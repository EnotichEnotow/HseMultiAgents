"""Level 5: MCP over stdio — connection, schemas to the model, calls, errors, policy."""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

from agent.mcp_client import MCPManager, MCPTimeout, ServerConfig, load_config, validate_args
from agent.model import ScriptedModel

from hw2_helpers import ROOT, TempProject, call, text, tools

HAS_SDK = importlib.util.find_spec("mcp") is not None


def clock(tmp: Path, mode: str = "", timeout: float = 5) -> ServerConfig:
    return ServerConfig(
        name="clock", command=[sys.executable, str(ROOT / "mcp_servers" / "clock_server.py")], cwd=tmp,
        env={"CLOCK_MODE": mode, "CLOCK_FIXED": "2026-11-20T10:00:00+03:00", "PATH": "/usr/bin:/bin"},
        timeout=timeout, connect_timeout=10, allow=["now", "days_until", "reset_clock"], deny=["reset_clock"],
        side_effects={"reset_clock"})


class ClientTest(TempProject):
    def manager(self, *configs: ServerConfig) -> tuple[MCPManager, list]:
        events: list = []
        manager = MCPManager(list(configs), log_dir=self.tmp / "logs",
                             emit=lambda kind, data, run_id=None: events.append((kind, data)))
        self.addCleanup(manager.close)
        return manager, events

    def test_connect_list_and_call_dependency_free_server(self) -> None:
        manager, events = self.manager(clock(self.tmp))
        manager.connect_all()
        self.assertTrue(manager.status["clock"]["connected"])
        names = [d["function"]["name"] for d in manager.definitions(planning=False)]
        self.assertEqual(names, ["mcp__clock__now", "mcp__clock__days_until"])  # denied tool hidden
        schema = [d for d in manager.definitions(planning=False)
                  if d["function"]["name"] == "mcp__clock__days_until"][0]["function"]["parameters"]
        self.assertEqual(schema["required"], ["date"])  # schema comes from the server
        result = manager.call("mcp__clock__days_until", {"date": "2026-11-25"}, run_id="r", output_room=1000)
        self.assertEqual(result["text"], "5")
        kinds = [k for k, _ in events]
        self.assertEqual(kinds[:2], ["mcp_connected", "mcp_tools_listed"])
        self.assertIn("mcp_call", kinds)
        self.assertIn("mcp_result", kinds)

    def test_timeout_is_reported_and_server_reconnected(self) -> None:
        manager, events = self.manager(clock(self.tmp, mode="timeout", timeout=0.8))
        manager.connect_all()
        with self.assertRaises(MCPTimeout):
            manager.call("mcp__clock__now", {}, run_id="r", output_room=1000)
        self.assertIn(("mcp_error", True), [(k, d.get("timeout")) for k, d in events])
        self.assertNotIn("clock", manager.clients)  # stuck process was dropped

    def test_tool_error_result(self) -> None:
        manager, events = self.manager(clock(self.tmp, mode="error"))
        manager.connect_all()
        with self.assertRaises(Exception) as ctx:
            manager.call("mcp__clock__now", {}, run_id="r", output_room=1000)
        self.assertIn("simulated", str(ctx.exception))
        self.assertEqual(events[-1][0], "mcp_error")

    def test_connection_failure_does_not_crash(self) -> None:
        broken = clock(self.tmp)
        broken.command = [sys.executable, "-c", "import sys; sys.exit(3)"]
        manager, events = self.manager(broken)
        manager.connect_all()
        self.assertFalse(manager.status["clock"]["connected"])
        self.assertEqual(events[0][0], "mcp_error")

    def test_schema_validation_before_call(self) -> None:
        schema = {"type": "object", "properties": {"date": {"type": "string"}}, "required": ["date"],
                  "additionalProperties": False}
        with self.assertRaises(ValueError):
            validate_args(schema, {})
        with self.assertRaises(ValueError):
            validate_args(schema, {"date": 5})
        with self.assertRaises(ValueError):
            validate_args(schema, {"date": "x", "extra": 1})
        validate_args({"properties": {"s": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}, {"s": None})

    def test_config_substitution_and_restricted_environment(self) -> None:
        import os
        os.environ["OPENAI_API_KEY"] = "sk-test-should-not-leak"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY")
        configs = load_config(ROOT / "mcp.json", project=ROOT, workspace=self.tmp,
                              substitutions={"tracker_data": "/data/tasks.json"})
        tracker = [c for c in configs if c.name == "tracker"][0]
        self.assertIn("/data/tasks.json", tracker.command)
        self.assertNotIn("OPENAI_API_KEY", tracker.env)
        self.assertEqual(tracker.side_effects, {"add_comment"})


class RuntimeMCPTest(TempProject):
    fixture = "mcp_only"

    def mcp_file(self, mode: str = "") -> Path:
        path = self.tmp / "mcp.json"
        path.write_text(json.dumps({"servers": {"clock": {
            "command": sys.executable, "args": [str(ROOT / "mcp_servers" / "clock_server.py")],
            "cwd": str(self.tmp), "env": {"CLOCK_MODE": mode, "CLOCK_FIXED": "2026-11-20T10:00:00+03:00"},
            "timeout_seconds": 1, "tools": {"allow": ["now", "reset_clock"], "deny": []},
            "side_effect_tools": ["reset_clock"]}}}), encoding="utf-8")
        return path

    def test_model_gets_mcp_tools_and_result_through_agent_loop(self) -> None:
        def first(messages, offered):
            self.assertIn("mcp__clock__now", [t["function"]["name"] for t in offered])
            return tools(call("m1", "mcp__clock__now"))
        model = ScriptedModel([first, text("Сейчас 10:00")])
        service = self.service(model, mcp_enabled=True, mcp_file=self.mcp_file(), skills_enabled=False)
        sid = service.create_session(mode="safe")  # reading MCP tool runs without approval
        state = service.send(sid, "Который час?")
        self.assertEqual(state["phase"], "completed")
        tool_msg = [m for m in model.requests[1] if m["role"] == "tool"][0]
        self.assertIn("2026-11-20T10:00:00+03:00", tool_msg["content"])
        stats = service.stats(sid)
        self.assertEqual(stats["mcp"], {"clock/now": 1})

    def test_side_effect_mcp_tool_requires_approval_in_safe_and_rejection_is_kept(self) -> None:
        model = ScriptedModel([tools(call("m1", "mcp__clock__reset_clock")), text("отменено")])
        service = self.service(model, mcp_enabled=True, mcp_file=self.mcp_file(), skills_enabled=False)
        sid = service.create_session(mode="safe")
        state = service.send(sid, "сбрось часы")
        self.assertEqual(state["phase"], "waiting_action_approval")
        service.decide(sid, False, "нельзя")
        kinds = self.types(service, sid)
        self.assertIn("approval_requested", kinds)
        self.assertNotIn("mcp_call", kinds)  # nothing reached the server

    def test_denied_and_unknown_mcp_tools_are_refused_by_policy(self) -> None:
        path = self.mcp_file()
        data = json.loads(path.read_text())
        data["servers"]["clock"]["tools"]["deny"] = ["reset_clock"]
        path.write_text(json.dumps(data))
        model = ScriptedModel([tools(call("m1", "mcp__clock__reset_clock"), call("m2", "mcp__ghost__x")),
                               text("нельзя")])
        service = self.service(model, mcp_enabled=True, mcp_file=path, skills_enabled=False)
        sid = service.create_session(mode="auto")
        service.send(sid, "сбрось")
        denied = [e for e in service.events(sid) if e["type"] == "policy_denied"]
        self.assertEqual(len(denied), 2)
        self.assertIn("denied by mcp.json", denied[0]["data"]["error"])

    def test_mcp_timeout_returns_error_to_model_and_run_continues(self) -> None:
        model = ScriptedModel([tools(call("m1", "mcp__clock__now")), text("Сервис времени недоступен")])
        service = self.service(model, mcp_enabled=True, mcp_file=self.mcp_file("timeout"), skills_enabled=False)
        sid = service.create_session(mode="auto")
        state = service.send(sid, "время?")
        self.assertEqual(state["phase"], "completed")
        tool_msg = [m for m in model.requests[1] if m["role"] == "tool"][0]
        self.assertIn("timed out", tool_msg["content"])
        self.assertIn("mcp_error", self.types(service, sid))


@unittest.skipUnless(HAS_SDK, "official mcp SDK is not installed")
class TrackerServerTest(TempProject):
    fixture = "mcp_only"

    def test_tracker_server_built_with_sdk(self) -> None:
        configs = load_config(ROOT / "mcp.json", project=ROOT, workspace=self.tmp / "workspace",
                              substitutions={"tracker_data": str(self.tmp / "tracker_service" / "tasks.json")})
        tracker = [c for c in configs if c.name == "tracker"]
        manager = MCPManager(tracker, log_dir=self.tmp / "logs")
        self.addCleanup(manager.close)
        manager.connect_all()
        self.assertTrue(manager.status["tracker"]["connected"], manager.status)
        result = manager.call("mcp__tracker__list_tasks", {"status": "open", "assignee": "anna"},
                              run_id=None, output_room=10000)
        ids = [t["id"] for t in json.loads(result["text"])["tasks"]]
        self.assertEqual(ids, ["T1", "T5"])

    def test_tracker_outage_mode(self) -> None:
        configs = load_config(ROOT / "mcp.json", project=ROOT, workspace=self.tmp / "workspace",
                              env_overrides={"tracker": {"TRACKER_FAIL": "error"}},
                              substitutions={"tracker_data": str(self.tmp / "tracker_service" / "tasks.json")})
        manager = MCPManager([c for c in configs if c.name == "tracker"], log_dir=self.tmp / "logs")
        self.addCleanup(manager.close)
        manager.connect_all()
        with self.assertRaises(Exception) as ctx:
            manager.call("mcp__tracker__list_tasks", {}, run_id=None, output_room=1000)
        # ToolError text reaches the client (and the model) in SDK 1.x and 2.x
        self.assertIn("unavailable", str(ctx.exception))
        self.assertEqual(type(ctx.exception).__name__, "MCPToolError")
