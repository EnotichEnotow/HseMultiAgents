"""Level 8: market — search/install, change detection, auto-update, broken packages."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agent.market import Market, MarketError, MarketTools
from agent.skills import SkillCatalog

ROOT = Path(__file__).resolve().parents[1]


class MarketCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        (self.tmp / "skills").mkdir()
        self.publish("v1")
        self.events: list[tuple[str, dict]] = []
        self.source = {"id": "study", "path": "market/current", "check_enabled": True, "auto_update": True,
                       "check_interval_minutes": 30}
        self.market = self.make(gate="validate")
        for name in ("export-task-ids", "weekly-status-report", "investigate-test-failure"):
            self.market.install(name)
        self.market.refresh()  # baseline: v1 extras are known
        self.events.clear()

    def make(self, gate: str) -> Market:
        return Market(self.tmp, self.tmp / "skills", self.tmp / "state", [self.source],
                      emit=lambda kind, data: self.events.append((kind, data)),
                      update_policy={"gate": gate})

    def publish(self, version: str) -> None:
        current = self.tmp / "market" / "current"
        if current.exists():
            shutil.rmtree(current)
        shutil.copytree(ROOT / "market" / version, current)

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]


class MarketTest(MarketCase):
    def test_install_records_source_version_hash_and_loader_sees_skill(self) -> None:
        info = self.market.install("deadline-planner")
        self.assertEqual(info["version"], "1.0.0")
        self.assertEqual(info["source"], "study")
        self.assertEqual(info["revision"], "r1")
        self.assertEqual(len(info["sha256"]), 64)
        names = {s.name for s in SkillCatalog(self.tmp / "skills").discover()[0]}
        self.assertIn("deadline-planner", names)

    def test_search_returns_only_not_installed(self) -> None:
        found = self.market.search("план дедлайн")
        self.assertEqual([f["name"] for f in found], ["deadline-planner"])
        self.assertEqual(self.market.search("сводка"), [])  # weekly-status-report is installed

    def test_market_tools_for_the_agent(self) -> None:
        tools = MarketTools(self.market)
        self.assertTrue(tools.is_side_effect("market_install"))
        self.assertFalse(tools.is_side_effect("market_search"))
        result = tools.execute("market_install", {"name": "deadline-planner"}, run_id="r")
        self.assertEqual(result["version"], "1.0.0")
        with self.assertRaises(ValueError):
            tools.execute("market_install", {"name": "no-such-skill"}, run_id="r")

    def test_v2_detects_update_and_new_skill_and_auto_updates(self) -> None:
        self.publish("v2")
        report = self.market.refresh()[0]
        self.assertEqual((report["old_revision"], report["new_revision"]), ("r1", "r2"))
        self.assertEqual([u["name"] for u in report["updates"]], ["weekly-status-report"])
        self.assertEqual(sorted(n["name"] for n in report["new_skills"]), ["broken-skill", "overdue-reminder"])
        self.assertEqual(self.market.installed()["weekly-status-report"]["version"], "1.1.0")
        self.assertIn("market_new_skill", self.kinds())
        self.assertIn("skill_update_found", self.kinds())
        # new skills are only announced, not installed
        self.assertNotIn("overdue-reminder", self.market.installed())

    def test_repeated_check_without_changes_creates_no_duplicates(self) -> None:
        self.publish("v2")
        self.market.refresh()
        self.events.clear()
        report = self.market.refresh()[0]
        self.assertEqual((report["updates"], report["new_skills"], report["applied"]), ([], [], []))
        self.assertNotIn("skill_installed", self.kinds())
        self.assertNotIn("market_new_skill", self.kinds())
        history = self.market.installed()["weekly-status-report"]["history"]
        self.assertEqual([h["version"] for h in history], ["1.0.0", "1.1.0"])

    def test_auto_update_disabled_only_notifies(self) -> None:
        self.source["auto_update"] = False
        self.publish("v2")
        report = self.market.refresh()[0]
        self.assertEqual(len(report["updates"]), 1)
        self.assertEqual(self.market.installed()["weekly-status-report"]["version"], "1.0.0")
        self.assertEqual(self.market.candidates(), [])

    def test_check_disabled_for_source(self) -> None:
        self.source["check_enabled"] = False
        self.publish("v2")
        self.assertEqual(self.market.refresh(), [])
        self.assertEqual(self.market.due_sources(), [])

    def test_broken_package_is_rejected_without_touching_installed(self) -> None:
        self.publish("v2")
        with self.assertRaises(MarketError) as ctx:
            self.market.install("broken-skill")
        self.assertIn("invalid SKILL.md", str(ctx.exception))
        self.assertFalse((self.tmp / "skills" / "broken-skill").exists())

    def test_hash_mismatch_of_update_keeps_working_copy(self) -> None:
        self.publish("v2")
        package = self.tmp / "market" / "current" / "packages" / "weekly-status-report" / "1.1.0" / "SKILL.md"
        package.write_text(package.read_text(encoding="utf-8") + "\nтайная правка\n", encoding="utf-8")
        before = (self.tmp / "skills" / "weekly-status-report" / "SKILL.md").read_text(encoding="utf-8")
        report = self.market.refresh()[0]
        self.assertTrue(any("sha256 mismatch" in e for e in report["errors"]))
        self.assertEqual(self.market.installed()["weekly-status-report"]["version"], "1.0.0")
        self.assertEqual((self.tmp / "skills" / "weekly-status-report" / "SKILL.md").read_text(encoding="utf-8"),
                         before)

    def test_unavailable_market_keeps_installed_skills(self) -> None:
        shutil.rmtree(self.tmp / "market" / "current")
        report = self.market.refresh()[0]
        self.assertTrue(report["errors"])
        self.assertIn("market_error", self.kinds())
        self.assertEqual(len(SkillCatalog(self.tmp / "skills").discover()[0]), 3)

    def test_eval_gate_creates_candidate_instead_of_applying(self) -> None:
        market = self.make(gate="eval")
        self.publish("v2")
        report = market.refresh()[0]
        self.assertEqual(len(report["candidates"]), 1)
        self.assertEqual(market.installed()["weekly-status-report"]["version"], "1.0.0")
        candidate = market.candidates()[0]
        self.assertEqual((candidate["name"], candidate["version"], candidate["status"]),
                         ("weekly-status-report", "1.1.0", "pending_eval"))
        self.assertEqual(market.refresh()[0]["candidates"], [])  # not recreated

    def test_rollback_restores_previous_version(self) -> None:
        self.publish("v2")
        self.market.refresh()
        info = self.market.rollback("weekly-status-report")
        self.assertEqual(info["version"], "1.0.0")
        text = (self.tmp / "skills" / "weekly-status-report" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('version: "1.0.0"', text)
        self.assertIn("skill_rolled_back", self.kinds())

    def test_due_sources_uses_interval(self) -> None:
        self.assertEqual(self.market.due_sources(), [])  # just checked
        seen = json.loads(self.market.seen_file.read_text())
        seen["study"]["last_check"] = "2000-01-01T00:00:00+03:00"
        self.market.seen_file.write_text(json.dumps(seen))
        self.assertEqual([s["id"] for s in self.market.due_sources()], ["study"])
