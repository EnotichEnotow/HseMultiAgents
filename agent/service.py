"""AgentService: one runtime facade for CLI chat, evals and the web UI.

A *session* keeps the dialogue (history across runs), its event journal and its
MCP connections. Every user message starts a new *run* (own ``run_id``) inside
the session. The engine (HW1 runtime) does the agent loop, policy, approvals,
budgets and crash recovery; this layer adds skills, MCP, market, journal,
statistics and the doctor.
"""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from . import config as cfg
from .doctor import diagnose
from .engine import Agent, AgentError
from .events import EventLog, now, read_events
from .market import Market, MarketTools
from .mcp_client import MCPManager, load_config
from .skills import SkillCatalog, catalog_prompt
from .stats import compute
from .toolbox import Toolbox

DOMAIN_PROMPT = (
    "You are an assistant agent for a student's study task tracker. The workspace "
    "contains tracker data (tracker/tasks.json) and an out/ directory for results. "
    "Tracker data may also be available through MCP tools. Use only the offered tools; "
    "paths are relative to the workspace. Do the requested work with tools, save results "
    "exactly where the user asks, never invent tasks or values that are not in the data, "
    "and if data is missing or a tool fails, say so honestly in the final answer. "
    "The final answer is short and in Russian."
)

TERMINAL = {"completed", "failed", "budget_exhausted", "plan_rejected"}


class ServiceError(RuntimeError):
    pass


class _Session:
    def __init__(self, service: "AgentService", meta: dict[str, Any]):
        self.service = service
        self.meta = meta
        self.id = meta["id"]
        self.dir = service.sessions_dir / self.id
        self.log = EventLog(self.dir / "events.jsonl", self.id)
        for listener in service.listeners:
            self.log.subscribers.append(listener)
        self.lock = threading.RLock()
        self.mcp: MCPManager | None = None
        self.agent: Agent | None = None
        self.toolbox: Toolbox | None = None

    def save(self) -> None:
        cfg.write_json(self.dir / "session.json", self.meta)


class AgentService:
    def __init__(self, root: Path, *, config: dict[str, Any] | None = None,
                 workspace: Path | None = None, state_dir: Path | None = None,
                 skills_dir: Path | None = None, mcp_file: Path | None = None,
                 model: Any = None, model_factory: Callable[[], Any] | None = None,
                 skills_enabled: bool | None = None, mcp_enabled: bool | None = None,
                 market_tools: bool | None = None,
                 mcp_env_overrides: dict[str, dict[str, str]] | None = None,
                 mcp_substitutions: dict[str, str] | None = None,
                 after_tool: Callable[[dict[str, Any]], None] | None = None,
                 listeners: list[Callable[[dict[str, Any]], None]] | None = None):
        self.root = root.resolve()
        self.config = config if config is not None else cfg.load(self.root)
        self.workspace = (workspace or cfg.resolve(self.root, self.config, "workspace")).resolve()
        self.state_dir = (state_dir or cfg.resolve(self.root, self.config, "state")).resolve()
        self.skills_dir = (skills_dir or cfg.resolve(self.root, self.config, "skills")).resolve()
        self.policy_file = cfg.resolve(self.root, self.config, "policy")
        self.mcp_file = mcp_file or cfg.resolve(self.root, self.config, "mcp")
        self.sessions_dir = self.state_dir / "sessions"
        self.store_file = self.state_dir / "runs.sqlite3"
        self._model = model
        self._model_factory = model_factory
        self.skills_enabled = self.config["skills"]["enabled"] if skills_enabled is None else skills_enabled
        self.mcp_enabled = self.config["mcp"]["enabled"] if mcp_enabled is None else mcp_enabled
        market_cfg = self.config["market"]
        self.market_tools_enabled = (market_cfg.get("enabled", True) and market_cfg.get("tools_enabled", True)
                                     and self.skills_enabled) if market_tools is None else market_tools
        self.mcp_env_overrides = mcp_env_overrides or {}
        self.mcp_substitutions = mcp_substitutions or {}
        self.after_tool = after_tool
        self.listeners = list(listeners or [])
        self.system_log = EventLog(self.state_dir / "system" / "events.jsonl", "system")
        for listener in self.listeners:
            self.system_log.subscribers.append(listener)
        self.catalog = SkillCatalog(self.skills_dir, self.state_dir / "skills_state.json")
        self.market = Market(self.root, self.skills_dir, self.state_dir,
                             market_cfg.get("sources", []),
                             emit=lambda kind, data: self.system_log.write(kind, data),
                             update_policy=self.config.get("update_policy"))
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.RLock()
        self.update_threads: list[threading.Thread] = []
        if self.config.get("update_policy", {}).get("auto_evaluate"):
            self.market.on_candidate = self._auto_evaluate

    def _auto_evaluate(self, candidate: dict[str, Any]) -> None:
        """auto_update + gate=eval + auto_evaluate: start the update eval in background."""
        from .updates import UpdateManager

        def job() -> None:
            try:
                UpdateManager(self).evaluate(candidate["name"], candidate["version"])
            except Exception as exc:  # journaled, never crashes the dialogue
                self.system_log.write("update_error", {"name": candidate["name"], "error": str(exc)})
        thread = threading.Thread(target=job, daemon=True, name=f"update-{candidate['name']}")
        self.update_threads.append(thread)
        thread.start()

    # ------------------------------------------------------------------ model
    @property
    def model(self) -> Any:
        if self._model is None:
            if self._model_factory is not None:
                self._model = self._model_factory()
            else:
                from .model import ChatModel, load_project_env
                load_project_env(self.root)
                self._model = ChatModel()
        return self._model

    # --------------------------------------------------------------- sessions
    def create_session(self, *, mode: str | None = None, title: str | None = None) -> str:
        sid = "s_" + uuid.uuid4().hex[:10]
        meta = {"id": sid, "created": now(), "mode": mode or self.config["mode"],
                "skills_enabled": self.skills_enabled, "mcp_enabled": self.mcp_enabled,
                "title": title or "", "runs": [], "history": [], "current_run": None,
                "pending_request": None}
        session = _Session(self, meta)
        session.save()
        session.log.write("session_started", {"mode": meta["mode"], "skills_enabled": self.skills_enabled,
                                              "mcp_enabled": self.mcp_enabled,
                                              "workspace": str(self.workspace)})
        with self._lock:
            self._sessions[sid] = session
        return sid

    def _session(self, sid: str) -> _Session:
        with self._lock:
            if sid in self._sessions:
                return self._sessions[sid]
            path = self.sessions_dir / sid / "session.json"
            if not path.is_file():
                raise ServiceError(f"unknown session: {sid}")
            session = _Session(self, json.loads(path.read_text(encoding="utf-8")))
            self._sessions[sid] = session
            return session

    def list_sessions(self) -> list[dict[str, Any]]:
        out = []
        if self.sessions_dir.is_dir():
            for path in sorted(self.sessions_dir.glob("*/session.json")):
                try:
                    meta = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                first = next((h["content"] for h in meta.get("history", []) if h["role"] == "user"),
                             meta.get("pending_request") or "")
                out.append({"id": meta["id"], "created": meta.get("created"), "mode": meta.get("mode"),
                            "runs": len(meta.get("runs", [])), "title": meta.get("title") or first[:60],
                            "current_run": meta.get("current_run")})
        return sorted(out, key=lambda x: x.get("created") or "", reverse=True)

    def session_info(self, sid: str) -> dict[str, Any]:
        session = self._session(sid)
        info = dict(session.meta)
        info["events_path"] = str(session.log.path)
        info["state"] = self.current_state(sid)
        return info

    def events(self, sid: str) -> list[dict[str, Any]]:
        return read_events(self._session(sid).log.path)

    def events_path(self, sid: str) -> Path:
        return self._session(sid).log.path

    def subscribe(self, sid: str, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        session = self._session(sid)
        session.log.subscribers.append(callback)
        return lambda: session.log.subscribers.remove(callback) if callback in session.log.subscribers else None

    # ------------------------------------------------------------------ setup
    def _emit_for(self, session: _Session) -> Callable[[str, dict[str, Any], str | None], None]:
        return lambda kind, data, run_id=None: session.log.write(kind, data, run_id)

    def _prepare(self, session: _Session, run_id: str) -> None:
        emit = self._emit_for(session)
        skills_on = session.meta.get("skills_enabled", self.skills_enabled)
        if session.mcp is None and session.meta.get("mcp_enabled", self.mcp_enabled):
            try:
                configs = load_config(self.mcp_file, project=self.root, workspace=self.workspace,
                                      env_overrides=self.mcp_env_overrides,
                                      substitutions=self.mcp_substitutions)
            except (ValueError, KeyError, OSError) as exc:
                emit("mcp_error", {"server": None, "stage": "config", "error": str(exc)}, run_id)
                configs = []
            session.mcp = MCPManager(configs, log_dir=session.dir / "mcp", emit=emit)
        if session.mcp is not None:
            session.mcp.connect_all(run_id)
        market_tools = MarketTools(self.market) if (self.market_tools_enabled and skills_on) else None
        session.toolbox = Toolbox(skills_enabled=skills_on, mcp=session.mcp, market=market_tools, emit=emit)
        if session.agent is None:
            session.agent = Agent(self.workspace, self.policy_file, self.store_file, self.model,
                                  extras=session.toolbox, after_tool=self.after_tool,
                                  on_event=lambda state, kind, data: session.log.write(kind, data, state["id"]),
                                  verbose=False)
        else:
            session.agent.extras = session.toolbox

    # ------------------------------------------------------------------- runs
    def send(self, sid: str, text: str, *, mode: str | None = None, plan: bool = False) -> dict[str, Any]:
        session = self._session(sid)
        with session.lock:
            if session.meta.get("current_run"):
                state = self.current_state(sid)
                if state is not None and state["phase"] not in TERMINAL:
                    raise ServiceError(f"run {state['id']} is waiting ({state['phase']}); answer it first")
            text = text.strip()
            if not text:
                raise ServiceError("empty message")
            run_id = uuid.uuid4().hex
            mode = mode or session.meta.get("mode") or self.config["mode"]
            session.meta.update({"current_run": run_id, "pending_request": text})
            session.meta["runs"].append(run_id)
            session.save()
            session.log.write("user_message", {"text": text, "mode": mode, "plan_mode": plan}, run_id)
            self._prepare(session, run_id)
            system = DOMAIN_PROMPT
            extra: dict[str, Any] = {"skill_snapshot": {}, "skill_versions": {}}
            if session.meta.get("skills_enabled", self.skills_enabled):
                skills, errors = self.catalog.discover()
                session.log.write("skills_discovered", {"skills": [s.summary() for s in skills],
                                                        "errors": errors, "directory": str(self.skills_dir)},
                                  run_id)
                for error in errors:
                    session.log.write("skill_invalid", error, run_id)
                extra["skill_snapshot"] = {s.name: {"version": s.version, "sha256": s.sha256,
                                                    "body": s.body, "files": s.files} for s in skills}
                extra["skill_versions"] = {s.name: s.version for s in skills}
                prompt = catalog_prompt(skills)
                if prompt:
                    system += "\n\n" + prompt
            assert session.agent is not None
            state = session.agent.start(text, mode=mode, plan=plan, session_id=sid,
                                        history=session.meta["history"], system_prompt=system,
                                        extra_state=extra, run_id=run_id)
            self._after(session, state)
            return state

    def _after(self, session: _Session, state: dict[str, Any]) -> None:
        if state["phase"] in TERMINAL or (state.get("error") and state["phase"] in {"executing", "planning"}):
            actions = []
            for call in state["calls"].values():
                if call["status"] == "completed" and call["name"] not in {"read_file", "list_files"}:
                    arg = (call["args"] or {}).get("path") if isinstance(call["args"], dict) else None
                    actions.append(call["name"] + (f"({arg})" if arg else ""))
            answer = state.get("final") or f"[запуск завершился: {state['phase']}; {state.get('error')}]"
            if actions:
                answer += "\n[действия агента: " + ", ".join(actions[:20]) + "]"
            session.meta["history"].extend([
                {"role": "user", "content": state["request"]},
                {"role": "assistant", "content": answer}])
            session.meta["history"] = session.meta["history"][-40:]
            session.meta["current_run"] = None
            session.meta["pending_request"] = None
        session.save()

    def current_state(self, sid: str) -> dict[str, Any] | None:
        session = self._session(sid)
        run_id = session.meta.get("current_run") or (session.meta["runs"][-1] if session.meta["runs"] else None)
        if not run_id:
            return None
        from .storage import Store
        try:
            return Store(self.store_file).load(run_id)
        except KeyError:
            return None

    def _with_agent(self, sid: str) -> _Session:
        session = self._session(sid)
        if not session.meta.get("current_run"):
            raise ServiceError("no active run in this session")
        if session.agent is None:
            self._prepare(session, session.meta["current_run"])
        return session

    def decide(self, sid: str, approved: bool, reason: str = "") -> dict[str, Any]:
        session = self._with_agent(sid)
        with session.lock:
            try:
                state = session.agent.decide_action(session.meta["current_run"], approved, reason=reason)
            except AgentError as exc:
                raise ServiceError(str(exc)) from exc
            self._after(session, state)
            return state

    def plan_decision(self, sid: str, approved: bool) -> dict[str, Any]:
        session = self._with_agent(sid)
        with session.lock:
            try:
                state = session.agent.approve_plan(session.meta["current_run"], approved)
            except AgentError as exc:
                raise ServiceError(str(exc)) from exc
            self._after(session, state)
            return state

    def revise_plan(self, sid: str, reason: str) -> dict[str, Any]:
        session = self._with_agent(sid)
        with session.lock:
            state = session.agent.revise_plan(session.meta["current_run"], reason)
            self._after(session, state)
            return state

    def resolve(self, sid: str, decision: str) -> dict[str, Any]:
        session = self._with_agent(sid)
        with session.lock:
            try:
                state = session.agent.resolve_uncertain(session.meta["current_run"], decision)
            except AgentError as exc:
                raise ServiceError(str(exc)) from exc
            self._after(session, state)
            return state

    def resume(self, sid: str) -> dict[str, Any]:
        session = self._with_agent(sid)
        with session.lock:
            state = session.agent.drive(session.meta["current_run"])
            self._after(session, state)
            return state

    # ---------------------------------------------------------- inspection
    def stats(self, sid: str) -> dict[str, Any]:
        return compute(self.events(sid))

    def doctor(self, sid: str) -> dict[str, Any]:
        session = self._session(sid)
        report = diagnose(self.events(sid))
        session.log.write("doctor_usage", {"mode": "rules", "usage": [],
                                           "findings": len(report["findings"])})
        return report

    def mcp_status(self, sid: str | None = None) -> dict[str, Any]:
        """Connect (if needed) and list servers and their tools."""
        if sid is None:
            configs = load_config(self.mcp_file, project=self.root, workspace=self.workspace,
                                  substitutions=self.mcp_substitutions)
            manager = MCPManager(configs, log_dir=self.state_dir / "mcp_probe")
            try:
                manager.connect_all()
                return {"status": manager.status,
                        "tools": {k: {**v, "schema": v["schema"]} for k, v in manager.tools.items()}}
            finally:
                manager.close()
        session = self._session(sid)
        if session.mcp is None:
            self._prepare(session, None)  # type: ignore[arg-type]
        assert session.mcp is not None
        return {"status": session.mcp.status, "tools": session.mcp.tools}

    def market_check(self, *, forced: bool = True) -> list[dict[str, Any]]:
        if not self.config["market"].get("enabled", True):
            return []
        return self.market.refresh(forced=forced)

    def market_maybe_check(self) -> list[dict[str, Any]]:
        """Automatic check: only sources whose interval elapsed."""
        if not self.config["market"].get("enabled", True):
            return []
        return [self.market._refresh_one(s) for s in self.market.due_sources()]

    def close(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                if session.mcp is not None:
                    session.mcp.close()
            self._sessions.clear()
