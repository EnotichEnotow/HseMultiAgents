"""Security decisions are deliberately separate from the agent loop."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PureWindowsPath


class PolicyError(ValueError):
    pass


class Policy:
    def __init__(self, workspace: Path, filename: Path):
        self.workspace = workspace.resolve(strict=True)
        self.filename = filename.resolve(strict=True)
        if self.filename == self.workspace or self.workspace in self.filename.parents:
            raise PolicyError("policy must be outside the mutable workspace")
        self.data = json.loads(self.filename.read_text(encoding="utf-8"))
        self.allow_dirs = [self._config_path(x) for x in self.data["directories"]["allow"]]
        self.deny_dirs = [self._config_path(x) for x in self.data["directories"]["deny"]]
        self.protected = [self._config_path(x) for x in self.data.get("protected_files", [])]
        self.limits = self.data["limits"]
        if not self.allow_dirs:
            raise PolicyError("at least one allowed directory is required")
        for name in ("model_requests", "tool_calls", "side_effects", "tool_output_bytes"):
            if not isinstance(self.limits[name], int) or self.limits[name] < 0:
                raise PolicyError(f"invalid limit: {name}")

    def _config_path(self, raw: str) -> Path:
        if not isinstance(raw, str) or not raw:
            raise PolicyError("invalid configured path")
        path = Path(raw)
        if path.is_absolute() or PureWindowsPath(raw).drive or ".." in path.parts:
            raise PolicyError(f"configured path must be relative to workspace: {raw}")
        resolved = (self.workspace / path).resolve(strict=False)
        if not self._inside(resolved, self.workspace):
            raise PolicyError(f"configured path escapes workspace: {raw}")
        return resolved

    @staticmethod
    def _inside(path: Path, parent: Path) -> bool:
        return path == parent or parent in path.parents

    def path(self, raw: str, *, write: bool = False) -> Path:
        if not isinstance(raw, str) or not raw:
            raise PolicyError("path must be a nonempty string")
        path = Path(raw)
        if path.is_absolute() or PureWindowsPath(raw).drive or ".." in path.parts:
            raise PolicyError("absolute paths and '..' are forbidden")
        target = (self.workspace / path).resolve(strict=False)
        if not self._inside(target, self.workspace):
            raise PolicyError("path escapes workspace, possibly through a symlink")
        if not any(self._inside(target, directory) for directory in self.allow_dirs):
            raise PolicyError("directory is not allowed")
        if any(self._inside(target, directory) for directory in self.deny_dirs):
            raise PolicyError("directory is denied by policy")
        if write and target in self.protected:
            raise PolicyError("file is protected by policy")
        return target

    def command(self, command: str, cwd: str) -> Path:
        directory = self.path(cwd)
        if not directory.is_dir():
            raise PolicyError("Bash cwd must be an existing directory")
        if not isinstance(command, str) or not command:
            raise PolicyError("command must be a nonempty string")
        # Only exact simple commands are supported. This excludes shell expansion,
        # pipelines, redirection, command substitution and nested shells.
        if re.search(r"[|&;<>()$`\\\n\r]", command):
            raise PolicyError("shell syntax is forbidden")
        try:
            words = shlex.split(command)
        except ValueError as exc:
            raise PolicyError(f"invalid command syntax: {exc}") from exc
        if not words or any("/" in word or "\\" in word or word == ".." for word in words):
            raise PolicyError("paths in Bash arguments are not supported")
        commands = self.data["commands"]
        if command in commands["deny"]:
            raise PolicyError("command is denied by policy")
        if command not in commands["allow"]:
            raise PolicyError("command is not explicitly allowed")
        if words[0] in {"bash", "sh", "zsh", "cmd", "powershell", "pwsh"}:
            raise PolicyError("nested command interpreters are forbidden")
        return directory
