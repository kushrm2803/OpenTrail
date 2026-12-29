from contextlib import closing

import pytest

from app.ingestion import repositories
from app.ingestion.python_parser import parse_python
from app.intelligence.dependency_graph import build_graph, related_code


def test_relative_import_aliases_inheritance_and_inferred_methods():
    files = [
        {"path": "src/pkg/base.py", **parse_python("class Parent: pass\ndef save(): pass")},
        {"path": "src/pkg/service.py", **parse_python("""from .base import Parent as Base
import pkg.base as db
class Child(Base):
    def run(self):
        self.save()
        db.save()
        self.store.save()
    def save(self): pass
""")},
        {"path": "broken.py", **parse_python("def broken(")},
    ]
    graph = build_graph(files)
    links = {
        (graph.nodes[a]["symbol"], data["relation"], graph.nodes[b]["symbol"], data["confidence"])
        for a, b, data in graph.edges(data=True)
    }
    assert ("Child", "inherits", "Parent", "static") in links
    assert ("", "imports", "Parent", "static") in links
    assert ("Child.run", "calls", "Child.save", "inferred") in links
    assert ("Child.run", "calls", "save", "static") in links
    assert [item["name"] for item in graph.graph["unresolved"]] == ["self.store.save"]
    assert graph.graph["skipped_files"] == ["broken.py"]


def test_conditional_imports_and_unknown_calls_stay_unresolved():
    files = [
        {"path": "fast.py", **parse_python("def run(): pass")},
        {"path": "slow.py", **parse_python("def run(): pass")},
        {"path": "main.py", **parse_python("""if enabled:
    from fast import run
else:
    from slow import run
def start():
    run()
    external.run()
""")},
    ]
    graph = build_graph(files)
    assert {edge["relation"] for _, _, edge in graph.edges(data=True)} == {"imports"}
    assert {item["name"] for item in graph.graph["unresolved"]} == {"run", "external.run"}


def test_context_is_bounded_and_pinned_to_the_index(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "test.sqlite3")
    snapshot = {"id": 42, "commit_sha": "a" * 40, "files": [{"path": "api.py"}]}
    repositories.repository_details(42)
    with closing(repositories.open_database()) as database, database:
        database.execute("INSERT INTO repositories (id, commit_sha, files) VALUES (42, ?, '[]')",
                         (snapshot["commit_sha"],))

    def blobs(directory, files):
        yield files[0], b"def helper(): pass\n@decorate\ndef first():\n    helper()\n    helper()\ndef second(): first()"

    monkeypatch.setattr(repositories, "read_blobs", blobs)
    saved = repositories.index_python(snapshot)
    graph = build_graph(repositories.repository_structure(saved))
    result = related_code(saved, graph, "api.py", 2, limit=1)
    assert result["center"]["symbol"] == "first"
    assert result["total_related"] == 2 and len(result["related"]) == 1
    assert result["related"][0]["content"] == "def helper(): pass"
    unbounded = related_code(saved, graph, "api.py", 4, limit=5)
    assert [(item["symbol"], item["direction"]) for item in unbounded["related"]] == [
        ("helper", "outgoing"), ("second", "incoming"),
    ]
    assert related_code(dict(saved, commit_sha="b" * 40), graph, "api.py", 4, 5)["related"] == []
    with pytest.raises(LookupError):
        related_code(saved, graph, "missing.py", 1, 5)
