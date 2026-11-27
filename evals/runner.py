"""Eval runner: prepare state, run A/B trials, check, journal, summarise.

``run_suite`` is shared by the level-7 A/B comparison (A: no skills, B: skills)
and the level-9 update gate (OLD vs NEW version of one skill). Every trial:

1. fresh copy of the fixture (workspace + tracker service data);
2. new session and new run_id, same model/limits/MCP for every variant;
3. the request runs in ``auto`` mode; approvals (deletion etc.) are rejected
   with the same fixed answer in every variant;
4. programmatic check of the result + routing and tool checks from the journal;
5. one line in results.jsonl (resume skips lines that already exist).
"""

from __future__ import annotations

import json
import shutil
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from agent.events import now, read_events
from agent.stats import compute

from .checks import run_check

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "evals"


@dataclass
class Variant:
    label: str
    skills_enabled: bool
    skills_dir: Path | None = None
    description: str = ""


@dataclass
class SuiteResult:
    out_dir: Path
    rows: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def load_cases(selected: list[str] | None = None) -> list[dict[str, Any]]:
    cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((EVALS / "cases").glob("*.json"))]
    if selected:
        wanted = set(selected)
        cases = [c for c in cases if c["id"] in wanted or c["id"].split("_")[0] in wanted]
    return cases


def trial_key(row: dict[str, Any]) -> tuple[str, str, int]:
    return row["case_id"], row["version"], int(row["trial"])


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


# ------------------------------------------------------------- one trial
def real_trial(case: dict[str, Any], variant: Variant, trial: int, trial_dir: Path,
               model_factory: Callable[[], Any]) -> dict[str, Any]:
    from agent.service import AgentService
    fixture = EVALS / "fixtures" / case["fixture"]
    if trial_dir.exists():
        shutil.rmtree(trial_dir)  # restore the initial state; a partial old attempt is discarded
    shutil.copytree(fixture / "workspace", trial_dir / "workspace")
    shutil.copytree(fixture / "tracker_service", trial_dir / "tracker_service")
    service = AgentService(
        ROOT, workspace=trial_dir / "workspace", state_dir=trial_dir / "state",
        skills_dir=variant.skills_dir, skills_enabled=variant.skills_enabled, market_tools=False,
        mcp_env_overrides=case.get("mcp_env") or {},
        mcp_substitutions={"tracker_data": str(trial_dir / "tracker_service" / "tasks.json")},
        model=model_factory(), listeners=[])
    sid = service.create_session(mode="auto")
    error = None
    state: dict[str, Any] | None = None
    started = time.monotonic()
    try:
        state = service.send(sid, case["request"])
        for _ in range(10):  # same fixed decision for every variant
            if state["phase"] == "waiting_action_approval":
                state = service.decide(sid, False, "eval: approvals are rejected automatically")
            elif state["phase"] == "uncertain":
                state = service.resolve(sid, "fail")
            else:
                break
        if state.get("error"):
            error = state["error"]
        elif state["phase"] != "completed":
            error = f"phase {state['phase']}"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        (trial_dir / "traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        service.close()
    events_path = service.events_path(sid)
    events = read_events(events_path)
    final = (state or {}).get("final") or ""
    outcome = run_check(case["check"], trial_dir / "workspace", final)
    stats = compute(events)
    loaded = [e["data"].get("name") for e in events if e["type"] == "skill_loaded"]
    called = {e["data"].get("name") for e in events if e["type"] == "tool_call"}
    tools_pass = all(any(t in called for t in group) for group in case.get("required_tools_any", []))
    if variant.skills_enabled:
        routing = (all(s in loaded for s in case["expected_skills"]) and
                   not any(s in loaded for s in case["forbidden_skills"]))
    else:
        routing = None
    usage = stats["usage"]
    return {
        "case_id": case["id"], "version": variant.label, "trial": trial,
        "run_id": (state or {}).get("id"), "session_id": sid,
        "outcome_pass": outcome["pass"], "outcome_detail": outcome["detail"],
        "routing_pass_or_na": "n/a" if routing is None else routing,
        "tools_pass": tools_pass,
        "skills_loaded": loaded, "forbidden_skill_loaded": any(s in loaded for s in case["forbidden_skills"]),
        "input_tokens": usage["input_tokens"] if usage["completeness"] != "unknown" else None,
        "output_tokens": usage["output_tokens"] if usage["completeness"] != "unknown" else None,
        "cached_tokens": usage["cached_tokens"], "usage_status": usage["completeness"],
        "model_requests": usage["requests"], "estimated_input_tokens": usage["estimated_input_tokens"],
        "skill_activations": len(loaded), "tool_calls": sum(stats["tools"].values()),
        "mcp_calls": sum(stats["mcp"].values()), "mcp_errors": sum(stats["mcp_errors"].values()),
        "policy_denied": stats["policy_denials"], "error": error,
        "seconds": round(time.monotonic() - started, 1), "final": final[:1500],
        "events_path": str(events_path.relative_to(trial_dir.parents[1])) if trial_dir.parents[1] in events_path.parents else str(events_path),
        "time": now(),
    }


# ----------------------------------------------------------------- suite
def run_suite(cases: list[dict[str, Any]], variants: list[Variant], *, trials: int, out_dir: Path,
              model_factory: Callable[[], Any] | None = None,
              executor: Callable[..., dict[str, Any]] | None = None,
              progress: Callable[[str], None] | None = None,
              meta: dict[str, Any] | None = None) -> SuiteResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    results_file = out_dir / "results.jsonl"
    rows = read_rows(results_file)
    done = {trial_key(r) for r in rows}
    say = progress or (lambda text: None)
    config = {"created": now(), "trials": trials, "cases": [c["id"] for c in cases],
              "variants": [{"label": v.label, "skills_enabled": v.skills_enabled,
                            "skills_dir": str(v.skills_dir) if v.skills_dir else "default",
                            "description": v.description} for v in variants], **(meta or {})}
    config_file = out_dir / "config.json"
    if not config_file.is_file():
        config_file.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    if executor is None:
        if model_factory is None:
            raise ValueError("model_factory is required for real trials")
        executor = lambda case, variant, trial, trial_dir: real_trial(case, variant, trial, trial_dir, model_factory)
    total = len(cases) * len(variants) * trials
    number = 0
    for case in cases:
        for trial in range(1, trials + 1):
            for variant in variants:  # alternate: A1, B1, A2, B2, A3, B3
                number += 1
                key = (case["id"], variant.label, trial)
                if key in done:
                    say(f"[{number}/{total}] {case['id']} {variant.label}{trial}: уже сохранён, пропуск")
                    continue
                say(f"[{number}/{total}] {case['id']} {variant.label}{trial}: запуск...")
                trial_dir = out_dir / "trials" / f"{case['id']}__{variant.label}__{trial}"
                row = executor(case, variant, trial, trial_dir)
                with results_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                rows.append(row)
                done.add(key)
                say(f"    outcome={'PASS' if row['outcome_pass'] else 'FAIL'} routing={row['routing_pass_or_na']} "
                    f"tokens={row['input_tokens']}/{row['output_tokens']} error={row['error']}")
    summary = summarize(rows, [v.label for v in variants], [c["id"] for c in cases])
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "summary.md").write_text(render_summary(summary, rows, config), encoding="utf-8")
    return SuiteResult(out_dir=out_dir, rows=rows, summary=summary)


# --------------------------------------------------------------- summary
def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def summarize(rows: list[dict[str, Any]], labels: list[str], case_ids: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"cases": {}, "totals": {}}
    for case_id in case_ids:
        out["cases"][case_id] = {}
        for label in labels:
            items = [r for r in rows if r["case_id"] == case_id and r["version"] == label]
            complete = [r for r in items if r["usage_status"] == "complete"]
            routing = [r for r in items if r["routing_pass_or_na"] != "n/a"]
            out["cases"][case_id][label] = {
                "trials": len(items), "passed": sum(1 for r in items if r["outcome_pass"]),
                "routing_errors": sum(1 for r in routing if r["routing_pass_or_na"] is False),
                "routing_applicable": bool(routing),
                "tools_failures": sum(1 for r in items if not r["tools_pass"]),
                "avg_input_tokens": _avg([r["input_tokens"] for r in complete]),
                "avg_output_tokens": _avg([r["output_tokens"] for r in complete]),
                "avg_total_tokens": _avg([r["input_tokens"] + r["output_tokens"] for r in complete]),
                "usage_complete_trials": len(complete),
                "avg_tool_calls": _avg([r["tool_calls"] for r in items]),
                "avg_mcp_calls": _avg([r["mcp_calls"] for r in items]),
                "skill_activations": sum(r["skill_activations"] for r in items),
                "errors": sum(1 for r in items if r["error"]),
                "policy_denied": sum(r.get("policy_denied", 0) for r in items),
                "forbidden_skill_loads": sum(1 for r in items if r.get("forbidden_skill_loaded")),
            }
    for label in labels:
        items = [r for r in rows if r["version"] == label and r["case_id"] in case_ids]
        complete = [r for r in items if r["usage_status"] == "complete"]
        out["totals"][label] = {
            "trials": len(items), "passed": sum(1 for r in items if r["outcome_pass"]),
            "avg_total_tokens": _avg([r["input_tokens"] + r["output_tokens"] for r in complete]),
            "usage_complete_trials": len(complete), "errors": sum(1 for r in items if r["error"]),
            "routing_errors": sum(1 for r in items if r["routing_pass_or_na"] is False),
        }
    return out


def render_summary(summary: dict[str, Any], rows: list[dict[str, Any]], config: dict[str, Any]) -> str:
    labels = [v["label"] for v in config["variants"]]
    lines = ["# Сводка eval (сгенерирована автоматически)", "",
             f"Создано: {config.get('created')}; trials на версию: {config['trials']}; "
             f"модель: {json.dumps(config.get('model'), ensure_ascii=False)}", ""]
    for variant in config["variants"]:
        lines.append(f"- **{variant['label']}**: skills={'on' if variant['skills_enabled'] else 'off'}, "
                     f"skills_dir={variant['skills_dir']} {variant.get('description', '')}")
    lines += ["", "## Итог по сценариям", "",
              "| сценарий | версия | успешно | ошибки выбора скиллов | ср. input | ср. output | usage complete | ср. вызовов | ср. MCP | ошибки |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for case_id, by_label in summary["cases"].items():
        for label in labels:
            s = by_label[label]
            routing = str(s["routing_errors"]) if s["routing_applicable"] else "n/a"
            lines.append(f"| {case_id} | {label} | {s['passed']}/{s['trials']} | {routing} | "
                         f"{s['avg_input_tokens'] if s['avg_input_tokens'] is not None else 'unknown'} | "
                         f"{s['avg_output_tokens'] if s['avg_output_tokens'] is not None else 'unknown'} | "
                         f"{s['usage_complete_trials']}/{s['trials']} | {s['avg_tool_calls']} | "
                         f"{s['avg_mcp_calls']} | {s['errors']} |")
    lines += ["", "## Всего", ""]
    for label, s in summary["totals"].items():
        lines.append(f"- {label}: успешно {s['passed']}/{s['trials']}, ошибок выбора скиллов "
                     f"{s['routing_errors']}, ср. токенов на trial {s['avg_total_tokens']} "
                     f"(usage complete {s['usage_complete_trials']}/{s['trials']}), ошибок {s['errors']}")
    lines += ["", "## Все trials", "",
              "| case_id | A/B | trial | run_id | outcome_pass | routing_pass_or_na | input_tokens | output_tokens | skill_activations | mcp_calls | error | журнал |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda x: (x["case_id"], x["trial"], x["version"])):
        lines.append(f"| {r['case_id']} | {r['version']} | {r['trial']} | `{(r['run_id'] or '-')[:12]}` | "
                     f"{r['outcome_pass']} | {r['routing_pass_or_na']} | {r['input_tokens']} | {r['output_tokens']} | "
                     f"{r['skill_activations']} | {r['mcp_calls']} | {(r['error'] or '')[:60]} | "
                     f"[events]({r['events_path']}) |")
    lines += ["", "Детали проверки каждой попытки — поле `outcome_detail` в results.jsonl.", ""]
    return "\n".join(lines)
