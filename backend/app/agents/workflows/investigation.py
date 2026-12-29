import asyncio
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from ..repository import repository_tools
from ..nodes.evidence import next_focus, review_evidence

from ..nodes.patch import propose_patch
from ..nodes.validation import apply_copy, validate
from ..nodes.report import investigate_cause
from ..nodes.planning import plan_investigation

MAX_SEARCHES = 3


class Investigation(TypedDict, total=False):
    repository_id: int
    repository_name: str
    commit_sha: str
    partial_snapshot: bool
    issue: str
    plan: list[dict]
    action: str
    query: str
    searches: list[str]
    evidence: list[dict]
    error: str | None
    review: dict | None
    clarification: str
    automatic: bool
    autonomous: bool
    patch: dict
    selection: list[str]
    repairs: int
    failures: list[dict]
    diagnosis: dict
    messages: list[dict]
    question: str
    issue_number: int
    matched_queries: list[str]


def choose_focus(state: Investigation) -> dict:
    choice = interrupt("Generate an investigation plan or select a Python symbol or keywords.")
    if isinstance(choice, dict) and choice.get("action") == "investigate":
        return {"action": "auto" if state.get("plan") else "plan", "autonomous": True, "error": None}
    if isinstance(choice, dict) and choice.get("action") == "plan":
        return {"action": "plan", "error": None}
    if isinstance(choice, str):
        choice = {"query": choice}
    return {"action": "lookup", "query": choice["query"], "error": None, "automatic": False, "autonomous": False,
            "clarification": choice.get("clarification") or state.get("clarification", "")}


async def retrieve(state: Investigation) -> list[dict]:
    async with repository_tools(state) as read:
        data = await read("search_code", query=state["query"], mode="keyword", limit=3)
        return [
            {field: row[field] for field in ("file_path", "symbol", "start_line", "end_line")}
            for row in data["results"]
        ]


def collect_evidence(state: Investigation) -> dict:
    try:
        evidence = asyncio.run(retrieve(state))
    except (OSError, RuntimeError, ExceptionGroup, KeyError, TimeoutError):
        return {"error": "Local MCP search failed. Retry with the same snapshot."}
    result = {"searches": [*state["searches"], state["query"]], "error": None}
    if evidence:
        previous = state["evidence"]
        seen = {(row["file_path"], row["start_line"]) for row in evidence}
        result["evidence"] = evidence + [
            row for row in previous if (row["file_path"], row["start_line"]) not in seen
        ]
        result["matched_queries"] = [*state.get("matched_queries", []), state["query"]]
        result["review"] = None
    return result


def after_search(state: Investigation) -> str:
    if state.get("error"):
        return END if state["evidence"] else "choose_focus"
    if state["query"] in state.get("matched_queries", []):
        return "review_evidence" if state.get("automatic") else END
    if state.get("autonomous") and len(state["searches"]) < MAX_SEARCHES and next_focus(state):
        return "follow_up"
    return END if len(state["searches"]) >= MAX_SEARCHES else "choose_focus"


def after_review(state: Investigation) -> str:
    if state.get("error"):
        return END
    if state["review"]["sufficient"]:
        return "investigate_cause" if state.get("autonomous") else END
    if len(state["searches"]) >= MAX_SEARCHES:
        return END
    if (not state.get("automatic") or state.get("autonomous")) and next_focus(state):
        return "follow_up"
    return "choose_focus"


def follow_up(state: Investigation) -> dict:
    return {"query": next_focus(state), "automatic": True, "action": "lookup"}


def review_patch(state: Investigation) -> dict:
    decision = interrupt("Review the proposed diff for this saved commit.")
    if decision not in ("approved", "rejected"):
        raise ValueError("A review decision is required")
    return {"patch": {**state["patch"], "decision": decision}}


def begin_repair(state: Investigation) -> dict:
    if state.get("repairs", 0) >= 2 or state["patch"]["validation"]["passed"]:
        return {"error": "No correction attempts available."}
    return {"repairs": state.get("repairs", 0) + 1}


workflow = StateGraph(Investigation)
workflow.add_node("apply_copy", apply_copy)
workflow.add_edge("apply_copy", END)
workflow.add_node("validate", validate)
workflow.add_edge("validate", END)
workflow.add_node("begin_repair", begin_repair)
workflow.add_conditional_edges("begin_repair", lambda state: END if state.get("error") else "propose_patch",
                               [END, "propose_patch"])
workflow.add_node("propose_patch", propose_patch)
workflow.add_node("review_patch", review_patch)
workflow.add_conditional_edges("propose_patch", lambda state: END if state.get("error") else "review_patch",
                               [END, "review_patch"])
workflow.add_edge("review_patch", END)
workflow.add_node("choose_focus", choose_focus)
workflow.add_node("collect_evidence", collect_evidence)
workflow.add_node("review_evidence", review_evidence)
workflow.add_node("follow_up", follow_up)
workflow.add_node("investigate_cause", investigate_cause)
workflow.add_edge("investigate_cause", END)
workflow.add_conditional_edges(START, lambda state: state.get("action"), {
    "apply": "apply_copy", "validate": "validate", "repair": "begin_repair",
    "patch": "propose_patch", None: "choose_focus", "lookup": "collect_evidence",
    "review": "review_evidence", "report": "investigate_cause", "message": "investigate_cause",
})
workflow.add_node("plan_investigation", plan_investigation)
workflow.add_conditional_edges("choose_focus", lambda state: state["action"],
                               {"auto": "follow_up", "plan": "plan_investigation", "lookup": "collect_evidence"})
workflow.add_conditional_edges("plan_investigation",
                               lambda state: "follow_up" if state.get("autonomous") and state.get("plan") else "choose_focus",
                               ["follow_up", "choose_focus"])
workflow.add_conditional_edges("collect_evidence", after_search, ["choose_focus", "review_evidence", "follow_up", END])
workflow.add_conditional_edges("review_evidence", after_review, ["choose_focus", "follow_up", "investigate_cause", END])
workflow.add_edge("follow_up", "collect_evidence")
