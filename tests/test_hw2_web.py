"""Level 10: web API over the same AgentService (scripted model, no network)."""

from __future__ import annotations

import importlib.util
import os
import time
import unittest

from agent.model import ScriptedModel

from hw2_helpers import ROOT, TempProject, call, text, tools

HAS_WEB = importlib.util.find_spec("fastapi") is not None and importlib.util.find_spec("httpx") is not None


@unittest.skipUnless(HAS_WEB, "fastapi/httpx not installed")
class WebTest(TempProject):
    def setUp(self) -> None:
        super().setUp()
        from fastapi.testclient import TestClient
        from agent.web.app import create_app
        self.model = ScriptedModel([
            tools(call("s", "load_skill", name="export-task-ids")),
            tools(call("w", "write_file", path="out/anna-open.json", content='["T1","T5"]')),
            text("Сохранено 2 ID"),
            text("Да, это T1 и T5"),
        ])
        self.svc = self.service(self.model)
        self.app = create_app(ROOT, service_factory=lambda: self.svc, background_market=False)
        self.client = TestClient(self.app)

    def wait(self, job: str) -> dict:
        for _ in range(100):
            item = self.client.get(f"/api/jobs/{job}").json()
            if item["status"] != "running":
                return item
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_dialogue_with_approval_events_stats_and_doctor(self) -> None:
        self.assertEqual(self.client.get("/").status_code, 200)
        sid = self.client.post("/api/sessions", json={"mode": "safe"}).json()["id"]
        job = self.client.post(f"/api/sessions/{sid}/messages", json={"text": "Выгрузи открытые задачи Анны"}).json()["job"]
        result = self.wait(job)["result"]
        self.assertEqual(result["phase"], "waiting_action_approval")
        info = self.client.get(f"/api/sessions/{sid}").json()
        self.assertEqual(info["state"]["pending"]["name"], "write_file")
        job = self.client.post(f"/api/sessions/{sid}/decision", json={"kind": "action", "approved": True}).json()["job"]
        self.assertEqual(self.wait(job)["result"]["phase"], "completed")
        # follow-up question in the same session
        job = self.client.post(f"/api/sessions/{sid}/messages", json={"text": "Какие именно?"}).json()["job"]
        self.assertEqual(self.wait(job)["result"]["final"], "Да, это T1 и T5")
        history = self.client.get(f"/api/sessions/{sid}").json()["history"]
        self.assertEqual(len(history), 4)
        events = self.client.get(f"/api/sessions/{sid}/events").json()["events"]
        kinds = [e["type"] for e in events]
        for kind in ("skill_loaded", "approval_requested", "approval_granted", "run_finished"):
            self.assertIn(kind, kinds)
        stats = self.client.get(f"/api/sessions/{sid}/stats").json()
        self.assertEqual(stats["skills_loaded"], {"export-task-ids": 1})
        doctor = self.client.get(f"/api/sessions/{sid}/doctor").json()
        self.assertEqual([f["rule"] for f in doctor["findings"]], ["R4_unverified_output"])
        self.assertIn(sid, [s["id"] for s in self.client.get("/api/sessions").json()])

    def test_skills_toggle_and_market_listing(self) -> None:
        skills = self.client.get("/api/skills").json()["skills"]
        self.assertEqual(len(skills), 3)
        self.client.post("/api/skills/investigate-test-failure/enabled", json={"enabled": False})
        enabled = {s["name"]: s["enabled"] for s in self.client.get("/api/skills").json()["skills"]}
        self.assertFalse(enabled["investigate-test-failure"])
        market = self.client.get("/api/market").json()
        self.assertTrue(market["catalog"])

    def test_settings_never_expose_the_key(self) -> None:
        os.environ["OPENAI_API_KEY"] = "sk-secret-value-123456"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY")
        body = self.client.get("/api/settings").text
        self.assertNotIn("sk-secret-value", body)
        bad = self.client.put("/api/settings", json={"mode": "auto", "evals": {"note": "sk-abcdefghijk"}})
        self.assertEqual(bad.status_code, 400)

    def test_policy_still_applies_through_ui(self) -> None:
        self.model = ScriptedModel([tools(call("w", "write_file", path="tracker/tasks.json", content="{}")),
                                    text("нельзя")])
        self.svc._model = self.model
        sid = self.client.post("/api/sessions", json={"mode": "auto"}).json()["id"]
        job = self.client.post(f"/api/sessions/{sid}/messages", json={"text": "сотри данные"}).json()["job"]
        self.wait(job)
        kinds = [e["type"] for e in self.client.get(f"/api/sessions/{sid}/events").json()["events"]]
        self.assertIn("policy_denied", kinds)
