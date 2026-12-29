import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from app.main import app


def api(method, path, payload=None):
    async def request():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            return await client.request(method, path, json=payload)

    return asyncio.run(request())


def search(payload):
    return api("POST", "/api/discovery/search", payload)


def test_beginner_search_filters_and_ranks(monkeypatch):
    candidate = {
        "id": 1,
        "full_name": "example/web",
        "html_url": "https://github.com/example/web",
        "language": "Python",
        "description": "FastAPI web project",
        "topics": [],
        "license": {"spdx_id": "MIT"},
        "pushed_at": datetime.now(timezone.utc).isoformat(),
        "size": 500,
        "open_issues_count": 30,
        "archived": False,
        "disabled": False,
        "fork": False,
        "has_issues": True,
    }
    items = [
        dict(candidate, archived=True),
        dict(candidate, license=None),
        dict(candidate, license={"spdx_id": "NOASSERTION"}),
        candidate,
        dict(candidate, id=2, full_name="example/search", topics=["retrieval"]),
    ]

    async def github_get(self, url, *, params):
        assert url == "https://api.github.com/search/repositories"
        assert 'language:"Python"' in params["q"]
        assert "good-first-issues:>0" in params["q"]
        return httpx.Response(200, json={"items": items}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", github_get)
    response = search(dict(language="Python", technology="FastAPI",
                           interests=["retrieval", "api"], complexity="small"))
    assert response.status_code == 200
    results = response.json()["repositories"]
    assert [item["full_name"] for item in results] == ["example/search", "example/web"]
    assert [item["score"] for item in results] == [90, 80]


@pytest.mark.parametrize("status, expected", [(403, 429), (500, 502)])
def test_github_failures(monkeypatch, status, expected):
    async def github_get(self, url, *, params):
        return httpx.Response(status, headers={"x-ratelimit-remaining": "0"},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", github_get)
    assert search({"language": "Python"}).status_code == expected


def test_saved_profile_drives_issue_ranking(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "profile.sqlite3")
    profile = {"language": "Python", "contribution": "testing", "interests": ["retrieval"]}
    assert api("GET", "/api/preferences").json() is None
    assert api("PUT", "/api/preferences", profile).is_success
    issue = {
        "number": 1, "state": "open", "title": "Improve retrieval", "body": None,
        "html_url": "https://github.com/example/web/issues/1", "assignees": [],
        "labels": [{"name": "good first issue"}], "locked": False, "comments": 1,
        "updated_at": "2026-12-01T00:00:00Z",
    }
    testing = dict(issue, number=2, labels=[{"name": "testing"}, {"name": "good first issue"},
                                          {"name": "size/S"}])
    items = [
        dict(testing, number=3, assignees=[{"login": "someone"}]),
        dict(issue, pull_request={}),
        dict(issue, state="closed"),
        issue,
        testing,
        dict(issue, number=4, locked=True),
    ]

    async def github_get(self, url, *, params):
        assert url == "https://api.github.com/repositories/42/issues"
        assert params["state"] == "open"
        return httpx.Response(200, json=items, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", github_get)
    path = "/api/repositories/42/issues"
    results = api("GET", path).json()["issues"]
    assert [item["number"] for item in results] == [2, 1, 4, 3]
    assert results[0]["matched_skills"] == ["retrieval"]
    assert results[0]["scope"] == "small"
    assert results[1]["scope"] == "unknown"
    assert results[2]["availability"] == "needs confirmation"
    assert results[3]["availability"] == "assigned"
    assert api("PUT", "/api/preferences", {"language": "Python", "experience": "advanced"}).is_success
    assert api("GET", "/api/preferences").json()["contribution"] is None
    assert api("GET", path + "?limit=1").json()["issues"][0]["number"] == 1
