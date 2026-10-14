"""Minimal OpenAI-compatible Chat Completions client and a test double."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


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
                }, "required": ["kind"]},
            }, "required": ["id", "description", "dependencies", "tools", "verification"],
        }},
        "risks": {"type": "array", "items": {"type": "string"}},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "done_when": {"type": "string"},
    },
    "required": ["goal", "steps", "risks", "assumptions", "done_when"],
}

COMPACT_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {key: {"type": "string"} for key in (
        "goal", "source_path", "test_path", "test_command", "risk", "assumption", "done_when")},
    "required": ["goal", "source_path", "test_path", "test_command",
                 "risk", "assumption", "done_when"],
}


class ChatModel:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout_seconds: float | None = None):
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "http://localhost:11434/v1/")).rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "ollama")
        self.model = model or os.environ.get("OPENAI_MODEL", "qwen3:4b")
        self.plan_format = os.environ.get("OPENAI_PLAN_FORMAT", "json_schema")
        if self.plan_format not in {"json_schema", "json_object", "none"}:
            raise ValueError("OPENAI_PLAN_FORMAT must be json_schema, json_object or none")
        self.timeout_seconds = (float(os.environ.get("OPENAI_TIMEOUT_SECONDS", "300"))
                                if timeout_seconds is None else timeout_seconds)
        if self.timeout_seconds <= 0:
            raise ValueError("OPENAI_TIMEOUT_SECONDS must be positive")

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, planning: bool = False, compact_plan: bool = False) -> dict[str, Any]:
        request_data: dict[str, Any] = {"model": self.model, "messages": messages,
                                        "tools": tools, "stream": False}
        if planning:
            request_data["temperature"] = 0
            if self.plan_format == "json_schema":
                request_data["response_format"] = {
                    "type": "json_schema", "json_schema": {
                        "name": "agent_plan_compact" if compact_plan else "agent_plan",
                        "schema": COMPACT_PLAN_SCHEMA if compact_plan else PLAN_SCHEMA}}
            elif self.plan_format == "json_object":
                request_data["response_format"] = {"type": "json_object"}
        body = json.dumps(request_data).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + "/chat/completions", data=body,
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", errors="replace")
            raise RuntimeError(f"model HTTP {exc.code}: {detail}") from exc
        return data["choices"][0]["message"]


class ScriptedModel:
    """Deterministic model for runtime tests; never makes network requests."""

    def __init__(self, replies: list[dict[str, Any]]):
        self.replies = iter(replies)
        self.requests: list[list[dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 *, planning: bool = False, compact_plan: bool = False) -> dict[str, Any]:
        self.requests.append(list(messages))
        return next(self.replies)
