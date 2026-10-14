"""Strict tool schemas and bounded, policy-checked execution."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from .policy import Policy, PolicyError


SPECS: dict[str, dict[str, type]] = {
    "list_files": {"path": str},
    "read_file": {"path": str},
    "write_file": {"path": str, "content": str},
    "delete_file": {"path": str},
    "bash": {"command": str, "cwd": str},
}
SIDE_EFFECTS = {"write_file", "delete_file", "bash"}


def definitions(*, planning: bool) -> list[dict[str, Any]]:
    names = ("list_files", "read_file") if planning else tuple(SPECS)
    descriptions = {
        "list_files": "List immediate children of a directory inside workspace.",
        "read_file": "Read a UTF-8 file inside workspace.",
        "write_file": "Replace a UTF-8 file inside workspace with exact content.",
        "delete_file": "Delete a file inside workspace; always requires user approval.",
        "bash": "Run one policy-allowed simple command through Bash in an allowed cwd.",
    }
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": descriptions[name],
                "parameters": {
                    "type": "object",
                    "properties": {key: {"type": "string"} for key in SPECS[name]},
                    "required": list(SPECS[name]),
                    "additionalProperties": False,
                },
            },
        }
        for name in names
    ]


def validate(name: str, args: Any) -> None:
    if name not in SPECS:
        raise ValueError(f"unknown tool: {name}")
    if not isinstance(args, dict) or set(args) != set(SPECS[name]):
        raise ValueError(f"{name} requires exactly: {', '.join(SPECS[name])}")
    for key, expected in SPECS[name].items():
        if type(args[key]) is not expected:
            raise ValueError(f"{name}.{key} must be a string")


def check(policy: Policy, name: str, args: dict[str, str], *, planning: bool) -> None:
    validate(name, args)
    if planning and name not in {"list_files", "read_file"}:
        raise PolicyError("Plan Mode permits reading tools only")
    if name == "bash":
        policy.command(args["command"], args["cwd"])
    else:
        policy.path(args["path"], write=name in {"write_file", "delete_file"})


def _capture_bash(command: str, cwd: Path, seconds: int, max_bytes: int) -> dict[str, Any]:
    executable = os.environ.get("BASH_EXECUTABLE", "bash")
    process = subprocess.Popen(
        [executable, "-c", command], cwd=cwd, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    )
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    cut = {"stdout": False, "stderr": False}

    def drain(which: str, stream: Any) -> None:
        while chunk := stream.read(4096):
            remaining = max(0, max_bytes - len(buffers[which]))
            buffers[which].extend(chunk[:remaining])
            if len(chunk) > remaining:
                cut[which] = True

    threads = [threading.Thread(target=drain, args=(key, stream), daemon=True)
               for key, stream in (("stdout", process.stdout), ("stderr", process.stderr))]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        process.wait()
    for thread in threads:
        thread.join(timeout=2)
    process.stdout.close()
    process.stderr.close()
    return {
        "stdout": buffers["stdout"].decode("utf-8", errors="replace"),
        "stderr": buffers["stderr"].decode("utf-8", errors="replace"),
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "truncated": any(cut.values()),
    }


def execute(policy: Policy, name: str, args: dict[str, str], *, output_room: int) -> dict[str, Any]:
    check(policy, name, args, planning=False)
    if name == "bash":
        directory = policy.command(args["command"], args["cwd"])
        return _capture_bash(args["command"], directory, policy.limits["bash_seconds"], output_room)
    target = policy.path(args["path"], write=name in {"write_file", "delete_file"})
    if name == "list_files":
        if not target.is_dir():
            raise ValueError("not a directory")
        names = sorted(child.name + ("/" if child.is_dir() else "") for child in target.iterdir())
        kept, size = [], 0
        for item in names:
            size += len(item.encode("utf-8")) + 4
            if size > output_room:
                return {"files": kept, "truncated": True}
            kept.append(item)
        return {"files": kept, "truncated": False}
    if name == "read_file":
        if not target.is_file():
            raise ValueError("not a file")
        if target.stat().st_size > policy.limits["file_bytes"]:
            raise ValueError("file exceeds configured size limit")
        with target.open("rb") as stream:
            raw = stream.read(max(0, output_room) + 1)
        truncated = len(raw) > output_room
        return {"content": raw[:output_room].decode("utf-8", errors="ignore"),
                "truncated": truncated}
    if name == "write_file":
        raw = args["content"].encode("utf-8")
        if len(raw) > policy.limits["file_bytes"]:
            raise ValueError("content exceeds configured size limit")
        if not target.parent.is_dir():
            raise ValueError("parent directory does not exist")
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, prefix=".agent-", delete=False) as temp:
                temp_name = temp.name
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_name, target)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)
        return {"path": args["path"], "bytes_written": len(raw)}
    if name == "delete_file":
        if not target.is_file():
            raise ValueError("not a file")
        target.unlink()
        return {"path": args["path"], "deleted": True}
    raise AssertionError(name)
