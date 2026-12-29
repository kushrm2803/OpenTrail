import asyncio
import json
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import PlainTextResponse, StreamingResponse
from mcp.server.fastmcp.exceptions import ToolError
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, PositiveInt, StringConstraints, field_validator

from .. import preferences
from ..mcp_servers.github import get_issue_details
from ..ingestion.fixture import COMBINED_ID, FIXTURE_ID, FIXTURES
from ..ingestion.repositories import open_fixture, repository_details
from ..mcp_servers.validation import CASES
from .nodes.validation import revise, trusted_example
from .nodes.patch import patch_changes
from .workflows.investigation import MAX_SEARCHES, workflow

router = APIRouter(prefix="/api", tags=["Investigations"])
ACTIVE = set()
RUN_LOCK = Lock()


class StartInvestigation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repository_id: PositiveInt
    issue: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint_id: UUID


class PatchReview(Checkpoint):
    decision: Literal["approved", "rejected"]


class Revision(Checkpoint):
    replacement: Annotated[str, StringConstraints(min_length=1, max_length=1200)]
    file_path: Annotated[str, StringConstraints(min_length=1, max_length=260)] | None = None


class TestSelection(Checkpoint):
    tests: list[str]


class Message(Checkpoint):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ResumeInvestigation(Checkpoint):
    clarification: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""

    @field_validator("query")
    @classmethod
    def valid_query(cls, value: str) -> str:
        if value and not any(char.isalnum() for char in value):
            raise ValueError("Enter a Python symbol or keywords.")
        return value


@contextmanager
def run_store():
    path = preferences.DATABASE.with_name("investigations.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, check_same_thread=False)) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS agent_runs (
                run_id TEXT PRIMARY KEY, repository_id INTEGER NOT NULL,
                commit_sha TEXT NOT NULL, issue TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS run_events (
                seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL, label TEXT NOT NULL
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS events_by_run ON run_events(run_id, seq)")
        yield db, workflow.compile(checkpointer=SqliteSaver(db))


def config(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}}


def run_details(graph, run_id: str) -> dict:
    state = graph.get_state(config(run_id))
    if not state.values:
        raise HTTPException(404, "Investigation not found.")
    if state.interrupts and state.values.get("patch"):
        status = "awaiting_approval"
    elif state.interrupts:
        status = "awaiting_query"
    elif state.next:
        status = "interrupted"
    elif state.values.get("diagnosis"):
        status = "reported"
    elif state.values.get("review") and (not state.values.get("error") or state.values["review"]["sufficient"]):
        status = "supported" if state.values["review"]["sufficient"] else "needs_clarification"
    elif state.values["evidence"]:
        status = "evidence_ready"
    else:
        status = "no_matches"
    saved = {
        "controlled": trusted_example(state.values),
        "run_id": run_id, "checkpoint_id": state.config["configurable"]["checkpoint_id"],
        "status": status, "max_searches": MAX_SEARCHES, **state.values,
    }
    if patch := saved.get("patch"):
        changes = []
        for change in patch_changes(patch):
            lines = change["diff"].splitlines()[2:]
            changes.append({**change, "additions": sum(line.startswith("+") for line in lines),
                            "deletions": sum(line.startswith("-") for line in lines)})
        saved["patch"] = {**patch, "changes": changes, "filename": patch_filename(saved),
                          "verification": verification_status(patch), "files_modified": len(changes),
                          "additions": sum(row["additions"] for row in changes),
                          "deletions": sum(row["deletions"] for row in changes)}
    return saved


@router.post("/repositories/{repository_id}/issues/{issue_number}/investigations", status_code=201)
async def github_investigation(repository_id: Annotated[int, Path(gt=0)], issue_number: Annotated[int, Path(gt=0)]):
    if not await asyncio.to_thread(repository_details, repository_id):
        raise HTTPException(404, "Import this repository first.")
    try:
        item = await get_issue_details(repository_id, issue_number)
    except ToolError as error:
        raise HTTPException(502, str(error)) from None
    issue = f"#{issue_number} {item['title']}\n{item['body']}"[:600]
    return await asyncio.to_thread(save_run, StartInvestigation(repository_id=repository_id, issue=issue), issue_number)


@router.post("/fixture", status_code=201)
def validation_example(combined: bool = False):
    repository_id = COMBINED_ID if combined else FIXTURE_ID
    open_fixture(repository_id)
    return save_run(StartInvestigation(repository_id=repository_id, issue=FIXTURES[repository_id][3]))


@router.post("/investigations", status_code=201)
def start_investigation(payload: StartInvestigation):
    return save_run(payload)


def save_run(payload: StartInvestigation, issue_number: int | None = None):
    snapshot = repository_details(payload.repository_id)
    if snapshot is None:
        raise HTTPException(404, "Import the repository before starting an investigation.")
    if not snapshot["chunk_count"]:
        raise HTTPException(409, "This snapshot has no indexed Python sections.")
    run_id = str(uuid4())
    initial = {"repository_id": payload.repository_id, "commit_sha": snapshot["commit_sha"],
               "repository_name": snapshot.get("full_name", ""),
               "partial_snapshot": bool(snapshot.get("limited")), "issue": payload.issue,
               "evidence": [], "searches": []}
    with run_store() as (db, graph):
        if issue_number:
            initial["issue_number"] = issue_number
        graph.invoke(initial, config(run_id))
        with db:
            db.execute(
                "INSERT INTO agent_runs (run_id,repository_id,commit_sha,issue) VALUES (?,?,?,?)",
                (run_id, payload.repository_id, snapshot["commit_sha"], payload.issue),
            )
        return run_details(graph, run_id)


@router.get("/repositories/{repository_id}/runs")
def recent_runs(repository_id: Annotated[int, Path(gt=0)]):
    with run_store() as (db, graph):
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT run_id, issue, commit_sha, created_at FROM agent_runs
               WHERE repository_id=? ORDER BY rowid DESC LIMIT 20""", (repository_id,),
        )
        return {"runs": [dict(row) for row in rows]}


@router.get("/runs/{run_id}")
def get_run(run_id: UUID):
    with run_store() as (_, graph):
        return run_details(graph, str(run_id))


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: UUID, payload: ResumeInvestigation):
    return advance(run_id, payload)


@router.post("/runs/{run_id}/plan")
def create_plan(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "plan")


@router.post("/runs/{run_id}/review")
def review_run(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "review")


@router.post("/runs/{run_id}/investigate")
def investigate(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "investigate")


@router.post("/runs/{run_id}/report")
def report(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "report")


@router.post("/runs/{run_id}/messages")
def message(run_id: UUID, payload: Message):
    return advance(run_id, payload, "message")


@router.post("/runs/{run_id}/patch")
def generate_patch(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "patch")


@router.get("/runs/{run_id}/patch")
def get_patch(run_id: UUID):
    saved = get_run(run_id)
    if not saved.get("patch"):
        raise HTTPException(404, "No patch has been proposed.")
    return {"checkpoint_id": saved["checkpoint_id"], "commit_sha": saved["commit_sha"], **saved["patch"]}


@router.get("/runs/{run_id}/patch.diff")
def export_diff(run_id: UUID):
    patch = get_patch(run_id)
    status = verification_status(patch)
    return PlainTextResponse(
        f"# OpenTrail | {status} | review: {patch['decision']} | commit {patch['commit_sha']}\n" + patch["diff"].rstrip("\n") + "\n",
        headers={"Content-Disposition": f'attachment; filename="{patch["filename"]}"'},
    )


def patch_filename(saved: dict) -> str:
    name = saved.get("repository_name")
    if not name:
        snapshot = repository_details(saved["repository_id"]) or {}
        name = snapshot.get("full_name", "local/repository")

    def slug(value: str, limit: int, fallback: str) -> str:
        plain = unicodedata.normalize("NFKD", value.lower()).encode("ascii", errors="ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:limit].rstrip("-") or fallback

    owner, _, repo = name.partition("/")
    descriptor = f"issue-{saved['issue_number']}" if saved.get("issue_number") else slug(saved["issue"], 40, "described-problem")
    return f"{slug(owner, 24, 'local')}-{slug(repo, 28, 'repository')}-{descriptor}-fix.diff"


def verification_status(patch: dict) -> str:
    result = patch.get("validation")
    if not result:
        return "UNVERIFIED"
    if not result["passed"]:
        return "FAILED selected checks"
    if len(result["results"]) < len(CASES):
        return "PARTIAL selected checks passed"
    if all(row["passed"] for row in result["baseline"]):
        return "PASSED baseline also passed"
    return "VERIFIED on controlled fixture"


@router.get("/runs/{run_id}/summary")
def final_report(run_id: UUID):
    saved = get_run(run_id)
    diagnosis = saved.get("diagnosis", {})
    review = saved.get("review") or {}
    patch = saved.get("patch", {})
    result = patch.get("validation")
    partial = saved.get("partial_snapshot")
    if partial is None:
        snapshot = repository_details(saved["repository_id"])
        partial = snapshot and snapshot["commit_sha"] == saved["commit_sha"] and snapshot.get("limited")
    lines = ["OpenTrail investigation", "Issue and requested behavior", saved["issue"], saved.get("clarification", ""),
             f"Snapshot {saved['repository_id']} @ {saved['commit_sha']}"]
    if partial:
        lines.append("Partial snapshot. This investigation covers the selected files only.")
    lines += ["", "Finding", diagnosis.get("explanation") or "Cause unresolved.",
              review.get("observation", "") if diagnosis.get("kind") != "unknown" else "", "Evidence"]
    cited = set(diagnosis.get("sources", []) + review.get("sources", []))
    for ref in review.get("sections", []):
        if ref["id"] in cited:
            lines.append(f"[{ref['id']}] {ref['file_path']} L{ref['start_line']}-{ref['end_line']}")
    if patch:
        lines += ["", f"Patch: {patch['filename']} ({patch['decision']})",
                  f"{patch['files_modified']} modified files | +{patch['additions']} -{patch['deletions']}",
                  *[change["file_path"] for change in patch["changes"]], patch["diff"]]
        if patch.get("workspace"):
            lines.append(f"Separate copy: {patch['workspace']['path']}")
    for number, previous in enumerate(saved.get("failures", []), start=1):
        failed = [test["name"] for test in previous["validation"]["results"] if not test["passed"]]
        lines.append(f"Prior draft {number} failed: {', '.join(failed)}")
    if result:
        lines.append("Selected checks (original / proposed)")
        for baseline, test in zip(result["baseline"], result["results"], strict=True):
            lines.append(f"{test['name']}: {baseline['detail']} / {test['detail']}")
    else:
        lines.append("Tests skipped or unavailable.")
    lines += [f"Corrections attempted: {saved.get('repairs', 0)}/2", verification_status(patch),
              "Remaining uncertainty", review.get("missing") or diagnosis.get("check") or "Confirm the expected outcome."]
    if result:
        lines.append("Coverage is limited to the selected inputs in the local exercise.")
    else:
        lines.append("Runtime behavior and regression coverage remain unverified.")
    if saved.get("error"):
        lines.append("Paused: " + saved["error"])
    return PlainTextResponse("\n".join(lines) + "\n",
                             headers={"Content-Disposition": f'attachment; filename="opentrail-{run_id}.txt"'})


@router.post("/runs/{run_id}/approve")
def decide_patch(run_id: UUID, payload: PatchReview):
    return advance(run_id, payload, "approval")


@router.post("/runs/{run_id}/revise")
def revise_patch(run_id: UUID, payload: Revision):
    return advance(run_id, payload, "revise")


@router.post("/runs/{run_id}/apply")
def apply_patch_copy(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "apply")


@router.post("/runs/{run_id}/validate")
def run_selected_tests(run_id: UUID, payload: TestSelection):
    return advance(run_id, payload, "validate")


@router.post("/runs/{run_id}/repair")
def repair_patch(run_id: UUID, payload: Checkpoint):
    return advance(run_id, payload, "repair")


@router.get("/runs/{run_id}/events")
def events(run_id: UUID, once: bool = False):
    thread = str(run_id)
    with run_store() as (db, _):
        if not db.execute("SELECT 1 FROM agent_runs WHERE run_id=?", (thread,)).fetchone():
            raise HTTPException(404, "Investigation not found.")

    async def progress():
        cursor = 0
        with closing(sqlite3.connect(preferences.DATABASE.with_name("investigations.sqlite3"))) as db:
            while True:
                rows = db.execute("SELECT seq, label FROM run_events WHERE run_id=? AND seq>? ORDER BY seq",
                                  (thread, cursor)).fetchall()
                for cursor, label in rows:
                    yield f"id: {cursor}\ndata: {json.dumps(label)}\n\n"
                if once:
                    return
                await asyncio.sleep(0.4)

    return StreamingResponse(progress(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


STAGES = {
    "plan_investigation": "Planning from indexed symbols",
    "apply_copy": "Copying the approved edit to an isolated folder",
    "validate": "Checking the selected fixture cases before and after",
    "propose_patch": "Drafting a change against the saved code",
    "collect_evidence": "Searching the saved commit",
    "review_evidence": "Reviewing source and related sections",
    "investigate_cause": "Assessing the evidence",
}


def advance(run_id: UUID, payload: Checkpoint, action: str = "resume"):
    thread = str(run_id)
    with RUN_LOCK:
        if thread in ACTIVE:
            raise HTTPException(409, "This investigation is already running.")
        ACTIVE.add(thread)
    try:
        with run_store() as (_, graph):
            saved = run_details(graph, thread)
            if saved["checkpoint_id"] != str(payload.checkpoint_id):
                raise HTTPException(409, "This checkpoint is stale. Reopen the saved investigation.")
            required = {
                "revise": "awaiting_approval", "apply": "reported", "validate": "reported", "repair": "reported",
                "patch": "reported", "approval": "awaiting_approval", "review": "evidence_ready",
                "report": "supported", "message": "reported", "resume": "awaiting_query",
                "investigate": "awaiting_query", "plan": "awaiting_query",
            }
            retry_report = action == "report" and saved["status"] == "reported" and not saved.get("patch")
            replay = action == "resume" and saved["status"] == "interrupted"
            refine = (action == "resume" and saved["status"] == "evidence_ready" and saved.get("error")
                      and len(saved["searches"]) < MAX_SEARCHES)
            if saved["status"] != required[action] and not (retry_report or replay or refine):
                raise HTTPException(409, "This action is unavailable at the saved step.")
            if isinstance(payload, ResumeInvestigation) and not replay and not payload.query:
                raise HTTPException(422, "Enter a Python symbol or keywords.")
            patch = saved.get("patch", {})
            if action in {"apply", "validate", "repair"} and patch.get("decision") != "approved":
                raise HTTPException(409, "Approve the current draft first.")
            if action == "validate" and patch.get("validation", {}).get("passed") is False:
                raise HTTPException(409, "The failed draft needs a new review.")
            if action == "apply" and patch.get("workspace"):
                raise HTTPException(409, "An approved copy already exists.")
            if action == "repair" and (saved.get("repairs", 0) >= 2 or patch.get("validation", {}).get("passed") is not False):
                raise HTTPException(409, "Corrections require a failed check and remaining attempts.")
            if isinstance(payload, TestSelection):
                if not trusted_example(saved) or not patch.get("checks") or not patch.get("workspace"):
                    raise HTTPException(403, "Only the trusted local exercise supports execution.")
                names = payload.tests
                if not names or len(set(names)) != len(names) or not set(names) <= CASES.keys():
                    raise HTTPException(422, "Choose distinct checks from the saved selection.")
            if saved.get("repairs", 0) and action == "patch":
                raise HTTPException(409, "A rejected correction ends this repair cycle.")
            if action == "patch" and (saved["diagnosis"]["kind"] != "probable_cause" or
                                      saved.get("patch", {}).get("decision") == "approved"):
                raise HTTPException(409, "A draft requires an unresolved probable cause.")
            if action == "investigate" and saved["searches"]:
                raise HTTPException(409, "Continue the existing searches manually.")
            snapshot = repository_details(saved["repository_id"])
            if not snapshot or snapshot["commit_sha"] != saved["commit_sha"]:
                raise HTTPException(409, "The saved commit is no longer available. Start a new investigation.")
            if isinstance(payload, Revision):
                try:
                    draft = revise(saved, payload.replacement, payload.file_path)
                except (ValueError, SyntaxError, LookupError, RuntimeError, OSError, RecursionError):
                    raise HTTPException(422, "Review the selected line, Python syntax and saved commit.") from None
                graph.update_state(config(thread), {"patch": draft, "error": None}, as_node="propose_patch")
                command = None
            elif isinstance(payload, PatchReview):
                command = Command(resume=payload.decision)
            elif action in {"review", "report", "message", "patch", "apply", "validate", "repair"}:
                command = {"action": action, "error": None, "automatic": False, "autonomous": False}
                if isinstance(payload, TestSelection):
                    command["selection"] = payload.tests
                if isinstance(payload, Message):
                    command["question"] = payload.question
            elif saved["status"] == "interrupted":
                # Replay the pending node with its saved input after a crash.
                command = None
            elif isinstance(payload, ResumeInvestigation):
                details = {"query": payload.query, "clarification": payload.clarification or saved.get("clarification", "")}
                command = ({**details, "action": "lookup", "error": None, "automatic": False, "autonomous": False}
                           if refine else Command(resume=details))
            else:
                if action == "plan" and saved.get("plan"):
                    raise HTTPException(409, "This checkpoint already has a plan.")
                command = Command(resume={"action": action})
            with closing(sqlite3.connect(preferences.DATABASE.with_name("investigations.sqlite3"))) as log:
                for event in graph.stream(command, config(thread), stream_mode="tasks"):
                    if event["name"] in STAGES and "input" in event:
                        label = "Answering a follow-up" if action == "message" else STAGES[event["name"]]
                        with log:
                            log.execute("INSERT INTO run_events(run_id, label) VALUES (?,?)", (thread, label))
            return run_details(graph, thread)
    finally:
        with RUN_LOCK:
            ACTIVE.remove(thread)
