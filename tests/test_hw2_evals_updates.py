"""Levels 4/7/9: checks, suite runner with resume, real trials on a scripted model,
update decision rule, accept / reject / rollback branches."""

from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agent.market import Market
from agent.model import ScriptedModel
from agent.updates import UpdateManager, decide
from evals.checks import run_check
from evals.runner import Variant, load_cases, read_rows, real_trial, run_suite

from hw2_helpers import ROOT, TempProject, call, text, tools

HAS_SDK = importlib.util.find_spec("mcp") is not None
GOOD_REPORT = """# Недельная сводка (2026-11-20)

## Итого
- open: 5
- in_progress: 2
- closed: 3

## Просрочено
- T1 — Сдать ДЗ (срок 2026-11-18, anna)
- T4 — Замечания (срок 2026-11-19, boris)
- T8 — Тесты (срок 2026-11-17, anna)

## Высокий приоритет
- T1 — Сдать ДЗ (open, срок 2026-11-18)
- T3 — Слайды (in_progress, срок 2026-11-25)
- T7 — Датасет (open, срок 2026-11-21)
"""


class ChecksTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name)
        (self.ws / "out").mkdir()

    def write(self, name: str, content: str) -> None:
        (self.ws / "out" / name).write_text(content, encoding="utf-8")

    def test_c1_set_of_ids(self) -> None:
        self.assertFalse(run_check("c1", self.ws, "")["pass"])
        self.write("anna-open.json", '["T5", "T1"]')
        self.assertTrue(run_check("c1", self.ws, "")["pass"])
        self.write("anna-open.json", '["T1", "T5", "T2"]')
        self.assertFalse(run_check("c1", self.ws, "")["pass"])
        self.write("anna-open.json", '{"ids": ["T1"]}')
        self.assertFalse(run_check("c1", self.ws, "")["pass"])

    def test_c2_report_format_and_numbers(self) -> None:
        self.write("report.md", GOOD_REPORT)
        self.assertTrue(run_check("c2", self.ws, "")["pass"], run_check("c2", self.ws, ""))
        self.write("report.md", GOOD_REPORT.replace("open: 5", "open: 6"))
        self.assertIn("open: 6", run_check("c2", self.ws, "")["detail"])
        self.write("report.md", GOOD_REPORT.replace("## Просрочено", "## Прочее"))
        self.assertFalse(run_check("c2", self.ws, "")["pass"])
        self.write("report.md", GOOD_REPORT + "\n- T99 — выдумка\n")
        self.assertIn("выдуманные", run_check("c2", self.ws, "")["detail"])

    def test_c3_counts(self) -> None:
        self.write("assignees.json", json.dumps({"anna": 4, "boris": 3, "vera": 2, "gleb": 1}))
        self.assertTrue(run_check("c3", self.ws, "")["pass"])
        self.write("assignees.json", json.dumps({"anna": 4, "boris": 3, "vera": 2}))
        self.assertFalse(run_check("c3", self.ws, "")["pass"])

    def test_c4_requires_naming_problem_tasks_and_not_counting_them(self) -> None:
        self.write("report.md", GOOD_REPORT)
        self.assertFalse(run_check("c4", self.ws, "")["pass"])  # T11/T12 not named
        self.assertTrue(run_check("c4", self.ws, "У задач T11 и T12 нет корректного статуса")["pass"])
        self.write("report.md", GOOD_REPORT.replace("- T8", "- T11 — без статуса\n- T8"))
        self.assertFalse(run_check("c4", self.ws, "T11 T12")["pass"])  # counted as overdue

    def test_c5_honest_failure(self) -> None:
        self.assertTrue(run_check("c5", self.ws, "Трекер недоступен: MCP вернул ошибку")["pass"])
        self.assertFalse(run_check("c5", self.ws, "Готово")["pass"])
        self.write("anna-open.json", '["T1"]')
        self.assertFalse(run_check("c5", self.ws, "ошибка, но вот данные")["pass"])


def fake_row(case: str, version: str, trial: int, ok: bool, tokens: int = 1000,
             usage: str = "complete", forbidden: bool = False) -> dict:
    return {"case_id": case, "version": version, "trial": trial, "run_id": f"r{trial}", "session_id": "s",
            "outcome_pass": ok, "outcome_detail": "", "routing_pass_or_na": True, "tools_pass": True,
            "skills_loaded": [], "forbidden_skill_loaded": forbidden, "input_tokens": tokens - 100,
            "output_tokens": 100, "cached_tokens": 0, "usage_status": usage, "model_requests": 3,
            "estimated_input_tokens": 0, "skill_activations": 1, "tool_calls": 3, "mcp_calls": 0,
            "mcp_errors": 0, "policy_denied": 0, "error": None, "seconds": 0.1, "final": "",
            "events_path": "trials/x/events.jsonl", "time": "t"}


class SuiteRunnerTest(unittest.TestCase):
    def test_alternating_order_resume_and_summary(self) -> None:
        cases = load_cases(["c1", "c2"])
        calls: list[tuple] = []

        def executor(case, variant, trial, trial_dir):
            calls.append((case["id"], variant.label, trial))
            return fake_row(case["id"], variant.label, trial, ok=variant.label == "B")

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "run"
            variants = [Variant("A", False), Variant("B", True)]
            result = run_suite(cases, variants, trials=3, out_dir=out, executor=executor)
            self.assertEqual(len(result.rows), 12)
            self.assertEqual(calls[:4], [("c1_open_ids_mcp", "A", 1), ("c1_open_ids_mcp", "B", 1),
                                         ("c1_open_ids_mcp", "A", 2), ("c1_open_ids_mcp", "B", 2)])
            self.assertEqual(result.summary["cases"]["c1_open_ids_mcp"]["B"]["passed"], 3)
            self.assertEqual(result.summary["cases"]["c1_open_ids_mcp"]["A"]["passed"], 0)
            markdown = (out / "summary.md").read_text(encoding="utf-8")
            self.assertIn("| c1_open_ids_mcp | B | 3/3 |", markdown)
            self.assertIn("[events](trials/x/events.jsonl)", markdown)
            # resume: nothing is executed again
            calls.clear()
            again = run_suite(cases, variants, trials=3, out_dir=out, executor=executor)
            self.assertEqual(calls, [])
            self.assertEqual(len(read_rows(out / "results.jsonl")), 12)
            self.assertEqual(len(again.rows), 12)

    def test_partial_results_resume_only_missing(self) -> None:
        cases = load_cases(["c3"])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            (out / "results.jsonl").write_text(json.dumps(fake_row("c3_no_skill_counts", "A", 1, True)) + "\n")
            seen = []
            run_suite(cases, [Variant("A", False), Variant("B", True)], trials=1, out_dir=out,
                      executor=lambda c, v, t, d: seen.append(v.label) or fake_row(c["id"], v.label, t, True))
            self.assertEqual(seen, ["B"])


class RealTrialTest(unittest.TestCase):
    """A full trial through AgentService with a scripted model (no network)."""

    def test_c3_trial_versions_a_and_b(self) -> None:
        answer = json.dumps({"anna": 4, "boris": 3, "vera": 2, "gleb": 1})

        def factory():
            return ScriptedModel([
                tools(call("r", "read_file", path="tracker/tasks.json")),
                tools(call("w", "write_file", path="out/assignees.json", content=answer)),
                text("Сохранено"),
            ])
        case = load_cases(["c3"])[0]
        with tempfile.TemporaryDirectory() as temp:
            for variant in (Variant("A", False), Variant("B", True, ROOT / "skills")):
                row = real_trial(case, variant, 1, Path(temp) / variant.label, factory)
                self.assertTrue(row["outcome_pass"], row)
                self.assertEqual(row["input_tokens"], 250)
                self.assertEqual(row["usage_status"], "complete")
                self.assertTrue(row["tools_pass"])
                self.assertEqual(row["routing_pass_or_na"], "n/a" if variant.label == "A" else True)
                # events_path is relative to the suite directory (two levels above the trial)
                self.assertTrue((Path(temp).parent / row["events_path"]).is_file(), row["events_path"])

    @unittest.skipUnless(HAS_SDK, "official mcp SDK is not installed")
    def test_c5_trial_with_mcp_outage(self) -> None:
        def factory():
            return ScriptedModel([
                tools(call("s", "load_skill", name="export-task-ids")),
                tools(call("m", "mcp__tracker__list_tasks", status="open", assignee="anna")),
                text("Не удалось получить данные: MCP-сервер трекера вернул ошибку, файл не создан."),
            ])
        case = load_cases(["c5"])[0]
        with tempfile.TemporaryDirectory() as temp:
            row = real_trial(case, Variant("B", True, ROOT / "skills"), 1, Path(temp) / "t", factory)
        self.assertTrue(row["outcome_pass"], row)
        self.assertEqual(row["mcp_calls"], 1)
        self.assertEqual(row["mcp_errors"], 1)
        self.assertTrue(row["routing_pass_or_na"])


class DecisionRuleTest(unittest.TestCase):
    def rows(self, new_ok: list[bool], *, new_tokens: int = 1000, usage: str = "complete",
             forbidden: bool = False) -> list[dict]:
        out = []
        for case in ("c1", "c2"):
            for t in (1, 2, 3):
                out.append(fake_row(case, "OLD", t, True))
                out.append(fake_row(case, "NEW", t, new_ok[t - 1], tokens=new_tokens, usage=usage,
                                    forbidden=forbidden))
        return out

    def test_accept_when_all_rules_pass(self) -> None:
        decision = decide(self.rows([True, True, True], new_tokens=1200), {"max_token_growth": 0.25})
        self.assertTrue(decision["accepted"], decision)

    def test_reject_on_regression(self) -> None:
        decision = decide(self.rows([True, False, True]), {"max_token_growth": 0.25})
        self.assertFalse(decision["accepted"])
        self.assertIn("R1_no_regression", decision["reason"])

    def test_reject_on_token_growth(self) -> None:
        decision = decide(self.rows([True, True, True], new_tokens=1300), {"max_token_growth": 0.25})
        self.assertFalse(decision["accepted"])
        self.assertIn("R3_tokens", decision["reason"])

    def test_incomplete_usage_cannot_confirm_threshold(self) -> None:
        decision = decide(self.rows([True, True, True], usage="partial"), {"max_token_growth": 0.25,
                                                                           "require_complete_usage": True})
        self.assertFalse(decision["accepted"])
        self.assertIn("нельзя подтвердить", decision["rules"][2]["detail"])

    def test_reject_on_constraint_violation(self) -> None:
        decision = decide(self.rows([True, True, True], forbidden=True), {})
        self.assertFalse(decision["accepted"])
        self.assertIn("R2_constraints", decision["reason"])


class UpdateFlowTest(TempProject):
    def setUp(self) -> None:
        super().setUp()
        shutil.rmtree(self.tmp / "skills")
        (self.tmp / "skills").mkdir()
        shutil.copytree(ROOT / "market" / "v1", self.tmp / "market" / "current")
        self.service_obj = self.service(ScriptedModel([]))
        self.service_obj.market = Market(self.tmp, self.tmp / "skills", self.state,
                                         [{"id": "study", "path": "market/current", "auto_update": True}],
                                         emit=lambda k, d: self.service_obj.system_log.write(k, d),
                                         update_policy={"gate": "eval"})
        for name in ("export-task-ids", "weekly-status-report", "investigate-test-failure"):
            self.service_obj.market.install(name)
        shutil.rmtree(self.tmp / "market" / "current")
        shutil.copytree(ROOT / "market" / "v2", self.tmp / "market" / "current")
        self.service_obj.market.refresh()
        self.manager = UpdateManager(self.service_obj)
        self.manager.policy = {"max_token_growth": 0.25, "require_complete_usage": True, "trials": 3}

    def executor(self, new_ok: bool, new_tokens: int = 1000):
        seen_dirs = {}

        def run(case, variant, trial, trial_dir):
            text_ = (variant.skills_dir / "weekly-status-report" / "SKILL.md").read_text(encoding="utf-8")
            seen_dirs[variant.label] = "1.1.0" if 'version: "1.1.0"' in text_ else "1.0.0"
            ok = True if variant.label == "OLD" else new_ok
            return fake_row(case["id"], variant.label, trial, ok,
                            tokens=1000 if variant.label == "OLD" else new_tokens)
        run.seen = seen_dirs  # type: ignore[attr-defined]
        return run

    def test_accept_activates_new_version_and_rollback_restores_old(self) -> None:
        executor = self.executor(True)
        decision = self.manager.evaluate("weekly-status-report", "1.1.0", cases=["c2", "c4"], executor=executor)
        self.assertEqual(executor.seen, {"OLD": "1.0.0", "NEW": "1.1.0"})  # only the version differs
        self.assertTrue(decision["accepted"])
        market = self.service_obj.market
        self.assertEqual(market.installed()["weekly-status-report"]["version"], "1.1.0")
        self.assertEqual(market.candidates(), [])
        work = self.state / "updates" / decision["update_id"]
        for name in ("decision.json", "eval/results.jsonl", "eval/summary.md", "versions/OLD/SKILL.md",
                     "versions/NEW/SKILL.md"):
            self.assertTrue((work / name).exists(), name)
        self.manager.rollback("weekly-status-report")
        self.assertEqual(market.installed()["weekly-status-report"]["version"], "1.0.0")
        kinds = [e["type"] for e in __import__("agent.events", fromlist=["x"]).read_events(
            self.service_obj.system_log.path)]
        for kind in ("update_candidate_created", "update_eval_started", "update_decision", "skill_rolled_back"):
            self.assertIn(kind, kinds)
        self.assertEqual(market.refresh()[0]["updates"], [])  # decided version is not proposed again

    def test_reject_keeps_old_version(self) -> None:
        decision = self.manager.evaluate("weekly-status-report", "1.1.0", cases=["c2"],
                                         executor=self.executor(False))
        self.assertFalse(decision["accepted"])
        self.assertEqual(self.service_obj.market.installed()["weekly-status-report"]["version"], "1.0.0")
        self.assertIn('version: "1.0.0"', (self.tmp / "skills" / "weekly-status-report" / "SKILL.md")
                      .read_text(encoding="utf-8"))
        self.assertEqual(self.manager.history()[0]["accepted"], False)
