"""Token usage normalisation.

Both OpenAI-compatible APIs report usage differently:

* Chat Completions: ``prompt_tokens``, ``completion_tokens``,
  ``prompt_tokens_details.cached_tokens``;
* Responses API: ``input_tokens``, ``output_tokens``,
  ``input_tokens_details.cached_tokens``.

Cached tokens are a *subset* of input tokens, so they are stored separately and
never added to the input total a second time. A missing number stays ``None``
(shown as ``unknown``); a response that has only some of the numbers is marked
``partial``. Local estimates (characters / 4) are kept in a separate field and
never mixed with API numbers.
"""

from __future__ import annotations

from typing import Any


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def normalize(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"input_tokens": None, "output_tokens": None, "cached_tokens": None,
                "status": "unknown"}
    inp = _int(raw.get("input_tokens", raw.get("prompt_tokens")))
    out = _int(raw.get("output_tokens", raw.get("completion_tokens")))
    details = raw.get("input_tokens_details") or raw.get("prompt_tokens_details") or {}
    cached = _int(details.get("cached_tokens")) if isinstance(details, dict) else None
    if inp is not None and out is not None:
        status = "complete"
    elif inp is None and out is None:
        status = "unknown"
    else:
        status = "partial"
    return {"input_tokens": inp, "output_tokens": out, "cached_tokens": cached, "status": status}


def empty_total() -> dict[str, Any]:
    return {"requests": 0, "requests_complete": 0, "requests_partial": 0, "requests_unknown": 0,
            "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "estimated_input_tokens": 0}


def add(total: dict[str, Any], usage: dict[str, Any], estimate: int | None = None) -> None:
    total["requests"] += 1
    total["requests_" + usage["status"]] += 1
    for key in ("input_tokens", "output_tokens", "cached_tokens"):
        if usage.get(key) is not None:
            total[key] += usage[key]
    if estimate:
        total["estimated_input_tokens"] += estimate


def completeness(total: dict[str, Any]) -> str:
    """complete: every request had full usage; unknown: none had any; else partial."""
    if total["requests"] == 0:
        return "unknown"
    if total["requests_complete"] == total["requests"]:
        return "complete"
    if total["requests_unknown"] == total["requests"]:
        return "unknown"
    return "partial"


def show(total: dict[str, Any], key: str) -> str:
    """Human value: number, number + '(неполно)' or 'unknown'."""
    state = completeness(total)
    if state == "unknown":
        return "unknown"
    value = str(total[key])
    return value if state == "complete" else value + " (неполно)"


def estimate_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    """Rough local estimate (chars/4). Stored separately from API usage."""
    size = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            size += len(content)
    size += sum(len(str(tool)) for tool in tools)
    return size // 4
