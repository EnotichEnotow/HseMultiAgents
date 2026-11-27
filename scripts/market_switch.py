"""Publish market version v1 or v2 as market/current (demo of a market update).

    python3 scripts/market_switch.py v2
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"v1", "v2"}:
        raise SystemExit("usage: market_switch.py v1|v2")
    source = ROOT / "market" / sys.argv[1]
    current = ROOT / "market" / "current"
    temp = ROOT / "market" / ".current.tmp"
    if temp.exists():
        shutil.rmtree(temp)
    shutil.copytree(source, temp)
    if current.exists():
        shutil.rmtree(current)
    temp.rename(current)
    print(f"market/current now = {sys.argv[1]}")
