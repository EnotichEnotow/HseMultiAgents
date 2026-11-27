from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.engine import Agent, AgentError, _parse_plan
from agent.model import ChatModel, ScriptedModel, load_project_env
from agent.policy import Policy, PolicyError
from agent.tools import execute as real_execute


ROOT = Path(__file__).resolve().parents[1]
BROKEN_ORDER = (
    "def calculate_total(prices: list[float], discount_percent: float) -> float:\n"
    "    return sum(prices) - discount_percent\n"
)
FIXED_ORDER = (
    "def calculate_total(prices: list[float], discount_percent: float) -> float:\n"
    "    if not 0 <= discount_percent <= 100:\n"
    "        raise ValueError('invalid discount')\n"
    "    return sum(prices) * (1 - discount_percent / 100)\n"
)


def call(ident: str, name: str, **kwargs: str) -> dict:
    return {"id": ident, "type": "function", "function":
            {"name": name, "arguments": json.dumps(kwargs)}}


def tool_reply(*calls: dict) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def final(text: str) -> dict:
    return {"role": "assistant", "content": text}


def plan(steps: list[dict] | None = None) -> dict:
    if steps is None:
        steps = [
            {"id": "inspect", "description": "Read source and tests", "dependencies": [],
             "tools": ["read_file"],
             "verification": {"kind": "read_files", "paths": ["order.py", "test_order.py"]}},
            {"id": "implement", "description": "Fix calculation", "dependencies": ["inspect"],
             "tools": ["write_file"],
             "verification": {"kind": "file_changed", "path": "order.py"}},
            {"id": "verify", "description": "Run tests", "dependencies": ["implement"],
             "tools": ["bash"],
             "verification": {"kind": "tests_pass", "command": "python3 -m unittest -v"}},
        ]
    return final(json.dumps({"goal": "Fix order total", "steps": steps,
                             "risks": ["Do not change tests"], "assumptions": [],
                             "done_when": "Unit tests pass"}))


def write_plan() -> dict:
    return plan([{"id": "edit", "description": "Fix order.py", "dependencies": [],
                  "tools": ["write_file"],
                  "verification": {"kind": "file_changed", "path": "order.py"}}])


def compact_plan() -> dict:
    return final(json.dumps({
        "goal": "Fix order total", "source_path": "order.py", "test_path": "test_order.py",
        "test_command": "python3 -m unittest -v", "risk": "Do not edit tests",
        "assumption": "unittest is available", "done_when": "Tests pass",
    }))


class RuntimeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        shutil.copytree(ROOT / "workspace", self.workspace)
        (self.workspace / "order.py").write_text(BROKEN_ORDER, encoding="utf-8")
        (self.workspace / "blocked").mkdir(exist_ok=True)
        self.policy_file = self.root / "policy.json"
        self.policy_data = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
        self.save_policy()
        self.store_file = self.root / "state.sqlite3"

    def save_policy(self) -> None:
        self.policy_file.write_text(json.dumps(self.policy_data), encoding="utf-8")

    def agent(self, replies: list[dict], **kwargs) -> Agent:
        return Agent(self.workspace, self.policy_file, self.store_file,
                     ScriptedModel(replies), **kwargs)

    def test_ollama_compatible_request_uses_supported_fields(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(json.loads(request.data))
            captured["timeout"] = timeout
            return io.BytesIO(json.dumps({"choices": [{"message": final("hello")}]})
                              .encode("utf-8"))

        with patch.dict(os.environ, {"OPENAI_TIMEOUT_SECONDS": "300", "OPENAI_REASONING_EFFORT": ""}):
            with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
                answer = ChatModel("http://localhost:11434/v1/", "ollama", "qwen3:4b").complete(
                    [{"role": "user", "content": "Hi"}], [])
        self.assertEqual(answer["content"], "hello")
        self.assertIn("tools", captured)
        self.assertNotIn("tool_choice", captured)
        self.assertNotIn("response_format", captured)
        self.assertNotIn("reasoning_effort", captured)
        self.assertEqual(captured["timeout"], 300)

    def test_planning_request_uses_json_schema_and_zero_temperature(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(json.loads(request.data))
            return io.BytesIO(json.dumps({"choices": [{"message": final("{}")}]})
                              .encode("utf-8"))

        with patch.dict(os.environ, {"OPENAI_REASONING_EFFORT": ""}):
            with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
                ChatModel(model="qwen3:4b").complete(
                    [{"role": "user", "content": "Plan"}], [], planning=True)
        self.assertEqual(captured["response_format"]["type"], "json_schema")
        schema = captured["response_format"]["json_schema"]["schema"]
        self.assertIn("steps", schema["required"])
        self.assertIn("verification", schema["properties"]["steps"]["items"]["required"])
        self.assertEqual(captured["temperature"], 0)

    def test_terra_max_request_uses_reasoning_effort_without_temperature(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(json.loads(request.data))
            captured["url"] = request.full_url
            return io.BytesIO(json.dumps({"output": [{"type": "message", "content": [
                {"type": "output_text", "text": "{}"}]}]})
                              .encode("utf-8"))

        with patch.dict(os.environ, {"OPENAI_REASONING_EFFORT": "max"}):
            with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
                ChatModel("https://axo-buffet.inotsleep.com/v1", "test-only-key",
                          "gpt-5.6-terra").complete(
                              [{"role": "user", "content": "Plan"}], [], planning=True)
        self.assertEqual(captured["model"], "gpt-5.6-terra")
        self.assertEqual(captured["reasoning"]["effort"], "max")
        self.assertNotIn("temperature", captured)
        self.assertEqual(captured["url"],
                         "https://axo-buffet.inotsleep.com/v1/responses")

    def test_responses_tool_round_trip_preserves_reasoning_and_call(self) -> None:
        captured = []
        reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "opaque",
                     "summary": []}
        function_call = {"type": "function_call", "call_id": "call_1",
                         "name": "read_file", "arguments": '{"path":"order.py"}'}

        def fake_urlopen(request, timeout):
            captured.append(json.loads(request.data))
            output = [reasoning, function_call] if len(captured) == 1 else [
                {"type": "message", "content": [
                    {"type": "output_text", "text": "Done"}]}]
            return io.BytesIO(json.dumps({"output": output}).encode("utf-8"))

        with patch.dict(os.environ, {"OPENAI_REASONING_EFFORT": "xhigh"}):
            with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
                model = ChatModel(model="gpt-5.6-terra")
                first = model.complete([{"role": "user", "content": "Read file"}], [
                    {"type": "function", "function": {"name": "read_file",
                     "description": "Read a file", "parameters": {"type": "object"}}}])
                second = model.complete([
                    {"role": "user", "content": "Read file"}, first,
                    {"role": "tool", "tool_call_id": "call_1", "content": "file content"}], [])
        self.assertEqual(first["tool_calls"][0]["id"], "call_1")
        self.assertEqual(captured[1]["input"][1:3], [reasoning, function_call])
        self.assertEqual(captured[1]["input"][3], {
            "type": "function_call_output", "call_id": "call_1", "output": "file content"})
        self.assertEqual(second["content"], "Done")

    def test_reasoning_effort_comes_only_from_env(self) -> None:
        # HW2: the gateway rejects "max", so there is no hidden default any more.
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ChatModel(model="gpt-5.6-terra").reasoning_effort)
            self.assertIsNone(ChatModel(model="qwen3:4b").reasoning_effort)

    def test_project_env_overrides_stale_exports_without_printing_key(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text(
                "OPENAI_BASE_URL=https://example.invalid/v1\n"
                "OPENAI_API_KEY=test-only-key\n"
                "OPENAI_MODEL=gpt-5.6-terra\n"
                "OPENAI_REASONING_EFFORT=max\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENAI_API_KEY": "ollama",
                                      "OPENAI_MODEL": "qwen3:4b"}):
                load_project_env(root)
                configured = ChatModel()
                self.assertEqual(configured.base_url, "https://example.invalid/v1")
                self.assertEqual(configured.api_key, "test-only-key")
                self.assertEqual(configured.model, "gpt-5.6-terra")
                self.assertEqual(configured.reasoning_effort, "max")

    def test_demo_env_pointer_reads_original_without_copying_secret(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "original"
            original.mkdir()
            (original / ".env").write_text("OPENAI_API_KEY=test-only-key\n",
                                           encoding="utf-8")
            demo = root / "demo"
            demo.mkdir()
            (demo / ".env-source").write_text(str(original / ".env") + "\n",
                                              encoding="utf-8")
            with patch.dict(os.environ, {"OPENAI_API_KEY": "ollama"}):
                load_project_env(demo)
                self.assertEqual(os.environ["OPENAI_API_KEY"], "test-only-key")
            self.assertFalse((demo / ".env").exists())

    def test_placeholder_key_is_rejected_before_network_request(self) -> None:
        with patch("agent.model.urllib.request.urlopen") as urlopen:
            with self.assertRaisesRegex(ValueError, "set a new OPENAI_API_KEY"):
                ChatModel(api_key="PASTE_NEW_KEY_HERE").complete([], [])
        urlopen.assert_not_called()

    def test_compact_planning_request_uses_flat_schema(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(json.loads(request.data))
            return io.BytesIO(json.dumps({"choices": [{"message": final("{}")}]})
                              .encode("utf-8"))

        with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
            ChatModel().complete([{"role": "user", "content": "Plan"}], [],
                                 planning=True, compact_plan=True)
        schema = captured["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["goal", "source_path", "test_path",
                                              "test_command", "risk", "assumption", "done_when"])

    def test_plan_format_can_be_disabled_for_partial_compatible_apis(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(json.loads(request.data))
            return io.BytesIO(json.dumps({"choices": [{"message": final("{}")}]})
                              .encode("utf-8"))

        with patch.dict(os.environ, {"OPENAI_PLAN_FORMAT": "none"}):
            with patch("agent.model.urllib.request.urlopen", side_effect=fake_urlopen):
                ChatModel().complete([{"role": "user", "content": "Plan"}], [], planning=True)
        self.assertNotIn("response_format", captured)

    def test_model_timeout_can_be_configured(self) -> None:
        with patch.dict(os.environ, {"OPENAI_TIMEOUT_SECONDS": "45"}):
            self.assertEqual(ChatModel().timeout_seconds, 45)
        with self.assertRaises(ValueError):
            ChatModel(timeout_seconds=0)

    def test_policy_commands_and_paths(self) -> None:
        policy = Policy(self.workspace, self.policy_file)
        self.assertEqual(policy.command("python3 -m unittest -v", "."), self.workspace.resolve())
        for command in ("python -m pip install malware", "python3 -m unittest -v | cat",
                        "bash -c echo", "python3 -m unittest -v; rm x"):
            with self.subTest(command=command), self.assertRaises(PolicyError):
                policy.command(command, ".")
        with self.assertRaises(PolicyError):
            policy.command("python3 -m unittest -v", "blocked")
        for path in ("../outside", str(self.policy_file), "blocked/secret.txt"):
            with self.subTest(path=path), self.assertRaises(PolicyError):
                policy.path(path)
        with self.assertRaises(PolicyError):
            policy.path("test_order.py", write=True)

    def test_symlink_escape(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        link = self.workspace / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("creating symlinks is unavailable on this host")
        with self.assertRaises(PolicyError):
            Policy(self.workspace, self.policy_file).path("link/secret.txt")

    def test_plan_mode_rejects_bash_and_preserves_files(self) -> None:
        original = (self.workspace / "order.py").read_bytes()
        agent = self.agent([
            tool_reply(call("bad", "bash", command="python3 -m unittest -v", cwd=".")),
            plan(),
        ])
        state = agent.start("Fix it")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(state["used"]["side_effects"], 0)
        self.assertFalse(json.loads(state["calls"]["bad"]["result"])["ok"])
        self.assertEqual((self.workspace / "order.py").read_bytes(), original)
        rejected = agent.approve_plan(state["id"], False)
        self.assertEqual(rejected["phase"], "plan_rejected")

    def test_small_model_plan_normalizes_numeric_ids_and_empty_tools(self) -> None:
        steps = [
            {"id": 1, "description": "Read source", "dependencies": [], "tools": ["read_file"],
             "verification": {"kind": "read_files", "paths": ["order.py"]}},
            {"id": 2, "description": "Edit source", "dependencies": [1], "tools": [],
             "verification": {"kind": "file_changed", "path": "order.py"}},
            {"id": 3, "description": "Run tests", "dependencies": [2], "tools": [],
             "verification": {"kind": "tests_pass", "command": "python3 -m unittest -v"}},
        ]
        state = self.agent([plan(steps)]).start("Fix")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual([x["id"] for x in state["plan"]["steps"]], ["1", "2", "3"])
        self.assertEqual(state["plan"]["steps"][1]["dependencies"], ["1"])
        self.assertEqual(state["plan"]["steps"][1]["tools"], ["write_file"])
        self.assertEqual(state["plan"]["steps"][2]["tools"], ["bash"])

    def test_plan_rejects_directory_as_read_file_evidence(self) -> None:
        bad = [{"id": "inspect", "description": "Inspect directory", "dependencies": [],
                "tools": ["list_files", "read_file"],
                "verification": {"kind": "read_files", "paths": ["."]}}]
        agent = self.agent([plan(bad), plan()])
        state = agent.start("Inspect and fix")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(state["used"]["model_requests"], 2)
        self.assertTrue(any("is not an existing file" in str(m.get("content"))
                            for m in state["messages"]))

    def test_invalid_plan_retries_keep_audit_but_compact_model_context(self) -> None:
        bad = final('{"goal":"", "steps": []}')
        model = ScriptedModel([bad, bad, plan()])
        agent = Agent(self.workspace, self.policy_file, self.store_file, model)
        state = agent.start("Fix order.py")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(state["used"]["model_requests"], 3)
        self.assertEqual(sum(m.get("content") == bad["content"] for m in state["messages"]), 2)
        for request in model.requests[1:]:
            self.assertFalse(any(m.get("content") == bad["content"] for m in request))
            self.assertEqual(sum(str(m.get("content", "")).startswith("Invalid plan: ")
                                 for m in request), 1)
            self.assertIn("\"done_when\"", request[2]["content"])

    def test_plan_cannot_skip_requested_edit_and_tests(self) -> None:
        read_only = plan([{"id": "inspect", "description": "Only read files",
                           "dependencies": [], "tools": ["read_file"],
                           "verification": {"kind": "read_files", "paths": ["order.py"]}}])
        edit_only = write_plan()
        agent = self.agent([read_only, compact_plan()])
        state = agent.start("Исправь order.py и запусти тесты")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(state["used"]["model_requests"], 2)
        self.assertEqual(len(state["plan"]["steps"]), 3)
        self.assertEqual(state["used"]["side_effects"], 0)
        with self.assertRaisesRegex(ValueError, "tests_pass"):
            agent._validate_plan_context(_parse_plan(edit_only["content"]),
                                         "Исправь order.py и запусти тесты")

    def test_compact_fallback_makes_three_verified_tasks_from_model_choices(self) -> None:
        model = ScriptedModel([final("{}"), compact_plan()])
        agent = Agent(self.workspace, self.policy_file, self.store_file, model)
        state = agent.start("Исправь order.py и запусти тесты")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(state["used"]["model_requests"], 2)
        self.assertEqual([step["verification"]["kind"] for step in state["plan"]["steps"]],
                         ["read_files", "file_changed", "tests_pass"])
        self.assertEqual(state["plan"]["steps"][2]["dependencies"], ["2"])
        self.assertEqual(state["used"]["side_effects"], 0)
        self.assertEqual(len(model.requests[-1]), 3)

    def test_user_can_request_plan_revision_without_new_run(self) -> None:
        agent = self.agent([plan(), write_plan()])
        first = agent.start("Fix")
        revised = agent.revise_plan(first["id"], "Use a smaller plan")
        self.assertEqual(revised["id"], first["id"])
        self.assertEqual(revised["phase"], "waiting_plan_approval")
        self.assertEqual(revised["used"]["model_requests"], 2)
        self.assertEqual(revised["used"]["side_effects"], 0)
        self.assertEqual(len(revised["plan"]["steps"]), 1)

    def test_existing_invalid_plan_cannot_be_approved(self) -> None:
        agent = self.agent([plan()])
        state = agent.start("Fix")
        state["plan"]["steps"][0]["verification"]["paths"] = ["."]
        agent.store.save(state)
        with self.assertRaisesRegex(AgentError, "revise-plan"):
            agent.approve_plan(state["id"], True)
        self.assertEqual(agent.store.load(state["id"])["phase"], "waiting_plan_approval")

    def test_three_tasks_dependency_resume_and_bash(self) -> None:
        original_test_hash = hashlib.sha256((self.workspace / "test_order.py").read_bytes()).hexdigest()
        replies = [
            tool_reply(call("list", "list_files", path=".")), plan(),
            tool_reply(call("read1", "read_file", path="order.py"),
                       call("read2", "read_file", path="test_order.py")), final("Inspected"),
            tool_reply(call("write", "write_file", path="order.py", content=FIXED_ORDER)), final("Fixed"),
            tool_reply(call("test", "bash", command="python3 -m unittest -v", cwd=".")), final("Tests pass"),
        ]
        agent = self.agent(replies)
        state = agent.start("Fix calculation without touching tests")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual([c["task_id"] for c in state["calls"].values()], [None])

        def bash_or_real(policy, name, args, *, output_room):
            if name == "bash":
                self.assertEqual(args["command"], "python3 -m unittest -v")
                return {"stdout": "", "stderr": "2 tests passed", "exit_code": 0,
                        "timed_out": False, "truncated": False}
            return real_execute(policy, name, args, output_room=output_room)

        with patch("agent.engine.execute", side_effect=bash_or_real):
            done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed")
        self.assertEqual([task["status"] for task in done["tasks"]], ["completed"] * 3)
        self.assertTrue(all(task["proof"] for task in done["tasks"]))
        self.assertEqual(done["calls"]["test"]["name"], "bash")
        self.assertEqual(hashlib.sha256((self.workspace / "test_order.py").read_bytes()).hexdigest(),
                         original_test_hash)
        self.assertEqual(agent.drive(state["id"])["used"], done["used"])

    def test_auto_accepts_exact_json_write_arguments_from_text(self) -> None:
        agent = self.agent([
            plan(),
            tool_reply(call("read1", "read_file", path="order.py"),
                       call("read2", "read_file", path="test_order.py")), final("Read"),
            final(json.dumps({"content": FIXED_ORDER})), final("Fixed"),
            final(json.dumps({"command": "python3 -m unittest -v"})), final("Tests pass"),
        ])
        state = agent.start("Fix calculation and run tests", mode="auto")

        def bash_or_real(policy, name, args, *, output_room):
            if name == "bash":
                return {"stdout": "", "stderr": "2 tests passed", "exit_code": 0,
                        "timed_out": False, "truncated": False}
            return real_execute(policy, name, args, output_room=output_room)

        with patch("agent.engine.execute", side_effect=bash_or_real):
            done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed", done.get("error"))
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)
        self.assertEqual([x["name"] for x in done["calls"].values()],
                         ["read_file", "read_file", "write_file", "bash"])
        self.assertTrue(all(task["proof"] for task in done["tasks"]))

    def test_json_text_write_still_waits_for_safe_approval(self) -> None:
        agent = self.agent([write_plan(), final(json.dumps({"content": FIXED_ORDER}))])
        state = agent.start("Fix", mode="safe")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertEqual(state["used"]["side_effects"], 0)
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), BROKEN_ORDER)
        self.assertEqual(state["calls"][state["pending"][0]]["args"]["path"], "order.py")

    def test_double_escaped_python_text_is_repaired_before_safe_approval(self) -> None:
        escaped = FIXED_ORDER.replace("\n", "\\n").replace("'invalid discount'",
                                                         '\\"invalid discount\\"')
        agent = self.agent([write_plan(), final(json.dumps({"content": escaped}))])
        state = agent.start("Fix", mode="safe")
        pending = agent.approve_plan(state["id"], True)
        self.assertEqual(pending["phase"], "waiting_action_approval")
        self.assertEqual(pending["used"]["side_effects"], 0)
        proposed = pending["calls"][pending["pending"][0]]["args"]["content"]
        self.assertEqual(proposed, FIXED_ORDER.replace("'invalid discount'",
                                                        '"invalid discount"'))
        self.assertIn("\n", proposed)
        self.assertNotIn("\\n", proposed)

    def test_prose_without_tool_fails_early_and_never_writes(self) -> None:
        agent = self.agent([write_plan()] + [final("I changed order.py") for _ in range(5)])
        state = agent.start("Fix", mode="auto")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "failed")
        self.assertIn("did not call a required tool", state["error"])
        self.assertEqual(state["used"]["model_requests"], 6)
        self.assertEqual(state["used"]["side_effects"], 0)
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), BROKEN_ORDER)

    def test_text_tool_request_cannot_bypass_protected_file(self) -> None:
        agent = self.agent([write_plan(), final(json.dumps({"path": "test_order.py",
                                                          "content": "bad"})),
                            final(json.dumps({"content": FIXED_ORDER})), final("Fixed")])
        state = agent.start("Fix", mode="auto")
        original_tests = (self.workspace / "test_order.py").read_bytes()
        done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed")
        self.assertEqual((self.workspace / "test_order.py").read_bytes(), original_tests)
        self.assertTrue(any("MUST invoke an offered tool" in str(m.get("content"))
                            for m in done["messages"]))

    def test_text_tool_request_cannot_change_another_allowed_file(self) -> None:
        agent = self.agent([write_plan(),
                            final(json.dumps({"path": "scratch.txt", "content": "surprise"})),
                            final(json.dumps({"content": FIXED_ORDER})), final("Fixed")])
        state = agent.start("Fix", mode="auto")
        done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed")
        self.assertFalse((self.workspace / "scratch.txt").exists())
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None,
                     "real Bash integration runs on Linux/WSL")
    def test_real_bash_runs_control_tests(self) -> None:
        (self.workspace / "order.py").write_text(FIXED_ORDER, encoding="utf-8")
        policy = Policy(self.workspace, self.policy_file)
        result = real_execute(policy, "bash", {"command": "python3 -m unittest -v", "cwd": "."},
                              output_room=5000)
        self.assertEqual(result["exit_code"], 0, result["stderr"])

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None,
                     "full agent Bash integration runs on Linux/WSL")
    def test_full_agent_executes_real_bash(self) -> None:
        agent = self.agent([
            plan(),
            tool_reply(call("read1", "read_file", path="order.py"),
                       call("read2", "read_file", path="test_order.py")), final("Read"),
            tool_reply(call("write", "write_file", path="order.py", content=FIXED_ORDER)), final("Fixed"),
            tool_reply(call("bash", "bash", command="python3 -m unittest -v", cwd=".")), final("Passed"),
        ])
        state = agent.start("Fix order calculation")
        done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed", done.get("error"))
        self.assertEqual(json.loads(done["calls"]["bash"]["result"])["data"]["exit_code"], 0)

    def test_safe_rejection_is_returned_to_model(self) -> None:
        agent = self.agent([
            write_plan(),
            tool_reply(call("write1", "write_file", path="order.py", content=FIXED_ORDER)),
            tool_reply(call("write2", "write_file", path="order.py", content=FIXED_ORDER)),
        ])
        state = agent.start("Fix", mode="safe")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertEqual(state["used"]["side_effects"], 0)
        state = agent.decide_action(state["id"], False,
                                    reason="Reject discounts outside 0..100 with ValueError")
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertIn("rejected by user", state["calls"]["write1"]["result"])
        self.assertIn("ValueError", state["calls"]["write1"]["result"])
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), BROKEN_ORDER)

    def test_read_verification_explains_that_prior_task_reads_do_not_count(self) -> None:
        steps = [
            {"id": "1", "description": "Read source", "dependencies": [],
             "tools": ["read_file"], "verification": {"kind": "read_files", "paths": ["order.py"]}},
            {"id": "2", "description": "Read source again", "dependencies": ["1"],
             "tools": ["read_file"], "verification": {"kind": "read_files", "paths": ["order.py"]}},
        ]
        agent = self.agent([
            plan(steps),
            tool_reply(call("read1", "read_file", path="order.py")), final("Read"),
            final("Already read it"),
            tool_reply(call("read2", "read_file", path="order.py")), final("Read again"),
        ])
        state = agent.start("Read source twice")
        done = agent.approve_plan(state["id"], True)
        self.assertEqual(done["phase"], "completed")
        self.assertTrue(any("Reads from earlier tasks do not count" in m.get("content", "")
                            for m in done["messages"] if isinstance(m.get("content"), str)))

    def test_resume_after_approval_keeps_completed_task(self) -> None:
        agent = self.agent([
            plan(),
            tool_reply(call("read1", "read_file", path="order.py"),
                       call("read2", "read_file", path="test_order.py")), final("Read both"),
            tool_reply(call("write", "write_file", path="order.py", content=FIXED_ORDER)),
        ])
        state = agent.start("Fix", mode="safe")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertEqual(state["tasks"][0]["status"], "completed")
        used_before = dict(state["used"])
        restarted = self.agent([
            final("Edited"),
            tool_reply(call("test", "bash", command="python3 -m unittest -v", cwd=".")),
        ])
        state = restarted.decide_action(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertEqual(state["tasks"][0]["status"], "completed")
        self.assertEqual(state["calls"]["read1"]["status"], "completed")
        self.assertEqual(state["used"]["tool_calls"], used_before["tool_calls"] + 1)

    def test_auto_delete_always_waits_for_approval(self) -> None:
        deletion_plan = plan([{"id": "remove", "description": "Remove unused file",
                               "dependencies": [], "tools": ["delete_file"],
                               "verification": {"kind": "file_deleted", "path": "unused.txt"}}])
        (self.workspace / "unused.txt").write_text("unused", encoding="utf-8")
        agent = self.agent([deletion_plan,
                            tool_reply(call("delete", "delete_file", path="unused.txt")),
                            final("Removed")])
        state = agent.start("Remove unused file", mode="auto")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.assertTrue((self.workspace / "unused.txt").exists())
        self.assertEqual(state["used"]["side_effects"], 0)
        done = agent.decide_action(state["id"], True)
        self.assertEqual(done["phase"], "completed")
        self.assertFalse((self.workspace / "unused.txt").exists())
        self.assertTrue(done["tasks"][0]["proof"]["deleted"])

    def test_tool_errors_and_denied_subdirectory_return_to_model(self) -> None:
        agent = self.agent([
            tool_reply(call("schema", "read_file"),
                       call("denied", "read_file", path="blocked/secret.txt")),
            plan(),
        ])
        state = agent.start("Inspect")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertFalse(json.loads(state["calls"]["schema"]["result"])["ok"])
        self.assertFalse(json.loads(state["calls"]["denied"]["result"])["ok"])

    def test_completed_tool_call_id_is_not_executed_again(self) -> None:
        agent = self.agent([
            tool_reply(call("same", "read_file", path="order.py")),
            tool_reply(call("same", "read_file", path="order.py")),
            plan(),
        ])
        count = 0

        def counted(policy, name, args, *, output_room):
            nonlocal count
            count += 1
            return real_execute(policy, name, args, output_room=output_room)

        with patch("agent.engine.execute", side_effect=counted):
            state = agent.start("Inspect")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        self.assertEqual(count, 1)

    def test_policy_is_rechecked_after_user_approval(self) -> None:
        agent = self.agent([write_plan(),
                            tool_reply(call("write", "write_file", path="order.py", content=FIXED_ORDER)),
                            final("Could not write")])
        state = agent.start("Fix", mode="safe")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "waiting_action_approval")
        self.policy_data["protected_files"].append("order.py")
        self.save_policy()
        restarted = self.agent([final("Could not write")])
        state = restarted.decide_action(state["id"], True)
        self.assertFalse(json.loads(state["calls"]["write"]["result"])["ok"])
        self.assertNotEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)

    def test_crash_is_uncertain_and_not_replayed(self) -> None:
        def crash(call_data):
            if call_data["name"] == "write_file":
                raise RuntimeError("injected crash after write")

        agent = self.agent([write_plan(), tool_reply(call("write", "write_file",
                                                        path="order.py", content=FIXED_ORDER))], after_tool=crash)
        state = agent.start("Fix")
        with self.assertRaisesRegex(RuntimeError, "injected crash"):
            agent.approve_plan(state["id"], True)
        self.assertEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)
        recovered = self.agent([]).drive(state["id"])
        self.assertEqual(recovered["phase"], "uncertain")
        self.assertEqual(recovered["used"]["side_effects"], 1)
        self.assertEqual(len(recovered["calls"]["write"]["attempts"]), 1)
        aborted = self.agent([]).resolve_uncertain(state["id"], "abort")
        self.assertEqual(aborted["phase"], "failed")

    def test_explicit_retry_is_a_new_attempt(self) -> None:
        crashed = False

        def once(call_data):
            nonlocal crashed
            if call_data["name"] == "write_file" and not crashed:
                crashed = True
                raise RuntimeError("crash")

        agent = self.agent([write_plan(), tool_reply(call("write", "write_file",
                                                        path="order.py", content=FIXED_ORDER)),
                            final("Done")], after_tool=once)
        state = agent.start("Fix")
        with self.assertRaises(RuntimeError):
            agent.approve_plan(state["id"], True)
        resumed = agent.drive(state["id"])
        self.assertEqual(resumed["phase"], "uncertain")
        done = agent.resolve_uncertain(state["id"], "retry")
        self.assertEqual(done["phase"], "completed")
        self.assertEqual(len(done["calls"]["write"]["attempts"]), 2)
        self.assertEqual(done["used"]["side_effects"], 2)

    def test_budgets_model_calls_batch_side_effects_and_output(self) -> None:
        self.policy_data["limits"]["model_requests"] = 1
        self.save_policy()
        agent = self.agent([write_plan()])
        state = agent.start("Fix")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "budget_exhausted")
        self.assertEqual(state["used"]["model_requests"], 1)
        self.assertEqual(agent.store.load(state["id"])["used"]["model_requests"], 1)

        self.policy_data["limits"]["model_requests"] = 30
        self.policy_data["limits"]["tool_calls"] = 1
        self.save_policy()
        agent = self.agent([tool_reply(call("a", "read_file", path="order.py"),
                                        call("b", "read_file", path="test_order.py"))])
        state = agent.start("Inspect")
        self.assertEqual(state["phase"], "budget_exhausted")
        self.assertEqual(state["used"]["tool_calls"], 0)
        self.assertEqual(state["calls"], {})

        self.policy_data["limits"]["tool_calls"] = 60
        self.policy_data["limits"]["side_effects"] = 0
        self.save_policy()
        agent = self.agent([write_plan(), tool_reply(call("write", "write_file",
                                                        path="order.py", content=FIXED_ORDER))])
        state = agent.start("Fix")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "budget_exhausted")
        self.assertNotEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)

        self.policy_data["limits"]["side_effects"] = 1
        self.save_policy()
        agent = self.agent([write_plan(), tool_reply(
            call("write_a", "write_file", path="order.py", content=FIXED_ORDER),
            call("write_b", "write_file", path="order.py", content=FIXED_ORDER))])
        state = agent.start("Fix")
        state = agent.approve_plan(state["id"], True)
        self.assertEqual(state["phase"], "budget_exhausted")
        self.assertEqual(state["used"]["side_effects"], 0)
        self.assertNotEqual((self.workspace / "order.py").read_text(encoding="utf-8"), FIXED_ORDER)

        self.policy_data["limits"]["side_effects"] = 12
        self.policy_data["limits"]["tool_output_bytes"] = 100
        self.save_policy()
        agent = self.agent([tool_reply(call("read", "read_file", path="test_order.py")), plan()])
        state = agent.start("Inspect")
        self.assertEqual(state["phase"], "waiting_plan_approval")
        result = json.loads(state["calls"]["read"]["result"])
        self.assertTrue(result.get("truncated") or result.get("data", {}).get("truncated"))
        self.assertLessEqual(state["used"]["tool_output_bytes"], 100)

    def test_protocol_id_mismatch_fails(self) -> None:
        agent = self.agent([
            tool_reply(call("same", "read_file", path="order.py")),
            tool_reply(call("same", "read_file", path="test_order.py")),
        ])
        state = agent.start("Inspect")
        self.assertEqual(state["phase"], "failed")
        self.assertIn("protocol error", state["error"])


if __name__ == "__main__":
    unittest.main()
