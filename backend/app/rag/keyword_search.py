import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing

from ..preferences import open_database


def prepare_index(database: sqlite3.Connection, repository_id: int, commit_sha: str):
    database.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS code_chunks USING fts5(
            symbol, content, file_path, repository_id UNINDEXED, commit_sha UNINDEXED,
            symbol_type UNINDEXED, language UNINDEXED, start_line UNINDEXED,
            end_line UNINDEXED, dependencies UNINDEXED
        )
    """)
    database.execute("DELETE FROM code_chunks WHERE repository_id=? AND commit_sha=?",
                     (repository_id, commit_sha))


def store_chunks(database: sqlite3.Connection, snapshot: dict, path: str, chunks: Iterable[dict]) -> int:
    cursor = database.executemany(
        """INSERT INTO code_chunks (repository_id, commit_sha, file_path, symbol, symbol_type,
           language, start_line, end_line, dependencies, content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ((snapshot["id"], snapshot["commit_sha"], path, chunk["symbol"], chunk["symbol_type"],
          chunk["language"], chunk["start_line"], chunk["end_line"], json.dumps(chunk["dependencies"]),
          chunk["content"]) for chunk in chunks),
    )
    return cursor.rowcount


def search_code(snapshot: dict, query: str, limit: int) -> list[dict]:
    name = query.strip().lower()
    terms = re.findall(r"[^\W_]+", name)
    if not terms:
        raise ValueError("Enter a symbol or keywords containing letters or numbers.")
    # Quote user terms so FTS operators and wildcards have no special meaning.
    expression = " AND ".join(f'"{term}"' for term in dict.fromkeys(terms))
    with closing(open_database()) as database:
        database.row_factory = sqlite3.Row
        rows = database.execute(
            """SELECT * FROM code_chunks
               WHERE code_chunks MATCH :expression AND repository_id=:id AND commit_sha=:sha
               ORDER BY CASE WHEN lower(symbol)=:name THEN 0
                             WHEN substr(lower(symbol), -length(:suffix))=:suffix THEN 1
                             ELSE 2 END,
                        bm25(code_chunks, 6, 1, 0.5), file_path, start_line LIMIT :limit""",
            {"expression": expression, "id": snapshot["id"], "sha": snapshot["commit_sha"],
             "name": name, "suffix": "." + name, "limit": limit},
        )
        return [dict(row, dependencies=json.loads(row["dependencies"])) for row in rows]
