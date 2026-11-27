"""Agent loop, approvals, crash recovery, budgets and task scheduler.

HW2 additions (the HW1 behaviour is unchanged when ``plan=True``):

* ``plan=False`` starts a *direct* run: no Plan Mode and no task list; the model
  works with all offered tools until it answers with text.
* ``extras`` adds external tools (skills, MCP, market). They go through the same
  queue, budget, approval and crash-recovery path as the built-in tools.
* ``on_event`` receives structured events (journal, terminal, web UI).
* API token usage is accumulated per run in ``state["usage"]``.
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Callable

from . import usage as usage_mod
from .policy import Policy, PolicyError
from .storage import Store
from .tools import SIDE_EFFECTS, SPECS, check, definitions, execute, validate

DEFAULT_SYSTEM = ("You are a coding agent. Use only offered tools. "
                  "The runtime enforces policy and verifies your work. Never edit tests unless explicitly allowed.")


class AgentError(RuntimeError):
    pass


PLAN_EXAMPLE = json.dumps({
    "goal": "Make order total calculation pass its tests",
    "steps": [
        {"id": "1", "description": "Read source and tests", "dependencies": [],
         "tools": ["read_file"],
         "verification": {"kind": "read_files", "paths": ["order.py", "test_order.py"]}},
        {"id": "2", "description": "Fix source", "dependencies": ["1"],
         "tools": ["write_file"],
         "verification": {"kind": "file_changed", "path": "order.py"}},
        {"id": "3", "description": "Run tests", "dependencies": ["2"],
         "tools": ["bash"],
         "verification": {"kind": "tests_pass", "command": "python3 -m unittest -v"}},
    ],
    "risks": ["Do not change tests"],
    "assumptions": ["The project uses unittest"],
    "done_when": "Tests pass",
}, ensure_ascii=False, separators=(",", ":"))


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _result(payload: dict[str, Any], room: int) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) <= room:
        return raw
    preview = raw.encode("utf-8")[:max(0, room - 70)].decode("utf-8", errors="ignore")
    while True:
        short = json.dumps({"ok": payload.get("ok", False), "truncated": True,
                            "preview": preview}, ensure_ascii=False, separators=(",", ":"))
        if len(short.encode("utf-8")) <= room:
            return short
        if not preview:
            raise AgentError("tool output budget cannot fit a result marker")
        preview = preview[:-1]


def _parse_plan(text: str, known: set[str] | None = None) -> dict[str, Any]:
    known = set(SPECS) if known is None else known
    plan = json.loads(text.strip())
    if not isinstance(plan, dict):
        raise ValueError("plan must be a JSON object")
    for field in ("goal", "done_when"):
        if not isinstance(plan.get(field), str) or not plan[field]:
            raise ValueError(f"plan.{field} must be a nonempty string")
    for field in ("risks", "assumptions"):
        if not isinstance(plan.get(field), list) or not all(isinstance(x, str) for x in plan[field]):
            raise ValueError(f"plan.{field} must be a list of strings")
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("plan.steps must be a nonempty list")
    seen: set[str] = set()
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("each step must be an object")
        raw_id, description = step.get("id"), step.get("description")
        if isinstance(raw_id, bool) or not isinstance(raw_id, (str, int)):
            raise ValueError("task ID must be a nonempty string or integer")
        ident = str(raw_id)
        if not ident or ident in seen:
            raise ValueError("task IDs must be unique nonempty strings")
        if not isinstance(description, str) or not description:
            raise ValueError("task description is required")
        deps, tools = step.get("dependencies"), step.get("tools")
        if not isinstance(deps, list) or any(isinstance(x, bool) or not isinstance(x, (str, int)) for x in deps):
            raise ValueError(f"task {ident}: dependencies must be a list of earlier IDs")
        deps = [str(x) for x in deps]
        if not all(x in seen for x in deps):
            raise ValueError(f"task {ident}: dependencies must refer to earlier tasks")
        proof = step.get("verification")
        if not isinstance(proof, dict) or proof.get("kind") not in {"read_files", "file_changed", "file_deleted", "tests_pass"}:
            raise ValueError(f"task {ident}: verification.kind must be read_files, file_changed, file_deleted or tests_pass")
        kind = proof["kind"]
        required_tool = {"read_files": "read_file", "file_changed": "write_file",
                         "file_deleted": "delete_file", "tests_pass": "bash"}[kind]
        if tools == []:
            tools = [required_tool]
        if not isinstance(tools, list) or not tools:
            raise ValueError(f"task {ident}: tools must list known names such as {required_tool}")
        normalized_tools = []
        for item in tools:
            name = item if isinstance(item, str) else item.get("name") if isinstance(item, dict) else None
            if not isinstance(name, str) or name not in known:
                raise ValueError(f"task {ident}: tools must list known names such as {required_tool}")
            if name not in normalized_tools:
                normalized_tools.append(name)
        tools = normalized_tools
        # Small local models often plan a discovery step with list_files only,
        # while read_files evidence also requires actual read_file calls.
        if kind == "read_files" and "list_files" in tools and "read_file" not in tools:
            tools.append("read_file")
        if required_tool not in tools:
            raise ValueError(f"task {ident}: tools must include {required_tool} for {kind}")
        if kind == "read_files" and (not isinstance(proof.get("paths"), list) or
                                      not proof["paths"] or not all(isinstance(x, str) for x in proof["paths"])):
            raise ValueError("read_files requires paths")
        if kind in {"file_changed", "file_deleted", "tests_pass"}:
            key = "command" if kind == "tests_pass" else "path"
            if not isinstance(proof.get(key), str) or not proof[key]:
                raise ValueError(f"{kind} requires {key}")
        step["id"] = ident
        step["dependencies"] = deps
        step["tools"] = tools
        seen.add(ident)
    return plan


def _can_compact_plan(request: str) -> bool:
    lower = request.lower()
    changes_code = any(word in lower for word in
                       ("исправ", "измени", "почин", "fix", "change", "modify"))
    runs_tests = ((("запусти" in lower or "запуск" in lower) and "тест" in lower) or
                  ("run" in lower and "test" in lower))
    return changes_code and runs_tests


def _parse_compact_plan(text: str) -> dict[str, Any]:
    """Build a standard three-task plan from model-chosen paths and command."""
    fields = json.loads(text.strip())
    if not isinstance(fields, dict):
        raise ValueError("compact plan must be a JSON object")
    required = ("goal", "source_path", "test_path", "test_command",
                "risk", "assumption", "done_when")
    for name in required:
        if not isinstance(fields.get(name), str) or not fields[name].strip():
            raise ValueError(f"compact plan.{name} must be a nonempty string")
    source, test, command = (fields[key].strip() for key in
                             ("source_path", "test_path", "test_command"))
    plan = {
        "goal": fields["goal"].strip(),
        "steps": [
            {"id": "1", "description": f"Read {source} and {test}",
             "dependencies": [], "tools": ["read_file"],
             "verification": {"kind": "read_files", "paths": [source, test]}},
            {"id": "2", "description": f"Change {source} to satisfy the request",
             "dependencies": ["1"], "tools": ["write_file"],
             "verification": {"kind": "file_changed", "path": source}},
            {"id": "3", "description": "Run the selected tests",
             "dependencies": ["2"], "tools": ["bash"],
             "verification": {"kind": "tests_pass", "command": command}},
        ],
        "risks": [fields["risk"].strip()],
        "assumptions": [fields["assumption"].strip()],
        "done_when": fields["done_when"].strip(),
    }
    return _parse_plan(json.dumps(plan, ensure_ascii=False))


class Agent:
    def __init__(self, workspace: Path, policy_file: Path, store_file: Path,
                 model: Any, *, after_tool: Callable[[dict[str, Any]], None] | None = None,
                 extras: Any = None,
                 on_event: Callable[[dict[str, Any], str, dict[str, Any]], None] | None = None,
                 verbose: bool = True):
        self.policy = Policy(workspace, policy_file)
        self.store = Store(store_file)
        self.model = model
        self.after_tool = after_tool
        self.extras = extras
        self.on_event = on_event
        self.verbose = verbose

    # ----------------------------------------------------------------- helpers
    def _print(self, *args: Any, **kwargs: Any) -> None:
        if self.verbose:
            print(*args, **kwargs)

    def _emit(self, state: dict[str, Any], kind: str, data: dict[str, Any]) -> None:
        if self.on_event is not None:
            self.on_event(state, kind, data)

    def _is_extra(self, name: Any) -> bool:
        return self.extras is not None and isinstance(name, str) and self.extras.has(name)

    def _is_side(self, name: Any) -> bool:
        if self._is_extra(name):
            return self.extras.is_side_effect(name)
        return name in SIDE_EFFECTS

    def _known_tools(self) -> set[str]:
        names = set(SPECS)
        if self.extras is not None:
            names |= {item["function"]["name"] for item in self.extras.definitions(planning=False)}
        return names

    def start(self, request: str, *, mode: str = "auto", plan: bool = True,
              session_id: str | None = None, history: list[dict[str, Any]] | None = None,
              system_prompt: str | None = None,
              extra_state: dict[str, Any] | None = None,
              run_id: str | None = None) -> dict[str, Any]:
        if mode not in {"safe", "auto"}:
            raise ValueError("mode must be safe or auto")
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt or DEFAULT_SYSTEM}]
        messages.extend(history or [])
        messages.append({"role": "user", "content": request})
        if plan:
            messages.append(
                {"role": "system", "content": "PLAN MODE: you may inspect using list_files and read_file. "
                 "Do not write files, delete files or run Bash before plan approval. "
                 "When ready, return ONLY one valid JSON object; no Markdown or explanation. "
                 "Every field shown in this complete example is required. Adapt goal, file paths, "
                 "steps and command to the user's task; do not invent nonexistent files. "
                 "Dependencies must name earlier step IDs. A read_files path must be a file, not '.'. "
                 "Use exact tool names as strings, and pair read_files with read_file, "
                 "file_changed with write_file, file_deleted with delete_file, "
                 "tests_pass with bash. Example: " + PLAN_EXAMPLE})
        state: dict[str, Any] = {
            "id": run_id or uuid.uuid4().hex, "request": request, "mode": mode,
            "session_id": session_id, "direct": not plan,
            "phase": "planning" if plan else "executing", "plan": None, "plan_decision": None,
            "tasks": [], "calls": {}, "pending": [],
            "messages": messages,
            "usage": usage_mod.empty_total(),
            "limits": {key: self.policy.limits[key] for key in
                       ("model_requests", "tool_calls", "side_effects", "tool_output_bytes")},
            "used": {"model_requests": 0, "tool_calls": 0, "side_effects": 0, "tool_output_bytes": 0},
            "plan_failures": 0,
            "compact_plan_feedback": None,
            "final": None, "error": None,
        }
        if extra_state:
            state.update(extra_state)
        self.store.save(state)
        self._emit(state, "run_started", {"request": request, "mode": mode, "plan_mode": plan,
                                          **({"skill_versions": state["skill_versions"]}
                                             if "skill_versions" in state else {})})
        self._print(f"run_id: {state['id']} (saved; {'starting Plan Mode' if plan else 'direct execution'})",
                    flush=True)
        return self.drive(state["id"])

    def _save(self, state: dict[str, Any]) -> None:
        self.store.save(state)

    def _room(self, state: dict[str, Any]) -> int:
        return state["limits"]["tool_output_bytes"] - state["used"]["tool_output_bytes"]

    def _text_tool_call(self, state: dict[str, Any], content: Any) -> dict[str, Any] | None:
        """Accept an exact JSON tool request when a model emits text, not tool_calls.

        It still goes through the normal queue, policy, budget and approval path.
        Prose and code fences are never interpreted as executable actions.
        """
        task = self._current_task(state)
        if task is None or not isinstance(content, str):
            return None
        try:
            raw = json.loads(content.strip())
        except ValueError:
            return None
        if not isinstance(raw, dict):
            return None
        if set(raw) == {"name", "arguments"}:
            name, args = raw["name"], raw["arguments"]
        elif len(task["tools"]) == 1:
            name, args = task["tools"][0], raw
        else:
            return None
        if not isinstance(name, str) or name not in task["tools"] or not isinstance(args, dict):
            return None
        args = dict(args)
        proof = task["verification"]
        # The approved plan already fixes this path. Small models sometimes
        # return just the replacement content, omitting the tool's path field.
        if name == "write_file" and proof["kind"] == "file_changed" and set(args) == {"content"}:
            args["path"] = proof["path"]
        if name == "bash" and proof["kind"] == "tests_pass" and set(args) == {"command"}:
            args["cwd"] = "."
        if (name == "write_file" and isinstance(args.get("path"), str) and
                args["path"].endswith(".py") and isinstance(args.get("content"), str)):
            original = args["content"]
            # A local model may JSON-escape the source *twice*. Only repair
            # this narrow case when the raw source is invalid Python and the
            # once-unescaped candidate is valid Python.
            if "\n" not in original and "\\n" in original:
                try:
                    ast.parse(original)
                except SyntaxError:
                    try:
                        candidate = json.loads('"' + original + '"')
                    except ValueError:
                        candidate = original.replace("\\n", "\n").replace('\\"', '"')
                    try:
                        ast.parse(candidate)
                    except SyntaxError:
                        pass
                    else:
                        args["content"] = candidate
                        self._print("[executing] repaired double-escaped Python newlines in JSON tool request",
                              flush=True)
        try:
            validate(name, args)
            check(self.policy, name, args, planning=False)
        except (ValueError, TypeError):
            return None
        if name == "write_file" and proof["kind"] == "file_changed":
            if self.policy.path(args["path"]) != self.policy.path(proof["path"]):
                return None
        if name == "delete_file" and proof["kind"] == "file_deleted":
            if self.policy.path(args["path"]) != self.policy.path(proof["path"]):
                return None
        if name == "bash" and proof["kind"] == "tests_pass":
            if args["command"] != proof["command"]:
                return None
        return {"id": "call_text_" + uuid.uuid4().hex, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}

    def _validate_plan_context(self, plan: dict[str, Any], request: str = "") -> None:
        """Reject plans whose evidence cannot be obtained or cannot satisfy the request."""
        for step in plan["steps"]:
            proof = step["verification"]
            if proof["kind"] == "read_files":
                for raw in proof["paths"]:
                    target = self.policy.path(raw)
                    if not target.is_file():
                        raise ValueError(
                            f"task {step['id']}: read_files path {raw!r} is not an existing file; "
                            "list directories with list_files, then read actual files"
                        )
            elif proof["kind"] in {"file_changed", "file_deleted"}:
                self.policy.path(proof["path"], write=True)
            elif proof["kind"] == "tests_pass":
                self.policy.command(proof["command"], ".")
        kinds = [step["verification"]["kind"] for step in plan["steps"]]
        request_lower = request.lower()
        if any(word in request_lower for word in ("исправ", "измени", "почин", "fix", "change", "modify")):
            if not any(kind in {"file_changed", "file_deleted"} for kind in kinds):
                raise ValueError("the request asks to change code; include a file_changed or file_deleted task")
        if "тест" in request_lower or "test" in request_lower:
            if "tests_pass" not in kinds:
                raise ValueError("the request asks to run tests; include a tests_pass task with bash")

    def _stop_budget(self, state: dict[str, Any], name: str) -> None:
        state["phase"] = "budget_exhausted"
        state["error"] = f"{name} budget exhausted"
        self._save(state)
        self._emit(state, "budget_exhausted", {"limit": name, "used": dict(state["used"]),
                                               "limits": dict(state["limits"])})

    @staticmethod
    def _planning_messages(state: dict[str, Any]) -> list[dict[str, Any]]:
        """Keep the audit trail, but do not teach the model its own malformed plans."""
        messages = state["messages"]
        omit: set[int] = set()
        last_feedback: dict[str, Any] | None = None
        for index, message in enumerate(messages):
            if (message.get("role") == "user" and
                isinstance(message.get("content"), str) and
                message["content"].startswith("Invalid plan: ")):
                omit.add(index)
                if index >= state.get("plan_attempt_start", 0):
                    last_feedback = message
                if index and messages[index - 1].get("role") == "assistant" and not messages[index - 1].get("tool_calls"):
                    omit.add(index - 1)
        compact = [message for index, message in enumerate(messages) if index not in omit]
        if last_feedback is not None:
            compact.append(last_feedback)
        return compact

    @staticmethod
    def _compact_plan_messages(state: dict[str, Any]) -> list[dict[str, Any]]:
        messages = [state["messages"][0], state["messages"][1], {
            "role": "system", "content":
                "Return ONLY one JSON object with seven nonempty strings: goal, source_path, "
                "test_path, test_command, risk, assumption, done_when. "
                "Choose actual files inside the workspace and a policy-allowed test command. "
                "For the control project, source_path is order.py, test_path is test_order.py, "
                "and test_command is python3 -m unittest -v. "
                "Do not guess the cause of the bug before reading the files; an assumption can "
                "simply say that the source must be inspected. "
                "The runtime will create read, edit and test tasks from your choices."
        }]
        if state.get("compact_plan_feedback"):
            messages.append({"role": "user", "content": state["compact_plan_feedback"]})
        return messages

    def _ask(self, state: dict[str, Any]) -> None:
        if state["used"]["model_requests"] >= state["limits"]["model_requests"]:
            self._stop_budget(state, "model_requests")
            return
        state["used"]["model_requests"] += 1
        self._save(state)  # the request is spent even if the process crashes or the API fails
        planning = state["phase"] == "planning"
        compact_plan = (planning and state.get("plan_failures", 0) >= 1 and
                        _can_compact_plan(state["request"]))
        self._print(f"[{state['phase']}] waiting for model request {state['used']['model_requests']}...", flush=True)
        offered = definitions(planning=planning)
        if self.extras is not None:
            offered = offered + self.extras.definitions(planning=planning)
        if compact_plan:
            offered = []
        if not planning:
            task = self._current_task(state)
            if task is not None:
                offered = [item for item in offered if item["function"]["name"] in task["tools"]]
        messages = (self._compact_plan_messages(state) if compact_plan else
                    self._planning_messages(state) if planning else state["messages"])
        estimate = usage_mod.estimate_tokens(messages, offered)
        self._emit(state, "model_request", {
            "number": state["used"]["model_requests"], "messages": len(messages),
            "tools": [item["function"]["name"] for item in offered],
            "estimated_input_tokens": estimate})
        try:
            answer = self.model.complete(messages, offered, planning=planning,
                                         compact_plan=compact_plan)
        except Exception as exc:
            state["error"] = f"model request failed: {exc}"
            usage_mod.add(state.setdefault("usage", usage_mod.empty_total()),
                          usage_mod.normalize(None), estimate)
            self._save(state)
            self._emit(state, "model_error", {"error": str(exc)[:1000]})
            return
        if not isinstance(answer, dict):
            state["error"] = "invalid model response"
            self._save(state)
            self._emit(state, "model_error", {"error": "invalid model response"})
            return
        answer = dict(answer)
        used = usage_mod.normalize(answer.pop("_usage", None))
        usage_mod.add(state.setdefault("usage", usage_mod.empty_total()), used, estimate)
        self._emit(state, "model_response", {
            "usage": used,
            "tool_calls": [((c.get("function") or {}).get("name") if isinstance(c, dict) else None)
                           for c in (answer.get("tool_calls") or [])
                           if isinstance(answer.get("tool_calls"), list)],
            "content": (answer.get("content") or "")[:2000] if isinstance(answer.get("content"), str) else None})
        calls = answer.get("tool_calls") or []
        if not isinstance(calls, list):
            state["error"] = "invalid tool_calls response"
            self._save(state)
            return
        if not calls and not planning:
            recovered = self._text_tool_call(state, answer.get("content"))
            if recovered is not None:
                calls = [recovered]
                self._print(f"[executing] accepted JSON tool request: {recovered['function']['name']}",
                      flush=True)
        state["messages"].append({"role": "assistant", "content": answer.get("content"),
                                  **({"tool_calls": calls} if calls and not compact_plan else {}),
                                  **({"response_output": answer["response_output"]}
                                     if "response_output" in answer else {})})
        if calls and compact_plan:
            state["plan_failures"] = state.get("plan_failures", 0) + 1
            state["compact_plan_feedback"] = "Compact plan must be JSON text, not tool calls."
            state["messages"].append({"role": "user", "content": "Invalid plan: " +
                                      state["compact_plan_feedback"]})
            self._save(state)
        elif calls:
            task = self._current_task(state)
            if task is not None:
                task["no_tool_replies"] = 0
            self._queue(state, calls)
        elif planning:
            try:
                if compact_plan:
                    candidate = _parse_compact_plan(answer.get("content") or "")
                else:
                    candidate = _parse_plan(answer.get("content") or "", self._known_tools())
                self._validate_plan_context(candidate, state["request"])
                state["plan"] = candidate
            except (ValueError, TypeError) as exc:
                state["plan_failures"] = state.get("plan_failures", 0) + 1
                if compact_plan:
                    state["compact_plan_feedback"] = f"Correct this compact plan error: {exc}"
                state["messages"].append({"role": "user", "content":
                                          f"Invalid plan: {exc}. " +
                                          ("Return the seven compact fields as JSON." if compact_plan else
                                           "Return one complete JSON object matching the system example.")})
                self._save(state)
                self._print(f"[planning] model plan needs correction: {exc}", flush=True)
                return
            state["phase"] = "waiting_plan_approval"
            self._save(state)
            self._print("[planning] plan is ready for approval", flush=True)
        else:
            task = self._current_task(state)
            if task is None:
                state["phase"] = "completed"
                state["final"] = answer.get("content")
            else:
                proof = self._verify(state, task)
                if proof is None:
                    task["no_tool_replies"] = task.get("no_tool_replies", 0) + 1
                    if task["no_tool_replies"] >= 5:
                        state["phase"] = "failed"
                        state["error"] = (f"task {task['id']}: model did not call a required tool "
                                          "after 5 replies; no unverified work was accepted")
                        self._save(state)
                        return
                    reminder = ("Task result is not verified. You MUST invoke an offered tool; "
                                "prose, code fences and claims of completion do not change files. "
                                f"Offered tools for this task: {json.dumps(task['tools'])}. "
                                "If native tool_calls are unavailable, return ONLY one JSON object "
                                "containing the exact arguments for the single offered tool. ")
                    if task["verification"]["kind"] == "read_files":
                        paths = task["verification"]["paths"]
                        reminder += (" For this task, call read_file for every path in "
                                     f"{json.dumps(paths)}. Reads from earlier tasks do not count. "
                                     "Do not report completion until these tool calls succeed.")
                    elif task["verification"]["kind"] == "file_changed":
                        reminder += (f"For write_file use path "
                                     f"{json.dumps(task['verification']['path'])} and content "
                                     "with the entire replacement file.")
                    elif task["verification"]["kind"] == "tests_pass":
                        reminder += (f"For bash use command "
                                     f"{json.dumps(task['verification']['command'])} and cwd '.'.")
                    state["messages"].append({"role": "user", "content": reminder})
                else:
                    task["status"] = "completed"
                    task["proof"] = proof
                    self._checklist(state)
                    if all(x["status"] == "completed" for x in state["tasks"]):
                        state["phase"] = "completed"
                        state["final"] = answer.get("content")
            self._save(state)

    def _queue(self, state: dict[str, Any], calls: list[dict[str, Any]]) -> None:
        if state["used"]["tool_calls"] + len(calls) > state["limits"]["tool_calls"]:
            self._stop_budget(state, "tool_calls batch")
            return
        side_count = sum(1 for raw in calls if isinstance(raw, dict) and
                         self._is_side((raw.get("function") or {}).get("name")) and
                         raw.get("id") not in state["calls"])
        if state["used"]["side_effects"] + side_count > state["limits"]["side_effects"]:
            self._stop_budget(state, "side_effects batch")
            return
        if self._room(state) < 50 * len(calls):
            self._stop_budget(state, "tool_output_bytes batch")
            return
        ids = [x.get("id") if isinstance(x, dict) else None for x in calls]
        if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
            state["phase"] = "failed"
            state["error"] = "protocol error: missing or duplicate tool_call_id in batch"
            self._save(state)
            return
        task = self._current_task(state) if state["phase"] == "executing" else None
        # Reserve the entire batch before executing any member.
        state["used"]["tool_calls"] += len(calls)
        for raw in calls:
            ident = raw["id"]
            function = raw.get("function") or {}
            name = function.get("name")
            try:
                args = json.loads(function.get("arguments", "{}"))
            except (ValueError, TypeError):
                args = None
            prior = state["calls"].get(ident)
            if prior is not None:
                if prior["name"] != name or prior["args"] != args:
                    state["phase"] = "failed"
                    state["error"] = "protocol error: tool_call_id reused with different name or arguments"
                    self._save(state)
                    return
                state["pending"].append(ident)
                continue
            state["calls"][ident] = {
                "id": ident, "name": name, "args": args,
                "task_id": task["id"] if task else None,
                "status": "queued", "attempts": [], "result": None,
            }
            state["pending"].append(ident)
        self._save(state)
        for raw in calls:
            call = state["calls"].get(raw["id"])
            if call is not None and call["status"] == "queued":
                self._emit(state, "tool_call", {"tool_call_id": call["id"], "name": call["name"],
                                                "args": call["args"],
                                                "side_effect": bool(self._is_side(call["name"]))})

    def _complete(self, state: dict[str, Any], call: dict[str, Any], payload: dict[str, Any],
                  *, event: str | None = None) -> None:
        content = _result(payload, self._room(state))
        state["used"]["tool_output_bytes"] += len(content.encode("utf-8"))
        call["result"] = content
        call["status"] = "completed"
        if call["attempts"]:
            call["attempts"][-1]["status"] = "completed"
        state["messages"].append({"role": "tool", "tool_call_id": call["id"], "content": content})
        state["pending"].pop(0)
        self._save(state)
        kind = event or ("tool_result" if payload.get("ok") else "tool_error")
        data_hash = hashlib.sha256(json.dumps(payload.get("data"), ensure_ascii=False,
                                              sort_keys=True, default=str).encode("utf-8")).hexdigest()
        self._emit(state, kind, {
            "tool_call_id": call["id"], "name": call["name"], "args": call["args"],
            "ok": bool(payload.get("ok")),
            **({"error": str(payload.get("error"))[:1000]} if not payload.get("ok") else {}),
            "result_preview": content[:600], "bytes": len(content.encode("utf-8")),
            "truncated": '"truncated":true' in content, "result_hash": data_hash})

    def _run_call(self, state: dict[str, Any], call: dict[str, Any]) -> None:
        name, args = call["name"], call["args"]
        if self._room(state) < 50:
            self._stop_budget(state, "tool_output_bytes")
            return
        extra = self._is_extra(name)
        try:
            if extra:
                self.extras.check(name, args, planning=state["phase"] == "planning")
            else:
                validate(name, args)
                check(self.policy, name, args, planning=state["phase"] == "planning")
            if state["phase"] == "executing" and not state.get("direct"):
                task = self._current_task(state)
                if task is None or name not in task["tools"]:
                    raise ValueError("tool is not declared for the current task")
        except PolicyError as exc:
            self._complete(state, call, {"ok": False, "error": f"denied by policy: {exc}"},
                           event="policy_denied")
            return
        except (ValueError, TypeError) as exc:
            self._complete(state, call, {"ok": False, "error": str(exc)})
            return
        side = self._is_side(name)
        if side and state["used"]["side_effects"] >= state["limits"]["side_effects"]:
            self._stop_budget(state, "side_effects")
            return
        if side:
            state["used"]["side_effects"] += 1
            attempt: dict[str, Any] = {"status": "started", "number": len(call["attempts"]) + 1}
            if name == "write_file":
                attempt["before_sha256"] = _sha(self.policy.path(args["path"], write=True))
            call["attempts"].append(attempt)
            call["status"] = "started"
            self._save(state)
        try:
            room = max(0, self._room(state) - 150)
            if extra:
                data = self.extras.execute(name, args, state=state, output_room=room)
            else:
                data = execute(self.policy, name, args, output_room=room)
            payload = {"ok": True, "data": data}
        except PolicyError as exc:
            payload = {"ok": False, "error": f"denied by policy: {exc}"}
        except Exception as exc:
            payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if self.after_tool:
            self.after_tool(call)  # deterministic crash point: action ran, result is not yet saved
        if side and name == "write_file" and payload["ok"]:
            call["attempts"][-1]["after_sha256"] = _sha(self.policy.path(args["path"], write=True))
        self._complete(state, call, payload)

    def _pending(self, state: dict[str, Any]) -> None:
        while state["pending"] and state["phase"] in {"planning", "executing"}:
            call = state["calls"][state["pending"][0]]
            if call["status"] == "completed":
                state["messages"].append({"role": "tool", "tool_call_id": call["id"],
                                          "content": call["result"]})
                state["pending"].pop(0)
                self._save(state)
                continue
            if call["status"] == "started":
                call["status"] = "uncertain"
                state["phase"] = "uncertain"
                self._save(state)
                return
            if self._is_extra(call["name"]):
                needs_approval = self.extras.needs_approval(call["name"], state["mode"])
            else:
                side = call["name"] in SIDE_EFFECTS
                needs_approval = side and (state["mode"] == "safe" or call["name"] == "delete_file")
            if needs_approval and call["status"] != "approved":
                call["status"] = "waiting_approval"
                state["phase"] = "waiting_action_approval"
                self._save(state)
                self._emit(state, "approval_requested", {"tool_call_id": call["id"],
                                                         "name": call["name"], "args": call["args"]})
                return
            self._run_call(state, call)

    def _current_task(self, state: dict[str, Any]) -> dict[str, Any] | None:
        done = {task["id"] for task in state["tasks"] if task["status"] == "completed"}
        for task in state["tasks"]:
            if task["status"] != "completed" and all(dep in done for dep in task["dependencies"]):
                return task
        return None

    def _verify(self, state: dict[str, Any], task: dict[str, Any]) -> dict[str, Any] | None:
        proof = task["verification"]
        calls = [c for c in state["calls"].values() if c["task_id"] == task["id"] and
                 c["status"] == "completed" and c["result"] and json.loads(c["result"]).get("ok")]
        kind = proof["kind"]
        def same_path(left: str, right: str) -> bool:
            try:
                return self.policy.path(left) == self.policy.path(right)
            except ValueError:
                return False

        if kind == "read_files":
            readable = [c for c in calls if c["name"] == "read_file" and
                        not json.loads(c["result"]).get("truncated") and
                        not json.loads(c["result"]).get("data", {}).get("truncated")]
            matched = [c["id"] for path in proof["paths"] for c in readable
                       if same_path(c["args"]["path"], path)]
            if len(matched) >= len(proof["paths"]) and all(
                any(same_path(c["args"]["path"], path) for c in readable)
                for path in proof["paths"]
            ):
                return {"tool_call_ids": matched}
        if kind == "file_changed":
            for c in calls:
                if c["name"] == "write_file" and same_path(c["args"]["path"], proof["path"]):
                    first = c["attempts"][0]
                    latest = c["attempts"][-1]
                    if (first.get("before_sha256") != latest.get("after_sha256") and
                        latest.get("after_sha256") == _sha(self.policy.path(proof["path"]))):
                        return {"tool_call_id": c["id"], "sha256": latest["after_sha256"]}
        if kind == "file_deleted":
            for c in calls:
                if c["name"] == "delete_file" and same_path(c["args"]["path"], proof["path"]):
                    if not self.policy.path(proof["path"]).exists():
                        return {"tool_call_id": c["id"], "deleted": True}
        if kind == "tests_pass":
            for c in calls:
                if c["name"] == "bash" and c["args"]["command"] == proof["command"]:
                    data = json.loads(c["result"]).get("data", {})
                    if data.get("exit_code") == 0 and not data.get("timed_out"):
                        return {"tool_call_id": c["id"], "exit_code": 0}
        return None

    def _checklist(self, state: dict[str, Any]) -> None:
        for task in state["tasks"]:
            marker = "x" if task["status"] == "completed" else " "
            self._print(f"[{marker}] {task['id']} - {task['description']}")

    def drive(self, run_id: str) -> dict[str, Any]:
        state = self._drive(run_id)
        self._terminal_event(state)
        return state

    def _terminal_event(self, state: dict[str, Any]) -> None:
        """Emit run_finished / run_failed once per terminal phase."""
        phase = state["phase"]
        marker = phase + "|" + str(state.get("error"))
        if state.get("_terminal_marker") == marker:
            return
        if phase == "completed":
            kind = "run_finished"
        elif phase in {"failed", "budget_exhausted", "plan_rejected"} or state.get("error"):
            kind = "run_failed"
        else:
            return
        state["_terminal_marker"] = marker
        self._save(state)
        self._emit(state, kind, {"phase": phase, "final": state.get("final"),
                                 "error": state.get("error"), "used": dict(state["used"]),
                                 "usage": dict(state.get("usage") or usage_mod.empty_total())})

    def _drive(self, run_id: str) -> dict[str, Any]:
        state = self.store.load(run_id)
        if any(c["status"] == "started" for c in state["calls"].values()):
            state["phase"] = "uncertain"
            for c in state["calls"].values():
                if c["status"] == "started":
                    c["status"] = "uncertain"
            self._save(state)
        if state["phase"] not in {"planning", "executing"}:
            return state
        state["error"] = None
        for _ in range(200):
            if state["pending"]:
                self._pending(state)
            if state["phase"] not in {"planning", "executing"}:
                return state
            if state["pending"]:
                continue
            if state["phase"] == "executing" and not state.get("direct"):
                task = self._current_task(state)
                if task is None:
                    state["phase"] = "completed"
                    self._save(state)
                    return state
                if not task.get("prompted"):
                    task["status"] = "running"
                    task["prompted"] = True
                    state["messages"].append({"role": "user", "content":
                        f"Current task {task['id']}: {task['description']}. "
                        f"Required evidence: {json.dumps(task['verification'])}. "
                        "You MUST invoke an offered tool to produce this evidence; do not merely "
                        "describe the change. Then report completion in plain text. "
                        "Work only on this task."})
                    self._checklist(state)
                    self._save(state)
            self._ask(state)
            if state["error"]:
                return state
        state["phase"] = "failed"
        state["error"] = "agent loop safety limit reached"
        self._save(state)
        return state

    def approve_plan(self, run_id: str, approved: bool) -> dict[str, Any]:
        state = self.store.load(run_id)
        if state["phase"] != "waiting_plan_approval":
            raise AgentError("run is not waiting for plan approval")
        if not approved:
            state["plan_decision"] = "rejected"
            state["phase"] = "plan_rejected"
            self._save(state)
            return state
        try:
            self._validate_plan_context(state["plan"], state["request"])
        except ValueError as exc:
            raise AgentError(f"plan cannot be approved: {exc}; use revise-plan") from exc
        state["tasks"] = [
            {"id": step["id"], "description": step["description"],
             "dependencies": step["dependencies"], "verification": step["verification"],
             "tools": step["tools"], "status": "pending", "proof": None, "prompted": False}
            for step in state["plan"]["steps"]
        ]
        state["plan_decision"] = "approved"
        state["phase"] = "executing"
        state["messages"].append({"role": "user", "content": "The plan is approved. Execute tasks in dependency order."})
        self._checklist(state)
        self._save(state)
        return self.drive(run_id)

    def revise_plan(self, run_id: str, reason: str) -> dict[str, Any]:
        state = self.store.load(run_id)
        if state["phase"] != "waiting_plan_approval":
            raise AgentError("run is not waiting for plan revision")
        reason = reason.strip()
        if not reason:
            raise AgentError("plan revision requires a reason")
        state["plan"] = None
        state["plan_decision"] = "revision_requested"
        state["phase"] = "planning"
        state["plan_failures"] = 0
        state["compact_plan_feedback"] = None
        state["messages"].append({"role": "user", "content":
                                  f"Revise the plan. User feedback: {reason[:1000]}. "
                                  "Return the complete corrected plan as JSON."})
        state["plan_attempt_start"] = len(state["messages"])
        self._save(state)
        return self.drive(run_id)

    def decide_action(self, run_id: str, approved: bool, reason: str = "") -> dict[str, Any]:
        state = self.store.load(run_id)
        if state["phase"] != "waiting_action_approval" or not state["pending"]:
            raise AgentError("run is not waiting for action approval")
        call = state["calls"][state["pending"][0]]
        call["decision"] = "approved" if approved else "rejected"
        state["phase"] = "executing"
        self._emit(state, "approval_granted" if approved else "approval_rejected",
                   {"tool_call_id": call["id"], "name": call["name"], "reason": reason.strip()[:1000]})
        if approved:
            call["status"] = "approved"
            self._save(state)
        else:
            detail = reason.strip()[:1000]
            error = "Action rejected by user"
            if detail:
                error += f": {detail}"
            self._complete(state, call, {"ok": False, "error": error}, event="tool_rejected")
        return self.drive(run_id)

    def resolve_uncertain(self, run_id: str, decision: str) -> dict[str, Any]:
        state = self.store.load(run_id)
        if state["phase"] != "uncertain" or not state["pending"]:
            raise AgentError("run has no uncertain action")
        call = state["calls"][state["pending"][0]]
        if call["status"] != "uncertain":
            raise AgentError("pending action is not uncertain")
        if decision == "abort":
            call["resolution"] = "abort"
            state["phase"] = "failed"
            state["error"] = "user aborted an uncertain action"
            self._save(state)
            return state
        if decision == "fail":
            call["resolution"] = "fail"
            state["phase"] = "executing"
            self._complete(state, call, {"ok": False, "error": "Uncertain action marked failed by user"})
            return self.drive(run_id)
        if decision != "retry":
            raise AgentError("decision must be retry, fail or abort")
        # Only an exact-content write is repeatable: replacing a file with the
        # same bytes is idempotent, and only while no third-party edit appeared.
        if call["name"] != "write_file":
            raise AgentError("only exact-content write_file can be retried safely")
        attempt = call["attempts"][-1]
        current = _sha(self.policy.path(call["args"]["path"], write=True))
        wanted = hashlib.sha256(call["args"]["content"].encode("utf-8")).hexdigest()
        if current not in {attempt.get("before_sha256"), wanted}:
            raise AgentError("file changed externally; retry is unsafe")
        call["resolution"] = "retry"
        call["status"] = "approved"  # a new attempt will be recorded by _run_call
        state["phase"] = "executing"
        self._save(state)
        return self.drive(run_id)
