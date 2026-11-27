"""Minimal MCP server without dependencies (stdio, JSON-RPC 2.0).

Shows that any compatible server is connected only through ``mcp.json``.
It is also used by deterministic runtime tests.

Tools:
  now()            — current date/time in Moscow (or CLOCK_FIXED if set)
  days_until(date) — days from today until an ISO date
  reset_clock()    — pretends to change server state (side effect, for policy tests)

CLOCK_MODE=timeout makes tools hang, CLOCK_MODE=error returns isError results.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))
MODE = os.environ.get("CLOCK_MODE", "")

TOOLS = [
    {"name": "now", "description": "Current date and time (Europe/Moscow), ISO 8601.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "days_until", "description": "Number of days from today until an ISO date (YYYY-MM-DD).",
     "inputSchema": {"type": "object", "properties": {"date": {"type": "string"}},
                     "required": ["date"], "additionalProperties": False}},
    {"name": "reset_clock", "description": "Reset the server clock state (changes state).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]


def today() -> datetime:
    fixed = os.environ.get("CLOCK_FIXED")
    return datetime.fromisoformat(fixed) if fixed else datetime.now(MSK)


def call(name: str, args: dict) -> dict:
    if MODE == "timeout":
        time.sleep(600)
    if MODE == "error":
        return {"content": [{"type": "text", "text": "clock backend failure (simulated)"}], "isError": True}
    if name == "now":
        text = today().isoformat(timespec="seconds")
    elif name == "days_until":
        target = date.fromisoformat(args["date"])
        text = str((target - today().date()).days)
    elif name == "reset_clock":
        text = "reset"
    else:
        return {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}
    return {"content": [{"type": "text", "text": text}], "isError": False}


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            continue  # notification
        if method == "initialize":
            result = {"protocolVersion": message["params"].get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "clock", "version": "1.0.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            result = call(params.get("name"), params.get("arguments") or {})
        elif method == "ping":
            result = {}
        else:
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "method not found"}})
            continue
        send({"jsonrpc": "2.0", "id": ident, "result": result})


if __name__ == "__main__":
    main()
