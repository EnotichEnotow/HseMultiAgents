"""Shared helpers for HW2 tests (no network, no real LLM)."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from agent.model import ScriptedModel
from agent.service import AgentService

ROOT = Path(__file__).resolve().parents[1]


def call(_ident: str, _tool: str, **kwargs: Any) -> dict[str, Any]:
    return {"id": _ident, "type": "function",
            "function": {"name": _tool, "arguments": json.dumps(kwargs, ensure_ascii=False)}}


DEFAULT = object()


def tools(*calls: dict[str, Any], usage: Any = DEFAULT) -> dict[str, Any]:
    """Assistant reply with tool calls; usage=None simulates a response without usage."""
    reply: dict[str, Any] = {"role": "assistant", "content": None, "tool_calls": list(calls)}
    reply["_usage"] = {"input_tokens": 100, "output_tokens": 10} if usage is DEFAULT else usage
    return reply


def text(content: str, usage: Any = DEFAULT) -> dict[str, Any]:
    return {"role": "assistant", "content": content,
            "_usage": {"input_tokens": 50, "output_tokens": 5} if usage is DEFAULT else usage}


class TempProject(unittest.TestCase):
    """A temporary copy of the parts of the project a service needs."""

    fixture = "local"

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        fixture = ROOT / "evals" / "fixtures" / self.fixture
        shutil.copytree(fixture / "workspace", self.tmp / "workspace")
        shutil.copytree(fixture / "tracker_service", self.tmp / "tracker_service")
        shutil.copytree(ROOT / "skills", self.tmp / "skills",
                        ignore=shutil.ignore_patterns(".staging", "skills_state.json"))
        self.state = self.tmp / "state"

    def service(self, model: ScriptedModel, **kwargs: Any) -> AgentService:
        options: dict[str, Any] = {"workspace": self.tmp / "workspace", "state_dir": self.state,
                                   "skills_dir": self.tmp / "skills", "model": model, "listeners": [],
                                   "mcp_enabled": False,
                                   "mcp_substitutions": {"tracker_data": str(self.tmp / "tracker_service" / "tasks.json")}}
        options.update(kwargs)
        service = AgentService(ROOT, **options)
        self.addCleanup(service.close)
        return service

    @staticmethod
    def types(service: AgentService, sid: str) -> list[str]:
        return [e["type"] for e in service.events(sid)]
