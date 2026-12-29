import asyncio
from contextlib import closing
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.mcp_servers.repository import excerpt, record_call
from app.preferences import open_database

TOOLS = {
    "list_repository_files", "read_source_file", "search_code", "get_symbol_definition",
    "get_function_dependencies", "get_repository_structure", "get_relevant_documentation",
}


def test_call_history_records_snapshot_and_outcome(tmp_path, monkeypatch):
    monkeypatch.setattr("app.preferences.DATABASE", tmp_path / "audit.sqlite3")
    record_call("search_code", 12, "a" * 40, "ok", 11)
    record_call("read_source_file", 12, None, "failed", 2)
    with closing(open_database()) as database:
        rows = database.execute(
            "SELECT tool, repository_id, commit_sha, status, elapsed_ms FROM tool_calls ORDER BY id"
        ).fetchall()
    assert rows == [("search_code", 12, "a" * 40, "ok", 11), ("read_source_file", 12, None, "failed", 2)]


def test_excerpt_bounds_and_source_lines():
    result = excerpt(["first", "line two", "line three"], 2, 3, 12)
    assert result == {"start_line": 2, "end_line": 2, "content": "line two", "truncated": True}
    assert excerpt(["file"] * 200, 10, 200, 8000)["end_line"] == 129
    assert len(excerpt(["x" * 9000], 1, 1, 8000)["content"]) == 8000


async def check_tools(snapshot_id: int | None = None):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.mcp_servers.repository"],
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    async with asyncio.timeout(120), stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        assert {tool.name for tool in tools} == TOOLS
        assert all(tool.annotations.readOnlyHint and not tool.annotations.openWorldHint for tool in tools)
        for name, args in [
            ("list_repository_files", {"repository_id": -1}),
            ("search_code", {"repository_id": 7, "query": "x", "mode": "shell"}),
            ("read_source_file", {"repository_id": 7, "file_path": "test.py", "start_line": 0}),
            ("get_repository_structure", {"repository_id": 2**63}),
        ]:
            assert (await session.call_tool(name, args)).isError
        if not snapshot_id:
            return

        async def call(name, **args):
            result = await session.call_tool(name, {"repository_id": snapshot_id, **args})
            assert not result.isError, str(result.content)[:150]
            data = result.structuredContent
            assert data["repository_id"] == snapshot_id
            return data

        manifest = await call("list_repository_files")
        path = "src/markupsafe/__init__.py"
        assert path in {item["path"] for item in manifest["files"]}
        for invalid in ["../.env", ".git/config", "C:/Windows/win.ini"]:
            response = await session.call_tool("read_source_file", {"repository_id": snapshot_id, "file_path": invalid})
            assert response.isError
        structure = await call("get_repository_structure", file_path=path, limit=50)
        symbol = next(item for item in structure["symbols"] if item["name"] == "escape_silent")
        definition = await call("get_symbol_definition", symbol="escape_silent", file_path=path)
        hit, = definition["definitions"]
        assert hit["definition_line"] == symbol["start_line"]
        source = await call("read_source_file", file_path=path, start_line=hit["start_line"], end_line=hit["end_line"])
        assert source["content"] == hit["content"]
        assert "def escape_silent(" in source["content"]
        matches = await call("search_code", query="escape_silent", limit=2)
        assert matches["results"][0]["symbol"] == "escape_silent"
        if os.getenv("OPENTRAIL_MCP_VECTORS") == "1":
            for mode in ("semantic", "hybrid"):
                answer = await call("search_code", query="remove HTML tags from text", mode=mode, limit=3)
                assert answer["results"][0]["symbol"] == "Markup.striptags"
                assert answer["commit_sha"] == manifest["commit_sha"]
                print(mode, answer["results"][0]["symbol"])
        graph = await call("get_function_dependencies", file_path=path, line=hit["definition_line"])
        assert any(item["symbol"] == "escape" for item in graph["related"])
        docs = await call("get_relevant_documentation", query="escape", limit=2)
        passage = docs["results"][0]
        check = await call("read_source_file", file_path=passage["file_path"],
                           start_line=passage["start_line"], end_line=passage["end_line"])
        assert check["content"] == passage["content"]
        assert all(result["commit_sha"] == manifest["commit_sha"] for result in
                   (structure, definition, source, matches, graph, docs, check))
        print(manifest["total"], hit["symbol"], hit["definition_line"], passage["file_path"], passage["start_line"])


def test_repository_stdio_contract():
    asyncio.run(check_tools())


@pytest.mark.skipif(not os.getenv("OPENTRAIL_MARKUPSAFE_ID"), reason="Requires an imported MarkupSafe snapshot")
def test_saved_repository_stdio():
    asyncio.run(check_tools(int(os.environ["OPENTRAIL_MARKUPSAFE_ID"])))
