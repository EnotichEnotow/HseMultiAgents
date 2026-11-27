"""Level 6: doctor rules — each rule on a problem case and on a similar normal case."""

from __future__ import annotations

import unittest

from agent.doctor import analyse_run, diagnose
from agent.model import ScriptedModel

from hw2_helpers import TempProject, call, text, tools

_counter = [0]


def ev(kind: str, **data) -> dict:
    _counter[0] += 1
    return {"id": f"e{_counter[0]}", "time": "t", "session_id": "s", "run_id": "r1", "type": kind, "data": data}


def rules(events: list[dict]) -> list[str]:
    return [f["rule"] for f in analyse_run("r1", events)]


class DoctorRulesTest(unittest.TestCase):
    def test_r1_repeated_identical_error(self) -> None:
        problem = [ev("tool_error", name="read_file", args={"path": "x"}, error="not a file"),
                   ev("tool_error", name="read_file", args={"path": "x"}, error="not a file")]
        normal = [ev("tool_error", name="read_file", args={"path": "x"}, error="not a file"),
                  ev("tool_error", name="read_file", args={"path": "y"}, error="not a file")]
        self.assertEqual(rules(problem), ["R1_repeated_error"])
        self.assertEqual(rules(normal), [])
        finding = analyse_run("r1", problem)[0]
        self.assertEqual(finding["counts"], {"identical_failures": 2})
        self.assertEqual(finding["event_ids"], [problem[0]["id"], problem[1]["id"]])

    def test_r2_reread_of_unchanged_data(self) -> None:
        read = dict(name="read_file", args={"path": "tracker/tasks.json"})
        problem = [ev("tool_call", tool_call_id="a", side_effect=False, **read),
                   ev("tool_result", tool_call_id="a", result_hash="h1", **read),
                   ev("tool_call", tool_call_id="b", side_effect=False, **read),
                   ev("tool_result", tool_call_id="b", result_hash="h1", **read)]
        # similar but normal: the file was written between the two reads
        normal = [ev("tool_call", tool_call_id="a", side_effect=False, **read),
                  ev("tool_result", tool_call_id="a", result_hash="h1", **read),
                  ev("tool_call", tool_call_id="w", side_effect=True, name="write_file", args={"path": "x"}),
                  ev("tool_result", tool_call_id="w", name="write_file", args={"path": "x"}, result_hash="h9"),
                  ev("tool_call", tool_call_id="b", side_effect=False, **read),
                  ev("tool_result", tool_call_id="b", result_hash="h1", **read)]
        changed = [ev("tool_result", tool_call_id="a", result_hash="h1", **read),
                   ev("tool_result", tool_call_id="b", result_hash="h2", **read)]
        self.assertEqual(rules(problem), ["R2_unchanged_reread"])
        self.assertEqual(rules(normal), [])
        self.assertEqual(rules(changed), [])

    def test_r3_skill_loaded_without_actions(self) -> None:
        problem = [ev("skill_loaded", name="weekly-status-report"), ev("run_finished")]
        normal = [ev("skill_loaded", name="weekly-status-report"),
                  ev("tool_call", name="read_file", args={"path": "a"}, side_effect=False), ev("run_finished")]
        self.assertEqual(rules(problem), ["R3_skill_without_action"])
        self.assertEqual(rules(normal), [])

    def test_r4_output_not_verified(self) -> None:
        write = dict(name="write_file", args={"path": "out/report.md"}, result_hash="h")
        problem = [ev("tool_result", **write), ev("run_finished")]
        normal = [ev("tool_result", **write),
                  ev("tool_result", name="read_file", args={"path": "out/report.md"}, result_hash="h2"),
                  ev("run_finished")]
        unfinished = [ev("tool_result", **write)]  # still running: not judged
        self.assertEqual(rules(problem), ["R4_unverified_output"])
        self.assertEqual(rules(normal), [])
        self.assertEqual(rules(unfinished), [])

    def test_missing_usage_is_reported_as_limitation_not_invented(self) -> None:
        report = diagnose([ev("run_started"), ev("model_response", usage={"input_tokens": None,
                                                                         "output_tokens": None,
                                                                         "status": "unknown"})])
        self.assertTrue(any("unknown" in item for item in report["limitations"]))
        self.assertEqual(report["runs"][0]["usage"]["completeness"], "unknown")


class DoctorOnSessionTest(TempProject):
    def test_doctor_on_a_real_session_journal(self) -> None:
        model = ScriptedModel([
            tools(call("a", "read_file", path="tracker/tasks.json")),
            tools(call("b", "read_file", path="tracker/tasks.json")),
            tools(call("c", "read_file", path="missing.json")),
            tools(call("d", "read_file", path="missing.json")),
            tools(call("e", "write_file", path="out/a.json", content="[]")),
            text("готово"),
        ])
        service = self.service(model, skills_enabled=False)
        sid = service.create_session(mode="auto")
        service.send(sid, "сделай")
        report = service.doctor(sid)
        found = sorted({f["rule"] for f in report["findings"]})
        self.assertEqual(found, ["R1_repeated_error", "R2_unchanged_reread", "R4_unverified_output"])
        for finding in report["findings"]:
            self.assertTrue(finding["event_ids"])
            self.assertTrue(finding["suggestion"])
        self.assertIn("doctor_usage", self.types(service, sid))  # doctor cost journaled separately
        self.assertEqual(service.stats(sid)["doctor_usage"]["requests"], 0)
