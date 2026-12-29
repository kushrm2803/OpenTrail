import json
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import Lock
from uuid import NAMESPACE_URL, uuid5

from ..preferences import open_database
from .keyword_search import search_code

ROOT = Path(__file__).resolve().parents[3]
MODEL_PATH = ROOT / "models" / "bge-small-en-v1.5"
VECTOR_PATH = ROOT / "storage" / "qdrant"
COLLECTION = "python_bge_small_en_v15"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
SEARCH_LOCK = Lock()


@lru_cache(maxsize=1)
def local_runtime():
    # Keep keyword discovery lightweight until someone requests semantic search.
    from qdrant_client import QdrantClient, models
    from sentence_transformers import SentenceTransformer
    import torch

    torch.set_num_threads(min(4, torch.get_num_threads()))
    encoder = SentenceTransformer(
        str(MODEL_PATH), device="cpu", local_files_only=True, trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )
    client = QdrantClient(path=str(VECTOR_PATH))
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            COLLECTION,
            vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),
        )
    return encoder, client


def index_snapshot(database: sqlite3.Connection, snapshot: dict, encoder, client):
    from qdrant_client import models

    key = f"{snapshot['id']}:{snapshot['commit_sha']}:{snapshot['indexed_at']}"
    scope = models.Filter(must=[models.FieldCondition(key="snapshot", match=models.MatchValue(value=key))])
    saved_count = client.count(COLLECTION, count_filter=scope, exact=True).count
    if saved_count == snapshot["chunk_count"]:
        return scope

    rows = database.execute(
        """SELECT rowid, file_path, symbol, content FROM code_chunks
           WHERE repository_id=? AND commit_sha=? ORDER BY rowid""",
        (snapshot["id"], snapshot["commit_sha"]),
    )
    while batch := rows.fetchmany(16):
        pending = {str(uuid5(NAMESPACE_URL, f"{key}:{row['rowid']}")): row for row in batch}
        if saved_count:
            for point in client.retrieve(COLLECTION, ids=list(pending), with_payload=False, with_vectors=False):
                pending.pop(str(point.id), None)
        if not pending:
            continue
        texts = [f"{row['file_path']} {row['symbol']}\n{row['content']}" for row in pending.values()]
        vectors = encoder.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False)
        points = [
            models.PointStruct(
                id=point_id,
                vector=vector.tolist(), payload={"snapshot": key, "row": row["rowid"]},
            )
            for (point_id, row), vector in zip(pending.items(), vectors, strict=True)
        ]
        client.upsert(COLLECTION, points=points, wait=True)
    return scope


def semantic_search(snapshot: dict, query: str, limit: int) -> list[dict]:
    if not snapshot["chunk_count"]:
        return []
    if not (MODEL_PATH / "model.safetensors").is_file():
        raise RuntimeError("BGE-small is missing. Switch to keyword search or install the local weights.")

    # Qdrant local mode and the shared CPU encoder have one owner per backend process.
    with SEARCH_LOCK, closing(open_database()) as database:
        database.row_factory = sqlite3.Row
        encoder, client = local_runtime()
        scope = index_snapshot(database, snapshot, encoder, client)
        vector = encoder.encode(QUERY_PREFIX + query.strip(), normalize_embeddings=True)
        hits = client.query_points(
            COLLECTION, query=vector.tolist(), query_filter=scope, limit=limit, with_payload=True,
        ).points
        ids = [hit.payload["row"] for hit in hits]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = database.execute(
            f"""SELECT rowid, * FROM code_chunks WHERE repository_id=? AND commit_sha=?
                AND rowid IN ({placeholders})""",
            (snapshot["id"], snapshot["commit_sha"], *ids),
        )
        matches = {}
        for row in rows:
            section = dict(row)
            section["dependencies"] = json.loads(section["dependencies"])
            matches[section.pop("rowid")] = section
        return [matches[row_id] for row_id in ids if row_id in matches]


def hybrid_search(snapshot: dict, query: str, limit: int) -> list[dict]:
    depth = max(15, limit * 2)
    keywords = search_code(snapshot, query, depth)
    semantic = semantic_search(snapshot, query, depth)
    scores = {}
    sections = {}
    for ranking in (keywords, semantic):
        for rank, section in enumerate(ranking, start=1):
            key = (section["file_path"], section["start_line"])
            sections[key] = section
            scores[key] = scores.get(key, 0) + 1 / (60 + rank)

    name = query.strip().lower()

    def priority(key):
        symbol = sections[key]["symbol"].lower()
        exact = symbol == name or symbol.endswith("." + name)
        return (symbol == name, exact, scores[key])

    ranked = sorted(sections, key=priority, reverse=True)
    return [sections[key] for key in ranked[:limit]]
