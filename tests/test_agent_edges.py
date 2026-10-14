"""Focused boundary tests for policy, tools, plan validation and storage."""

import json
import tempfile
import unittest
from pathlib import Path

from agent.engine import _parse_plan
from agent.policy import Policy, PolicyError
from agent.storage import Store
from agent.tools import check, execute, validate


ROOT = Path(__file__).resolve().parents[1]


def valid_plan() -> dict:
    return {
        "goal": "Inspect source",
        "steps": [{"id": "inspect", "description": "Read source", "dependencies": [],
                   "tools": ["read_file"],
                   "verification": {"kind": "read_files", "paths": ["order.py"]}}],
        "risks": [], "assumptions": [], "done_when": "Source was read",
    }


class PolicyAndToolsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "order.py").write_text("total = 123\n", encoding="utf-8")
        (self.workspace / "test_order.py").write_text("test = True\n", encoding="utf-8")
        (self.workspace / "blocked").mkdir()
        (self.workspace / "blocked" / "note.txt").write_text("private", encoding="utf-8")
        self.policy_file = self.root / "policy.json"
        self.data = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
        self.save_policy()

    def save_policy(self) -> None:
        self.policy_file.write_text(json.dumps(self.data), encoding="utf-8")

    def policy(self) -> Policy:
        return Policy(self.workspace, self.policy_file)

    def test_policy_file_inside_workspace_is_rejected(self) -> None:
        inside = self.workspace / "policy.json"
        inside.write_text(json.dumps(self.data), encoding="utf-8")
        with self.assertRaises(PolicyError):
            Policy(self.workspace, inside)

    def test_configured_parent_directory_is_rejected(self) -> None:
        self.data["directories"]["allow"] = [".."]
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy()

    def test_empty_allow_directories_is_rejected(self) -> None:
        self.data["directories"]["allow"] = []
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy()

    def test_negative_budget_is_rejected(self) -> None:
        self.data["limits"]["tool_calls"] = -1
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy()

    def test_absolute_file_path_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().path(str(self.workspace / "order.py"))

    def test_parent_file_path_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().path("../policy.json")

    def test_windows_drive_path_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().path("C:\\outside\\secret.txt")

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        try:
            (self.workspace / "link.txt").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this host")
        with self.assertRaises(PolicyError):
            self.policy().path("link.txt")

    def test_protected_file_can_be_read_but_not_written(self) -> None:
        policy = self.policy()
        self.assertTrue(policy.path("test_order.py").is_file())
        with self.assertRaises(PolicyError):
            policy.path("test_order.py", write=True)

    def test_denied_directory_and_descendants_are_rejected(self) -> None:
        policy = self.policy()
        for path in ("blocked", "blocked/note.txt"):
            with self.subTest(path=path), self.assertRaises(PolicyError):
                policy.path(path)

    def test_unlisted_directory_is_rejected(self) -> None:
        (self.workspace / "allowed").mkdir()
        self.data["directories"]["allow"] = ["allowed"]
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy().path("order.py")

    def test_directory_deny_overrides_allow(self) -> None:
        self.data["directories"]["allow"] = [".", "blocked"]
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy().path("blocked/note.txt")

    def test_exact_allowed_command_is_accepted(self) -> None:
        self.assertEqual(self.policy().command("python3 -m unittest -v", "."),
                         self.workspace.resolve())

    def test_explicit_command_deny_overrides_allow(self) -> None:
        self.data["commands"]["deny"].append("python3 -m unittest -v")
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v", ".")

    def test_unlisted_command_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m pip list", ".")

    def test_pipeline_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v | cat", ".")

    def test_command_substitution_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v $(whoami)", ".")

    def test_redirection_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v > result.txt", ".")

    def test_nested_shell_is_rejected_even_if_allowlisted(self) -> None:
        self.data["commands"]["allow"].append("bash -c true")
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy().command("bash -c true", ".")

    def test_bash_path_argument_is_rejected(self) -> None:
        self.data["commands"]["allow"].append("python3 ./test_order.py")
        self.save_policy()
        with self.assertRaises(PolicyError):
            self.policy().command("python3 ./test_order.py", ".")

    def test_command_in_denied_cwd_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v", "blocked")

    def test_command_in_missing_cwd_is_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            self.policy().command("python3 -m unittest -v", "missing")

    def test_unknown_tool_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate("send_email", {"to": "someone"})

    def test_tool_arguments_must_match_schema_exactly(self) -> None:
        for args in ({}, {"path": "order.py", "extra": "unexpected"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate("read_file", args)

    def test_tool_arguments_must_have_correct_types(self) -> None:
        with self.assertRaises(ValueError):
            validate("read_file", {"path": 42})

    def test_plan_mode_blocks_write(self) -> None:
        with self.assertRaises(PolicyError):
            check(self.policy(), "write_file", {"path": "order.py", "content": "new"},
                  planning=True)

    def test_list_files_marks_incomplete_output(self) -> None:
        result = execute(self.policy(), "list_files", {"path": "."}, output_room=5)
        self.assertTrue(result["truncated"])

    def test_read_file_marks_incomplete_output(self) -> None:
        result = execute(self.policy(), "read_file", {"path": "order.py"}, output_room=5)
        self.assertEqual(result["content"], "total")
        self.assertTrue(result["truncated"])

    def test_write_and_delete_lifecycle(self) -> None:
        policy = self.policy()
        execute(policy, "write_file", {"path": "scratch.txt", "content": "hello"}, output_room=100)
        self.assertEqual((self.workspace / "scratch.txt").read_text(encoding="utf-8"), "hello")
        execute(policy, "delete_file", {"path": "scratch.txt"}, output_room=100)
        self.assertFalse((self.workspace / "scratch.txt").exists())

    def test_file_size_limit_blocks_read_and_write(self) -> None:
        self.data["limits"]["file_bytes"] = 4
        self.save_policy()
        policy = self.policy()
        with self.assertRaises(ValueError):
            execute(policy, "read_file", {"path": "order.py"}, output_room=100)
        with self.assertRaises(ValueError):
            execute(policy, "write_file", {"path": "scratch.txt", "content": "hello"}, output_room=100)
        self.assertFalse((self.workspace / "scratch.txt").exists())


class PlanValidationCase(unittest.TestCase):
    def test_object_style_tools_from_local_model_are_normalized(self) -> None:
        plan = valid_plan()
        plan["steps"][0]["tools"] = [{"name": "list_files", "arguments": {"path": "."}}]
        plan["steps"].append({"id": "edit", "description": "Fix source",
                              "dependencies": ["inspect"], "tools": [],
                              "verification": {"kind": "file_changed", "path": "order.py"}})
        parsed = _parse_plan(json.dumps(plan))
        self.assertEqual(parsed["steps"][0]["tools"], ["list_files", "read_file"])
        self.assertEqual(parsed["steps"][1]["tools"], ["write_file"])

    def test_invalid_json_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _parse_plan("not JSON")

    def test_duplicate_task_id_is_rejected(self) -> None:
        plan = valid_plan()
        plan["steps"].append(dict(plan["steps"][0]))
        with self.assertRaises(ValueError):
            _parse_plan(json.dumps(plan))

    def test_forward_dependency_is_rejected(self) -> None:
        plan = valid_plan()
        plan["steps"][0]["dependencies"] = ["later"]
        with self.assertRaises(ValueError):
            _parse_plan(json.dumps(plan))

    def test_missing_required_tool_is_rejected(self) -> None:
        plan = valid_plan()
        plan["steps"][0]["tools"] = ["bash"]
        with self.assertRaises(ValueError):
            _parse_plan(json.dumps(plan))


class StorageCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.filename = Path(self.temp.name) / "runs.sqlite3"

    def test_unknown_run_id_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            Store(self.filename).load("missing")

    def test_new_store_instance_reads_latest_saved_state(self) -> None:
        store = Store(self.filename)
        store.save({"id": "abc", "phase": "planning", "used": {"model_requests": 1}})
        store.save({"id": "abc", "phase": "executing", "used": {"model_requests": 2}})
        state = Store(self.filename).load("abc")
        self.assertEqual(state["phase"], "executing")
        self.assertEqual(state["used"]["model_requests"], 2)
