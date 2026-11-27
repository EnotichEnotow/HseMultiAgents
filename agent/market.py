"""Skill market: catalog, search, restricted install, update detection.

A market source is a directory with ``index.json``::

    {"name": "study-market", "revision": "r2",
     "skills": [{"name": "...", "version": "1.1.0", "description": "...",
                 "path": "packages/<name>/<version>", "sha256": "<dir hash>"}]}

Install is done by the runtime only: copy package → verify sha256 and
``SKILL.md`` in a staging folder → atomic rename. Catalog strings are data;
nothing from the catalog is ever executed. A broken package or an unreachable
market never touches the installed working copy.

Layout of the skills directory::

    skills/<name>/                 active version (what the loader sees)
    skills/.versions/<name>/<v>/<name>/  every installed version (for rollback)
    skills/.candidates/<name>/<v>/ downloaded update waiting for its eval (level 9)
    skills/installed.json          name -> version, source, revision, sha256, history
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from .config import write_json
from .events import now
from .policy import PolicyError
from .skills import SkillError, dir_hash, load_skill_dir


class MarketError(RuntimeError):
    pass


def version_key(version: str) -> tuple[int, ...]:
    parts = []
    for item in str(version).split("."):
        digits = "".join(ch for ch in item if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


class Market:
    def __init__(self, root: Path, skills_dir: Path, state_dir: Path, sources: list[dict[str, Any]],
                 *, emit: Callable[[str, dict[str, Any]], None] | None = None,
                 update_policy: dict[str, Any] | None = None):
        self.root = root
        self.skills_dir = skills_dir
        self.state_dir = state_dir
        self.sources = sources
        self.emit = emit or (lambda kind, data: None)
        self.update_policy = update_policy or {"gate": "eval"}
        self.on_candidate: Callable[[dict[str, Any]], None] | None = None

    # ----------------------------------------------------------------- files
    @property
    def installed_file(self) -> Path:
        return self.skills_dir / "installed.json"

    @property
    def seen_file(self) -> Path:
        return self.state_dir / "market_seen.json"

    @property
    def decisions_file(self) -> Path:
        return self.state_dir / "updates" / "decisions.json"

    def installed(self) -> dict[str, dict[str, Any]]:
        if not self.installed_file.is_file():
            return {}
        return json.loads(self.installed_file.read_text(encoding="utf-8")).get("skills", {})

    def _save_installed(self, data: dict[str, dict[str, Any]]) -> None:
        write_json(self.installed_file, {"skills": data})

    def _seen(self) -> dict[str, Any]:
        if not self.seen_file.is_file():
            return {}
        return json.loads(self.seen_file.read_text(encoding="utf-8"))

    def decisions(self) -> dict[str, Any]:
        if not self.decisions_file.is_file():
            return {}
        return json.loads(self.decisions_file.read_text(encoding="utf-8"))

    def source(self, source_id: str | None = None) -> dict[str, Any]:
        for item in self.sources:
            if source_id is None or item["id"] == source_id:
                return item
        raise MarketError(f"unknown market source: {source_id}")

    def source_path(self, source: dict[str, Any]) -> Path:
        path = Path(source["path"])
        return path if path.is_absolute() else self.root / path

    # --------------------------------------------------------------- catalog
    def read_index(self, source: dict[str, Any]) -> dict[str, Any]:
        path = self.source_path(source) / "index.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise MarketError(f"market {source['id']} is unavailable: {path} not found") from exc
        except (OSError, ValueError) as exc:
            raise MarketError(f"market {source['id']} index is invalid: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("skills"), list):
            raise MarketError(f"market {source['id']} index has no skills list")
        clean = []
        for entry in data["skills"]:
            if not isinstance(entry, dict):
                continue
            if not all(isinstance(entry.get(k), str) and entry.get(k) for k in
                       ("name", "version", "description", "path", "sha256")):
                continue
            if Path(entry["path"]).is_absolute() or ".." in Path(entry["path"]).parts:
                continue  # catalog paths may not escape the market folder
            clean.append(entry)
        return {"name": data.get("name", source["id"]), "revision": str(data.get("revision", "")),
                "skills": clean}

    def latest(self, index: dict[str, Any]) -> dict[str, dict[str, Any]]:
        best: dict[str, dict[str, Any]] = {}
        for entry in index["skills"]:
            current = best.get(entry["name"])
            if current is None or version_key(entry["version"]) > version_key(current["version"]):
                best[entry["name"]] = entry
        return best

    def catalog(self) -> list[dict[str, Any]]:
        installed = self.installed()
        out = []
        for source in self.sources:
            try:
                index = self.read_index(source)
            except MarketError as exc:
                out.append({"source": source["id"], "error": str(exc)})
                continue
            for entry in self.latest(index).values():
                inst = installed.get(entry["name"])
                out.append({"source": source["id"], "name": entry["name"], "version": entry["version"],
                            "description": entry["description"],
                            "installed_version": inst["version"] if inst else None})
        return out

    def search(self, query: str) -> list[dict[str, Any]]:
        words = [w for w in query.lower().split() if len(w) > 2]
        found = []
        for item in self.catalog():
            if "error" in item or item["installed_version"]:
                continue
            text = (item["name"] + " " + item["description"]).lower()
            if not words or any(w[:5] in text for w in words):
                found.append({k: item[k] for k in ("source", "name", "version", "description")})
        return found

    # --------------------------------------------------------------- install
    def _stage(self, source: dict[str, Any], entry: dict[str, Any]) -> Path:
        """Copy a package into staging and verify it. Never touches active copies."""
        package = (self.source_path(source) / entry["path"]).resolve()
        base = self.source_path(source).resolve()
        if base not in package.parents or not package.is_dir():
            raise MarketError(f"package {entry['name']} {entry['version']} not found in market")
        staging = self.skills_dir / ".staging" / f"{entry['name']}-{entry['version']}-{uuid.uuid4().hex[:6]}"
        staging.parent.mkdir(parents=True, exist_ok=True)
        target = staging / entry["name"]
        shutil.copytree(package, target, symlinks=False)
        try:
            actual = dir_hash(target)
            if actual != entry["sha256"]:
                raise MarketError(f"package {entry['name']} {entry['version']}: sha256 mismatch "
                                  f"(catalog {entry['sha256'][:12]}, actual {actual[:12]})")
            try:
                skill = load_skill_dir(target)
            except SkillError as exc:
                raise MarketError(f"package {entry['name']} {entry['version']}: invalid SKILL.md: {exc}") from exc
            if skill.version != entry["version"]:
                raise MarketError(f"package {entry['name']}: SKILL.md version {skill.version} "
                                  f"!= catalog version {entry['version']}")
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return target

    def _store_version(self, staged: Path, name: str, version: str) -> Path:
        destination = self.skills_dir / ".versions" / name / version / name
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        staged.rename(destination)
        shutil.rmtree(staged.parent, ignore_errors=True)
        return destination

    def activate(self, name: str, version: str, *, source: str, revision: str, reason: str) -> dict[str, Any]:
        stored = self.skills_dir / ".versions" / name / version / name
        if not stored.is_dir():
            raise MarketError(f"version {version} of {name} is not stored locally")
        skill = load_skill_dir(stored)
        temp = self.skills_dir / f".{name}.swap-{uuid.uuid4().hex[:6]}"
        shutil.copytree(stored, temp)
        active = self.skills_dir / name
        old = self.skills_dir / f".{name}.old-{uuid.uuid4().hex[:6]}"
        if active.exists():
            active.rename(old)
        temp.rename(active)
        shutil.rmtree(old, ignore_errors=True)
        data = self.installed()
        previous = data.get(name, {})
        history = list(previous.get("history", []))
        history.append({"version": version, "time": now(), "reason": reason})
        data[name] = {"version": version, "source": source, "revision": revision,
                      "sha256": skill.sha256, "installed_at": now(), "history": history[-20:]}
        self._save_installed(data)
        return data[name]

    def install(self, name: str, *, source_id: str | None = None, version: str | None = None,
                reason: str = "install") -> dict[str, Any]:
        sources = [self.source(source_id)] if source_id else self.sources
        last_error = None
        for source in sources:
            try:
                index = self.read_index(source)
            except MarketError as exc:
                last_error = exc
                continue
            entries = [e for e in index["skills"] if e["name"] == name and
                       (version is None or e["version"] == version)]
            if not entries:
                continue
            entry = max(entries, key=lambda e: version_key(e["version"]))
            staged = self._stage(source, entry)
            self._store_version(staged, name, entry["version"])
            info = self.activate(name, entry["version"], source=source["id"],
                                 revision=index["revision"], reason=reason)
            self.emit("skill_installed", {"name": name, "version": entry["version"],
                                          "source": source["id"], "revision": index["revision"],
                                          "sha256": info["sha256"], "reason": reason})
            return info
        raise MarketError(str(last_error) if last_error else f"skill {name} not found in market")

    # ----------------------------------------------------------- candidates
    def candidate_dir(self, name: str, version: str) -> Path:
        return self.skills_dir / ".candidates" / name / version

    def candidates(self) -> list[dict[str, Any]]:
        base = self.skills_dir / ".candidates"
        out = []
        if base.is_dir():
            for name_dir in sorted(base.iterdir()):
                for ver_dir in sorted(name_dir.iterdir()) if name_dir.is_dir() else []:
                    meta = ver_dir / "candidate.json"
                    info = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
                    out.append({"name": name_dir.name, "version": ver_dir.name, **info})
        return out

    def create_candidate(self, source: dict[str, Any], entry: dict[str, Any], revision: str) -> dict[str, Any]:
        staged = self._stage(source, entry)
        destination = self.candidate_dir(entry["name"], entry["version"])
        if destination.exists():
            shutil.rmtree(destination)
        destination.mkdir(parents=True)
        staged.rename(destination / entry["name"])
        shutil.rmtree(staged.parent, ignore_errors=True)
        installed = self.installed().get(entry["name"], {})
        info = {"name": entry["name"], "version": entry["version"], "old_version": installed.get("version"),
                "source": source["id"], "revision": revision, "created_at": now(),
                "sha256": entry["sha256"], "status": "pending_eval"}
        write_json(destination / "candidate.json", info)
        self.emit("update_candidate_created", info)
        return info

    def candidate_skill_path(self, name: str, version: str) -> Path:
        return self.candidate_dir(name, version) / name

    # --------------------------------------------------------------- refresh
    def refresh(self, source_id: str | None = None, *, forced: bool = False) -> list[dict[str, Any]]:
        reports = []
        for source in ([self.source(source_id)] if source_id else self.sources):
            if not forced and not source.get("check_enabled", True):
                continue
            reports.append(self._refresh_one(source))
        return reports

    def _refresh_one(self, source: dict[str, Any]) -> dict[str, Any]:
        seen_all = self._seen()
        seen = seen_all.get(source["id"], {"revision": None, "known": {}, "notified": []})
        report: dict[str, Any] = {"source": source["id"], "time": now(), "old_revision": seen.get("revision"),
                                  "new_revision": None, "new_skills": [], "updates": [],
                                  "applied": [], "candidates": [], "errors": []}
        try:
            index = self.read_index(source)
        except MarketError as exc:
            report["errors"].append(str(exc))
            seen["last_check"] = report["time"]
            seen_all[source["id"]] = seen
            write_json(self.seen_file, seen_all)
            self.emit("market_error", {"source": source["id"], "error": str(exc)})
            self.emit("market_checked", report)
            return report
        report["new_revision"] = index["revision"]
        installed = self.installed()
        decisions = self.decisions()
        latest = self.latest(index)
        notified = set(seen.get("notified", []))
        for name, entry in latest.items():
            inst = installed.get(name)
            if inst is None:
                if name not in notified:
                    notified.add(name)
                    report["new_skills"].append({"name": name, "version": entry["version"],
                                                 "description": entry["description"]})
                    self.emit("market_new_skill", {"source": source["id"], "name": name,
                                                   "version": entry["version"],
                                                   "description": entry["description"]})
                continue
            if version_key(entry["version"]) <= version_key(inst["version"]):
                continue
            key = f"{name}@{entry['version']}"
            already = (self.candidate_dir(name, entry["version"]).exists() or key in decisions)
            if already:
                continue
            update = {"name": name, "old_version": inst["version"], "new_version": entry["version"]}
            report["updates"].append(update)
            self.emit("skill_update_found", {"source": source["id"], **update,
                                             "old_revision": inst.get("revision"),
                                             "new_revision": index["revision"]})
            if not source.get("auto_update", False):
                continue
            try:
                if self.update_policy.get("gate", "eval") == "validate":
                    staged = self._stage(source, entry)
                    self._store_version(staged, name, entry["version"])
                    self.activate(name, entry["version"], source=source["id"],
                                  revision=index["revision"], reason="auto-update")
                    record = dict(decisions)
                    record[key] = {"accepted": True, "reason": "gate=validate", "time": now()}
                    write_json(self.decisions_file, record)
                    decisions = record
                    report["applied"].append(update)
                    self.emit("skill_installed", {"name": name, "version": entry["version"],
                                                  "source": source["id"], "reason": "auto-update"})
                else:
                    candidate = self.create_candidate(source, entry, index["revision"])
                    report["candidates"].append(candidate)
                    if self.on_candidate is not None:
                        self.on_candidate(candidate)
            except (MarketError, OSError) as exc:
                report["errors"].append(str(exc))
                self.emit("market_error", {"source": source["id"], "name": name,
                                           "version": entry["version"], "error": str(exc)})
        seen.update({"revision": index["revision"], "last_check": report["time"],
                     "known": {n: e["version"] for n, e in latest.items()},
                     "notified": sorted(notified)})
        seen_all[source["id"]] = seen
        write_json(self.seen_file, seen_all)
        self.emit("market_checked", report)
        return report

    def due_sources(self) -> list[dict[str, Any]]:
        """Sources whose check interval elapsed (for the automatic timer)."""
        from datetime import datetime
        seen = self._seen()
        due = []
        for source in self.sources:
            if not source.get("check_enabled", True):
                continue
            minutes = float(source.get("check_interval_minutes", 30))
            last = seen.get(source["id"], {}).get("last_check")
            if last is None:
                due.append(source)
                continue
            age = (datetime.fromisoformat(now()) - datetime.fromisoformat(last)).total_seconds()
            if age >= minutes * 60:
                due.append(source)
        return due

    def versions(self, name: str) -> list[str]:
        base = self.skills_dir / ".versions" / name
        return sorted((p.name for p in base.iterdir() if p.is_dir()), key=version_key) if base.is_dir() else []

    def rollback(self, name: str) -> dict[str, Any]:
        info = self.installed().get(name)
        if info is None:
            raise MarketError(f"skill {name} is not installed")
        history = [h["version"] for h in info.get("history", [])]
        current = info["version"]
        previous = None
        for version in reversed(history[:-1]):
            if version != current and (self.skills_dir / ".versions" / name / version).is_dir():
                previous = version
                break
        if previous is None:
            raise MarketError(f"skill {name} has no previous version to roll back to")
        result = self.activate(name, previous, source=info.get("source", "local"),
                               revision=info.get("revision", ""), reason=f"rollback from {current}")
        self.emit("skill_rolled_back", {"name": name, "from": current, "to": previous})
        return result


class MarketTools:
    """market_search / market_install exposed to the model."""

    DEFS = [
        {"type": "function", "function": {
            "name": "market_search",
            "description": "Search the skill market for skills that are NOT installed yet. "
                           "Use when no installed skill fits the task.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                           "required": ["query"], "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "market_install",
            "description": "Install one skill from the market by exact name (runtime verifies "
                           "hash and SKILL.md). It becomes available from the NEXT run.",
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                           "required": ["name"], "additionalProperties": False}}},
    ]

    def __init__(self, market: Market):
        self.market = market

    def definitions(self, *, planning: bool) -> list[dict[str, Any]]:
        return [d for d in self.DEFS if not (planning and d["function"]["name"] == "market_install")]

    def has(self, name: str) -> bool:
        return name in {"market_search", "market_install"}

    def is_side_effect(self, name: str) -> bool:
        return name == "market_install"

    def check(self, name: str, args: Any, *, planning: bool) -> None:
        key = "query" if name == "market_search" else "name"
        if not isinstance(args, dict) or set(args) != {key} or not isinstance(args[key], str):
            raise ValueError(f"{name} requires exactly: {key} (string)")
        if planning and name == "market_install":
            raise PolicyError("Plan Mode permits reading tools only")

    def execute(self, name: str, args: dict[str, Any], *, run_id: str | None) -> Any:
        if name == "market_search":
            return {"results": self.market.search(args["query"])}
        try:
            info = self.market.install(args["name"], reason=f"agent run {run_id}")
        except MarketError as exc:
            raise ValueError(str(exc)) from exc
        return {"installed": args["name"], "version": info["version"], "sha256": info["sha256"],
                "note": "available from the next run"}
