"""Session statistics computed only from the event journal."""

from __future__ import annotations

from collections import Counter
from typing import Any

from . import usage as usage_mod
from .events import iter_runs


def run_usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    total = usage_mod.empty_total()
    for event in events:
        if event["type"] == "model_response":
            usage_mod.add(total, event["data"].get("usage") or usage_mod.normalize(None),
                          None)
        elif event["type"] == "model_error":
            usage_mod.add(total, usage_mod.normalize(None), None)
        elif event["type"] == "model_request":
            total["estimated_input_tokens"] += int(event["data"].get("estimated_input_tokens") or 0)
    total["completeness"] = usage_mod.completeness(total)
    return total


def compute(events: list[dict[str, Any]]) -> dict[str, Any]:
    skills_loaded: Counter[str] = Counter()
    skills_discovered: set[str] = set()
    tools: Counter[str] = Counter()
    mcp: Counter[str] = Counter()
    mcp_errors: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    denials = rejections = 0
    for event in events:
        kind, data = event["type"], event.get("data") or {}
        if kind == "skills_discovered":
            skills_discovered.update(s["name"] for s in data.get("skills", []))
        elif kind == "skill_loaded":
            skills_loaded[data.get("name", "?")] += 1
        elif kind == "tool_call":
            tools[data.get("name", "?")] += 1
        elif kind == "mcp_call":
            mcp[f"{data.get('server')}/{data.get('tool')}"] += 1
        elif kind == "mcp_error":
            mcp_errors[f"{data.get('server')}/{data.get('tool') or 'connect'}"] += 1
        elif kind in {"tool_error", "run_failed", "model_error"}:
            errors[kind] += 1
        elif kind == "policy_denied":
            denials += 1
        elif kind == "tool_rejected":
            rejections += 1
    runs = []
    session_total = usage_mod.empty_total()
    for run_id, run_events in iter_runs(events):
        u = run_usage(run_events)
        for key in ("requests", "requests_complete", "requests_partial", "requests_unknown",
                    "input_tokens", "output_tokens", "cached_tokens", "estimated_input_tokens"):
            session_total[key] += u[key]
        start = next((e for e in run_events if e["type"] == "run_started"), None)
        end = next((e for e in reversed(run_events) if e["type"] in {"run_finished", "run_failed"}), None)
        runs.append({"run_id": run_id,
                     "request": (start or {}).get("data", {}).get("request"),
                     "status": end["type"] if end else "in_progress",
                     "usage": u})
    doctor = [e for e in events if e["type"] == "doctor_usage"]
    doctor_total = usage_mod.empty_total()
    for event in doctor:
        for item in event["data"].get("usage", []):
            usage_mod.add(doctor_total, item)
    session_total["completeness"] = usage_mod.completeness(session_total)
    doctor_total["completeness"] = usage_mod.completeness(doctor_total)
    return {
        "events": len(events), "runs": runs,
        "skills_loaded": dict(skills_loaded), "skills_discovered": sorted(skills_discovered),
        "tools": dict(tools), "mcp": dict(mcp), "mcp_errors": dict(mcp_errors),
        "unique_skills": len(skills_loaded), "unique_tools": len(tools),
        "unique_mcp_tools": len(mcp), "errors": dict(errors),
        "policy_denials": denials, "user_rejections": rejections,
        "usage": session_total, "doctor_usage": doctor_total,
    }


def render(stats: dict[str, Any]) -> str:
    u = stats["usage"]
    lines = [f"Событий: {stats['events']}; запусков (run): {len(stats['runs'])}",
             "Скиллы (загрузки): " + (", ".join(f"{k}={v}" for k, v in stats["skills_loaded"].items()) or "нет")
             + f"; уникальных: {stats['unique_skills']}",
             "Инструменты (вызовы): " + (", ".join(f"{k}={v}" for k, v in stats["tools"].items()) or "нет")
             + f"; уникальных: {stats['unique_tools']}",
             "MCP (сервер/инструмент): " + (", ".join(f"{k}={v}" for k, v in stats["mcp"].items()) or "нет")
             + f"; уникальных: {stats['unique_mcp_tools']}",
             f"Ошибки: {stats['errors'] or 'нет'}; MCP-ошибки: {stats['mcp_errors'] or 'нет'}; "
             f"запреты policy: {stats['policy_denials']}; отказы пользователя: {stats['user_rejections']}",
             f"Токены сессии (агент): запросов {u['requests']}, input {usage_mod.show(u, 'input_tokens')}, "
             f"output {usage_mod.show(u, 'output_tokens')}, cached {usage_mod.show(u, 'cached_tokens')}; "
             f"usage: {u['completeness']}; оценка токенизатора (отдельно): ~{u['estimated_input_tokens']}",
             f"Токены доктора (отдельно): {stats['doctor_usage']['requests']} запросов"
             + (" — rule-based, к модели не обращался" if stats['doctor_usage']['requests'] == 0 else "")]
    for run in stats["runs"]:
        ru = run["usage"]
        lines.append(f"  run {run['run_id'][:12]} [{run['status']}] in={usage_mod.show(ru, 'input_tokens')} "
                     f"out={usage_mod.show(ru, 'output_tokens')} req={ru['requests']} — {(run['request'] or '')[:60]}")
    return "\n".join(lines)
