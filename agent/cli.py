"""Console interface.

HW2 (study tracker):
  chat      interactive dialogue (default)       once      one non-interactive run (evals)
  sessions  list saved sessions                  stats     statistics of a session
  doctor    analyse a session                    events    print the event journal
  skills    list/enable/disable/versions/rollback
  market    check/list/search/install/status     mcp       connect servers and list tools
  updates   list/evaluate/history                ui        local web interface

HW1 commands (coding agent with Plan Mode) are kept unchanged:
  run, resume, status, approve-plan, reject-plan, revise-plan, approve, reject, resolve
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import config as cfg
from .engine import Agent, AgentError
from .events import short
from .model import ChatModel, load_project_env

ROOT = Path(__file__).resolve().parent.parent
DIM, RESET, BOLD = ("\033[2m", "\033[0m", "\033[1m") if sys.stdout.isatty() else ("", "", "")


def printer(event: dict[str, Any]) -> None:
    line = short(event)
    if line:
        print(f"{DIM}{line}{RESET}", flush=True)


def make_service(args: argparse.Namespace, **extra: Any):
    from .service import AgentService
    load_project_env(ROOT)
    kwargs: dict[str, Any] = {"listeners": [printer] if not getattr(args, "quiet", False) else []}
    if getattr(args, "no_skills", False):
        kwargs["skills_enabled"] = False
    if getattr(args, "workspace2", None):
        kwargs["workspace"] = Path(args.workspace2)
    if getattr(args, "state", None):
        kwargs["state_dir"] = Path(args.state)
    kwargs.update(extra)
    return AgentService(ROOT, **kwargs)


# --------------------------------------------------------------------- chat
def _ask(prompt: str) -> str:
    try:
        answer = input(prompt)
    except EOFError:
        return "/exit"
    if not sys.stdin.isatty():  # scripted demo: show what was "typed"
        print(answer, flush=True)
    return answer


def resolve_waiting(service: Any, sid: str, state: dict[str, Any], *, auto_answer: str | None = None) -> dict[str, Any]:
    """Approvals, plan decisions and uncertain actions inside the dialogue."""
    while True:
        phase = state["phase"]
        if phase == "waiting_action_approval":
            call = state["calls"][state["pending"][0]]
            print(f"{BOLD}Нужно подтверждение:{RESET} {call['name']} "
                  f"{json.dumps(call['args'], ensure_ascii=False)[:800]}")
            answer = auto_answer if auto_answer is not None else _ask("Разрешить? [y — да / иначе причина отказа]: ")
            if answer.strip().lower() in {"y", "yes", "д", "да"}:
                state = service.decide(sid, True)
            else:
                state = service.decide(sid, False, answer.strip() or "rejected by user")
        elif phase == "waiting_plan_approval":
            print(json.dumps(state["plan"], ensure_ascii=False, indent=2))
            answer = auto_answer if auto_answer is not None else _ask("Утвердить план? [y / n / r <замечание>]: ")
            if answer.strip().lower() in {"y", "yes", "да"}:
                state = service.plan_decision(sid, True)
            elif answer.strip().lower().startswith("r "):
                state = service.revise_plan(sid, answer.strip()[2:])
            else:
                state = service.plan_decision(sid, False)
        elif phase == "uncertain":
            call = state["calls"][state["pending"][0]]
            print(f"Неопределённый вызов после сбоя: {call['name']} {call['args']}")
            answer = _ask("Решение [retry / fail / abort]: ").strip()
            state = service.resolve(sid, answer if answer in {"retry", "fail", "abort"} else "fail")
        else:
            return state


def show_result(state: dict[str, Any]) -> None:
    if state.get("final"):
        print(f"{BOLD}агент>{RESET} {state['final']}")
    elif state.get("error"):
        print(f"{BOLD}агент> [ошибка]{RESET} {state['error']}")
    u = state.get("usage") or {}
    print(f"{DIM}[run {state['id'][:12]}: {state['phase']}; запросов к модели {u.get('requests', 0)}; "
          f"tokens in/out {u.get('input_tokens', 0) if u.get('requests_complete') else 'unknown'}/"
          f"{u.get('output_tokens', 0) if u.get('requests_complete') else 'unknown'}]{RESET}")


HELP = """Команды: /stats  /doctor  /skills  /mcp  /market  /updates  /rollback <скилл>
         /plan <запрос>  /mode safe|auto  /session  /help  /exit
Любой другой текст — задача агенту (контекст диалога сохраняется)."""


def chat(args: argparse.Namespace) -> None:
    from .doctor import render as render_doctor
    from .service import ServiceError
    from .stats import render as render_stats
    service = make_service(args)
    sid = args.session or service.create_session(mode=args.mode)
    if args.session and args.mode:
        service._session(sid).meta["mode"] = args.mode
    mode = service._session(sid).meta.get("mode")
    print(f"{BOLD}Агент учебного трекера (ДЗ 2){RESET}. session_id={sid}, режим={mode}, "
          f"скиллы={'вкл' if service.skills_enabled else 'выкл'}, MCP={'вкл' if service.mcp_enabled else 'выкл'}")
    print(HELP)
    if service.config["market"].get("enabled") and any(
            s.get("check_on_start") for s in service.config["market"].get("sources", [])):
        service.market_check(forced=False)
    try:
        while True:
            service.market_maybe_check()
            line = _ask(f"{BOLD}вы>{RESET} ").strip()
            if not line:
                continue
            try:
                if line in {"/exit", "/quit", "exit"}:
                    break
                if line == "/help":
                    print(HELP)
                elif line == "/stats":
                    print(render_stats(service.stats(sid)))
                elif line == "/doctor":
                    print(render_doctor(service.doctor(sid)))
                elif line == "/session":
                    print(json.dumps({k: v for k, v in service.session_info(sid).items() if k != "state"},
                                     ensure_ascii=False, indent=2)[:4000])
                elif line == "/skills":
                    print_skills(service)
                elif line == "/mcp":
                    print_mcp(service.mcp_status(sid))
                elif line == "/market":
                    for item in service.market.catalog():
                        print(item)
                elif line == "/updates":
                    print_updates(service)
                elif line.startswith("/rollback "):
                    info = service.market.rollback(line.split(maxsplit=1)[1].strip())
                    print(f"откат выполнен: активна версия {info['version']}")
                elif line.startswith("/mode "):
                    service._session(sid).meta["mode"] = line.split()[1]
                    service._session(sid).save()
                    print("режим:", line.split()[1])
                elif line.startswith("/plan "):
                    state = service.send(sid, line[6:], plan=True)
                    show_result(resolve_waiting(service, sid, state))
                elif line.startswith("/"):
                    print("неизвестная команда; /help")
                else:
                    state = service.send(sid, line)
                    show_result(resolve_waiting(service, sid, state))
            except (ServiceError, AgentError, ValueError, KeyError, RuntimeError) as exc:
                print(f"ошибка: {exc}")
    finally:
        print(f"session_id={sid} сохранена. Журнал: {service.events_path(sid)}")
        service.close()


def print_skills(service: Any) -> None:
    skills, errors = service.catalog.discover(include_disabled=True)
    switches = service.catalog.switches()
    installed = service.market.installed()
    for skill in skills:
        inst = installed.get(skill.name, {})
        print(f"  {'[x]' if switches.get(skill.name, True) else '[ ]'} {skill.name} {skill.version} "
              f"(источник {inst.get('source', 'local')}, ревизия {inst.get('revision', '-')}, "
              f"sha {skill.sha256[:12]}) — {skill.description[:90]}")
    for error in errors:
        print(f"  [!] {error['path']}: {error['error']}")


def print_mcp(status: dict[str, Any]) -> None:
    for name, item in status["status"].items():
        print(f"  {name}: {'подключён' if item.get('connected') else 'ошибка: ' + str(item.get('error'))}"
              f" {item.get('server_info', '')}")
    for exposed, info in status["tools"].items():
        mark = "разрешён" if info["permitted"] else "ЗАПРЕЩЁН"
        side = ", побочный эффект" if info["side_effect"] else ""
        print(f"    {exposed} [{mark}{side}] {json.dumps(info['schema'], ensure_ascii=False)[:160]}")


def print_updates(service: Any) -> None:
    from .updates import UpdateManager
    manager = UpdateManager(service)
    print("Кандидаты:", json.dumps(service.market.candidates(), ensure_ascii=False, indent=2))
    print("Решения:", json.dumps(manager.history(), ensure_ascii=False, indent=2)[:4000])


# -------------------------------------------------------------- one-shot
def once(args: argparse.Namespace) -> None:
    service = make_service(args)
    sid = service.create_session(mode=args.mode)
    try:
        state = service.send(sid, args.request, plan=args.plan)
        state = resolve_waiting(service, sid, state, auto_answer=args.answer)
        show_result(state)
        print(f"session_id={sid} run_id={state['id']} events={service.events_path(sid)}")
    finally:
        service.close()


# ------------------------------------------------------------- inspection
def find_session_events(state_dir: Path, sid: str) -> Path:
    path = state_dir / "sessions" / sid / "events.jsonl"
    if not path.is_file():
        raise SystemExit(f"нет журнала для сессии {sid}: {path}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m agent", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path, default=ROOT / "workspace", help="HW1 commands only")
    parser.add_argument("--policy", type=Path, default=ROOT / "policy.json")
    parser.add_argument("--state", type=Path, default=None, help="state directory (default .agent_state)")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("chat", help="interactive dialogue")
    p.add_argument("--mode", choices=("safe", "auto"))
    p.add_argument("--no-skills", action="store_true", help="version A: no skill catalog and loader")
    p.add_argument("--session", help="continue a saved session")

    p = sub.add_parser("once", help="one non-interactive run")
    p.add_argument("request")
    p.add_argument("--mode", choices=("safe", "auto"), default="auto")
    p.add_argument("--no-skills", action="store_true")
    p.add_argument("--plan", action="store_true")
    p.add_argument("--answer", default="n", help="fixed answer to approvals (default: reject)")

    sub.add_parser("sessions", help="list saved sessions")
    for name in ("stats", "doctor", "events"):
        p = sub.add_parser(name)
        p.add_argument("session_id")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("skills")
    p.add_argument("action", choices=("list", "enable", "disable", "versions", "rollback"))
    p.add_argument("name", nargs="?")

    p = sub.add_parser("market")
    p.add_argument("action", choices=("check", "auto", "list", "search", "install", "status", "set"))
    p.add_argument("value", nargs="*")

    sub.add_parser("mcp", help="connect configured servers and list tools")

    p = sub.add_parser("updates")
    p.add_argument("action", choices=("list", "evaluate", "history", "apply", "reject"))
    p.add_argument("name", nargs="?")
    p.add_argument("--version")
    p.add_argument("--trials", type=int)
    p.add_argument("--cases", default=None)

    p = sub.add_parser("ui", help="local web interface")
    p.add_argument("--host")
    p.add_argument("--port", type=int)

    # HW1 commands
    run = sub.add_parser("run", help="HW1: coding task in Plan Mode")
    run.add_argument("request")
    run.add_argument("--mode", choices=("safe", "auto"), default="auto")
    for name in ("resume", "status", "approve-plan", "reject-plan", "approve", "reject"):
        sub.add_parser(name).add_argument("run_id")
    sub.choices["reject"].add_argument("--reason", default="")
    revise = sub.add_parser("revise-plan")
    revise.add_argument("run_id")
    revise.add_argument("--reason", required=True)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("run_id")
    resolve.add_argument("decision", choices=("retry", "fail", "abort"))

    args = parser.parse_args()
    command = args.command or "chat"
    if command == "chat" and args.command is None:
        args.mode, args.no_skills, args.session = None, False, None
    config = cfg.load(ROOT)
    state_dir = args.state or cfg.resolve(ROOT, config, "state")
    try:
        if command == "chat":
            chat(args)
        elif command == "once":
            once(args)
        elif command == "sessions":
            service = make_service(args, listeners=[])
            for item in service.list_sessions():
                print(f"{item['id']}  {item['created']}  runs={item['runs']}  {item['title']}")
        elif command in {"stats", "doctor", "events"}:
            from .events import read_events
            events = read_events(find_session_events(Path(state_dir), args.session_id))
            if command == "stats":
                from .stats import compute, render
                data = compute(events)
                print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else render(data))
            elif command == "doctor":
                service = make_service(args, listeners=[])
                report = service.doctor(args.session_id)
                from .doctor import render
                print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
            else:
                for event in events:
                    print(json.dumps(event, ensure_ascii=False) if args.json else
                          f"{event['id']} {event['time']} {event['run_id'] and event['run_id'][:8]} "
                          f"{event['type']} {json.dumps(event['data'], ensure_ascii=False)[:200]}")
        elif command == "skills":
            skills_command(args)
        elif command == "market":
            market_command(args)
        elif command == "mcp":
            service = make_service(args, listeners=[])
            print_mcp(service.mcp_status())
        elif command == "updates":
            updates_command(args)
        elif command == "ui":
            from .web.app import serve
            serve(ROOT, host=args.host, port=args.port)
        else:
            hw1(args, command)
    except (AgentError, KeyError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"error: {exc}\n")


def skills_command(args: argparse.Namespace) -> None:
    service = make_service(args, listeners=[printer])
    if args.action == "list":
        print_skills(service)
        return
    if not args.name:
        raise ValueError("skill name is required")
    if args.action in {"enable", "disable"}:
        service.catalog.set_enabled(args.name, args.action == "enable")
        print(f"{args.name}: {'включён' if args.action == 'enable' else 'выключен'} (со следующего run)")
    elif args.action == "versions":
        print(service.market.versions(args.name), "активна:",
              service.market.installed().get(args.name, {}).get("version"))
    elif args.action == "rollback":
        info = service.market.rollback(args.name)
        print(f"откат выполнен: {args.name} -> {info['version']}")


def market_command(args: argparse.Namespace) -> None:
    service = make_service(args, listeners=[printer])
    if args.action in {"check", "auto"}:
        reports = service.market_check(forced=True) if args.action == "check" else service.market_maybe_check()
        for report in reports:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        if not reports:
            print("проверка не требуется (интервал не истёк или проверка выключена)")
    elif args.action == "list":
        for item in service.market.catalog():
            print(item)
    elif args.action == "search":
        print(json.dumps(service.market.search(" ".join(args.value)), ensure_ascii=False, indent=2))
    elif args.action == "install":
        # market install <name|id> [source_id]
        info = service.market.install(args.value[0], source_id=args.value[1] if len(args.value) > 1 else None,
                                      reason="cli")
        origin = info.get("origin") or {}
        print(f"установлен {args.value[0]} {info['version']} из {info['source']} sha={info['sha256'][:12]}"
              + (f" ({origin.get('url')})" if origin.get("url") else ""))
    elif args.action == "status":
        print(json.dumps({"sources": service.market.sources, "seen": service.market._seen(),
                          "installed": service.market.installed(),
                          "candidates": service.market.candidates()}, ensure_ascii=False, indent=2))
    elif args.action == "set":
        # market set <source_id> <check_enabled|auto_update|check_interval_minutes> <value>
        source_id, key, value = args.value
        config = cfg.load(ROOT)
        for source in config["market"]["sources"]:
            if source["id"] == source_id:
                source[key] = (value.lower() in {"1", "true", "on", "yes"}) if key != "check_interval_minutes" else float(value)
        cfg.save(ROOT, config)
        print(f"{source_id}.{key} = {value}")


def updates_command(args: argparse.Namespace) -> None:
    from .updates import UpdateManager
    service = make_service(args, listeners=[printer])
    manager = UpdateManager(service)
    if args.action == "list":
        print(json.dumps(service.market.candidates(), ensure_ascii=False, indent=2))
    elif args.action == "history":
        print(json.dumps(manager.history(), ensure_ascii=False, indent=2))
    elif args.action == "evaluate":
        candidates = [c for c in service.market.candidates() if c["name"] == args.name and
                      (args.version is None or c["version"] == args.version)]
        if not candidates:
            raise ValueError("no candidate; run `market check` with auto_update on first")
        cases = args.cases.split(",") if args.cases else None
        decision = manager.evaluate(candidates[-1]["name"], candidates[-1]["version"],
                                    trials=args.trials, cases=cases, progress=print)
        print(json.dumps(decision, ensure_ascii=False, indent=2))
    elif args.action in {"apply", "reject"}:
        candidates = [c for c in service.market.candidates() if c["name"] == args.name]
        if not candidates:
            raise ValueError("no candidate")
        c = candidates[-1]
        decision = manager.manual(c["name"], c["version"], accept=args.action == "apply")
        print(json.dumps(decision, ensure_ascii=False, indent=2))


def hw1(args: argparse.Namespace, command: str) -> None:
    load_project_env(ROOT)
    state = Path(args.state) / "runs.sqlite3" if args.state else ROOT / ".agent_state" / "hw1_runs.sqlite3"
    agent = Agent(args.workspace, args.policy, state, ChatModel())
    if command == "run":
        result = agent.start(args.request, mode=args.mode)
    elif command == "resume":
        result = agent.drive(args.run_id)
    elif command == "status":
        result = agent.store.load(args.run_id)
    elif command in {"approve-plan", "reject-plan"}:
        result = agent.approve_plan(args.run_id, command == "approve-plan")
    elif command == "revise-plan":
        result = agent.revise_plan(args.run_id, args.reason)
    elif command in {"approve", "reject"}:
        result = agent.decide_action(args.run_id, command == "approve",
                                     reason=args.reason if command == "reject" else "")
    else:
        result = agent.resolve_uncertain(args.run_id, args.decision)
    print(f"run_id: {result['id']}")
    print(f"phase: {result['phase']}")
    if result["phase"] == "waiting_plan_approval":
        print("plan:")
        print(json.dumps(result["plan"], ensure_ascii=False, indent=2))
    if result["phase"] in {"waiting_action_approval", "uncertain"}:
        call = result["calls"][result["pending"][0]]
        print("approval needed:" if result["phase"] == "waiting_action_approval" else "uncertain tool call:")
        print(json.dumps({"tool_call_id": call["id"], "name": call["name"], "arguments": call["args"],
                          "attempts": call["attempts"]}, ensure_ascii=False, indent=2))
    if result["tasks"]:
        agent._checklist(result)
        for task in result["tasks"]:
            if task["proof"] is not None:
                print(f"proof {task['id']}:", json.dumps(task["proof"], ensure_ascii=False))
    print("budget used:", json.dumps(result["used"], ensure_ascii=False))
    if result.get("error"):
        print("error:", result["error"])
    if result.get("final"):
        print("answer:", result["final"])


if __name__ == "__main__":
    main()
