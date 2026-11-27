"""Minimal OpenAI-compatible model client and a test double."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


ENV_KEYS = {"OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL",
            "OPENAI_REASONING_EFFORT", "OPENAI_TIMEOUT_SECONDS", "OPENAI_PLAN_FORMAT",
            "BASH_EXECUTABLE"}


def read_project_env(root: Path) -> dict[str, str]:
    """Parse .env without touching os.environ (used by the UI to show settings)."""
    env_file = root / ".env"
    pointer = root / ".env-source"
    if pointer.is_file():
        env_file = Path(pointer.read_text(encoding="utf-8").strip())
    values: dict[str, str] = {}
    if not env_file.is_file():
        return values
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() in ENV_KEYS and not line.strip().startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values


def load_project_env(root: Path) -> None:
    """Load an ignored local .env; demo copies point to the original file."""
    env_file = root / ".env"
    pointer = root / ".env-source"
    if pointer.is_file():
        env_file = Path(pointer.read_text(encoding="utf-8").strip())
    if not env_file.is_file():
        return
    for number, line in enumerate(env_file.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key.strip() not in ENV_KEYS:
            raise ValueError(f"invalid .env entry at line {number}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ[key.strip()] = value


PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "goal": {"type": "string"},
        "steps": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "description": {"type": "string"},
                "dependencies": {"type": "array", "items": {"type": "string"}},
                "tools": {"type": "array", "items": {"type": "string"}},
                "verification": {"type": "object", "properties": {
                    "kind": {"type": "string", "enum":
                             ["read_files", "file_changed", "file_deleted", "tests_pass"]},
                    "paths": {"type": "array", "items": {"type": "string"}},
                    "path": {"type": "string"},
                    "command": {"type": "string"},
                }, "required": ["kind", "paths", "path", "command"],
                    "additionalProperties": False},
            }, "required": ["id", "description", "dependencies", "tools", "verification"],
                "additionalProperties": False,
        }},
        "risks": {"type": "array", "items": {"type": "string"}},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "done_when": {"type": "string"},
    },
    "required": ["goal", "steps", "risks", "assumptions", "done_when"],
    "additionalProperties": False,
}

COMPACT_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {key: {"type": "string"} for key in (
        "goal", "source_path", "test_path", "test_command", "risk", "assumption", "done_when")},
    "required": ["goal", "source_path", "test_path", "test_command",
                 "risk", "assumption", "done_when"],
    "additionalProperties": False,
}


class ChatModel:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout_seconds: float | None = None):
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "http://localhost:11434/v1/")).rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "ollama")
        self.model = model or os.environ.get("OPENAI_MODEL", "qwen3:4b")
        effort = os.environ.get("OPENAI_REASONING_EFFORT")
        # HW2: the gateway rejects "max"; the default comes only from .env.
        self.reasoning_effort = effort if effort is not None else None
        if self.reasoning_effort == "":
            self.reasoning_effort = None
        if self.reasoning_effort not in {None, "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("OPENAI_REASONING_EFFORT must be none, minimal, low, medium, high, xhigh or max")
        self.plan_format = os.environ.get("OPENAI_PLAN_FORMAT", "json_schema")
        if self.plan_format not in {"json_schema", "json_object", "none"}:
            raise ValueError("OPENAI_PLAN_FORMAT must be json_schema, json_object or none")
        self.timeout_seconds = (float(os.environ.get("OPENAI_TIMEOUT_SECONDS", "300"))
                                if timeout_seconds is None else timeout_seconds)
        if self.timeout_seconds <= 0:
            raise ValueError("OPENAI_TIMEOUT_SECONDS must be positive")

    @staticmethod
    def _response_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "tool":
                items.append({"type": "function_call_output",
                              "call_id": message["tool_call_id"],
                              "output": message["content"]})
            elif role == "assistant" and "response_output" in message:
                items.extend(message["response_output"])
            elif role == "assistant" and message.get("tool_calls"):
                if message.get("content"):
                    items.append({"role": "assistant", "content": message["content"]})
                for call in message["tool_calls"]:
                    items.append({"type": "function_call", "call_id": call["id"],
                                  "name": call["function"]["name"],
                                  "arguments": call["function"]["arguments"]})
            elif message.get("content") is not None:
                items.append({"role": role, "content": message["content"]})
        return items

    @staticmethod
    def _chat_message_from_response(data: dict[str, Any]) -> dict[str, Any]:
        output = data.get("output", [])
        content = "\n".join(part.get("text", "")
                            for item in output if item.get("type") == "message"
                            for part in item.get("content", [])
                            if part.get("type") == "output_text") or None
        calls = [{"id": item["call_id"], "type": "function",
                  "function": {"name": item["name"], "arguments": item["arguments"]}}
                 for item in output if item.get("type") == "function_call"]
        return {"role": "assistant", "content": content, "tool_calls": calls,
                "response_output": output}

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, planning: bool = False, compact_plan: bool = False) -> dict[str, Any]:
        if self.api_key in {"", "PASTE_NEW_KEY_HERE"}:
            raise ValueError("set a new OPENAI_API_KEY in the ignored .env file")
        responses = (self.model == "gpt-5.6-terra" and
                     self.reasoning_effort not in {None, "none"})
        if responses:
            request_data: dict[str, Any] = {
                "model": self.model, "input": self._response_input(messages),
                "tools": [{"type": "function", **tool["function"]} for tool in tools],
                "reasoning": {"effort": self.reasoning_effort},
                "include": ["reasoning.encrypted_content"],
                "store": False, "stream": False,
            }
        else:
            request_data = {"model": self.model, "messages": messages,
                            "tools": tools, "stream": False}
            if self.reasoning_effort is not None:
                request_data["reasoning_effort"] = self.reasoning_effort
        if planning:
            if self.reasoning_effort in {None, "none"}:
                request_data["temperature"] = 0
            if self.plan_format == "json_schema":
                format_spec = {
                    "type": "json_schema",
                    "name": "agent_plan_compact" if compact_plan else "agent_plan",
                    "schema": COMPACT_PLAN_SCHEMA if compact_plan else PLAN_SCHEMA}
                if responses:
                    request_data["text"] = {"format": format_spec}
                else:
                    request_data["response_format"] = {
                        "type": "json_schema", "json_schema": {
                            "name": format_spec["name"], "schema": format_spec["schema"]}}
            elif self.plan_format == "json_object":
                if responses:
                    request_data["text"] = {"format": {"type": "json_object"}}
                else:
                    request_data["response_format"] = {"type": "json_object"}
        body = json.dumps(request_data).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + ("/responses" if responses else "/chat/completions"), data=body,
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", errors="replace")
            raise RuntimeError(f"model HTTP {exc.code}: {detail}") from exc
        message = (self._chat_message_from_response(data) if responses
                   else dict(data["choices"][0]["message"]))
        # Raw API usage travels to the runtime in a private key; it is never
        # sent back to the model.
        message["_usage"] = data.get("usage")
        return message


    def describe(self) -> dict[str, Any]:
        """Configuration recorded in eval reports (never includes the key)."""
        return {"base_url": self.base_url, "model": self.model,
                "reasoning_effort": self.reasoning_effort, "timeout_seconds": self.timeout_seconds}


class ScriptedModel:
    """Deterministic model for runtime tests; never makes network requests.

    A reply may be a dict or a callable ``(messages, tools) -> dict`` so a test
    can react to what the runtime offered (for example the skill catalog).
    """

    def __init__(self, replies: list[Any]):
        self.replies = iter(replies)
        self.requests: list[list[dict[str, Any]]] = []
        self.tools: list[list[dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, planning: bool = False, compact_plan: bool = False) -> dict[str, Any]:
        self.requests.append(list(messages))
        self.tools.append(list(tools))
        reply = next(self.replies)
        if callable(reply):
            reply = reply(messages, tools)
        return dict(reply)

    def describe(self) -> dict[str, Any]:
        return {"model": "scripted"}
