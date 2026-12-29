import pytest

from app.rag import qa


@pytest.mark.parametrize("raw", [
    'not JSON',
    '{"answer":"Invented","sources":[]}',
    '{"answer":"Wrong","sources":[0]}',
    '{"answer":"Wrong","sources":[1,2]}',
    '{"answer":"Wrong","sources":[true]}',
    '{"answer":"Wrong","sources":["1"]}',
])
def test_unsupported_or_invalid_citations_are_rejected(raw):
    assert qa.verified_answer(raw, [{"id": 1}]) == {"answer": qa.NO_ANSWER, "sources": []}


def test_citations_come_from_local_sections_only():
    source = {"id": 1, "file_path": "api.py", "content": "def read(): pass", "start_line": 8}
    raw = '{"answer":"Defines read.","sources":[1,1],"file_path":"fake.py","start_line":1}'
    assert qa.verified_answer(raw, [source]) == {"answer": "Defines read.", "sources": [source]}


def test_explicit_symbol_gets_its_helper_and_exact_line_range(monkeypatch):
    snapshot = {"id": 11, "commit_sha": "a" * 40, "indexed_at": "now"}
    function = {"symbol": "load_data", "file_path": "io.py", "start_line": 8,
                "content": "def load_data():\n    return parse()"}
    helper = {"symbol": "parse", "file_path": "utils.py", "direction": "outgoing",
              "start_line": 12, "content": "def parse():\n    return 0\n" + "x" * 2300}
    test = dict(function, file_path="tests.py", symbol="test_load_data")
    monkeypatch.setattr(qa, "hybrid_search", lambda *_: [test, function, helper])
    monkeypatch.setattr(qa, "snapshot_graph", lambda *_: None)

    def context(current, graph, path, line, limit):
        assert current == snapshot and path == "io.py" and line == 8
        return {"related": [helper]}

    monkeypatch.setattr(qa, "related_code", context)
    first, second = qa.retrieve_evidence(snapshot, "What does load_data() call?")
    assert first["symbol"] == "load_data" and first["end_line"] == 9
    assert second["content"] == "def parse():\n    return 0"
    assert second["end_line"] == 13 and second["id"] == 2
