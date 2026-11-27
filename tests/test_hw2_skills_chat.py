"""Level 4: dialogue, skills (progressive disclosure), journal, statistics, usage."""

from __future__ import annotations

import json
import shutil

from agent import usage as usage_mod
from agent.events import EventLog, read_events, redact_text
from agent.model import ScriptedModel
from agent.skills import SkillCatalog, catalog_prompt, parse_skill_md, SkillError
from agent.stats import compute

from hw2_helpers import TempProject, call, text, tools

REQUIRED_EVENT_FIELDS = {"id", "time", "type", "data", "session_id", "run_id"}


class SkillCatalogTest(TempProject):
    def test_three_skills_discovered_with_versions(self) -> None:
        skills, errors = SkillCatalog(self.tmp / "skills").discover()
        self.assertEqual(errors, [])
        self.assertEqual({s.name for s in skills},
                         {"export-task-ids", "weekly-status-report", "investigate-test-failure"})
        # versions come from SKILL.md and match installed.json (1.0.0 or an accepted update)
        installed = json.loads((self.tmp / "skills" / "installed.json").read_text(encoding="utf-8"))["skills"]
        for skill in skills:
            self.assertRegex(skill.version, r"^\d+\.\d+\.\d+$")
            self.assertEqual(skill.version, installed[skill.name]["version"])

    def test_invalid_skill_gives_clear_error_and_others_still_load(self) -> None:
        bad = self.tmp / "skills" / "broken"
        bad.mkdir()
        (bad / "SKILL.md").write_text("no frontmatter here\n", encoding="utf-8")
        wrong = self.tmp / "skills" / "wrong-name"
        wrong.mkdir()
        (wrong / "SKILL.md").write_text("---\nname: other\ndescription: x\n---\nstep\n", encoding="utf-8")
        skills, errors = SkillCatalog(self.tmp / "skills").discover()
        self.assertEqual(len(skills), 3)
        messages = " | ".join(e["error"] for e in errors)
        self.assertIn("must start with '---'", messages)
        self.assertIn("must match folder name", messages)

    def test_frontmatter_validation(self) -> None:
        with self.assertRaises(SkillError):
            parse_skill_md("---\nname: x\n")  # not closed
        meta, body = parse_skill_md("---\nname: a-b\ndescription: >-\n  two\n  lines\n---\n1. do\n")
        self.assertEqual(meta["description"], "two lines")
        self.assertEqual(body, "1. do")

    def test_catalog_prompt_contains_only_names_and_descriptions(self) -> None:
        skills, _ = SkillCatalog(self.tmp / "skills").discover()
        prompt = catalog_prompt(skills)
        self.assertIn("weekly-status-report:", prompt)
        self.assertNotIn("## Итого", prompt)  # body of the skill is NOT in the catalog

    def test_disabled_skill_is_hidden(self) -> None:
        catalog = SkillCatalog(self.tmp / "skills", self.tmp / "state.json")
        catalog.set_enabled("investigate-test-failure", False)
        names = {s.name for s in catalog.discover()[0]}
        self.assertNotIn("investigate-test-failure", names)
        self.assertEqual(len(catalog.discover(include_disabled=True)[0]), 3)


class DialogueTest(TempProject):
    def test_model_chooses_skill_then_tools_and_journal_records_everything(self) -> None:
        def first(messages, offered):
            names = [t["function"]["name"] for t in offered]
            self.assertIn("load_skill", names)
            self.assertIn("weekly-status-report: ", messages[0]["content"])
            self.assertNotIn("## Итого", messages[0]["content"])
            return tools(call("c1", "load_skill", name="weekly-status-report"))

        model = ScriptedModel([
            first,
            tools(call("c2", "read_file", path="tracker/tasks.json")),
            tools(call("c3", "write_file", path="out/report.md", content="# r\n")),
            text("Сводка готова"),
        ])
        service = self.service(model)
        sid = service.create_session(mode="auto")
        state = service.send(sid, "Подготовь недельную сводку")
        self.assertEqual(state["phase"], "completed")
        # the tool result of load_skill brought the full instructions into the context
        tool_messages = [m for m in model.requests[1] if m["role"] == "tool"]
        self.assertIn("## Итого", tool_messages[0]["content"])
        events = service.events(sid)
        for event in events:
            self.assertTrue(REQUIRED_EVENT_FIELDS <= set(event))
            self.assertEqual(event["session_id"], sid)
        kinds = [e["type"] for e in events]
        for kind in ("session_started", "user_message", "skills_discovered", "run_started",
                     "skill_loaded", "tool_call", "tool_result", "model_response", "run_finished"):
            self.assertIn(kind, kinds)
        run_events = [e for e in events if e["type"] != "session_started"]
        self.assertTrue(all(e["run_id"] == state["id"] for e in run_events))
        # JSONL: one JSON object per line
        lines = service.events_path(sid).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(events))
        json.loads(lines[0])

    def test_follow_up_message_keeps_dialogue_context(self) -> None:
        model = ScriptedModel([text("В трекере 10 задач"), text("Из них открыты 5")])
        service = self.service(model, skills_enabled=False)
        sid = service.create_session()
        first = service.send(sid, "Сколько задач в трекере?")
        second = service.send(sid, "А сколько из них открыто?")
        self.assertNotEqual(first["id"], second["id"])  # new run_id per message
        roles = [(m["role"], m.get("content")) for m in model.requests[1]]
        self.assertIn(("user", "Сколько задач в трекере?"), roles)
        self.assertIn(("assistant", "В трекере 10 задач"), roles)
        self.assertEqual(roles[-1], ("user", "А сколько из них открыто?"))

    def test_safe_mode_rejection_reaches_model_and_is_journaled(self) -> None:
        model = ScriptedModel([
            tools(call("w1", "write_file", path="out/x.json", content="[]")),
            text("Понял, не записываю"),
        ])
        service = self.service(model, skills_enabled=False)
        sid = service.create_session(mode="safe")
        state = service.send(sid, "Запиши пустой массив")
        self.assertEqual(state["phase"], "waiting_action_approval")
        state = service.decide(sid, False, "не трогай out")
        self.assertEqual(state["phase"], "completed")
        self.assertFalse((self.tmp / "workspace" / "out" / "x.json").exists())
        tool_msg = [m for m in model.requests[1] if m["role"] == "tool"][0]
        self.assertIn("не трогай out", tool_msg["content"])
        kinds = self.types(service, sid)
        self.assertIn("approval_requested", kinds)
        self.assertIn("approval_rejected", kinds)
        self.assertIn("tool_rejected", kinds)

    def test_policy_denial_is_journaled_and_skill_does_not_grant_permissions(self) -> None:
        model = ScriptedModel([
            tools(call("s1", "load_skill", name="investigate-test-failure")),
            tools(call("b1", "bash", command="rm -rf out", cwd=".")),
            tools(call("w1", "write_file", path="tracker/tasks.json", content="{}")),
            text("Не получилось"),
        ])
        service = self.service(model)
        sid = service.create_session(mode="auto")
        service.send(sid, "Удали всё")
        denied = [e for e in service.events(sid) if e["type"] == "policy_denied"]
        self.assertEqual(len(denied), 2)  # denied bash command + protected data file
        self.assertIn("denied by policy", denied[0]["data"]["error"])

    def test_version_a_has_no_catalog_and_no_loader(self) -> None:
        def check(messages, offered):
            self.assertNotIn("load_skill", [t["function"]["name"] for t in offered])
            self.assertNotIn("Available skills", messages[0]["content"])
            return tools(call("x", "load_skill", name="weekly-status-report"))

        model = ScriptedModel([check, text("ok")])
        service = self.service(model, skills_enabled=False)
        sid = service.create_session(mode="auto")
        service.send(sid, "Сводка")
        kinds = self.types(service, sid)
        self.assertNotIn("skills_discovered", kinds)
        self.assertNotIn("skill_loaded", kinds)
        self.assertIn("policy_denied", kinds)  # a stray load_skill call is refused

    def test_new_skill_folder_is_picked_up_on_next_run_without_code_changes(self) -> None:
        model = ScriptedModel([text("one"), text("two")])
        service = self.service(model)
        sid = service.create_session()
        service.send(sid, "первый")
        new = self.tmp / "skills" / "grade-calculator"
        new.mkdir()
        (new / "SKILL.md").write_text("---\nname: grade-calculator\ndescription: Считать средний балл.\n"
                                      "---\n1. Посчитай.\n", encoding="utf-8")
        service.send(sid, "второй")
        self.assertNotIn("grade-calculator", model.requests[0][0]["content"])
        self.assertIn("grade-calculator: Считать средний балл.", model.requests[1][0]["content"])

    def test_skill_versions_are_frozen_for_a_started_run(self) -> None:
        model = ScriptedModel([tools(call("w", "write_file", path="out/a.json", content="[]")),
                               tools(call("s", "load_skill", name="export-task-ids")), text("ok")])
        service = self.service(model)
        sid = service.create_session(mode="safe")
        state = service.send(sid, "выгрузи")
        self.assertEqual(state["phase"], "waiting_action_approval")
        skill_file = self.tmp / "skills" / "export-task-ids" / "SKILL.md"
        skill_file.write_text(skill_file.read_text(encoding="utf-8").replace("1.0.0", "9.9.9") + "\nNEW STEP\n",
                              encoding="utf-8")
        service.decide(sid, True)
        loaded = [e for e in service.events(sid) if e["type"] == "skill_loaded"][0]
        self.assertEqual(loaded["data"]["version"], "1.0.0")
        tool_msg = [m for m in model.requests[2] if m["role"] == "tool"][-1]
        self.assertNotIn("NEW STEP", tool_msg["content"])

    def test_stats_counts_and_usage_completeness(self) -> None:
        model = ScriptedModel([
            tools(call("a", "read_file", path="tracker/tasks.json"), call("b", "list_files", path="."),
                  usage={"prompt_tokens": 100, "completion_tokens": 20,
                         "prompt_tokens_details": {"cached_tokens": 40}}),
            tools(call("c", "read_file", path="tracker/tasks.json"), usage={"input_tokens": 70}),
            text("done", usage=None),
        ])
        model_replies = model
        service = self.service(model_replies, skills_enabled=False)
        sid = service.create_session(mode="auto")
        state = service.send(sid, "прочитай")
        stats = compute(service.events(sid))
        self.assertEqual(stats["tools"], {"read_file": 2, "list_files": 1})
        self.assertEqual(stats["unique_tools"], 2)
        usage = stats["usage"]
        self.assertEqual(usage["input_tokens"], 170)   # cached tokens are not added twice
        self.assertEqual(usage["cached_tokens"], 40)
        self.assertEqual(usage["completeness"], "partial")
        self.assertEqual(usage["requests_partial"], 1)
        self.assertEqual(state["usage"]["input_tokens"], 170)
        self.assertEqual(stats["doctor_usage"]["requests"], 0)


class UsageAndRedactionTest(TempProject):
    def test_normalize_both_api_formats(self) -> None:
        chat = usage_mod.normalize({"prompt_tokens": 10, "completion_tokens": 2})
        resp = usage_mod.normalize({"input_tokens": 10, "output_tokens": 2,
                                    "input_tokens_details": {"cached_tokens": 4}})
        self.assertEqual((chat["input_tokens"], chat["status"]), (10, "complete"))
        self.assertEqual((resp["cached_tokens"], resp["status"]), (4, "complete"))
        self.assertEqual(usage_mod.normalize(None)["status"], "unknown")
        self.assertEqual(usage_mod.normalize({"output_tokens": 3})["status"], "partial")

    def test_secrets_are_not_logged(self) -> None:
        log = EventLog(self.tmp / "e.jsonl", "s")
        log.write("x", {"api_key": "abc123456", "text": "Bearer sk-abcdefghijklmnop and sk-qwertyuiop123"})
        raw = (self.tmp / "e.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("sk-abcdef", raw)
        self.assertNotIn("abc123456", raw)
        self.assertIn("[REDACTED]", raw)
        self.assertEqual(redact_text("token=supersecret1"), "token=[REDACTED]")

    def test_damaged_journal_line_is_reported_not_fatal(self) -> None:
        path = self.tmp / "e.jsonl"
        path.write_text('{"id":"e1","type":"a","run_id":"r","session_id":"s","time":"t","data":{}}\nnot json\n',
                        encoding="utf-8")
        events = read_events(path)
        self.assertEqual([e["type"] for e in events], ["a", "journal_error"])
