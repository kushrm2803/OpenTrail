import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import datetime, timezone
from itertools import batched
from pathlib import Path, PurePosixPath
from threading import Lock

from ..config import GITHUB_WEB_URL
from ..preferences import open_database
from ..rag import keyword_search
from .fixture import FIXTURE_ID, FIXTURES
from .chunker import code_chunks
from .python_parser import parse_python

LARGE_REPOSITORY_KB = 100_000
MAX_FILE_BYTES = 256 * 1024
MAX_SOURCE_BYTES = 20 * 1024 * 1024
MAX_FILES = 1000
FILE_BATCH_SIZE = 8
MIN_FREE_DISK_BYTES = 256 * 1024 * 1024

REPOS = Path(__file__).resolve().parents[3] / "workspace" / "repos"
IMPORT_LOCK = Lock()
SKIP_DIRS = {
    "node_modules", "__pycache__", "venv", "env", "site-packages", "build",
    "dist", "vendor", "generated", "third_party", "htmlcov", "target", "dist-packages",
}
SECRET = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-)[\w-]{16,}"
    rb"|AKIA[A-Z0-9]{16}|://[^\s/:]+:[^\s/@]+@"
    rb"|(?:secret|password|passwd|token|api[_-]?key|private[_-]?key)['\x22]?\s*[:=]\s*['\x22][^'\x22\n]+",
    re.I,
)


def git(directory: Path, *args: str, data: bytes = b"", network: bool = False) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https" if network else "")
    return subprocess.run(
        ["git", "-c", "core.hooksPath=NUL", "-c", "credential.helper=", *args],
        cwd=directory, env=env, input=data, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=True, timeout=60,
    ).stdout


def relevant_path(name: str) -> bool:
    path = PurePosixPath(name.lower())
    if path.is_absolute() or path.as_posix() != name.lower():
        return False
    if "\\" not in name and re.fullmatch(
        r"\.github/(?:(?:contributing|contribution|pull_request_template)(?:\.(?:md|rst|txt))?|pull_request_template/[\w-]+\.(?:md|rst|txt))",
        path.as_posix(),
    ):
        return True
    if "\\" in name or any(part.startswith(".") or part in SKIP_DIRS for part in path.parts):
        return False
    if any(word in path.name for word in ("credential", "secret", "password", "generated", "_pb2")):
        return False
    return (configuration(name) or path.name in {"readme", "contributing", "contribution", "readme.txt",
                                                "contributing.txt", "contribution.txt"}
            or path.suffix in {".py", ".pyi", ".md", ".rst"}) and path.name not in {
        "config.py", "settings.py", "local_settings.py", "conf.py",
    }


MANIFESTS = {"pyproject.toml", "setup.cfg", "tox.ini", "package.json", "pipfile", "environment.yml",
             "requirements.txt", "requirements-dev.txt", "dev-requirements.txt"}


def configuration(name: str) -> bool:
    path = PurePosixPath(name.lower())
    return path.name in MANIFESTS or ("requirements" in path.parts and path.suffix == ".txt")


def priority(item: dict) -> tuple:
    path = PurePosixPath(item["path"].lower())
    if path.name.startswith(("readme", "contribut", "development", "getting_started", "install", "quickstart",
                             "pull_request_template")) or path.parent.name == "pull_request_template" or configuration(item["path"]):
        group = 0
    elif path.suffix in {".py", ".pyi"}:
        group = 2 if {"test", "tests", "benchmarks", "examples", "docs"} & set(path.parts) else 1
    else:
        group = 3
    return group, len(path.parts), str(path)


def selected_files(entries: list[dict]) -> tuple[list[dict], bool]:
    candidates = []
    remaining = MAX_SOURCE_BYTES
    limited = False
    for item in sorted(entries, key=priority):
        if len(candidates) >= MAX_FILES or item["bytes"] > remaining:
            limited = True
            continue
        remaining -= item["bytes"]
        candidates.append(item)
    return candidates, limited


def load_manifest(directory: Path, commit: str, fetch_tree: Callable[[str], dict]) -> tuple[list[dict], int, bool]:
    tree_sha = git(directory, "rev-parse", "--verify", f"{commit}^{{tree}}").decode("ascii").strip()
    manifest = fetch_tree(tree_sha)
    if manifest.get("sha") != tree_sha or not isinstance(manifest.get("tree"), list):
        raise ValueError("GitHub returned a different tree for the pinned snapshot. Retry the import.")
    candidates = []
    total = 0
    for item in manifest["tree"]:
        if item.get("type") != "blob":
            continue
        total += 1
        name, size, oid = item["path"], item.get("size", 0), item["sha"]
        if (item["mode"] not in {"100644", "100755"} or not 0 < size <= MAX_FILE_BYTES
                or not relevant_path(name) or not re.fullmatch("[0-9a-f]{40}", oid)):
            continue
        candidates.append({"path": name, "blob": oid, "bytes": size})
    chosen, limited = selected_files(candidates)
    if chosen:
        # A single bulk fetch keeps Git from making one network request per missing blob.
        objects = dict.fromkeys(item["blob"] for item in chosen)
        git(directory, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "origin", "--no-tags",
            "--no-write-fetch-head", "--recurse-submodules=no", "--filter=blob:none", "--stdin",
            data="".join(oid + "\n" for oid in objects).encode("ascii"), network=True)
    return chosen, total, limited or bool(manifest.get("truncated"))


def filter_files(
    directory: Path, commit: str, fetch_tree: Callable[[str], dict] | None = None,
) -> tuple[list[dict], int, bool]:
    if fetch_tree is not None:
        candidates, total, limited = load_manifest(directory, commit, fetch_tree)
    else:
        entries = []
        tree = git(directory, "ls-tree", "-rlz", commit).split(b"\0")
        total = len(tree) - 1
        for record in tree:
            if not record:
                continue
            metadata, raw_name = record.split(b"\t", 1)
            mode, _, oid, size = metadata.split()
            if mode not in {b"100644", b"100755"} or not 0 < int(size) <= MAX_FILE_BYTES:
                continue
            try:
                name = raw_name.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if relevant_path(name):
                entries.append({"path": name, "blob": oid.decode(), "bytes": int(size)})
        candidates, limited = selected_files(entries)

    selected = [file for file, _ in selected_text(directory, candidates)]
    return selected, total, limited


def read_blobs(directory: Path, files: list[dict] | tuple[dict, ...]) -> Iterator[tuple[dict, bytes]]:
    fixture = FIXTURES.get(int(directory.name)) if directory.parent == REPOS and directory.name.isdecimal() else None
    if fixture:
        for file in files:
            yield file, fixture[2][file["path"]]
        return

    for batch in batched(files, FILE_BATCH_SIZE):
        yield from read_blob_batch(directory, batch)


def read_blob_batch(directory: Path, files: tuple[dict, ...]) -> Iterator[tuple[dict, bytes]]:
    # Read raw blobs by ID so Git never checks out files or applies content filters.
    ids = "".join(file["blob"] + "\n" for file in files)
    contents = git(directory, "cat-file", "--batch", data=ids.encode())
    offset = 0
    for file in files:
        size = file["bytes"]
        header = f"{file['blob']} blob {size}\n".encode()
        if not contents.startswith(header, offset):
            raise ValueError("Git returned incomplete repository data.")
        offset += len(header)
        body = contents[offset:offset + size]
        offset += size + 1
        if len(body) != size or contents[offset - 1:offset] != b"\n":
            raise ValueError("Git returned incomplete repository data.")
        yield file, body


def selected_text(directory: Path, files: list[dict]) -> Iterator[tuple[dict, str]]:
    for file, body in read_blobs(directory, files):
        if b"\0" in body or SECRET.search(body):
            continue
        try:
            yield file, body.decode("utf-8-sig")
        except UnicodeDecodeError:
            continue


def imported_repositories() -> list[dict]:
    with closing(open_database()) as database:
        if not database.execute("SELECT 1 FROM sqlite_master WHERE name='repositories'").fetchone():
            return []
        database.row_factory = sqlite3.Row
        columns = {column[1] for column in database.execute("PRAGMA table_info(repositories)")}
        if "chunk_count" not in columns:
            return []
        limited = "limited" if "limited" in columns else "0"
        rows = database.execute(f"""
            SELECT id, full_name, branch, commit_sha, imported_at, total_files, {limited} AS limited,
                   json_array_length(files) AS selected_files
            FROM repositories WHERE chunk_count IS NOT NULL ORDER BY imported_at DESC, id
        """)
        return [dict(row) for row in rows]


def snapshot_source(snapshot: dict, path: str) -> str:
    file = next((item for item in snapshot["files"] if item["path"] == path), None)
    if file is None:
        raise LookupError("File is outside the selected snapshot.")
    # Only the stored Git object ID crosses the process boundary.
    _, body = next(read_blobs(REPOS / str(snapshot["id"]), [file]))
    if SECRET.search(body) or b"\0" in body:
        raise LookupError("Source excluded by file filters.")
    return body.decode("utf-8-sig")


def repository_details(repository_id: int, *, include_pending: bool = False) -> dict | None:
    with closing(open_database()) as database, database:
        database.execute("""
            CREATE TABLE IF NOT EXISTS repositories (
                id INTEGER PRIMARY KEY, full_name TEXT, url TEXT, branch TEXT,
                commit_sha TEXT, imported_at TEXT, indexed_at TEXT, total_files INTEGER,
                files TEXT NOT NULL, chunk_count INTEGER, limited INTEGER NOT NULL DEFAULT 0
            )
        """)
        columns = {column[1] for column in database.execute("PRAGMA table_info(repositories)")}
        if "limited" not in columns:
            database.execute("ALTER TABLE repositories ADD COLUMN limited INTEGER NOT NULL DEFAULT 0")
        if "chunk_count" not in columns:
            database.execute("ALTER TABLE repositories ADD COLUMN chunk_count INTEGER")
        database.row_factory = sqlite3.Row
        row = database.execute("SELECT * FROM repositories WHERE id=?", (repository_id,)).fetchone()
    if row is None or (row["chunk_count"] is None and not include_pending):
        return None
    details = dict(row)
    details["files"] = json.loads(row["files"])
    return details


def index_python(snapshot: dict) -> dict:
    repository_id = snapshot["id"]
    scope = (repository_id, snapshot["commit_sha"])
    files = python_files(snapshot)
    with closing(open_database()) as database:
        with database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS code_symbols (
                    repository_id INTEGER NOT NULL, commit_sha TEXT NOT NULL, file_path TEXT NOT NULL,
                    analysis TEXT NOT NULL, PRIMARY KEY (repository_id, commit_sha, file_path)
                )
            """)
            database.execute("""
                CREATE TABLE IF NOT EXISTS repository_index_progress (
                    repository_id INTEGER PRIMARY KEY, commit_sha TEXT NOT NULL,
                    done INTEGER NOT NULL, chunks INTEGER NOT NULL
                )
            """)
            progress = database.execute(
                "SELECT done, chunks FROM repository_index_progress WHERE repository_id=? AND commit_sha=?", scope,
            ).fetchone()
            if progress is None:
                keyword_search.prepare_index(database, *scope)
                database.execute("DELETE FROM code_symbols WHERE repository_id=? AND commit_sha=?", scope)
                database.execute("INSERT OR REPLACE INTO repository_index_progress VALUES (?, ?, 0, 0)", scope)
        done, count = progress or (0, 0)
        for batch in batched(files[done:], FILE_BATCH_SIZE):
            with database:
                for file, body in read_blobs(REPOS / str(repository_id), batch):
                    source = body.decode("utf-8-sig")
                    analysis = parse_python(source)
                    count += keyword_search.store_chunks(database, snapshot, file["path"], code_chunks(source, analysis))
                    database.execute("INSERT INTO code_symbols VALUES (?, ?, ?, ?)",
                                     (*scope, file["path"], json.dumps(analysis)))
                done += len(batch)
                database.execute("UPDATE repository_index_progress SET done=?, chunks=? WHERE repository_id=? AND commit_sha=?",
                                 (done, count, *scope))
        indexed_at = datetime.now(timezone.utc).isoformat()
        with database:
            database.execute(
                "UPDATE repositories SET indexed_at=?, chunk_count=? WHERE id=? AND commit_sha=?",
                (indexed_at, count, *scope),
            )
            database.execute("DELETE FROM repository_index_progress WHERE repository_id=? AND commit_sha=?", scope)
    return {**snapshot, "indexed_at": indexed_at, "chunk_count": count}


def python_files(snapshot: dict) -> list[dict]:
    return [file for file in snapshot["files"] if file["path"].lower().endswith((".py", ".pyi"))]


def import_progress(repository_id: int) -> dict:
    snapshot = repository_details(repository_id, include_pending=True)
    if snapshot is None:
        return {"stage": "preparing"}
    if snapshot["chunk_count"] is not None:
        return {"stage": "ready"}
    with closing(open_database()) as database:
        progress = None
        if database.execute("SELECT 1 FROM sqlite_master WHERE name='repository_index_progress'").fetchone():
            progress = database.execute(
                "SELECT done FROM repository_index_progress WHERE repository_id=? AND commit_sha=?",
                (repository_id, snapshot["commit_sha"]),
            ).fetchone()
    return {"stage": "indexing", "done": progress[0] if progress else 0, "total": len(python_files(snapshot))}


def repository_structure(snapshot: dict) -> list[dict]:
    with closing(open_database()) as database:
        rows = database.execute(
            """SELECT file_path, analysis FROM code_symbols
               WHERE repository_id=? AND commit_sha=? ORDER BY file_path""",
            (snapshot["id"], snapshot["commit_sha"]),
        )
        return [{"path": path, **json.loads(analysis)} for path, analysis in rows]


def ensure_index(snapshot: dict) -> dict:
    if snapshot["chunk_count"] is not None:
        return snapshot
    return index_python(snapshot)


def saved_snapshot(repository_id: int) -> dict | None:
    with IMPORT_LOCK:
        existing = repository_details(repository_id, include_pending=True)
        if existing is None or not (REPOS / str(repository_id)).is_dir():
            return None
        return ensure_index(existing)


def open_fixture(repository_id: int = FIXTURE_ID) -> dict:
    name, revision, bodies, _ = FIXTURES[repository_id]
    with IMPORT_LOCK:
        snapshot = repository_details(repository_id, include_pending=True)
        if snapshot and snapshot["commit_sha"] == revision:
            return ensure_index(snapshot)
        files = [{"path": path, "bytes": len(body)} for path, body in bodies.items()]
        with closing(open_database()) as database, database:
            database.execute(
                """INSERT OR REPLACE INTO repositories
                   (id, full_name, url, branch, commit_sha, imported_at, total_files, files)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (repository_id, name, "", "fixture", revision,
                 datetime.now(timezone.utc).isoformat(), len(files), json.dumps(files)),
            )
        return index_python(repository_details(repository_id, include_pending=True))


def import_repository(
    repository_id: int, full_name: str, size_kb: int, fetch_tree: Callable[[str], dict] | None = None,
) -> dict:
    if repository_id in FIXTURES:
        raise ValueError("Reserved for the local validation example.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}", full_name):
        raise ValueError("Invalid GitHub repository name.")

    with IMPORT_LOCK:
        directory = REPOS / str(repository_id)
        existing = repository_details(repository_id, include_pending=True)
        if existing and directory.is_dir():
            return ensure_index(existing)
        if size_kb > LARGE_REPOSITORY_KB and fetch_tree is None:
            raise ValueError("The large project needs a GitHub file list. Retry the import.")
        url = f"{GITHUB_WEB_URL}/{full_name}"
        REPOS.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(REPOS).free < MIN_FREE_DISK_BYTES:
            raise ValueError("Free at least 256 MiB on the repository drive before importing.")
        with tempfile.TemporaryDirectory(dir=REPOS) as staging:
            snapshot = Path(staging) / "snapshot"
            filters = ["--filter=blob:none"] if fetch_tree is not None else []
            git(Path(staging), "clone", *filters, "--bare", "--depth=1", "--single-branch", "--no-tags",
                "--template=", "--", url + ".git", "snapshot", network=True)
            branch = git(snapshot, "symbolic-ref", "--short", "HEAD").decode().strip()
            commit = git(snapshot, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
            files, total, limited = filter_files(snapshot, commit, fetch_tree)
            if not files:
                raise ValueError("No eligible Python or documentation files found.")
            timestamp = datetime.now(timezone.utc).isoformat()
            with closing(open_database()) as database, database:
                database.execute(
                    """INSERT OR REPLACE INTO repositories
                       (id, full_name, url, branch, commit_sha, imported_at, total_files, files, limited)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repository_id, full_name, url, branch, commit, timestamp, total, json.dumps(files), limited),
                )
                if database.execute("SELECT 1 FROM sqlite_master WHERE name='repository_index_progress'").fetchone():
                    database.execute("DELETE FROM repository_index_progress WHERE repository_id=?", (repository_id,))
            snapshot.rename(directory)
        return index_python(repository_details(repository_id, include_pending=True))
