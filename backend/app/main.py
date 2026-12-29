import logging
from contextlib import contextmanager
from functools import partial
from subprocess import CalledProcessError, TimeoutExpired, SubprocessError
from typing import Annotated, Literal

import httpx
from anyio import from_thread
from fastapi import FastAPI, HTTPException, Path, Query
from fastapi.concurrency import run_in_threadpool
from ollama import ResponseError
from pydantic import BaseModel, PositiveInt, StringConstraints

from .agents.runs import router as investigation_router
from .config import API_HOST, API_PORT, OLLAMA_MODEL, OLLAMA_URL
from .discovery.github_client import github_get, list_issues, search_repositories
from .ingestion import repositories
from .intelligence.dependency_graph import related_code, snapshot_graph
from .rag.keyword_search import search_code
from .rag import onboarding
from .rag.qa import answer_question
from .rag.semantic_search import hybrid_search, semantic_search
from .discovery.issue_ranker import rank_issues
from .discovery.repository_ranker import rank_repositories
from .preferences import Preferences, load_preferences, save_preferences

app = FastAPI(title="OpenTrail")
app.include_router(investigation_router)


class ImportRequest(BaseModel):
    repository_id: PositiveInt


class Question(BaseModel):
    repository_id: PositiveInt
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


@app.post("/api/chat")
def chat(payload: Question):
    snapshot = get_repository(payload.repository_id)
    if snapshot["chunk_count"] is None:
        raise HTTPException(409, "Import the repository before asking a question.")
    if not any(char.isalnum() for char in payload.question):
        raise HTTPException(422, "Enter a question containing letters or numbers.")
    try:
        result = answer_question(snapshot, payload.question)
    except MemoryError as error:
        raise HTTPException(503, str(error)) from None
    except (ConnectionError, httpx.HTTPError, ResponseError):
        raise HTTPException(503, f"Check that Ollama is running at {OLLAMA_URL} with {OLLAMA_MODEL}.") from None
    except (OSError, RuntimeError, ImportError, ValueError):
        logging.exception("Local question answering failed for repository %s", payload.repository_id)
        raise HTTPException(503, "Local retrieval is unavailable. Check the code index and retry.") from None
    return {"repository_id": payload.repository_id, "commit_sha": snapshot["commit_sha"], **result}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/preferences")
def get_preferences() -> Preferences | None:
    return load_preferences()


@app.put("/api/preferences")
def update_preferences(preferences: Preferences) -> Preferences:
    return save_preferences(preferences)


@contextmanager
def github_errors():
    try:
        yield
    except httpx.TimeoutException:
        raise HTTPException(504, "GitHub request timed out.") from None
    except httpx.HTTPStatusError as error:
        response = error.response
        if response.status_code == 429 or (
            response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            raise HTTPException(429, "GitHub request limit reached. Try again later.") from None
        if response.status_code == 404:
            raise HTTPException(404, "GitHub repository unavailable.") from None
        if response.status_code == 422:
            raise HTTPException(422, "GitHub rejected the search. Check the language and technology.") from None
        raise HTTPException(502, "GitHub request failed.") from None
    except (httpx.RequestError, ValueError):
        raise HTTPException(502, "Could not retrieve data from GitHub.") from None


@app.post("/api/discovery/search")
async def discover(preferences: Preferences | None = None):
    preferences = preferences or load_preferences()
    if preferences is None:
        raise HTTPException(422, "Supply search preferences or save a profile first.")
    with github_errors():
        candidates = await search_repositories(
            preferences.language, preferences.technology, preferences.experience == "beginner"
        )
    return {
        "candidates": len(candidates),
        "repositories": rank_repositories(candidates, preferences),
    }


@app.get("/api/repositories/{repository_id}/issues")
async def recommend_issues(
    repository_id: Annotated[int, Path(gt=0)],
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
    beginner_only: bool = False,
):
    with github_errors():
        issues = await list_issues(repository_id)
    ranked = rank_issues(issues, load_preferences(), len(issues))
    if beginner_only:
        ranked = [item for item in ranked if item["difficulty"] == "easy" and item["availability"] != "assigned"]
    return {
        "candidates": len(issues),
        "issues": ranked[:limit],
    }


@app.post("/api/repositories/import")
async def import_snapshot(request: ImportRequest):
    try:
        existing = await run_in_threadpool(repositories.saved_snapshot, request.repository_id)
        if existing:
            return existing
        with github_errors():
            repo = await github_get(f"repositories/{request.repository_id}")
            if not isinstance(repo, dict) or repo.get("id") != request.repository_id:
                raise ValueError("Unexpected GitHub repository")
        if repo["private"] or repo["disabled"] or repo["archived"] or not repo["default_branch"]:
            raise HTTPException(422, "Select an active public repository with a default branch.")
        async def fetch_tree(tree_sha: str) -> dict:
            with github_errors():
                manifest = await github_get(f"repositories/{request.repository_id}/git/trees/{tree_sha}", {"recursive": "1"})
                if not isinstance(manifest, dict) or not isinstance(manifest.get("tree"), list):
                    raise ValueError("Unexpected GitHub file list")
                return manifest

        tree_loader = partial(from_thread.run, fetch_tree) if repo["size"] > repositories.LARGE_REPOSITORY_KB else None
        return await run_in_threadpool(
            repositories.import_repository, repo["id"], repo["full_name"], repo["size"], tree_loader,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except TimeoutExpired:
        raise HTTPException(504, "Git import timed out. Try a smaller repository.") from None
    except CalledProcessError:
        raise HTTPException(502, "Git could not read this repository. Check connectivity and retry.") from None
    except OSError:
        raise HTTPException(500, "Check the Git installation and local storage permissions.") from None


@app.get("/api/repositories")
def list_snapshots():
    return {"repositories": repositories.imported_repositories()}


@app.get("/api/repositories/{repository_id}/import-progress")
def snapshot_import_progress(repository_id: Annotated[int, Path(gt=0)]):
    return repositories.import_progress(repository_id)


@app.get("/api/repositories/{repository_id}")
def get_repository(repository_id: Annotated[int, Path(gt=0)]):
    details = repositories.repository_details(repository_id)
    if details is None:
        raise HTTPException(404, "Repository has not been imported.")
    return details


@app.get("/api/repositories/{repository_id}/onboarding")
def saved_guide(repository_id: Annotated[int, Path(gt=0)]):
    snapshot = get_repository(repository_id)
    try:
        return onboarding.cached(snapshot)
    except (LookupError, OSError, SubprocessError, ValueError):
        raise HTTPException(503, "Could not refresh this snapshot's onboarding sources.") from None


@app.get("/api/repositories/{repository_id}/onboarding/checks")
def documented_checks(repository_id: Annotated[int, Path(gt=0)]):
    snapshot = get_repository(repository_id)
    try:
        return {"testing": onboarding.documented_actions(snapshot)["testing"]}
    except (LookupError, OSError, SubprocessError, ValueError):
        raise HTTPException(503, "Could not read this snapshot's documented checks.") from None


@app.post("/api/repositories/{repository_id}/onboarding")
def create_guide(repository_id: Annotated[int, Path(gt=0)]):
    snapshot = get_repository(repository_id)
    try:
        return onboarding.generate(snapshot)
    except (MemoryError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    except (ConnectionError, httpx.HTTPError, ResponseError):
        raise HTTPException(503, f"Check that Ollama is running at {OLLAMA_URL} and retry the guide.") from None
    except ValueError:
        raise HTTPException(503, "The local summary was incomplete. Retry the guide.") from None
    except (LookupError, OSError, SubprocessError):
        raise HTTPException(503, "The saved sources are unavailable. Check local snapshot storage.") from None


@app.get("/api/repositories/{repository_id}/source")
def get_source(
    repository_id: Annotated[int, Path(gt=0)],
    file_path: Annotated[str, Query(min_length=1)],
    commit_sha: Annotated[str, Query(pattern=r"^[a-f0-9]{40}$")],
):
    snapshot = get_repository(repository_id)
    if snapshot["commit_sha"] != commit_sha:
        raise HTTPException(409, "The snapshot changed. Reopen the repository.")
    try:
        content = repositories.snapshot_source(snapshot, file_path)
    except LookupError:
        raise HTTPException(404, "File unavailable in this snapshot.") from None
    except (OSError, CalledProcessError, TimeoutExpired, ValueError):
        raise HTTPException(503, "Could not read the saved snapshot. Check local Git storage.") from None
    return {"file_path": file_path, "commit_sha": commit_sha, "content": content}


@app.get("/api/repositories/{repository_id}/structure")
def get_structure(repository_id: Annotated[int, Path(gt=0)]):
    details = get_repository(repository_id)
    if not details["indexed_at"]:
        raise HTTPException(409, "Import this repository again to analyze the saved snapshot.")
    return {
        "commit_sha": details["commit_sha"],
        "files": repositories.repository_structure(details),
    }


@app.get("/api/repositories/{repository_id}/graph")
def get_graph(
    repository_id: Annotated[int, Path(gt=0)],
    file_path: Annotated[str | None, Query(min_length=1)] = None,
    line: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
):
    snapshot = get_repository(repository_id)
    if not snapshot["indexed_at"]:
        raise HTTPException(409, "Import the repository before requesting its graph.")
    if (file_path is None) != (line is None):
        raise HTTPException(422, "Supply both file_path and line to inspect a symbol.")
    commit = snapshot["commit_sha"]
    graph = snapshot_graph(repository_id, commit, snapshot["indexed_at"])
    if file_path is not None and line is not None:
        try:
            return {"commit_sha": commit, **related_code(snapshot, graph, file_path, line, limit)}
        except LookupError:
            raise HTTPException(404, "No indexed symbol at this location.") from None
    return {
        "commit_sha": commit,
        "nodes": [{"id": key, **node} for key, node in graph.nodes(data=True)],
        "edges": [{"source": source, "target": target, **data}
                  for source, target, data in graph.edges(data=True)],
        "unresolved": graph.graph["unresolved"],
        "skipped_files": graph.graph["skipped_files"],
    }


@app.get("/api/repositories/{repository_id}/search")
def search_repository(
    repository_id: Annotated[int, Path(gt=0)],
    q: Annotated[str, Query(min_length=1, max_length=120)],
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
    mode: Literal["keyword", "semantic", "hybrid"] = "keyword",
):
    snapshot = get_repository(repository_id)
    if snapshot["chunk_count"] is None:
        raise HTTPException(409, "Import this repository again to enable code search.")
    if not any(char.isalnum() for char in q):
        raise HTTPException(422, "Enter a symbol or keywords containing letters or numbers.")
    lookup = {"keyword": search_code, "semantic": semantic_search, "hybrid": hybrid_search}
    try:
        return {"results": lookup[mode](snapshot, q, limit), "mode": mode}
    except (ImportError, RuntimeError, OSError, ValueError):
        if mode == "keyword":
            raise
        logging.exception("Local retrieval failed for repository %s", repository_id)
        raise HTTPException(503, "Local vector search is unavailable. Try keyword search.") from None


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=API_HOST, port=API_PORT)
