"""Reset installed skills to the initial state: market v1, three skills installed.

    python3 scripts/reset_skills.py          # also clears market/update state
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent import config as cfg  # noqa: E402
from agent.market import Market  # noqa: E402

BASE = ["export-task-ids", "weekly-status-report", "investigate-test-failure"]

if __name__ == "__main__":
    subprocess.run([sys.executable, str(ROOT / "scripts" / "market_switch.py"), "v1"], check=True)
    skills = ROOT / "skills"
    if skills.exists():
        shutil.rmtree(skills)
    skills.mkdir()
    state = ROOT / ".agent_state"
    for name in ("market_seen.json", "skills_state.json", "market_online.json"):
        (state / name).unlink(missing_ok=True)
    shutil.rmtree(state / "updates", ignore_errors=True)
    config = cfg.load(ROOT)
    market = Market(ROOT, skills, state, config["market"]["sources"])
    for name in BASE:
        info = market.install(name, source_id="study-market", reason="initial install")
        print(f"installed {name} {info['version']}")
    market.refresh(forced=True)  # remember what the market had, so v1 extras are not "new" later
    print("skills reset to market v1")
