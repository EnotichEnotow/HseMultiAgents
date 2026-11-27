"""Model Context Protocol client over stdio (JSON-RPC 2.0, newline-delimited).

The runtime starts every configured server as a child process and speaks the
protocol itself:

1. ``initialize`` → server capabilities, then ``notifications/initialized``;
2. ``tools/list`` (with pagination) → names, descriptions, JSON Schemas;
3. the schemas are given to the model as ``mcp__<server>__<tool>`` functions;
4. a chosen call goes through policy, then ``tools/call`` on the server;
5. the result (or an error / timeout) returns to the model as a tool message.

Any server that implements MCP over stdio works (our tracker server is built
with the official Python SDK; a ready-made one such as ``mcp-server-time`` can
be added in ``mcp.json``). Supported: tools. Not supported: resources, prompts,
sampling, roots, HTTP/SSE transports.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .policy import PolicyError

PROTOCOL_VERSION = "2025-06-18"
SAFE_ENV = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "PYTHONPATH", "VIRTUAL_ENV", "HOME", "TMPDIR")


class MCPError(RuntimeError):
    pass


class MCPTimeout(MCPError):
    pass


class MCPToolError(MCPError):
    """The server executed the tool and reported isError=true."""


class StdioMCPClient:
    def __init__(self, name: str, command: list[str], *, env: dict[str, str],
                 cwd: Path, timeout: float, stderr_log: Path | None = None):
        self.name = name
        self.command = command
        self.env = env
        self.cwd = cwd
        self.timeout = timeout
        self.stderr_log = stderr_log
        self.process: subprocess.Popen[bytes] | None = None
        self._next = 0
        self._pending: dict[int, "queue.Queue[dict[str, Any]]"] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self.server_info: dict[str, Any] = {}
        self.protocol_version: str | None = None
        self._stderr_stream = None

    # ---------------------------------------------------------------- process
    def start(self) -> None:
        if self.stderr_log is not None:
            self.stderr_log.parent.mkdir(parents=True, exist_ok=True)
            self._stderr_stream = self.stderr_log.open("ab")
        try:
            self.process = subprocess.Popen(
                self.command, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr_stream or subprocess.DEVNULL,
                start_new_session=os.name == "posix")
        except OSError as exc:
            raise MCPError(f"cannot start server: {exc}") from exc
        threading.Thread(target=self._reader, daemon=True).start()
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "homework2-agent", "version": "2.0.0"}})
        self.protocol_version = result.get("protocolVersion")
        self.server_info = result.get("serverInfo") or {}
        if "tools" not in (result.get("capabilities") or {}):
            raise MCPError("server does not declare the tools capability")
        self.notify("notifications/initialized", {})

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def close(self) -> None:
        if self.process is not None:
            try:
                if self.process.stdin:
                    self.process.stdin.close()
                self.process.terminate()
                self.process.wait(timeout=3)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            try:
                if self.process.stdout:
                    self.process.stdout.close()
            except Exception:
                pass
            self.process = None
        if self._stderr_stream is not None:
            self._stderr_stream.close()
            self._stderr_stream = None
        with self._lock:
            for waiter in self._pending.values():
                waiter.put({"error": {"message": "connection closed"}})
            self._pending.clear()

    # --------------------------------------------------------------- protocol
    def _reader(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        stream = self.process.stdout
        for raw in iter(stream.readline, b""):
            try:
                message = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue  # servers must not print non-JSON to stdout; ignore noise
            if not isinstance(message, dict):
                continue
            if "method" in message and "id" in message:
                self._answer_server_request(message)
                continue
            if "id" in message:
                with self._lock:
                    waiter = self._pending.pop(message["id"], None)
                if waiter is not None:
                    waiter.put(message)
        with self._lock:
            for waiter in self._pending.values():
                waiter.put({"error": {"message": "server closed the connection"}})
            self._pending.clear()

    def _answer_server_request(self, message: dict[str, Any]) -> None:
        if message.get("method") == "ping":
            self._send({"jsonrpc": "2.0", "id": message["id"], "result": {}})
        else:
            self._send({"jsonrpc": "2.0", "id": message["id"],
                        "error": {"code": -32601, "message": "client does not support this method"}})

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.alive() or self.process is None or self.process.stdin is None:
            raise MCPError("server process is not running")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                self.process.stdin.write(data)
                self.process.stdin.flush()
            except OSError as exc:
                raise MCPError(f"write to server failed: {exc}") from exc

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        with self._lock:
            self._next += 1
            ident = self._next
            waiter: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=1)
            self._pending[ident] = waiter
        self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        try:
            message = waiter.get(timeout=timeout or self.timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(ident, None)
            try:  # tell the server we gave up (spec: notifications/cancelled)
                self.notify("notifications/cancelled", {"requestId": ident, "reason": "timeout"})
            except MCPError:
                pass
            raise MCPTimeout(f"{method} timed out after {timeout or self.timeout:g}s") from None
        if "error" in message:
            error = message["error"] or {}
            raise MCPError(f"{method} failed: {error.get('message', error)}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        for _ in range(50):
            result = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(t for t in result.get("tools", []) if isinstance(t, dict) and t.get("name"))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments}, timeout)


# ------------------------------------------------------------------- schemas
_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
               "array": list, "object": dict, "null": type(None)}


def validate_args(schema: dict[str, Any], args: Any) -> None:
    """Minimal JSON Schema check done by the runtime before a call is sent."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    schema = schema or {}
    props = schema.get("properties") or {}
    for key in schema.get("required") or []:
        if key not in args:
            raise ValueError(f"missing required argument: {key}")
    if schema.get("additionalProperties") is False:
        extra = set(args) - set(props)
        if extra:
            raise ValueError(f"unexpected arguments: {', '.join(sorted(extra))}")
    for key, value in args.items():
        spec = props.get(key) or {}
        options = spec.get("anyOf") or ([spec] if spec else [])
        allowed = [o.get("type") for o in options if o.get("type")]
        flat: list[str] = []
        for item in allowed:
            flat.extend(item if isinstance(item, list) else [item])
        if not flat:
            continue
        ok = False
        for kind in flat:
            expected = _JSON_TYPES.get(kind)
            if expected is None:
                ok = True
            elif kind in {"integer", "number"} and isinstance(value, bool):
                continue
            elif isinstance(value, expected):
                ok = True
        if not ok:
            raise ValueError(f"argument {key} must be {' or '.join(flat)}")


def _tool_name(server: str, tool: str) -> str:
    name = f"mcp__{server}__{tool}"
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)[:64]


@dataclass
class ServerConfig:
    name: str
    command: list[str]
    cwd: Path
    env: dict[str, str]
    timeout: float
    connect_timeout: float
    allow: list[str]
    deny: list[str]
    side_effects: set[str]
    enabled: bool = True
    raw: dict[str, Any] = field(default_factory=dict)

    def permitted(self, tool: str) -> bool:
        if tool in self.deny or "*" in self.deny:
            return False
        return "*" in self.allow or tool in self.allow


def load_config(path: Path, *, project: Path, workspace: Path,
                env_overrides: dict[str, dict[str, str]] | None = None,
                substitutions: dict[str, str] | None = None) -> list[ServerConfig]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    servers = []
    for name, raw in (data.get("servers") or {}).items():
        if not re.match(r"^[A-Za-z0-9_-]{1,24}$", name):
            raise ValueError(f"invalid MCP server name: {name}")
        values = {"project": str(project), "workspace": str(workspace),
                  "tracker_data": str(project / "tracker_service" / "tasks.json")}
        values.update(substitutions or {})

        def subst(text: Any) -> str:
            text = str(text)
            for key, value in values.items():
                text = text.replace("{" + key + "}", value)
            return text
        command = [subst(raw["command"])] + [subst(a) for a in raw.get("args", [])]
        if command[0] in {"python", "python3"}:
            # run Python servers with the agent's own interpreter (same venv, same SDK)
            command[0] = sys.executable
        cwd = Path(subst(raw.get("cwd", "{project}")))
        # Restricted environment: never inherit the model API key or other secrets.
        env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
        for key in raw.get("env_allow", []):
            if key in os.environ and "KEY" not in key.upper() and "TOKEN" not in key.upper():
                env[key] = os.environ[key]
        env.update({k: subst(v) for k, v in (raw.get("env") or {}).items()})
        env.update((env_overrides or {}).get(name, {}))
        tools = raw.get("tools") or {}
        servers.append(ServerConfig(
            name=name, command=command, cwd=cwd, env=env,
            timeout=float(raw.get("timeout_seconds", 10)),
            connect_timeout=float(raw.get("connect_timeout_seconds", 20)),
            allow=list(tools.get("allow", ["*"])), deny=list(tools.get("deny", [])),
            side_effects=set(raw.get("side_effect_tools", [])),
            enabled=bool(raw.get("enabled", True)), raw=raw))
    return servers


class MCPManager:
    """Connects configured servers and exposes their tools to the runtime."""

    def __init__(self, configs: list[ServerConfig], *, log_dir: Path,
                 emit: Callable[[str, dict[str, Any], str | None], None] | None = None):
        self.configs = {c.name: c for c in configs if c.enabled}
        self.log_dir = log_dir
        self.emit = emit or (lambda kind, data, run_id=None: None)
        self.clients: dict[str, StdioMCPClient] = {}
        self.tools: dict[str, dict[str, Any]] = {}  # exposed name -> info
        self.status: dict[str, dict[str, Any]] = {}

    def connect_all(self, run_id: str | None = None) -> None:
        for name in self.configs:
            if name not in self.clients:
                self._connect(name, run_id)

    def _connect(self, name: str, run_id: str | None) -> bool:
        config = self.configs[name]
        client = StdioMCPClient(name, config.command, env=config.env, cwd=config.cwd,
                                timeout=config.connect_timeout,
                                stderr_log=self.log_dir / f"{name}.stderr.log")
        try:
            client.start()
            listed = client.list_tools()
        except MCPError as exc:
            client.close()
            self.status[name] = {"connected": False, "error": str(exc)}
            self.emit("mcp_error", {"server": name, "stage": "connect", "error": str(exc)}, run_id)
            return False
        client.timeout = config.timeout
        self.clients[name] = client
        for key in [k for k, v in self.tools.items() if v["server"] == name]:
            del self.tools[key]
        exposed, hidden = [], []
        for tool in listed:
            info = {"server": name, "tool": tool["name"],
                    "description": tool.get("description") or "",
                    "schema": tool.get("inputSchema") or {"type": "object", "properties": {}},
                    "side_effect": tool["name"] in config.side_effects,
                    "permitted": config.permitted(tool["name"])}
            self.tools[_tool_name(name, tool["name"])] = info
            (exposed if info["permitted"] else hidden).append(tool["name"])
        self.status[name] = {"connected": True, "server_info": client.server_info,
                             "protocol_version": client.protocol_version,
                             "tools": exposed, "denied_tools": hidden}
        self.emit("mcp_connected", {"server": name, "tools": len(exposed), "tool_names": exposed,
                                    "denied_tools": hidden, "server_info": client.server_info,
                                    "protocol_version": client.protocol_version}, run_id)
        self.emit("mcp_tools_listed", {"server": name, "tools": [
            {"name": t["name"], "description": t.get("description"),
             "inputSchema": t.get("inputSchema")} for t in listed]}, run_id)
        return True

    def close(self) -> None:
        for client in self.clients.values():
            client.close()
        self.clients.clear()

    # ------------------------------------------------------- tool provider API
    def definitions(self, *, planning: bool) -> list[dict[str, Any]]:
        out = []
        for exposed, info in self.tools.items():
            if not info["permitted"] or (planning and info["side_effect"]):
                continue
            schema = dict(info["schema"])
            schema.setdefault("type", "object")
            schema.setdefault("properties", {})
            out.append({"type": "function", "function": {
                "name": exposed,
                "description": f"[MCP server '{info['server']}'] {info['description']}"[:1000],
                "parameters": schema}})
        return out

    def has(self, name: str) -> bool:
        # Every mcp__* name is routed here, so an unknown or denied MCP tool is
        # rejected by policy (and journaled) instead of being an unknown tool.
        return name.startswith("mcp__")

    def info(self, name: str) -> dict[str, Any] | None:
        return self.tools.get(name)

    def check(self, name: str, args: Any, *, planning: bool) -> None:
        info = self.tools.get(name)
        if info is None:
            raise PolicyError(f"MCP tool {name} is not provided by any connected server")
        if not info["permitted"]:
            raise PolicyError(f"MCP tool {info['server']}/{info['tool']} is denied by mcp.json")
        if planning and info["side_effect"]:
            raise PolicyError("Plan Mode permits reading tools only")
        validate_args(info["schema"], args)

    def call(self, name: str, args: dict[str, Any], *, run_id: str | None,
             output_room: int) -> dict[str, Any]:
        info = self.tools[name]
        server, tool = info["server"], info["tool"]
        self.emit("mcp_call", {"server": server, "tool": tool, "args": args}, run_id)
        client = self.clients.get(server)
        if client is None or not client.alive():
            if not self._connect(server, run_id):
                error = f"server {server} is unavailable"
                self.emit("mcp_error", {"server": server, "tool": tool, "error": error}, run_id)
                raise MCPError(error)
            client = self.clients[server]
        started = time.monotonic()
        try:
            result = client.call_tool(tool, args, timeout=self.configs[server].timeout)
        except MCPTimeout as exc:
            # A timed-out stdio server may be stuck: drop it, reconnect next time.
            client.close()
            self.clients.pop(server, None)
            self.emit("mcp_error", {"server": server, "tool": tool, "error": str(exc),
                                    "timeout": True}, run_id)
            raise
        except MCPError as exc:
            self.emit("mcp_error", {"server": server, "tool": tool, "error": str(exc)}, run_id)
            raise
        texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict)
                 and c.get("type") == "text"]
        text = "\n".join(texts)
        if len(text.encode("utf-8")) > output_room:
            text = text.encode("utf-8")[:max(0, output_room)].decode("utf-8", errors="ignore")
            truncated = True
        else:
            truncated = False
        elapsed = round(time.monotonic() - started, 3)
        if result.get("isError"):
            self.emit("mcp_error", {"server": server, "tool": tool, "error": text[:1000],
                                    "is_error": True}, run_id)
            raise MCPToolError(text or "tool reported an error")
        self.emit("mcp_result", {"server": server, "tool": tool, "ok": True,
                                 "preview": text[:600], "seconds": elapsed,
                                 "truncated": truncated}, run_id)
        payload: dict[str, Any] = {"server": server, "tool": tool, "text": text, "truncated": truncated}
        if result.get("structuredContent") is not None and not truncated:
            structured = json.dumps(result["structuredContent"], ensure_ascii=False)
            if len(structured.encode("utf-8")) + len(text.encode("utf-8")) <= output_room:
                payload["structured"] = result["structuredContent"]
        return payload
