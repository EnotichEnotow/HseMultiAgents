"""Study-tracker MCP server (stdio), built with the official Python MCP SDK (1.x or 2.x).

Run:  python3 mcp_servers/tracker_server.py --data workspace/tracker/tasks.json

Tools:
  list_tasks(status?, assignee?)  read   — tasks filtered by status/assignee
  get_task(id)                    read   — one task by ID
  add_comment(id, text)           write  — appends a comment (side effect)

Failure modes for tests/evals (environment variable TRACKER_FAIL):
  error    — every tool call fails with an error result
  timeout  — every tool call sleeps longer than any sane client timeout
  crash    — the process exits immediately (connection error)

The server reads only the one data file it was given and writes only to it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

try:  # official MCP Python SDK 1.x
    from mcp.server.fastmcp import FastMCP as Server
    from mcp.server.fastmcp.exceptions import ToolError
except ModuleNotFoundError:  # SDK 2.x renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError

parser = argparse.ArgumentParser()
parser.add_argument("--data", required=True)
ARGS, _ = parser.parse_known_args()
DATA = Path(ARGS.data).resolve()
FAIL = os.environ.get("TRACKER_FAIL", "")

if FAIL == "crash":
    sys.exit(3)

mcp = Server("study-tracker")


def _load() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _guard() -> None:
    if FAIL == "error":
        raise ToolError("tracker backend is unavailable (simulated outage)")
    if FAIL == "timeout":
        time.sleep(600)


@mcp.tool()
def list_tasks(status: str | None = None, assignee: str | None = None) -> str:
    """List tracker tasks as JSON. Optional exact filters: status (open, in_progress,
    closed) and assignee (login). Also returns the tracker's 'today' date."""
    _guard()
    data = _load()
    tasks = data.get("tasks", [])
    if status is not None:
        tasks = [t for t in tasks if t.get("status") == status]
    if assignee is not None:
        tasks = [t for t in tasks if t.get("assignee") == assignee]
    return json.dumps({"today": data.get("today"), "count": len(tasks), "tasks": tasks},
                      ensure_ascii=False)


@mcp.tool()
def get_task(id: str) -> str:
    """Return one tracker task by its ID (for example T3) as JSON."""
    _guard()
    for task in _load().get("tasks", []):
        if task.get("id") == id:
            return json.dumps(task, ensure_ascii=False)
    raise ToolError(f"task {id} not found")


@mcp.tool()
def add_comment(id: str, text: str) -> str:
    """Append a comment to a task. This CHANGES tracker data."""
    _guard()
    data = _load()
    for task in data.get("tasks", []):
        if task.get("id") == id:
            task.setdefault("comments", []).append(text[:500])
            DATA.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return json.dumps({"id": id, "comments": len(task["comments"])})
    raise ToolError(f"task {id} not found")


if __name__ == "__main__":
    mcp.run("stdio")
