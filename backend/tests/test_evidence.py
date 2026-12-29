from langgraph.graph import END

import pytest

from app.agents.nodes import report
from app.agents.nodes.evidence import bounded_sections, validated_review
from app.agents.workflows.investigation import MAX_SEARCHES, after_review, after_search, follow_up


def test_review_only_keeps_visible_locations_and_valid_citations():
    source = {"file_path": "value.py", "symbol": "render", "kind": "source",
              "start_line": 10, "content": "def render(x):\n    return clean(x)\n" + "x" * 2400}
    helper = dict(source, file_path="html.py", kind="dependency", symbol="clean",
                  start_line=50, content="def clean(x): return x.strip()")
    sections = bounded_sections([source, helper])
    raw = '{"sufficient":true,"observation":"Calls clean.","sources":[1,2,1],"missing":""}'
    review = validated_review(raw, sections)
    assert review["sources"] == [1, 2]
    assert review["sections"][0]["end_line"] == 11
    assert review["sections"][1]["end_line"] == 50
    assert all("content" not in row for row in review["sections"])
    for bad in ["[2]", "[1,3]", "[0]", "[]", "[true]"]:
        with pytest.raises(ValueError):
            validated_review(raw.replace("[1,2,1]", bad), sections)
    unknown = validated_review('{"sufficient":false,"observation":"guess","sources":[],"missing":"Example?"}', sections)
    assert not unknown["observation"] and unknown["missing"] == "Example?"


def test_follow_up_stops_after_one_additional_planned_lookup():
    state = {"issue": "Escaping missing values", "searches": ["escape"],
             "review": {"sufficient": False}, "plan": [{"query": "Escape"}, {"query": "escape_silent"},
                                                          {"query": "Markup.escape"}]}
    assert after_review(state) == "follow_up"
    state.update(follow_up(state))
    assert state["query"] == "escape_silent"
    state["searches"].append(state["query"])
    state["matched_queries"] = [state["query"]]
    assert after_search(state) == "review_evidence"
    assert after_review(state) == "choose_focus"
    assert after_review(dict(state, automatic=False, plan=[])) == "choose_focus"
    assert after_review(dict(state, review={"sufficient": True})) == END
    assert after_review(dict(state, error="MCP unavailable")) == END
    assert after_review(dict(state, searches=["x"] * MAX_SEARCHES)) == END


def test_autonomous_review_requires_support_and_stops_at_the_search_limit():
    state = {"autonomous": True, "automatic": True, "searches": ["escape"],
             "review": {"sufficient": False}, "plan": [{"query": "escape_silent"}]}
    assert after_review(state) == "follow_up"
    assert after_review(dict(state, searches=["x"] * MAX_SEARCHES)) == END
    assert after_review(dict(state, review={"sufficient": True})) == "investigate_cause"
    assert after_review(dict(state, error="Low memory")) == END


def test_reports_reject_missing_or_invented_evidence_and_uncited_replies(monkeypatch):
    state = {"issue": "Empty output", "action": "report", "review": {"observation": "None accepted"}}
    sections = [{"id": 1}, {"id": 3}]
    raw = '{"kind":"behavior","explanation":"None handled","check":"assert result","sources":[1,1]}'
    monkeypatch.setattr(report, "generate_json", lambda *_: raw)
    diagnosis = report.assess(state, sections)["diagnosis"]
    assert diagnosis["sources"] == [1] and "assert" not in diagnosis["check"]
    for invalid in ("[]", "[3]", "[2]", "[0]"):
        raw = raw.replace("[1,1]", invalid)
        with pytest.raises(ValueError):
            report.assess(state, sections)
        raw = raw.replace(invalid, "[1,1]")

    state.update(action="message", question="Which branch?", messages=[{"question": "a", "answer": "b"}] * 10)
    raw = '{"answer":"An unsupported guess","sources":[]}'
    result = report.assess(state, sections)
    assert len(result["messages"]) == 10
    assert not result["messages"][-1]["sources"]
    assert "guess" not in result["messages"][-1]["answer"]


def test_a_docstring_example_cannot_substantiate_a_different_helper():
    sources = [
        {"id": 1, "symbol": "Reader.read", "content": "    def read(self):\n        return parse(self.value)"},
        {"id": 2, "symbol": "parse", "content": 'def parse(value):\n    """Similar to shlex.split"""\n    return shlex.shlex(value)'},
    ]
    assert report.grounded_names("See `Reader.read`.", sources, [1])
    assert report.grounded_names("Uses `shlex.shlex`.", sources, [1, 2])
    assert not report.grounded_names("Uses `shlex.shlex`.", sources, [1])
    assert not report.grounded_names("Uses `shlex.split`.", sources, [1, 2])
