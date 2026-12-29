"""Only the bundled eligibility example has an execution policy."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from ..ingestion.fixture import COMBINED_TESTS, SOURCE, TEST_PATH, TESTS

server = FastMCP("OpenTrail validation")
WORKSPACES = Path(__file__).resolve().parents[3] / "workspace" / "validation"
TestName = Literal["test_boundary", "test_younger", "test_older"]
CASES = {
    "test_boundary": "Age 18 must qualify",
    "test_younger": "Age 17 must stay ineligible",
    "test_older": "Age 19 must qualify",
}
# Only these developer-reviewed variants of the built-in function can run.
TRUSTED = [SOURCE.replace("age > 18", expression) for expression in
           ("age > 18", "age >= 18", "age > 17", "age == 18", "age >= 17", "age > 19")]


def workspace_digest(files: dict[str, bytes]) -> str:
    if len(files) == 1:
        return hashlib.sha256(next(iter(files.values()))).hexdigest()
    digest = hashlib.sha256()
    for path, body in sorted(files.items()):
        digest.update(path.encode("utf-8") + b"\0" + hashlib.sha256(body).digest())
    return digest.hexdigest()


def run_checks(source: str, selected: list[TestName], tests: str = TESTS) -> list[dict]:
    if not selected or any(name not in CASES for name in selected):
        raise ToolError("Unknown test selection.")
    trusted = next((item for item in TRUSTED if source == item), None)
    if trusted is None or tests not in {TESTS, COMBINED_TESTS}:
        raise ToolError("This edit is outside the trusted exercise. Export for manual review.")
    harness = trusted + tests.partition("\n")[2]
    harness += """
import sys
for name in sys.argv[1:]:
    try:
        if name == "test_boundary":
            assert is_eligible(18) is True, "Expected the corrected behavior for age 18"
        globals()[name]()
        print("PASS")
    except AssertionError as error:
        print("FAIL", error)
"""
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", harness, *selected],
        cwd=Path(__file__).parent, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=5, check=True,
    )
    rows = result.stdout.splitlines()
    if len(rows) != len(selected):
        raise ToolError("The fixture produced incomplete results.")
    return [{"name": name, "passed": line == "PASS", "detail": line} for name, line in zip(selected, rows)]


@server.tool()
def validate_fixture(
    run_id: UUID, workspace_id: UUID, digest: str, tests: list[TestName], combined: bool = False,
) -> dict[str, Any]:
    """Run only the explicitly selected, fixed eligibility checks on an approved workspace."""
    if not tests or len(tests) != len(set(tests)) or not set(tests) <= CASES.keys():
        raise ToolError("Select one or more distinct trusted tests.")
    folder = WORKSPACES / str(run_id) / str(workspace_id)
    files = {}
    for name in ("eligibility.py", TEST_PATH) if combined else ("eligibility.py",):
        path = folder / name
        if path.resolve() != path or path.stat().st_size > 2048:
            raise ToolError("Unexpected fixture path or size.")
        files[name] = path.read_bytes()
    if workspace_digest(files) != digest:
        raise ToolError("The reviewed copy changed.")
    baseline = run_checks(SOURCE, tests, COMBINED_TESTS if combined else TESTS)
    results = run_checks(files["eligibility.py"].decode("utf-8"), tests,
                         files[TEST_PATH].decode("utf-8") if combined else TESTS)
    return {"baseline": baseline, "results": results, "passed": all(row["passed"] for row in results)}


if __name__ == "__main__":
    server.run(transport="stdio")
