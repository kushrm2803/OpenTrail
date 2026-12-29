import os
from contextlib import closing
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app import preferences
from app.agents.nodes import planning
from app.agents.nodes.planning import validate_plan
from app.agents.runs import (
    Checkpoint, create_plan,
    ResumeInvestigation, StartInvestigation, final_report, get_run, recent_runs, resume_run, start_investigation,
)
from app.ingestion.repositories import repository_details


def test_plan_only_uses_saved_definition_locations():
    candidate = {"query": "Api.load", "file_path": "src/api.py", "start_line": 5, "end_line": 10}
    raw = """{"steps":[{"target":1,"check":"return value","file_path":"other.py","start_line":1},
                       {"target":1,"check":"callers"}]}"""
    assert validate_plan(raw, [candidate]) == [{**candidate, "check": "return value"}]
    for invalid in ['{"steps":[{"target":0,"check":"callers"}]}',
                    '{"steps":[{"target":2,"check":"callers"}]}',
                    '{"steps":[{"target":1,"check":"execute patch"}]}', 'not json']:
        with pytest.raises(ValueError):
            validate_plan(invalid, [candidate])


def test_explicit_script_can_be_selected_without_named_functions(monkeypatch):
    files = [{"path": "bench.py", "symbols": [{"name": "", "start_line": 1, "end_line": 30, "docstring": None}]},
             {"path": "text.py", "symbols": [{"name": "escape", "start_line": 10, "end_line": 14,
                                               "docstring": "Returns a string."}]}]
    monkeypatch.setattr(planning, "repository_structure", lambda _: files)
    result = planning.plan_investigation({"repository_id": 1, "commit_sha": "a" * 40,
                                          "issue": "Extra escape warnings from `bench.py`"})
    assert result["plan"] == [{"query": "bench.py", "file_path": "bench.py", "start_line": 1,
                              "end_line": 30, "check": "control flow"}]


def test_unmatched_issue_pauses_without_using_search_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "local.sqlite3")
    repository_details(8)
    with closing(preferences.open_database()) as db, db:
        db.execute("INSERT INTO repositories (id, files, commit_sha, chunk_count) VALUES (8, '[]', ?, 2)",
                   ("c" * 40,))
        db.execute("CREATE TABLE code_symbols (repository_id INTEGER, file_path TEXT, commit_sha TEXT, analysis TEXT)")
    saved = start_investigation(StartInvestigation(repository_id=8, issue="Where is the issue?"))
    run_id = UUID(saved["run_id"])
    request = Checkpoint(checkpoint_id=saved["checkpoint_id"])
    paused = create_plan(run_id, request)
    assert paused["status"] == "awaiting_query" and paused["error"]
    assert paused["searches"] == [] and not paused.get("plan")
    assert get_run(run_id) == paused
    with pytest.raises(HTTPException) as replay:
        create_plan(run_id, request)
    assert replay.value.status_code == 409


def test_paused_run_reopens_and_rejects_changed_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "local.sqlite3")
    repository_details(12)
    with closing(preferences.open_database()) as db, db:
        db.execute("""INSERT INTO repositories (id, files, commit_sha, chunk_count)
                      VALUES (12, '[]', ?, 4)""", ("a" * 40,))
    saved = start_investigation(StartInvestigation(repository_id=12, issue="Review input validation"))
    assert saved["status"] == "awaiting_query"
    assert recent_runs(12)["runs"][0]["run_id"] == saved["run_id"]
    assert recent_runs(14)["runs"] == []
    run_id = UUID(saved["run_id"])
    assert get_run(run_id) == saved


def test_partial_coverage_survives_reopening_the_report(tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "local.sqlite3")
    repository_details(12)
    with closing(preferences.open_database()) as db, db:
        db.execute("INSERT INTO repositories (id, files, commit_sha, chunk_count, limited) VALUES (12, '[]', ?, 4, 1)",
                   ("a" * 40,))
    saved = start_investigation(StartInvestigation(repository_id=12, issue="Review input validation"))
    run_id = UUID(saved["run_id"])
    assert saved["partial_snapshot"] is True
    with closing(preferences.open_database()) as db, db:
        db.execute("UPDATE repositories SET limited=0, commit_sha=? WHERE id=12", ("b" * 40,))
    assert get_run(run_id)["partial_snapshot"] is True
    assert b"Partial snapshot. This investigation covers the selected files only." in final_report(run_id).body
    with pytest.raises(HTTPException) as stale:
        resume_run(run_id, ResumeInvestigation(query="validate", checkpoint_id=uuid4()))
    assert stale.value.status_code == 409
    with closing(preferences.open_database()) as db, db:
        db.execute("UPDATE repositories SET commit_sha=? WHERE id=12", ("b" * 40,))
    with pytest.raises(HTTPException) as changed:
        resume_run(run_id, ResumeInvestigation(query="validate", checkpoint_id=saved["checkpoint_id"]))
    assert changed.value.status_code == 409
    assert get_run(run_id) == saved


@pytest.mark.skipif(not os.getenv("OPENTRAIL_MARKUPSAFE_ID"), reason="Requires imported MarkupSafe")
def test_real_graph_and_mcp_search_survive_pause(tmp_path, monkeypatch):
    repository_id = int(os.environ["OPENTRAIL_MARKUPSAFE_ID"])
    snapshot = repository_details(repository_id)
    # Isolate the run store. The MCP subprocess reads the actual immutable snapshot.
    monkeypatch.setattr(preferences, "DATABASE", tmp_path / "runs.sqlite3")
    monkeypatch.setattr("app.agents.runs.repository_details", lambda rid: snapshot if rid == repository_id else None)
    saved = start_investigation(StartInvestigation(repository_id=repository_id, issue="How is None escaped?"))
    run_id = UUID(saved["run_id"])
    first = ResumeInvestigation(query="OpenTrailAbsentSymbol991", checkpoint_id=saved["checkpoint_id"])
    paused = resume_run(run_id, first)
    assert paused["status"] == "awaiting_query" and paused["searches"] == [first.query]
    with pytest.raises(HTTPException) as replay:
        resume_run(run_id, first)
    assert replay.value.status_code == 409
    next_request = ResumeInvestigation(query="escape_silent", checkpoint_id=paused["checkpoint_id"])
    finished = resume_run(run_id, next_request)
    assert finished["status"] == "evidence_ready"
    assert finished["evidence"][0]["symbol"] == "escape_silent"
    assert "content" not in finished["evidence"][0]
    assert get_run(run_id)["commit_sha"] == snapshot["commit_sha"]
    with pytest.raises(HTTPException) as completed:
        resume_run(run_id, ResumeInvestigation(query="escape", checkpoint_id=finished["checkpoint_id"]))
    assert completed.value.status_code == 409
