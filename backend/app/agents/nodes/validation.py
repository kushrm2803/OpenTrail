import asyncio
from pathlib import Path
from subprocess import SubprocessError
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig

from ...ingestion.fixture import COMBINED_ID, COMBINED_TESTS, FIXTURES, TEST_PATH, TESTS
from ...ingestion.repositories import repository_details, snapshot_source
from ...mcp_servers.validation import CASES, TRUSTED, WORKSPACES, workspace_digest
from ..repository import local_session
from .patch import Edit, assemble_patch, patch_changes, preview


def pinned_snapshot(state: dict) -> dict:
    snapshot = repository_details(state["repository_id"])
    if not snapshot or snapshot["commit_sha"] != state["commit_sha"]:
        raise ValueError("The pinned commit changed.")
    return snapshot


def revise(state: dict, replacement: str, path: str | None = None) -> dict:
    saved = state["patch"]
    changes = patch_changes(saved)
    if path is None and len(changes) == 1:
        path = changes[0]["file_path"]
    selected = next((change for change in changes if change["file_path"] == path), None)
    if selected is None:
        raise ValueError("Choose a file in the proposed patch.")
    row = selected["start_line"]
    section = {"file_path": path, "start_line": row, "end_line": row, "content": selected["before"]}
    updated = preview(snapshot_source(pinned_snapshot(state), path), section, Edit(line=row, after=replacement))
    if updated["after"] == selected["after"]:
        raise ValueError("The diff is identical.")
    return assemble_patch([updated if change is selected else change for change in changes], saved.get("test"))


def trusted_example(state: dict) -> bool:
    fixture = FIXTURES.get(state["repository_id"])
    return bool(fixture and state["commit_sha"] == fixture[1])


def apply_copy(state: dict, config: RunnableConfig) -> dict:
    try:
        return materialize(state, config["configurable"]["thread_id"])
    except (OSError, ValueError, RuntimeError, SyntaxError, LookupError, SubprocessError):
        return {"error": "Could not copy the approved change. Check the saved commit and available disk space."}


def materialize(state: dict, run_id: str) -> dict:
    patch = state["patch"]
    if patch["decision"] != "approved" or patch.get("workspace"):
        raise ValueError("Approve this exact draft first.")
    changes = patch_changes(patch)
    if assemble_patch(changes)["diff"].rstrip("\n") != patch["diff"].rstrip("\n"):
        raise ValueError("Reviewed patch mismatch.")
    snapshot = pinned_snapshot(state)
    files = {change["file_path"]: checked_source(snapshot_source(snapshot, change["file_path"]), change).encode("utf-8")
             for change in changes}
    choices = []
    if trusted_example(state) and files.get("eligibility.py", b"").decode("utf-8") in TRUSTED:
        combined = state["repository_id"] == COMBINED_ID
        if combined:
            for name in ("eligibility.py", TEST_PATH):
                if name not in files:
                    files[name] = snapshot_source(snapshot, name).encode("utf-8")
        if ((not combined and files.keys() == {"eligibility.py"}) or
                (combined and files.keys() == {"eligibility.py", TEST_PATH}
                 and files[TEST_PATH].decode("utf-8") in {TESTS, COMBINED_TESTS})):
            choices = [{"name": key, "purpose": value} for key, value in CASES.items()]
    parent = WORKSPACES / str(UUID(run_id))
    if parent.resolve() != parent:
        raise ValueError("Unsafe workspace")
    parent.mkdir(exist_ok=True, parents=True)
    folder = parent / str(uuid4())
    with TemporaryDirectory(dir=parent) as staging:
        copy = Path(staging) / "copy"
        for name, body in files.items():
            destination = copy / name
            if destination.resolve() != destination:
                raise ValueError("Unsafe destination")
            destination.parent.mkdir(exist_ok=True, parents=True)
            with destination.open("xb") as handle:
                handle.write(body)
        copy.rename(folder)
    info = {"id": folder.name, "digest": workspace_digest(files),
            "path": folder.relative_to(WORKSPACES.parents[1]).as_posix()}
    return {"patch": {**patch, "workspace": info, "checks": choices}, "error": None}


def checked_source(source: str, patch: dict) -> str:
    line = patch["start_line"]
    section = {"file_path": patch["file_path"], "start_line": line, "end_line": line, "content": patch["before"]}
    rebuilt = preview(source, section, Edit(line=line, after=patch["after"]))
    if rebuilt["diff"].rstrip("\n") != patch["diff"].rstrip("\n"):
        raise ValueError("Reviewed diff mismatch")
    lines = source.splitlines(keepends=True)
    ending = lines[line - 1][len(patch["before"]):]
    lines[line - 1] = patch["after"].replace("\n", ending or "\n") + ending
    return "".join(lines)


async def validation_results(state: dict, run_id: str) -> dict:
    copy = state["patch"]["workspace"]
    async with local_session("validation") as session:
        result = await session.call_tool("validate_fixture", {
            "run_id": run_id, "workspace_id": copy["id"], "digest": copy["digest"], "tests": state["selection"],
            "combined": state["repository_id"] == COMBINED_ID,
        })
        if result.isError or not result.structuredContent:
            raise RuntimeError("The trusted runner refused this workspace or test selection.")
        return result.structuredContent


def validate(state: dict, config: RunnableConfig) -> dict:
    patch = state["patch"]
    if (not trusted_example(state) or patch.get("decision") != "approved" or not patch.get("workspace")
            or not patch.get("checks") or not state.get("selection")):
        return {"error": "Approved fixture and test selection required."}
    try:
        result = asyncio.run(validation_results(state, config["configurable"]["thread_id"]))
        previous = patch.get("validation")
        if previous:
            combined = {row["name"]: (before, row) for batch in (previous, result)
                        for before, row in zip(batch["baseline"], batch["results"], strict=True)}
            result = {"baseline": [pair[0] for pair in combined.values()],
                      "results": [pair[1] for pair in combined.values()],
                      "passed": all(row["passed"] for _, row in combined.values())}
        return {"patch": {**patch, "validation": result}, "error": None}
    except (OSError, RuntimeError, TimeoutError, ExceptionGroup, SubprocessError):
        return {"error": "Validation stopped. Verify the approved copy and retry the selected checks."}
