import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..config import environment_overrides


@asynccontextmanager
async def local_session(name: Literal["repository", "validation"]):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", f"app.mcp_servers.{name}"],
        cwd=str(Path(__file__).resolve().parents[2]),
        env=environment_overrides(),
    )
    async with asyncio.timeout(30), stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()

        yield session


@asynccontextmanager
async def repository_tools(state: dict):
    async with local_session("repository") as session:
        async def read(tool: Literal["search_code", "read_source_file", "get_function_dependencies",
                                     "get_relevant_documentation"], **arguments) -> dict:
            result = await session.call_tool(tool, {"repository_id": state["repository_id"], **arguments})
            if result.isError or not result.structuredContent:
                raise RuntimeError("Local repository lookup failed.")
            data = result.structuredContent
            if data["repository_id"] != state["repository_id"] or data["commit_sha"] != state["commit_sha"]:
                raise RuntimeError("Snapshot mismatch.")
            return data

        yield read
