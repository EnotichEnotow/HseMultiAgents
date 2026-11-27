"""Create a disposable copy of the agent and the broken control project."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path


PROJECT = Path(__file__).resolve().parent
BROKEN_ORDER = (
    "def calculate_total(prices: list[float], discount_percent: float) -> float:\n"
    "    return sum(prices) - discount_percent\n"
)


def create_demo(root: Path) -> None:
    """Populate an existing empty directory; never overwrite a prior run."""
    if any(root.iterdir()):
        raise ValueError(f"demo directory is not empty: {root}")
    shutil.copytree(PROJECT / "agent", root / "agent",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(PROJECT / "policy.json", root / "policy.json")
    (root / ".env-source").write_text(str(PROJECT / ".env") + "\n", encoding="utf-8")
    workspace = root / "workspace"
    workspace.mkdir()
    (workspace / "order.py").write_text(BROKEN_ORDER, encoding="utf-8")
    shutil.copy2(PROJECT / "workspace" / "test_order.py", workspace / "test_order.py")
    (workspace / "blocked").mkdir()
    (workspace / "blocked" / "note.txt").write_text("This directory is denied by policy.\n",
                                                      encoding="utf-8")


if __name__ == "__main__":
    destination = Path(tempfile.mkdtemp(prefix="homework1-demo-"))
    create_demo(destination)
    print(destination)
