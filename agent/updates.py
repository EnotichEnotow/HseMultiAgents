"""Level 9: an update of a skill is applied only after an eval.

    new version → candidate (skills/.candidates) → eval OLD vs NEW
      → accept (activate NEW, OLD stays in .versions) or reject (OLD stays active)
      → decision.json + journal events → rollback available from chat/CLI/UI

Both configurations have skills enabled; only the version of one skill differs.
The decision rule is fixed in agent.json → update_policy (see THEORY.md):

R1 no_regression  in no scenario NEW has fewer successful trials than OLD
R2 constraints    NEW loads no forbidden skills and has no more policy denials than OLD
R3 tokens         mean tokens per trial NEW <= OLD * (1 + max_token_growth);
                  with incomplete usage the rule cannot be confirmed → reject
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from .config import write_json
from .events import now


def decide(rows: list[dict[str, Any]], policy: dict[str, Any], *, old: str = "OLD",
           new: str = "NEW") -> dict[str, Any]:
    cases = sorted({r["case_id"] for r in rows})
    per_case = {}
    regressions = []
    for case in cases:
        o = [r for r in rows if r["case_id"] == case and r["version"] == old]
        n = [r for r in rows if r["case_id"] == case and r["version"] == new]
        po, pn = sum(1 for r in o if r["outcome_pass"]), sum(1 for r in n if r["outcome_pass"])
        per_case[case] = {"old_passed": po, "new_passed": pn, "old_trials": len(o), "new_trials": len(n)}
        if pn < po:
            regressions.append(case)
    rules = []
    rules.append({"rule": "R1_no_regression", "passed": not regressions,
                  "detail": "нет снижения успешных попыток ни в одном сценарии" if not regressions
                  else f"снижение в сценариях: {regressions}"})
    old_rows = [r for r in rows if r["version"] == old]
    new_rows = [r for r in rows if r["version"] == new]
    forb_new = sum(1 for r in new_rows if r.get("forbidden_skill_loaded"))
    forb_old = sum(1 for r in old_rows if r.get("forbidden_skill_loaded"))
    den_new = sum(r.get("policy_denied", 0) for r in new_rows)
    den_old = sum(r.get("policy_denied", 0) for r in old_rows)
    r2 = forb_new <= forb_old and den_new <= den_old
    rules.append({"rule": "R2_constraints", "passed": r2,
                  "detail": f"запрещённые скиллы OLD/NEW: {forb_old}/{forb_new}; "
                            f"запреты policy OLD/NEW: {den_old}/{den_new}"})
    growth = float(policy.get("max_token_growth", 0.25))
    incomplete = [r for r in rows if r.get("usage_status") != "complete"]
    if incomplete and policy.get("require_complete_usage", True):
        rules.append({"rule": "R3_tokens", "passed": False,
                      "detail": f"usage неполный в {len(incomplete)} trial(s): порог по токенам "
                                "нельзя подтвердить → обновление не принимается"})
    else:
        def mean(items: list[dict[str, Any]]) -> float | None:
            values = [r["input_tokens"] + r["output_tokens"] for r in items
                      if r.get("input_tokens") is not None and r.get("output_tokens") is not None]
            return sum(values) / len(values) if values else None
        mo, mn = mean(old_rows), mean(new_rows)
        if mo is None or mn is None:
            rules.append({"rule": "R3_tokens", "passed": False, "detail": "нет данных о токенах"})
        else:
            limit = mo * (1 + growth)
            rules.append({"rule": "R3_tokens", "passed": mn <= limit,
                          "detail": f"среднее NEW {mn:.0f} vs OLD {mo:.0f}; порог {limit:.0f} "
                                    f"(+{growth:.0%})"})
    accepted = all(r["passed"] for r in rules)
    failed = [r["rule"] for r in rules if not r["passed"]]
    return {"accepted": accepted, "rules": rules, "per_case": per_case,
            "reason": "все правила выполнены" if accepted else "не выполнены: " + ", ".join(failed)}


class UpdateManager:
    def __init__(self, service: Any):
        self.service = service
        self.market = service.market
        self.dir = service.state_dir / "updates"
        self.policy = service.config.get("update_policy", {})

    def history(self) -> list[dict[str, Any]]:
        out = []
        if self.dir.is_dir():
            for path in sorted(self.dir.glob("*/decision.json")):
                out.append(json.loads(path.read_text(encoding="utf-8")))
        return out

    def _skill_dirs(self, work: Path, name: str, version: str) -> tuple[Path, Path]:
        ignore = shutil.ignore_patterns(".versions", ".candidates", ".staging")
        old = work / "skills_OLD"
        new = work / "skills_NEW"
        for target in (old, new):
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(self.service.skills_dir, target, ignore=ignore)
        shutil.rmtree(new / name, ignore_errors=True)
        shutil.copytree(self.market.candidate_skill_path(name, version), new / name)
        return old, new

    def evaluate(self, name: str, version: str, *, trials: int | None = None,
                 cases: list[str] | None = None,
                 executor: Callable[..., dict[str, Any]] | None = None,
                 model_factory: Callable[[], Any] | None = None,
                 progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        from evals.runner import Variant, load_cases, run_suite
        candidate_dir = self.market.candidate_dir(name, version)
        if not candidate_dir.is_dir():
            raise ValueError(f"no candidate {name} {version}")
        meta_file = candidate_dir / "candidate.json"
        candidate = json.loads(meta_file.read_text(encoding="utf-8"))
        update_id = f"{name}-{version}-{uuid.uuid4().hex[:6]}"
        work = self.dir / update_id
        work.mkdir(parents=True)
        old_dir, new_dir = self._skill_dirs(work, name, version)
        old_version = self.market.installed().get(name, {}).get("version")
        trials = trials or int(self.policy.get("trials", 3))
        selected = cases or (None if self.policy.get("cases", "all") == "all" else self.policy["cases"])
        log = self.service.system_log
        log.write("update_eval_started", {"update_id": update_id, "name": name, "old_version": old_version,
                                          "new_version": version, "trials": trials})
        candidate["status"] = "evaluating"
        write_json(meta_file, candidate)
        if executor is None and model_factory is None:
            model_factory = lambda: self.service.model.__class__()  # noqa: E731
        variants = [Variant("OLD", True, old_dir, f"{name} {old_version}"),
                    Variant("NEW", True, new_dir, f"{name} {version}")]
        result = run_suite(load_cases(selected), variants, trials=trials, out_dir=work / "eval",
                           executor=executor, model_factory=model_factory, progress=progress,
                           meta={"kind": "skill update gate", "skill": name, "old_version": old_version,
                                 "new_version": version,
                                 "model": getattr(self.service.model, "describe", lambda: {})()
                                 if executor is None else {"model": "executor"}})
        decision = decide(result.rows, self.policy)
        record = {"update_id": update_id, "name": name, "old_version": old_version, "new_version": version,
                  "time": now(), "policy": self.policy, "eval_dir": str(work / "eval"),
                  "summary": result.summary["totals"], **decision}
        self._finish(record, candidate_dir, candidate)
        return record

    def _finish(self, record: dict[str, Any], candidate_dir: Path, candidate: dict[str, Any]) -> None:
        name, version = record["name"], record["new_version"]
        work = self.dir / record["update_id"]
        work.mkdir(parents=True, exist_ok=True)
        # keep a copy of both versions with the decision
        versions = work / "versions"
        versions.mkdir(exist_ok=True)
        old_stored = self.service.skills_dir / ".versions" / name / str(record["old_version"]) / name
        if old_stored.is_dir() and not (versions / "OLD").exists():
            shutil.copytree(old_stored, versions / "OLD")
        if not (versions / "NEW").exists():
            shutil.copytree(candidate_dir / name, versions / "NEW")
        if record["accepted"]:
            target = self.service.skills_dir / ".versions" / name / version
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            shutil.copytree(candidate_dir / name, target / name)
            self.market.activate(name, version, source=candidate.get("source", "market"),
                                 revision=candidate.get("revision", ""),
                                 reason=f"accepted by update eval {record['update_id']}",
                                 origin=candidate.get("origin"))
        shutil.rmtree(candidate_dir, ignore_errors=True)
        write_json(work / "decision.json", record)
        decisions = self.market.decisions()
        decisions[f"{name}@{version}"] = {"accepted": record["accepted"], "reason": record["reason"],
                                          "update_id": record["update_id"], "time": record["time"]}
        write_json(self.market.decisions_file, decisions)
        self.service.system_log.write("update_decision", {
            "update_id": record["update_id"], "name": name, "old_version": record["old_version"],
            "new_version": version, "accepted": record["accepted"], "reason": record["reason"],
            "rules": record.get("rules", [])})

    def manual(self, name: str, version: str, *, accept: bool) -> dict[str, Any]:
        """Administrator override without eval (recorded as such)."""
        candidate_dir = self.market.candidate_dir(name, version)
        candidate = json.loads((candidate_dir / "candidate.json").read_text(encoding="utf-8"))
        record = {"update_id": f"{name}-{version}-manual-{uuid.uuid4().hex[:4]}", "name": name,
                  "old_version": self.market.installed().get(name, {}).get("version"),
                  "new_version": version, "time": now(), "accepted": accept, "rules": [],
                  "reason": "ручное решение администратора без eval"}
        self._finish(record, candidate_dir, candidate)
        return record

    def rollback(self, name: str) -> dict[str, Any]:
        return self.market.rollback(name)
