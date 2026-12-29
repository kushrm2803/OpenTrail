import asyncio
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TOOLS = {
    "search_repositories", "get_repository_details", "search_issues", "get_issue_details",
    "get_issue_comments", "get_pull_requests", "get_commit_history",
}


async def check_server(live: bool):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.mcp_servers.github"],
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    async with asyncio.timeout(100), stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        assert {tool.name for tool in tools} == TOOLS
        assert all(tool.annotations.readOnlyHint for tool in tools)
        for arguments in [{"repository_id": "../users"}, {"repository_id": 42, "limit": 21}]:
            result = await session.call_tool("get_commit_history", arguments)
            assert result.isError
        if not live:
            return

        async def call(name, **arguments):
            result = await session.call_tool(name, arguments)
            assert not result.isError, result.content
            data = result.structuredContent
            return data["result"] if "result" in data else data

        repos = await call("search_repositories", language="Python", technology="FastAPI", limit=1)
        repo_id = repos[0]["id"]
        details = await call("get_repository_details", repository_id=repo_id)
        assert details["id"] == repo_id
        issues = await call("search_issues", repository_id=repo_id, limit=5)
        number = max(issues, key=lambda item: item["comments"])["number"]
        issue = await call("get_issue_details", repository_id=repo_id, issue_number=number)
        assert issue["number"] == number
        comments = await call("get_issue_comments", repository_id=repo_id, issue_number=number)
        assert all("body" in comment and len(comment["body"]) <= 1500 for comment in comments)
        pulls = await call("get_pull_requests", repository_id=repo_id, state="all")
        commits = await call("get_commit_history", repository_id=repo_id)
        assert commits and commits[0]["sha"]
        print(details["name"], number, len(comments), len(pulls), len(commits))


def test_stdio_contract():
    asyncio.run(check_server(live=False))


@pytest.mark.skipif(os.getenv("OPENTRAIL_LIVE") != "1", reason="Requires public GitHub access")
def test_live_github_tools():
    asyncio.run(check_server(live=True))
