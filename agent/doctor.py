"""Session doctor: rule-based analysis of a saved event journal.

Rules are fixed in advance (see THEORY.md) and every finding cites the run, the
event IDs and the real counters. The doctor never invents "wasted tokens": when
usage is missing it says so. It does not call the model, so its own token
usage is zero and is journaled separately (``doctor_usage``).

R1 repeated_error      the same tool with the same arguments failed >= 2 times in one run
R2 unchanged_reread    the same read returned an identical result (same hash) twice,
                       with no side-effect action in between
R3 skill_without_action a skill was loaded but no tool was called after it in that run
R4 unverified_output   a file was written and the run finished without reading it back
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from . import usage as usage_mod
from .events import iter_runs
from .stats import compute, run_usage

READ_TOOLS = {"read_file", "list_files"}


def _key(data: dict[str, Any]) -> str:
    return data.get("name", "?") + " " + json.dumps(data.get("args"), ensure_ascii=False, sort_keys=True)


def analyse_run(run_id: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    side_calls = {e["data"].get("tool_call_id") for e in events
                  if e["type"] == "tool_call" and e["data"].get("side_effect")}

    # R1 repeated identical failures
    failures: dict[str, list[str]] = defaultdict(list)
    for event in events:
        if event["type"] in {"tool_error", "policy_denied"}:
            failures[_key(event["data"])].append(event["id"])
    for key, ids in failures.items():
        if len(ids) >= 2:
            findings.append({
                "rule": "R1_repeated_error", "run_id": run_id, "event_ids": ids,
                "counts": {"identical_failures": len(ids)},
                "interpretation": f"Вызов `{key[:160]}` завершился ошибкой {len(ids)} раза с теми же "
                                  "аргументами: повтор без изменения аргументов не мог дать другой результат.",
                "suggestion": "Добавить в инструкцию (system prompt/скилл) правило: после ошибки менять "
                              "аргументы или сообщать об ограничении; в runtime — подсказку модели после "
                              "второй одинаковой ошибки."})

    # R2 unchanged re-read
    last: dict[str, tuple[str, str]] = {}
    repeats: dict[str, list[str]] = defaultdict(list)
    for event in events:
        if event["type"] == "tool_call" and event["data"].get("side_effect"):
            last.clear()  # data may have changed
        if event["type"] != "tool_result":
            continue
        data = event["data"]
        is_read = data.get("name") in READ_TOOLS or (
            str(data.get("name", "")).startswith("mcp__") and data.get("tool_call_id") not in side_calls)
        if not is_read:
            continue
        key = _key(data)
        if key in last and last[key][0] == data.get("result_hash"):
            if not repeats[key]:
                repeats[key].append(last[key][1])
            repeats[key].append(event["id"])
        last[key] = (data.get("result_hash"), event["id"])
    for key, ids in repeats.items():
        findings.append({
            "rule": "R2_unchanged_reread", "run_id": run_id, "event_ids": ids,
            "counts": {"reads": len(ids), "identical_results": len(ids)},
            "interpretation": f"`{key[:160]}` прочитан {len(ids)} раза, результат не менялся (одинаковый "
                              "хеш), между чтениями не было действий с побочным эффектом. Повтор сам по "
                              "себе не доказывает бесполезность (модель могла перепроверять), но "
                              "результат повторного чтения ничего нового не дал.",
            "suggestion": "Сохранять прочитанные данные в рабочих заметках/ответе; в скилле явно "
                          "указать «прочитай источник один раз»."})

    # R3 skill loaded without related actions
    for index, event in enumerate(events):
        if event["type"] != "skill_loaded":
            continue
        later = [e for e in events[index + 1:] if e["type"] == "tool_call" and e["data"].get("name") != "load_skill"]
        if not later:
            findings.append({
                "rule": "R3_skill_without_action", "run_id": run_id, "event_ids": [event["id"]],
                "counts": {"tool_calls_after_load": 0},
                "interpretation": f"Скилл {event['data'].get('name')} загружен, но после загрузки не было "
                                  "ни одного вызова инструментов: инструкции скилла не превратились в действия "
                                  "(скилл выбран неверно или работа прервалась).",
                "suggestion": "Уточнить description скилла (когда применять / когда НЕ применять), "
                              "чтобы модель не загружала его для неподходящих задач."})

    # R4 written output that was never read back
    finished = any(e["type"] == "run_finished" for e in events)
    if finished:
        for index, event in enumerate(events):
            if event["type"] != "tool_result" or event["data"].get("name") != "write_file":
                continue
            path = (event["data"].get("args") or {}).get("path")
            verified = any(e["type"] == "tool_result" and e["data"].get("name") == "read_file" and
                           (e["data"].get("args") or {}).get("path") == path for e in events[index + 1:])
            if not verified:
                findings.append({
                    "rule": "R4_unverified_output", "run_id": run_id, "event_ids": [event["id"]],
                    "counts": {"writes": 1, "read_backs_after_write": 0},
                    "interpretation": f"Файл {path} записан, и запуск завершился без повторного чтения "
                                      "результата: агент не проверил, что сохранил именно то, что заявляет.",
                    "suggestion": "Добавить в скилл шаг «перечитай сохранённый файл и сверь с данными» "
                                  "перед финальным ответом."})
    return findings


def diagnose(events: list[dict[str, Any]]) -> dict[str, Any]:
    stats = compute(events)
    findings: list[dict[str, Any]] = []
    runs = []
    for run_id, run_events in iter_runs(events):
        findings.extend(analyse_run(run_id, run_events))
        u = run_usage(run_events)
        categories = defaultdict(int)
        for event in run_events:
            if event["type"] == "tool_call":
                name = event["data"].get("name", "")
                cat = ("mcp" if name.startswith("mcp__") else "skill" if name == "load_skill"
                       else "market" if name.startswith("market_") else "builtin")
                categories[cat] += 1
        runs.append({"run_id": run_id, "usage": u, "tool_calls_by_category": dict(categories)})
    limitations = []
    if stats["usage"]["completeness"] != "complete":
        limitations.append(f"usage {stats['usage']['completeness']}: расход токенов по части запросов "
                           "неизвестен; доктор не оценивает «лишние токены».")
    limitations.append("Доктор не оценивает токены, потраченные на отдельные действия: API даёт usage "
                       "только на весь запрос к модели.")
    return {"runs": runs, "skills_loaded": stats["skills_loaded"], "mcp": stats["mcp"],
            "tools": stats["tools"], "session_usage": stats["usage"], "findings": findings,
            "limitations": limitations, "doctor_mode": "rules", "doctor_usage": usage_mod.empty_total()}


def render(report: dict[str, Any]) -> str:
    lines = ["== Доктор сессии (rule-based; токены доктора: 0, отдельно от агента) =="]
    for run in report["runs"]:
        u = run["usage"]
        lines.append(f"run {run['run_id'][:12]}: запросов {u['requests']}, input "
                     f"{usage_mod.show(u, 'input_tokens')}, output {usage_mod.show(u, 'output_tokens')}, "
                     f"вызовы по категориям {run['tool_calls_by_category'] or '{}'}")
    lines.append(f"Скиллы: {report['skills_loaded'] or 'нет'}; MCP: {report['mcp'] or 'нет'}")
    if not report["findings"]:
        lines.append("Находок нет.")
    for number, item in enumerate(report["findings"], 1):
        lines.append(f"\n#{number} {item['rule']} run={item['run_id'][:12]} события={item['event_ids']}")
        lines.append(f"   счётчики: {item['counts']}")
        lines.append(f"   интерпретация: {item['interpretation']}")
        lines.append(f"   предложение: {item['suggestion']}")
    for text in report["limitations"]:
        lines.append(f"Ограничение: {text}")
    return "\n".join(lines)
