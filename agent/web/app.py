"""Local web UI over the same AgentService that the CLI uses.

    python3 -m agent ui          # http://127.0.0.1:8765

Long operations (agent runs, evals, update evals) run in background threads;
the page follows events through Server-Sent Events. The UI can only answer
what the runtime asks (approve/reject); it cannot bypass policy. The API key is
never accepted or returned: it stays in .env.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

from .. import config as cfg
from ..doctor import diagnose
from ..events import read_events, redact
from ..service import AgentService, ServiceError
from ..skills import load_skill_dir

STATIC = Path(__file__).resolve().parent / "static"


class Jobs:
    """Background jobs (runs, evals, update evals) with a log for the UI."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, title: str, target: Callable[[Callable[[str], None]], Any]) -> str:
        ident = "job_" + uuid.uuid4().hex[:8]
        job = {"id": ident, "kind": kind, "title": title, "status": "running", "log": [], "result": None,
               "error": None}
        with self.lock:
            self.items[ident] = job

        def say(text: str) -> None:
            job["log"].append(text)
            job["log"] = job["log"][-400:]

        def run() -> None:
            try:
                job["result"] = target(say)
                job["status"] = "done"
            except Exception as exc:
                job["status"] = "error"
                job["error"] = f"{type(exc).__name__}: {exc}"
                say(traceback.format_exc()[-2000:])

        threading.Thread(target=run, daemon=True, name=ident).start()
        return ident

    def list(self) -> list[dict[str, Any]]:
        with self.lock:
            return [{k: v for k, v in j.items() if k != "log"} | {"log_tail": j["log"][-5:]}
                    for j in reversed(list(self.items.values()))]


def _public_state(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if state is None:
        return None
    pending = None
    if state.get("pending") and state["phase"] in {"waiting_action_approval", "uncertain"}:
        call = state["calls"][state["pending"][0]]
        pending = {"tool_call_id": call["id"], "name": call["name"], "args": call["args"]}
    return redact({"id": state["id"], "phase": state["phase"], "request": state.get("request"),
                   "final": state.get("final"), "error": state.get("error"), "mode": state.get("mode"),
                   "plan": state.get("plan") if state["phase"] == "waiting_plan_approval" else None,
                   "pending": pending, "usage": state.get("usage"), "used": state.get("used"),
                   "skill_versions": state.get("skill_versions")})


def create_app(root: Path, *, service_factory: Callable[[], AgentService] | None = None,
               background_market: bool = True) -> FastAPI:
    app = FastAPI(title="HW2 study-tracker agent")
    holder: dict[str, AgentService] = {}
    factory = service_factory or (lambda: AgentService(root))
    jobs = Jobs()
    busy: dict[str, bool] = {}

    def svc() -> AgentService:
        if "s" not in holder:
            holder["s"] = factory()
        return holder["s"]

    def reload_service() -> None:
        old = holder.pop("s", None)
        if old is not None:
            old.close()

    def run_in_background(sid: str, title: str, fn: Callable[[], Any]) -> str:
        if busy.get(sid):
            raise HTTPException(409, "в этой сессии уже выполняется действие")
        busy[sid] = True

        def target(say: Callable[[str], None]) -> Any:
            try:
                state = fn()
                return _public_state(state)
            except ServiceError as exc:
                svc().events_path(sid)
                raise RuntimeError(str(exc)) from exc
            finally:
                busy[sid] = False
        return jobs.start("run", title, target)

    # ------------------------------------------------------------- pages
    @app.get("/", response_class=HTMLResponse)
    def index() -> Any:
        return FileResponse(STATIC / "index.html")

    # ---------------------------------------------------------- sessions
    @app.get("/api/sessions")
    def sessions() -> Any:
        return svc().list_sessions()

    @app.post("/api/sessions")
    def new_session(body: dict = Body(default={})) -> Any:
        mode = body.get("mode") or svc().config["mode"]
        if mode not in {"safe", "auto"}:
            raise HTTPException(400, "mode must be safe or auto")
        return {"id": svc().create_session(mode=mode)}

    @app.get("/api/sessions/{sid}")
    def session(sid: str) -> Any:
        try:
            info = svc().session_info(sid)
        except ServiceError as exc:
            raise HTTPException(404, str(exc)) from exc
        info["state"] = _public_state(info.get("state"))
        info["busy"] = busy.get(sid, False)
        return redact(info)

    @app.post("/api/sessions/{sid}/messages")
    def send(sid: str, body: dict = Body(...)) -> Any:
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "empty message")
        mode = body.get("mode")
        plan = bool(body.get("plan"))
        svc()._session(sid)
        return {"job": run_in_background(sid, f"run: {text[:40]}",
                                         lambda: svc().send(sid, text, mode=mode, plan=plan))}

    @app.post("/api/sessions/{sid}/decision")
    def decision(sid: str, body: dict = Body(...)) -> Any:
        approved = bool(body.get("approved"))
        reason = str(body.get("reason", ""))
        kind = body.get("kind", "action")
        if kind == "plan":
            if body.get("revise"):
                fn = lambda: svc().revise_plan(sid, str(body["revise"]))  # noqa: E731
            else:
                fn = lambda: svc().plan_decision(sid, approved)  # noqa: E731
        elif kind == "uncertain":
            fn = lambda: svc().resolve(sid, str(body.get("decision", "fail")))  # noqa: E731
        else:
            fn = lambda: svc().decide(sid, approved, reason)  # noqa: E731
        return {"job": run_in_background(sid, f"decision: {kind}", fn)}

    @app.get("/api/sessions/{sid}/events")
    def events(sid: str, after: int = 0) -> Any:
        items = svc().events(sid)
        return {"events": items[after:], "next": len(items)}

    @app.get("/api/sessions/{sid}/stream")
    async def stream(sid: str, after: int = 0) -> Any:
        path = svc().events_path(sid)

        async def generate() -> Any:
            count = after
            idle = 0
            while idle < 3600:
                items = read_events(path)
                if len(items) > count:
                    for item in items[count:]:
                        yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                    count = len(items)
                    idle = 0
                else:
                    idle += 1
                    if idle % 30 == 0:
                        yield ": keep-alive\n\n"
                await asyncio.sleep(0.4)
        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.get("/api/sessions/{sid}/stats")
    def stats(sid: str) -> Any:
        return svc().stats(sid)

    @app.get("/api/sessions/{sid}/doctor")
    def doctor(sid: str) -> Any:
        return svc().doctor(sid)

    # -------------------------------------------------------------- jobs
    @app.get("/api/jobs")
    def list_jobs() -> Any:
        return jobs.list()

    @app.get("/api/jobs/{ident}")
    def job(ident: str) -> Any:
        item = jobs.items.get(ident)
        if item is None:
            raise HTTPException(404, "unknown job")
        return item

    # ------------------------------------------------------------ skills
    @app.get("/api/skills")
    def skills() -> Any:
        service = svc()
        found, errors = service.catalog.discover(include_disabled=True)
        switches = service.catalog.switches()
        installed = service.market.installed()
        return {"skills": [{**s.summary(), "enabled": switches.get(s.name, True),
                            "installed": installed.get(s.name), "versions": service.market.versions(s.name),
                            "body": s.body} for s in found],
                "errors": errors, "directory": str(service.skills_dir)}

    @app.post("/api/skills/{name}/enabled")
    def skill_enabled(name: str, body: dict = Body(...)) -> Any:
        svc().catalog.set_enabled(name, bool(body.get("enabled")))
        return {"ok": True}

    @app.post("/api/skills/{name}/rollback")
    def skill_rollback(name: str) -> Any:
        try:
            return svc().market.rollback(name)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    # ------------------------------------------------------------ market
    @app.get("/api/market")
    def market() -> Any:
        service = svc()
        system = read_events(service.system_log.path)
        news = [e for e in system if e["type"] in {"market_new_skill", "skill_update_found", "market_error",
                                                   "skill_installed", "update_candidate_created",
                                                   "update_decision", "skill_rolled_back", "market_checked"}]
        return {"sources": service.config["market"]["sources"], "enabled": service.config["market"]["enabled"],
                "catalog": service.market.catalog(), "seen": service.market._seen(),
                "candidates": service.market.candidates(), "events": news[-60:]}

    @app.post("/api/market/check")
    def market_check() -> Any:
        return svc().market_check(forced=True)

    @app.get("/api/market/search")
    def market_search(q: str = "") -> Any:
        if not q.strip():
            raise HTTPException(400, "empty query")
        return {"results": svc().market.search(q.strip()[:200])}

    @app.post("/api/market/install")
    def market_install(body: dict = Body(...)) -> Any:
        try:
            return svc().market.install(str(body.get("name")), source_id=body.get("source") or None,
                                        reason="web ui")
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/market/sources/{source_id}")
    def market_source(source_id: str, body: dict = Body(...)) -> Any:
        config = cfg.load(root)
        for source in config["market"]["sources"]:
            if source["id"] == source_id:
                for key in ("check_enabled", "auto_update", "check_on_start"):
                    if key in body:
                        source[key] = bool(body[key])
                if "check_interval_minutes" in body:
                    source["check_interval_minutes"] = max(1.0, float(body["check_interval_minutes"]))
                break
        else:
            raise HTTPException(404, "unknown source")
        cfg.save(root, config)
        reload_service()
        return {"ok": True}

    # ---------------------------------------------------------------- mcp
    @app.get("/api/mcp")
    def mcp() -> Any:
        service = svc()
        data = json.loads(service.mcp_file.read_text(encoding="utf-8")) if service.mcp_file.is_file() else {"servers": {}}
        try:
            probe = service.mcp_status()
        except Exception as exc:
            probe = {"status": {}, "tools": {}, "error": str(exc)}
        return redact({"config": data, "status": probe["status"],
                       "tools": {k: {kk: vv for kk, vv in v.items()} for k, v in probe["tools"].items()}})

    @app.put("/api/mcp/{name}")
    def mcp_put(name: str, body: dict = Body(...)) -> Any:
        if not re.match(r"^[A-Za-z0-9_-]{1,24}$", name):
            raise HTTPException(400, "invalid server name")
        if not isinstance(body.get("command"), str) or not body["command"]:
            raise HTTPException(400, "command is required")
        if not isinstance(body.get("args", []), list):
            raise HTTPException(400, "args must be a list")
        clean = {k: body[k] for k in ("enabled", "command", "args", "cwd", "env", "env_allow", "timeout_seconds",
                                      "connect_timeout_seconds", "tools", "side_effect_tools") if k in body}
        for value in json.dumps(clean.get("env", {})).split('"'):
            if value.startswith("sk-"):
                raise HTTPException(400, "secrets must not be stored in mcp.json")
        path = svc().mcp_file
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"servers": {}}
        data.setdefault("servers", {})[name] = {**data["servers"].get(name, {}), **clean}
        cfg.write_json(path, data)
        reload_service()
        return {"ok": True}

    @app.post("/api/mcp/{name}/enabled")
    def mcp_enabled(name: str, body: dict = Body(...)) -> Any:
        path = svc().mcp_file
        data = json.loads(path.read_text(encoding="utf-8"))
        if name not in data.get("servers", {}):
            raise HTTPException(404, "unknown server")
        data["servers"][name]["enabled"] = bool(body.get("enabled"))
        cfg.write_json(path, data)
        reload_service()
        return {"ok": True}

    # ------------------------------------------------------------ updates
    @app.get("/api/updates")
    def updates() -> Any:
        from ..updates import UpdateManager
        service = svc()
        return {"candidates": service.market.candidates(), "history": UpdateManager(service).history(),
                "policy": service.config.get("update_policy")}

    @app.post("/api/updates/evaluate")
    def updates_evaluate(body: dict = Body(...)) -> Any:
        from ..updates import UpdateManager
        name, version = str(body.get("name")), str(body.get("version"))
        trials = int(body["trials"]) if body.get("trials") else None
        cases = body.get("cases") or None

        def target(say: Callable[[str], None]) -> Any:
            return UpdateManager(svc()).evaluate(name, version, trials=trials, cases=cases, progress=say)
        return {"job": jobs.start("update-eval", f"update eval {name} {version}", target)}

    @app.post("/api/updates/manual")
    def updates_manual(body: dict = Body(...)) -> Any:
        from ..updates import UpdateManager
        return UpdateManager(svc()).manual(str(body["name"]), str(body["version"]),
                                           accept=bool(body.get("accept")))

    # -------------------------------------------------------------- evals
    results_dir = root / "evals" / "results"

    @app.get("/api/evals")
    def evals_list() -> Any:
        out = []
        if results_dir.is_dir():
            for directory in sorted(results_dir.iterdir(), reverse=True):
                summary = directory / "summary.json"
                config_file = directory / "config.json"
                if config_file.is_file():
                    out.append({"name": directory.name,
                                "config": json.loads(config_file.read_text(encoding="utf-8")),
                                "totals": json.loads(summary.read_text(encoding="utf-8"))["totals"]
                                if summary.is_file() else None})
        updates_root = svc().state_dir / "updates"
        for decision in sorted(updates_root.glob("*/decision.json")) if updates_root.is_dir() else []:
            out.append({"name": "update:" + decision.parent.name,
                        "config": json.loads(decision.read_text(encoding="utf-8")), "totals": None})
        return out

    def _eval_dir(name: str) -> Path:
        if name.startswith("update:"):
            path = (svc().state_dir / "updates" / name[7:] / "eval").resolve()
            base = (svc().state_dir / "updates").resolve()
        else:
            path = (results_dir / name).resolve()
            base = results_dir.resolve()
        if base not in path.parents or not path.is_dir():
            raise HTTPException(404, "unknown eval")
        return path

    @app.get("/api/evals/{name}")
    def eval_detail(name: str) -> Any:
        from evals.runner import read_rows
        path = _eval_dir(name)
        return {"rows": read_rows(path / "results.jsonl"),
                "summary": json.loads((path / "summary.json").read_text(encoding="utf-8"))
                if (path / "summary.json").is_file() else None,
                "markdown": (path / "summary.md").read_text(encoding="utf-8")
                if (path / "summary.md").is_file() else ""}

    @app.get("/api/evals/{name}/events")
    def eval_events(name: str, path: str) -> Any:
        base = _eval_dir(name)
        target = (base / path).resolve()
        if base not in target.parents or target.name != "events.jsonl":
            raise HTTPException(400, "path must point to a trial journal")
        return read_events(target)

    @app.post("/api/evals/run")
    def eval_run(body: dict = Body(default={})) -> Any:
        from evals.ab import run_ab
        cases = body.get("cases") or None
        trials = int(body["trials"]) if body.get("trials") else None

        def target(say: Callable[[str], None]) -> Any:
            result = run_ab(cases=cases, trials=trials, progress=say)
            return {"dir": result.out_dir.name, "totals": result.summary["totals"]}
        return {"job": jobs.start("eval", "A/B eval", target)}

    # ----------------------------------------------------------- settings
    @app.get("/api/settings")
    def settings() -> Any:
        from ..model import read_project_env
        env = {**{k: v for k, v in os.environ.items() if k.startswith("OPENAI_")}, **read_project_env(root)}
        return {"agent": cfg.load(root),
                "model": {"base_url": env.get("OPENAI_BASE_URL"), "model": env.get("OPENAI_MODEL"),
                          "reasoning_effort": env.get("OPENAI_REASONING_EFFORT"),
                          "api_key": "set in .env" if env.get("OPENAI_API_KEY") else "not set"},
                "policy": json.loads(svc().policy_file.read_text(encoding="utf-8"))}

    @app.put("/api/settings")
    def settings_put(body: dict = Body(...)) -> Any:
        try:
            cfg.save(root, body)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        reload_service()
        return {"ok": True}

    @app.get("/api/system/events")
    def system_events() -> Any:
        return read_events(svc().system_log.path)[-200:]

    @app.exception_handler(ServiceError)
    def service_error(_: Any, exc: ServiceError) -> Any:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    if background_market:
        def market_timer() -> None:
            import time
            time.sleep(2)
            try:
                svc().market_check(forced=False)  # check_on_start
            except Exception:
                pass
            while True:
                time.sleep(60)
                try:
                    svc().market_maybe_check()
                except Exception:
                    pass
        threading.Thread(target=market_timer, daemon=True, name="market-timer").start()
    app.state.service = svc
    app.state.jobs = jobs
    return app


def serve(root: Path, *, host: str | None = None, port: int | None = None) -> None:
    import uvicorn
    config = cfg.load(root)
    host = host or config["ui"]["host"]
    port = port or int(config["ui"]["port"])
    print(f"UI: http://{host}:{port}  (Ctrl+C — остановить)")
    uvicorn.run(create_app(root), host=host, port=port, log_level="warning")
