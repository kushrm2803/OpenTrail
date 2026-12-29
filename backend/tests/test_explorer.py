from contextlib import closing

import pytest
from fastapi import HTTPException

from app.ingestion import repositories
from app.main import get_source
from app.rag.onboarding import guide_actions, guide_files


def test_onboarding_extracts_workflow_and_keeps_missing_steps_visible():
    path = ".github/CONTRIBUTING.md"
    assert repositories.relevant_path(path)
    assert not repositories.relevant_path(".github/workflows/build.yml")
    body = """# Contributing
1. Fork this repository on GitHub.
2. Clone your fork locally.
   git clone https://github.com/example/project.git
3. Create a branch for your changes.
   python -m pip install -e .
   python -m pytest
4. Open a pull request with the issue number.
5. Reply to reviewer comments in the pull request conversation.
"""
    guide = guide_actions([(path, body)])
    workflow = guide["workflow"]
    assert all(workflow.values())
    assert any(step["copy"] for step in workflow["clone"])
    assert workflow["review"][0]["path"] == path and workflow["review"][0]["line"] == 9
    assert guide["setup"][0]["text"] == "python -m pip install -e ."
    assert guide["testing"][0]["text"] == "python -m pytest"
    assert guide_actions([("README.md", "# Example")])["workflow"]["review"] == []


def test_onboarding_keeps_older_selective_snapshots_on_their_local_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(repositories, "REPOS", tmp_path)
    pack = tmp_path / "9" / "objects" / "pack"
    pack.mkdir(parents=True)
    (pack / "pack-snapshot.promisor").touch()
    monkeypatch.setattr(repositories, "git", lambda *args, **kwargs: pytest.fail("Do not look up missing blobs."))
    files = [{"path": "README.md"}]
    assert guide_files({"id": 9, "commit_sha": "a" * 40, "limited": 0, "files": files}) == files


def test_explorer_reads_only_a_pinned_eligible_blob(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "browser.sqlite3")
    assert repositories.imported_repositories() == []
    repositories.repository_details(9)
    commit = "a" * 40
    manifest = '[{"path":"src/example.py","blob":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","bytes":5}]'
    with closing(repositories.open_database()) as db, db:
        db.execute("INSERT INTO repositories (id, commit_sha, files, chunk_count) VALUES (?, ?, ?, 0)", (9, commit, manifest))
    assert repositories.imported_repositories()[0]["selected_files"] == 1
    requests = []

    def read(directory, command, option, *, data):
        requests.append(data)
        assert command == "cat-file" and option == "--batch"
        return b"b" * 40 + b" blob 5\nhello\n"

    monkeypatch.setattr(repositories, "git", read)
    for path, sha, status in [
        ("../example.py", commit, 404),
        ("src/.env", commit, 404),
        ("src/example.py", "c" * 40, 409),
    ]:
        with pytest.raises(HTTPException) as error:
            get_source(9, path, sha)
        assert error.value.status_code == status
    assert requests == []
    assert get_source(9, "src/example.py", commit)["content"] == "hello"
    assert requests == [b"b" * 40 + b"\n"]
