from contextlib import closing
import os
import sqlite3

import pytest

from app.ingestion.chunker import MAX_LINES, code_chunks
from app.ingestion.python_parser import parse_python
from app.preferences import open_database
from app.rag.keyword_search import prepare_index, search_code, store_chunks
from app.rag import semantic_search as retrieval


def test_fusion_preserves_exact_names_and_rewards_agreement(monkeypatch):
    exact = {"symbol": "escape", "file_path": "html.py", "start_line": 1}
    shared = dict(exact, symbol="html_escape", start_line=10)
    related = dict(exact, symbol="encode", start_line=12)
    monkeypatch.setattr(retrieval, "search_code", lambda *_: [exact, shared])
    monkeypatch.setattr(retrieval, "semantic_search", lambda *_: [related, shared])
    assert retrieval.hybrid_search({}, "escape", 2) == [exact, shared]
    assert retrieval.hybrid_search({}, "protect html", 3) == [shared, exact, related]


def test_vector_index_reuses_saved_batches_after_interruption(tmp_path):
    import numpy as np
    from qdrant_client import QdrantClient, models

    snapshot = {"id": 7, "commit_sha": "a" * 40, "indexed_at": "start", "chunk_count": 17}

    class Encoder:
        def __init__(self):
            self.batches = []

        def encode(self, texts, **kwargs):
            self.batches.append(len(texts))
            if self.batches == [16, 1]:
                raise RuntimeError("Interrupted embedding")
            return np.ones((len(texts), 2))

    with closing(sqlite3.connect(":memory:")) as database:
        database.row_factory = sqlite3.Row
        prepare_index(database, snapshot["id"], snapshot["commit_sha"])
        source = "def example(): pass"
        for i in range(snapshot["chunk_count"]):
            store_chunks(database, snapshot, f"src/file{i}.py", code_chunks(source, parse_python(source)))
        encoder = Encoder()
        path = str(tmp_path / "qdrant")
        with closing(QdrantClient(path=path)) as client:
            client.create_collection(retrieval.COLLECTION, vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
            with pytest.raises(RuntimeError, match="Interrupted"):
                retrieval.index_snapshot(database, snapshot, encoder, client)
            assert client.count(retrieval.COLLECTION).count == 16
        with closing(QdrantClient(path=path)) as client:
            scope = retrieval.index_snapshot(database, snapshot, encoder, client)
            assert client.count(retrieval.COLLECTION, count_filter=scope).count == 17
            retrieval.index_snapshot(database, snapshot, encoder, client)
            assert encoder.batches == [16, 1, 1]


@pytest.mark.skipif(os.getenv("OPENTRAIL_EMBEDDINGS") != "1", reason="Requires local BGE-small weights")
def test_local_retrieval_reuses_vectors_and_scopes_snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "local.sqlite3")
    monkeypatch.setattr(retrieval, "VECTOR_PATH", tmp_path / "qdrant")
    first = {"id": 1, "commit_sha": "a" * 40, "indexed_at": "first", "chunk_count": 1}
    second = dict(first, id=2)
    third = dict(first, commit_sha="b" * 40)
    sources = [
        (first, "def convert(s): return s.strip()"),
        (second, "def trim(s): return s.strip()"),
        (third, "def remove_spaces(s): return s.strip()"),
    ]
    with closing(open_database()) as database, database:
        for snapshot, source in sources:
            prepare_index(database, snapshot["id"], snapshot["commit_sha"])
            store_chunks(database, snapshot, "example.py", code_chunks(source, parse_python(source)))
    encoder, client = retrieval.local_runtime()
    try:
        for snapshot, source in sources:
            hit, = retrieval.semantic_search(snapshot, "remove leading whitespace", 5)
            assert hit["content"] == source
        assert client.count(retrieval.COLLECTION).count == 3
        assert retrieval.hybrid_search(first, "convert", 1)[0]["symbol"] == "convert"
        assert client.count(retrieval.COLLECTION).count == 3
    finally:
        client.close()
        retrieval.local_runtime.cache_clear()


def test_decorated_and_nested_symbols_cover_source_once():
    source = """import sys

class Reader(Base):
    @route("text")
    def read(self):
        def decode(data):
            return data.strip()
        return decode(self.body)

value = Reader()
"""
    chunks = list(code_chunks(source, parse_python(source)))
    assert [(item["symbol"], item["start_line"], item["end_line"]) for item in chunks] == [
        ("", 1, 1), ("Reader", 3, 3), ("Reader.read", 4, 5), ("Reader.read.decode", 6, 7),
        ("Reader.read", 8, 8), ("", 10, 10),
    ]
    assert [item["dependencies"] for item in chunks] == [
        ["import sys"], ["Base"], ["route"], ["data.strip"], ["decode"], ["Reader"],
    ]
    assert chunks[2]["content"].startswith("    @route")
    assert chunks[2]["symbol_type"] == "method"


def test_large_function_preserves_source_lines_and_dependency_locations():
    source = "def long_function():\r\n" + "    read()\r\n" * (MAX_LINES + 2) + "    finish()"
    chunks = list(code_chunks(source, parse_python(source)))
    assert len(chunks) == 2
    assert all(chunk["symbol"] == "long_function" for chunk in chunks)
    assert chunks[1]["start_line"] == MAX_LINES + 1
    assert chunks[0]["dependencies"] == ["read"]
    assert chunks[1]["dependencies"] == ["read", "finish"]
    assert "\n".join(chunk["content"] for chunk in chunks) == source.replace("\r\n", "\n")
    assert not list(code_chunks("def (", parse_python("def (")))


def test_keyword_search_scopes_results_to_repository_and_commit(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "index.sqlite3")
    snapshot = {"id": 7, "commit_sha": "a" * 40}
    source = "def escape_text(s):\n    return sanitize(s)\n"
    with closing(open_database()) as database, database:
        for item in [snapshot, dict(snapshot, id=8), dict(snapshot, commit_sha="b" * 40), snapshot]:
            prepare_index(database, item["id"], item["commit_sha"])
            assert store_chunks(database, item, "src/core.py", code_chunks(source, parse_python(source))) == 1

    hit, = search_code(snapshot, "escape_text", 5)
    assert hit["repository_id"] == 7 and hit["commit_sha"] == snapshot["commit_sha"]
    assert hit["language"] == "python" and hit["file_path"] == "src/core.py"
    assert hit["dependencies"] == ["sanitize"]
    assert hit["content"] == source.rstrip()
    assert not search_code(snapshot, 'escape" OR missing*', 5)
    with pytest.raises(ValueError):
        search_code(snapshot, "***", 5)


def test_exact_symbol_beats_short_test_and_call_sites(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "ranking.sqlite3")
    snapshot = {"id": 42, "commit_sha": "d" * 40}
    source = """def test_escape():
    escape()

def escape(text):
    return text.replace("a", "b")

class Text:
    def escape(self):
        return escape(self.data)
"""
    with closing(open_database()) as database, database:
        prepare_index(database, snapshot["id"], snapshot["commit_sha"])
        store_chunks(database, snapshot, "code.py", code_chunks(source, parse_python(source)))
    assert [item["symbol"] for item in search_code(snapshot, "Escape", 2)] == ["escape", "Text.escape"]
    assert search_code(snapshot, "Text.escape", 1)[0]["start_line"] == 8
