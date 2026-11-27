"""agent.json: paths and feature switches shared by CLI, evals and web UI.

Secrets are never stored here: the endpoint, key and model come from ``.env``.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "mode": "safe",
    "paths": {"workspace": "workspace", "policy": "policy.json", "mcp": "mcp.json",
              "skills": "skills", "state": ".agent_state", "evals": "evals"},
    "skills": {"enabled": True},
    "mcp": {"enabled": True},
    "market": {"enabled": True, "tools_enabled": True, "sources": []},
    "update_policy": {"gate": "eval", "trials": 3, "cases": "all",
                      "max_token_growth": 0.25, "require_complete_usage": True,
                      "auto_evaluate": False},
    "evals": {"trials": 3, "cases": "all"},
    "ui": {"host": "127.0.0.1", "port": 8765},
}

EDITABLE_TOP = {"mode", "skills", "mcp", "market", "update_policy", "evals", "ui"}


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load(root: Path, filename: str = "agent.json") -> dict[str, Any]:
    path = root / filename
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return _merge(DEFAULTS, data)


def save(root: Path, data: dict[str, Any], filename: str = "agent.json") -> None:
    """Atomic write; only known top-level keys are kept (no secrets)."""
    current = load(root, filename)
    clean = {k: v for k, v in data.items() if k in EDITABLE_TOP or k == "paths"}
    merged = _merge(current, clean)
    if merged.get("mode") not in {"safe", "auto"}:
        raise ValueError("mode must be safe or auto")
    for value in json.dumps(merged).lower().split('"'):
        if value.startswith("sk-"):
            raise ValueError("secrets must stay in .env")
    write_json(root / filename, merged)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temp, path)


def resolve(root: Path, config: dict[str, Any], key: str) -> Path:
    raw = Path(config["paths"][key])
    return raw if raw.is_absolute() else (root / raw)
