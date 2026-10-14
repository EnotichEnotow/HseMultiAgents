"""Console commands for new runs, approvals, recovery and inspection."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .engine import Agent, AgentError
from .model import ChatModel


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(prog="homework-agent")
    parser.add_argument("--workspace", type=Path, default=root / "workspace")
    parser.add_argument("--policy", type=Path, default=root / "policy.json")
    parser.add_argument("--state", type=Path, default=root / ".agent_state" / "runs.sqlite3")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="start in Plan Mode")
    run.add_argument("request")
    run.add_argument("--mode", choices=("safe", "auto"), default="auto")
    for name in ("resume", "status", "approve-plan", "reject-plan", "approve", "reject"):
        sub.add_parser(name).add_argument("run_id")
    sub.choices["reject"].add_argument("--reason", default="", help="explain to the model why this action was rejected")
    revise = sub.add_parser("revise-plan", help="ask the model to revise a saved plan")
    revise.add_argument("run_id")
    revise.add_argument("--reason", required=True)
    resolve = sub.add_parser("resolve", help="resolve an uncertain side effect")
    resolve.add_argument("run_id")
    resolve.add_argument("decision", choices=("retry", "fail", "abort"))
    args = parser.parse_args()
    try:
        agent = Agent(args.workspace, args.policy, args.state, ChatModel())
        if args.command == "run":
            state = agent.start(args.request, mode=args.mode)
        elif args.command == "resume":
            state = agent.drive(args.run_id)
        elif args.command == "status":
            state = agent.store.load(args.run_id)
        elif args.command in {"approve-plan", "reject-plan"}:
            state = agent.approve_plan(args.run_id, args.command == "approve-plan")
        elif args.command == "revise-plan":
            state = agent.revise_plan(args.run_id, args.reason)
        elif args.command in {"approve", "reject"}:
            state = agent.decide_action(args.run_id, args.command == "approve",
                                        reason=args.reason if args.command == "reject" else "")
        else:
            state = agent.resolve_uncertain(args.run_id, args.decision)
        print(f"run_id: {state['id']}")
        print(f"phase: {state['phase']}")
        if state["phase"] == "waiting_plan_approval":
            print("plan:")
            print(json.dumps(state["plan"], ensure_ascii=False, indent=2))
        if state["phase"] == "waiting_action_approval":
            call = state["calls"][state["pending"][0]]
            print("approval needed:")
            print(json.dumps({"tool_call_id": call["id"], "name": call["name"],
                              "arguments": call["args"]}, ensure_ascii=False, indent=2))
        if state["phase"] == "uncertain":
            call = state["calls"][state["pending"][0]]
            print("uncertain tool call:")
            print(json.dumps({"tool_call_id": call["id"], "name": call["name"],
                              "arguments": call["args"], "attempts": call["attempts"]},
                             ensure_ascii=False, indent=2))
        if state["tasks"]:
            agent._checklist(state)
            for task in state["tasks"]:
                if task["proof"] is not None:
                    print(f"proof {task['id']}:", json.dumps(task["proof"], ensure_ascii=False))
        print("budget used:", json.dumps(state["used"], ensure_ascii=False))
        if state.get("error"):
            print("error:", state["error"])
        if state.get("final"):
            print("answer:", state["final"])
    except (AgentError, KeyError, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    main()
