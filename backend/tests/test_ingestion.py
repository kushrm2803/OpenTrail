import json
from contextlib import closing

import pytest

from app.ingestion import repositories
from app.ingestion.python_parser import parse_python
from app.intelligence.dependency_graph import build_graph


def test_symbol_locations_and_scoped_calls():
    source = '''"""Local example."""
from .helpers import (
    clean as normalize,
)
class Handler(base.Parent[str]):
    """Handles a request."""
    @register()
    async def process(self, data=default()):
        def convert():
            return normalize(data)
        return self.save(convert())
'''
    result = parse_python(source)
    module, handler, process, convert = result["symbols"]
    assert module["imports"] == [
        {"statement": "from .helpers import clean as normalize", "start_line": 2, "end_line": 4}
    ]
    assert handler["bases"] == ["base.Parent"]
    assert handler["docstring"] == "Handles a request."
    assert [call["name"] for call in handler["calls"]] == ["register", "default"]
    assert process["kind"] == "method" and process["async"]
    assert (process["name"], process["start_line"], process["end_line"]) == ("Handler.process", 8, 11)
    assert [call["name"] for call in process["calls"]] == ["self.save", "convert"]
    assert convert["name"] == "Handler.process.convert"
    assert convert["kind"] == "function"
    assert convert["calls"] == [{"name": "normalize", "start_line": 10, "end_line": 10}]


def test_index_keeps_valid_symbols_when_one_file_fails(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "test.sqlite3")
    monkeypatch.setattr(repositories, "REPOS", tmp_path / "repos")
    snapshot = {"id": 7, "commit_sha": "a" * 40, "files": [{"path": "good.pyi"}, {"path": "bad.py"}]}
    repositories.repository_details(7)
    with repositories.open_database() as database:
        database.execute("INSERT INTO repositories (id, commit_sha, files) VALUES (7, ?, '[]')",
                         (snapshot["commit_sha"],))
    def blobs(directory, files):
        yield files[0], b"def public(x: int) -> int: ..."
        yield files[1], b"def broken("

    monkeypatch.setattr(repositories, "read_blobs", blobs)
    repositories.index_python(snapshot)
    broken, good = repositories.repository_structure(snapshot)
    assert broken["error"] == "Syntax error at line 1" and not broken["symbols"]
    assert good["symbols"][1]["name"] == "public"
    assert repositories.repository_details(7)["indexed_at"]
    assert repositories.repository_structure(dict(snapshot, commit_sha="b" * 40)) == []


def test_filter_only_reads_bounded_regular_files(monkeypatch, tmp_path):
    entries = [
        ("src/math.py", b"def add(a, b): return a + b", "100644"),
        ("docs/start.md", b"# Start", "100644"),
        ("docs/link.md", b"../outside", "120000"),
        ("nested/.env.py", b"ignored", "100644"),
        ("vendor/app.py", b"ignored", "100644"),
        ("package/.venv/tool.py", b"ignored", "100644"),
        ("config.py", b"ignored", "100644"),
        ("assets/banner.md", b"ab\0cd", "100644"),
        ("src/generated.py", b"data", "100644"),
        ("src/large.py", b"x" * 262145, "100644"),
        ("unsafe.py", b'password = "example"', "100644"),
        ("dependency", b"", "160000"),
    ]
    tree = bytearray()
    blobs = {}
    for index, (name, body, mode) in enumerate(entries):
        oid = f"{index:040x}".encode()
        size = str(len(body)).encode()
        kind = b"commit" if mode == "160000" else b"blob"
        tree.extend(mode.encode() + b" " + kind + b" " + oid + b" " + size + b"\t" + name.encode() + b"\0")
        blobs[oid] = oid + b" blob " + size + b"\n" + body + b"\n"

    def git(directory, command, *args, data=b""):
        if command == "ls-tree":
            return bytes(tree)
        assert command == "cat-file"
        assert [int(oid, 16) for oid in data.splitlines()] == [10, 0, 7, 1]
        return b"".join(blobs[oid] for oid in data.splitlines())

    monkeypatch.setattr(repositories, "git", git)
    files, total, limited = repositories.filter_files(tmp_path, "a" * 40)
    assert total == len(entries) and not limited
    assert [file["path"] for file in files] == ["src/math.py", "docs/start.md"]


def test_failed_import_leaves_no_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "test.sqlite3")
    monkeypatch.setattr(repositories, "REPOS", tmp_path / "repos")

    def failed_clone(directory, *args, **kwargs):
        (directory / "snapshot").mkdir()
        raise ValueError("Interrupted clone")

    monkeypatch.setattr(repositories, "git", failed_clone)
    with pytest.raises(ValueError, match="Invalid GitHub"):
        repositories.import_repository(42, "example/../outside", 20)
    with pytest.raises(ValueError, match="Interrupted clone"):
        repositories.import_repository(42, "example/project", 20)
    assert repositories.repository_details(42) is None
    assert not list(repositories.REPOS.iterdir())


def test_large_import_uses_tree_hash_and_fetches_only_selected_blobs(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "test.sqlite3")
    monkeypatch.setattr(repositories, "REPOS", tmp_path / "repos")
    commit, tree_sha, blob = "a" * 40, "b" * 40, "c" * 40
    body = b"def main(): pass\n"
    manifest = {"sha": tree_sha, "truncated": True, "tree": [
        {"type": "blob", "mode": "100644", "path": "src/app.py", "size": len(body), "sha": blob},
        {"type": "blob", "mode": "100644", "path": "vendor/big.py", "size": 2, "sha": "d" * 40},
    ]}
    fetched = []

    def git(directory, *args, data=b"", network=False):
        if args[0] == "clone":
            assert network and "--filter=blob:none" in args
            (directory / "snapshot").mkdir()
        elif args[0] == "symbolic-ref":
            return b"main\n"
        elif args[0] == "rev-parse":
            assert args[-1] in {"HEAD^{commit}", f"{commit}^{{tree}}"}
            return (tree_sha if args[-1].endswith("{tree}") else commit).encode()
        elif "fetch" in args:
            assert network and data == (blob + "\n").encode()
            fetched.append(data)
        else:
            assert args == ("cat-file", "--batch") and not network
            return f"{blob} blob {len(body)}\n".encode() + body + b"\n"

    monkeypatch.setattr(repositories, "git", git)
    with pytest.raises(ValueError, match="different tree"):
        repositories.import_repository(42, "example/project", 100_001, lambda _: {**manifest, "sha": commit})
    assert not fetched

    def fetch_tree(requested_sha):
        assert requested_sha == tree_sha
        return manifest

    imported = repositories.import_repository(42, "example/project", 100_001, fetch_tree)
    assert imported["commit_sha"] == commit and imported["limited"]
    assert imported["chunk_count"] == 1 and len(fetched) == 1
    assert [file["path"] for file in imported["files"]] == ["src/app.py"]


def test_interrupted_index_hides_snapshot_and_resumes_at_batch(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "test.sqlite3")
    monkeypatch.setattr(repositories, "REPOS", tmp_path / "repos")
    (repositories.REPOS / "42").mkdir(parents=True)
    commit = "a" * 40
    files = [{"path": f"src/example/file{i}.py"} for i in range(repositories.FILE_BATCH_SIZE + 1)]
    repositories.repository_details(42)
    with closing(repositories.open_database()) as db, db:
        db.execute("INSERT INTO repositories (id, commit_sha, files) VALUES (42, ?, ?)",
                   (commit, json.dumps(files)))

    batches = []

    def blobs(directory, batch):
        batches.append([file["path"] for file in batch])
        if len(batches) == 2:
            raise OSError("Interrupted read")
        for file in batch:
            if file == files[-1]:
                yield file, b"from .file0 import example\ndef caller(): example()\n"
            else:
                yield file, b"def example(): pass\n"

    monkeypatch.setattr(repositories, "read_blobs", blobs)
    with pytest.raises(OSError, match="Interrupted"):
        repositories.saved_snapshot(42)
    assert repositories.imported_repositories() == []
    assert repositories.repository_details(42) is None
    assert repositories.import_progress(42) == {"stage": "indexing", "done": len(files) - 1, "total": len(files)}
    resumed = repositories.saved_snapshot(42)
    assert batches[1] == batches[2] == [files[-1]["path"]]
    assert resumed["chunk_count"] == len(files) + 1
    structure = repositories.repository_structure(resumed)
    assert len(structure) == len(files)
    graph = build_graph(structure)
    assert any(
        graph.nodes[caller]["file_path"] == files[-1]["path"]
        and graph.nodes[target]["file_path"] == files[0]["path"]
        and edge["relation"] == "calls"
        for caller, target, edge in graph.edges(data=True)
    )
    assert repositories.import_progress(42) == {"stage": "ready"}
