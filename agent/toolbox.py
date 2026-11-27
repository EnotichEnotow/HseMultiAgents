"""External tools: skills, MCP and market, behind one provider interface.

The engine treats them exactly like built-in tools: schema check, policy check,
budget, approval and crash recovery all happen in the same place. A skill only
returns text; it cannot widen permissions.
"""

from __future__ import annotations

from typing import Any, Callable

from .policy import PolicyError
from .skills import LOAD_SKILL_DEF


class Toolbox:
    def __init__(self, *, skills_enabled: bool, mcp: Any = None, market: Any = None,
                 emit: Callable[[str, dict[str, Any], str | None], None]):
        self.skills_enabled = skills_enabled
        self.mcp = mcp
        self.market = market
        self.emit = emit

    # ------------------------------------------------------------ discovery
    def definitions(self, *, planning: bool) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if self.skills_enabled:
            out.append(LOAD_SKILL_DEF)
        if self.mcp is not None:
            out.extend(self.mcp.definitions(planning=planning))
        if self.market is not None:
            out.extend(self.market.definitions(planning=planning))
        return out

    def has(self, name: str) -> bool:
        if name == "load_skill":
            return True  # also in version A, so a stray call is refused and journaled
        if name.startswith("mcp__"):
            return True
        return self.market is not None and self.market.has(name) or name.startswith("market_")

    def is_side_effect(self, name: str) -> bool:
        if name.startswith("mcp__") and self.mcp is not None:
            info = self.mcp.info(name)
            return bool(info and info["side_effect"])
        if self.market is not None and self.market.has(name):
            return self.market.is_side_effect(name)
        return False

    def needs_approval(self, name: str, mode: str) -> bool:
        # Same table as HW1: reads run at once; changes need approval in safe.
        return self.is_side_effect(name) and mode == "safe"

    # -------------------------------------------------------------- checks
    def check(self, name: str, args: Any, *, planning: bool) -> None:
        if name == "load_skill":
            if not self.skills_enabled:
                raise PolicyError("skills are disabled in this configuration")
            if not isinstance(args, dict) or set(args) != {"name"} or not isinstance(args["name"], str):
                raise ValueError("load_skill requires exactly: name (string)")
            return
        if name.startswith("mcp__"):
            if self.mcp is None:
                raise PolicyError("MCP is disabled in this configuration")
            self.mcp.check(name, args, planning=planning)
            return
        if self.market is None or not self.market.has(name):
            raise PolicyError(f"tool {name} is not available in this configuration")
        self.market.check(name, args, planning=planning)

    def execute(self, name: str, args: dict[str, Any], *, state: dict[str, Any],
                output_room: int) -> Any:
        run_id = state["id"]
        if name == "load_skill":
            snapshot = state.get("skill_snapshot") or {}
            skill = snapshot.get(args["name"])
            if skill is None:
                raise ValueError(f"unknown skill {args['name']!r}; choose a name from the catalog")
            self.emit("skill_loaded", {"name": args["name"], "version": skill["version"],
                                       "sha256": skill["sha256"]}, run_id)
            return {"name": args["name"], "version": skill["version"],
                    "instructions": skill["body"], "files": skill.get("files", [])}
        if name.startswith("mcp__"):
            return self.mcp.call(name, args, run_id=run_id, output_room=output_room)
        return self.market.execute(name, args, run_id=run_id)
