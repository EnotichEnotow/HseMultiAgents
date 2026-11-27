"""Append-only JSONL event journal.

One line = one event::

    {"id": "ev_...", "time": "2026-11-26T18:00:00+03:00", "session_id": "...",
     "run_id": "...", "type": "tool_call", "data": {...}}

Secrets are redacted before anything is written. Subscribers (terminal
printer, web UI) receive the same dict that was written to disk.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

MSK = timezone(timedelta(hours=3))
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r'(?i)("?(?:api[_-]?key|authorization|token|password)"?\s*[:=]\s*"?)([^"\s,}]{4,})'),
]


def now() -> str:
    return datetime.now(MSK).isoformat(timespec="seconds")


def _secret_values() -> list[str]:
    values = []
    for key in ("OPENAI_API_KEY",):
        value = os.environ.get(key, "")
        if len(value) >= 6 and value not in {"ollama", "PASTE_NEW_KEY_HERE"}:
            values.append(value)
    return values


def redact_text(text: str) -> str:
    for value in _secret_values():
        text = text.replace(value, "[REDACTED]")
    text = _SECRET_PATTERNS[0].sub("[REDACTED]", text)
    text = _SECRET_PATTERNS[1].sub(r"\1[REDACTED]", text)
    text = _SECRET_PATTERNS[2].sub(r"\1[REDACTED]", text)
    return text


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if isinstance(k, str) and k.lower() in
                    {"api_key", "authorization", "openai_api_key", "password"} else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class EventLog:
    """Thread-safe JSONL writer for one session."""

    def __init__(self, path: Path, session_id: str):
        self.path = path
        self.session_id = session_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.subscribers: list[Callable[[dict[str, Any]], None]] = []

    def write(self, kind: str, data: dict[str, Any] | None = None,
              run_id: str | None = None) -> dict[str, Any]:
        event = {"id": "ev_" + uuid.uuid4().hex[:12], "time": now(),
                 "session_id": self.session_id, "run_id": run_id, "type": kind,
                 "data": redact(data or {})}
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
                stream.flush()
        for subscriber in list(self.subscribers):
            try:
                subscriber(event)
            except Exception:  # a broken printer must never break the agent
                pass
        return event


def read_events(path: Path) -> list[dict[str, Any]]:
    """Read a journal line by line; a damaged line is reported, not fatal."""
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                events.append({"id": f"invalid_line_{number}", "type": "journal_error",
                               "run_id": None, "session_id": None, "time": None,
                               "data": {"line": number}})
    return events


def iter_runs(events: list[dict[str, Any]]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    order: list[str] = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        run_id = event.get("run_id")
        if not run_id:
            continue
        if run_id not in grouped:
            grouped[run_id] = []
            order.append(run_id)
        grouped[run_id].append(event)
    for run_id in order:
        yield run_id, grouped[run_id]


def short(event: dict[str, Any]) -> str | None:
    """Compact terminal line for an event (None = do not print)."""
    kind, data = event["type"], event.get("data") or {}
    if kind == "skills_discovered":
        return f"[skills] Найдено скиллов: {len(data.get('skills', []))}" + (
            f"; ошибок: {len(data['errors'])}" if data.get("errors") else "")
    if kind == "skill_invalid":
        return f"[skills] Ошибка скилла {data.get('path')}: {data.get('error')}"
    if kind == "skill_loaded":
        return f"[skills] Загружен скилл: {data.get('name')} {data.get('version') or ''}".rstrip()
    if kind == "mcp_connected":
        return f"[mcp] Подключён сервер {data.get('server')}: инструментов {data.get('tools')}"
    if kind == "mcp_error":
        return f"[mcp] Ошибка {data.get('server')}/{data.get('tool') or '-'}: {data.get('error')}"
    if kind == "mcp_call":
        return f"[mcp] {data.get('server')}.{data.get('tool')} {json.dumps(data.get('args'), ensure_ascii=False)[:200]}"
    if kind == "tool_call":
        return f"[tool] {data.get('name')} {json.dumps(data.get('args'), ensure_ascii=False)[:200]}"
    if kind in {"tool_result", "tool_error", "policy_denied", "tool_rejected"}:
        label = {"tool_result": "Результат", "tool_error": "Ошибка",
                 "policy_denied": "Запрещено policy", "tool_rejected": "Отклонено пользователем"}[kind]
        detail = data.get("error") if kind != "tool_result" else data.get("result_preview", "")[:160]
        return f"[tool] {label} {data.get('name')}: {detail}"
    if kind == "approval_requested":
        return f"[policy] Нужно подтверждение: {data.get('name')}"
    if kind == "model_response":
        u = data.get("usage") or {}
        return (f"[model] ответ: tool_calls={data.get('tool_calls')} "
                f"in={u.get('input_tokens') if u.get('input_tokens') is not None else 'unknown'} "
                f"out={u.get('output_tokens') if u.get('output_tokens') is not None else 'unknown'}")
    if kind == "model_error":
        return f"[model] ошибка: {data.get('error')}"
    if kind == "budget_exhausted":
        return f"[budget] Исчерпан лимит: {data.get('limit')}"
    if kind in {"market_new_skill", "skill_update_found", "skill_installed", "update_decision",
                "skill_rolled_back", "market_error", "update_candidate_created", "update_eval_started"}:
        return f"[market] {kind}: {json.dumps(data, ensure_ascii=False)[:240]}"
    if kind == "run_finished":
        u = data.get("usage") or {}
        return (f"[usage] Запросов к модели: {u.get('requests')}; input tokens: "
                f"{u.get('input_tokens') if u.get('requests_complete') else 'unknown'}; "
                f"output tokens: {u.get('output_tokens') if u.get('requests_complete') else 'unknown'}")
    if kind == "run_failed":
        return f"[run] Ошибка запуска: {data.get('error')}"
    return None
