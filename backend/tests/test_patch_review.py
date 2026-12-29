import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import HTTPException
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import preferences
from app.agents import runs
from app.agents import repository as repository_mcp
from app.agents.nodes import patch as proposals, validation
from app.agents.nodes.validation import checked_source, materialize
from app.agents.workflows.investigation import begin_repair
from app.ingestion.fixture import COMBINED_FILES, COMBINED_TESTS, SOURCE, TEST_PATH
from app.ingestion.repositories import repository_details, snapshot_source
from app.mcp_servers import validation as validation_server
from app.mcp_servers.validation import run_checks
from app.agents.nodes.patch import Edit, preview

CODE = "def eligible(age):\n    return age > 18\n"
SECTION = {"file_path": "src/user.py", "start_line": 1, "end_line": 2, "content": CODE.rstrip()}
EDIT = Edit(line=2, after="    return age >= 18")


def test_proposal_is_bound_to_one_source_range_and_parseable():
    proposal = preview(CODE, SECTION, EDIT)
    assert proposal["decision"] == "pending" and "+    return age >= 18" in proposal["diff"]
    assert preview(CODE, dict(SECTION, file_path="tests/test_user.py"), EDIT)
    for path in ("../bad.py", "src\\user.py", "setup.py", "config.ini", "src/file.py:extra", "src/aux.py"):
        with pytest.raises(ValueError):
            preview(CODE, dict(SECTION, file_path=path), EDIT)
    with pytest.raises(ValueError):
        preview(CODE, dict(SECTION, content="different"), EDIT)
    with pytest.raises(ValueError):
        preview(CODE, SECTION, Edit(line=2, after="    return age > 18  # no change"))
    with pytest.raises(ValueError):
        preview(CODE, SECTION, Edit(line=3, after="    return True"))
    with pytest.raises(SyntaxError):
        preview(CODE, SECTION, Edit(line=2, after="    return ("))


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_review_is_pinned_to_one_checkpoint(tmp_path, monkeypatch, decision):
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "local.sqlite3")
    snapshot = {"commit_sha": "b" * 40, "chunk_count": 1}
    monkeypatch.setattr(runs, "repository_details", lambda _: snapshot)
    saved = runs.start_investigation(runs.StartInvestigation(repository_id=7, issue="Boundary condition"))
    run_id = UUID(saved["run_id"])
    with runs.run_store() as (_, graph):
        graph.update_state(runs.config(str(run_id)), {"patch": preview(CODE, SECTION, EDIT),
                           "diagnosis": {"kind": "probable_cause"}}, as_node="propose_patch")
        graph.invoke(None, runs.config(str(run_id)))
    pending = runs.get_run(run_id)
    assert pending["status"] == "awaiting_approval"
    request = runs.PatchReview(decision=decision, checkpoint_id=pending["checkpoint_id"])
    snapshot["commit_sha"] = "c" * 40
    with pytest.raises(HTTPException) as changed:
        runs.decide_patch(run_id, request)
    assert changed.value.status_code == 409
    snapshot["commit_sha"] = saved["commit_sha"]
    reviewed = runs.decide_patch(run_id, request)
    assert reviewed["status"] == "reported"
    assert runs.get_patch(run_id)["decision"] == decision
    with pytest.raises(HTTPException) as replay:
        runs.decide_patch(run_id, request)
    assert replay.value.status_code == 409


def test_validation_bounds_and_trust_gate():
    from mcp.server.fastmcp.exceptions import ToolError

    baseline = run_checks(SOURCE, ["test_boundary"])
    assert len(baseline) == 1 and not baseline[0]["passed"]
    with pytest.raises(ToolError):
        run_checks(SOURCE + "# outside the approved exercise", ["test_boundary"])
    with pytest.raises(ToolError):
        run_checks(SOURCE, ["unlisted"])
    state = {"patch": {"validation": {"passed": False}}}
    for expected in (1, 2):
        state.update(begin_repair(state))
        assert state["repairs"] == expected
    assert begin_repair(state)["error"]
    assert runs.verification_status({"validation": {"passed": True, "results": [{}]}}).startswith("PARTIAL")


def test_workspace_rebuild_preserves_original_line_endings_and_checks_reviewed_diff():
    windows = CODE.replace("\n", "\r\n")
    patch = preview(windows, SECTION, EDIT)
    assert checked_source(windows, patch) == windows.replace("> 18", ">= 18")
    with pytest.raises(ValueError):
        checked_source(windows, {**patch, "after": "    return False"})
    with pytest.raises(ValueError):
        checked_source(CODE, {**patch, "file_path": "../unrelated.py"})


def test_download_keeps_the_last_hunk_and_labels_unverified_drafts(monkeypatch):
    proposal = preview(CODE.rstrip(), SECTION, EDIT)
    assert proposal["diff"].count("No newline at end of file") == 2
    legacy = {**preview(CODE, SECTION, EDIT), "commit_sha": "a" * 40, "filename": "owner-repo-boundary-fix.diff"}
    legacy["diff"] = legacy["diff"].rstrip("\n")
    monkeypatch.setattr(runs, "get_patch", lambda _: legacy)
    body = runs.export_diff(UUID(int=1)).body
    assert b"UNVERIFIED" in body and body.endswith(b"+    return age >= 18\n")


def test_filenames_use_readable_issue_metadata():
    metadata = {"repository_name": "Foo-Team/Bár_Repo", "issue": "Wrong AGE at 18: / boundary?", "issue_number": 42}
    assert runs.patch_filename(metadata) == "foo-team-bar-repo-issue-42-fix.diff"
    assert runs.patch_filename({**metadata, "issue_number": None}) == "foo-team-bar-repo-wrong-age-at-18-boundary-fix.diff"


def test_two_file_patch_review_apply_validate_and_export(tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "scenario.sqlite3")
    workspace = tmp_path / "validation"
    monkeypatch.setattr(validation, "WORKSPACES", workspace)
    saved = runs.validation_example(combined=True)
    run_id = UUID(saved["run_id"])
    primary = {"id": 1, "file_path": "eligibility.py", "symbol": "is_eligible", "kind": "source",
               "start_line": 1, "end_line": 3}
    evidence = {"review": {"sections": [primary], "sources": [1], "sufficient": True, "observation": "Age 18 is excluded."},
                "diagnosis": {"kind": "probable_cause", "explanation": "The boundary excludes 18.", "sources": [1]}}

    @asynccontextmanager
    async def isolated_session(name):
        code = ("import sys; from pathlib import Path; from app import preferences; "
                "preferences.DATABASE = Path(sys.argv[1]); "
                f"from app.mcp_servers import {name} as tools; ")
        if name == "validation":
            code += "tools.WORKSPACES = Path(sys.argv[2]); "
        params = StdioServerParameters(
            command=sys.executable, args=["-c", code + "tools.server.run()", str(preferences.DATABASE), str(workspace)],
            cwd=str(Path(runs.__file__).resolve().parents[2]),
        )
        async with asyncio.timeout(30), stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            yield session

    edits = [{"target": 1, "line": 3, "after": "    return age >= 18"},
             {"target": 2, "line": 5, "after": '    assert is_eligible(18) is True, "Age 18 must qualify"'}]
    monkeypatch.setattr(repository_mcp, "local_session", isolated_session)
    monkeypatch.setattr(validation, "local_session", isolated_session)

    def model_response(system, payload, schema, **kwargs):
        assert [row["path"] for row in payload["targets"][:2]] == ["eligibility.py", TEST_PATH]
        assert 5 in payload["targets"][1]["numbered_source"]
        return json.dumps({"edits": edits})

    monkeypatch.setattr(proposals, "generate_json", model_response)
    for operation in ("create", "delete", "rename"):
        with pytest.raises(ValueError):
            proposals.Proposal.model_validate({"edits": [{**edits[0], "operation": operation, "path": "extra.py"}]})
    draft = proposals.propose_patch({**saved, **evidence})
    assert len(draft["patch"]["changes"]) == 2
    with runs.run_store() as (_, graph):
        graph.update_state(runs.config(str(run_id)), {**evidence, **draft}, as_node="propose_patch")
        graph.invoke(None, runs.config(str(run_id)))
    pending = runs.get_run(run_id)
    assert pending["patch"]["files_modified"] == pending["patch"]["additions"] == pending["patch"]["deletions"] == 2
    revised = runs.revise_patch(run_id, runs.Revision(checkpoint_id=pending["checkpoint_id"], file_path=TEST_PATH,
                                                    replacement=edits[1]["after"].replace('qualify"', 'qualify."')))
    assert revised["patch"]["changes"][0]["diff"] == pending["patch"]["changes"][0]["diff"]
    restored = runs.revise_patch(run_id, runs.Revision(checkpoint_id=revised["checkpoint_id"], file_path=TEST_PATH,
                                                     replacement=edits[1]["after"]))
    approved = runs.decide_patch(run_id, runs.PatchReview(checkpoint_id=restored["checkpoint_id"], decision="approved"))

    broken = {**approved["patch"], "changes": [{**change, "after": "    return False"} if change["file_path"] == TEST_PATH
                                              else change for change in approved["patch"]["changes"]]}
    with pytest.raises(ValueError):
        materialize({**approved, "patch": broken}, str(run_id))
    assert not workspace.exists()

    applied = runs.apply_patch_copy(run_id, runs.Checkpoint(checkpoint_id=approved["checkpoint_id"]))
    copy = workspace / str(run_id) / applied["patch"]["workspace"]["id"]
    assert (copy / "eligibility.py").read_text() == SOURCE.replace("> 18", ">= 18")
    assert (copy / TEST_PATH).read_text() == COMBINED_TESTS.replace("is False, \"Age 18", "is True, \"Age 18")
    assert not run_checks((copy / "eligibility.py").read_text(), ["test_boundary"], COMBINED_TESTS)[0]["passed"]
    assert not run_checks(SOURCE, ["test_boundary"], (copy / TEST_PATH).read_text())[0]["passed"]

    validated = runs.run_selected_tests(run_id, runs.TestSelection(checkpoint_id=applied["checkpoint_id"],
                                                                  tests=list(validation_server.CASES)))
    assert validated["patch"]["verification"] == "VERIFIED on controlled fixture"
    download = runs.export_diff(run_id)
    filename = validated["patch"]["filename"]
    assert f'filename="{filename}"' in download.headers["content-disposition"]
    assert filename.encode() in runs.final_report(run_id).body
    clone = tmp_path / "clone"
    clone.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=clone, check=True)
    subprocess.run(["git", "config", "--local", "core.autocrlf", "false"], cwd=clone, check=True)
    for path, body in COMBINED_FILES.items():
        destination = clone / path
        destination.parent.mkdir(exist_ok=True, parents=True)
        destination.write_bytes(body)
    patch_file = clone / filename
    patch_file.write_bytes(download.body)
    subprocess.run(["git", "apply", "--check", "--", filename], cwd=clone, check=True)
    subprocess.run(["git", "apply", "--", filename], cwd=clone, check=True)
    snapshot = repository_details(saved["repository_id"])
    for path, original in COMBINED_FILES.items():
        assert (clone / path).read_bytes() == (copy / path).read_bytes() != original
        assert snapshot_source(snapshot, path).encode() == original
