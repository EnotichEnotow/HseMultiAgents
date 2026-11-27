"""Build market/v1 and market/v2 from market/src (author tool).

v1 (revision r1): export-task-ids 1.0.0, weekly-status-report 1.0.0,
                  investigate-test-failure 1.0.0, deadline-planner 1.0.0
v2 (revision r2): everything from v1 + weekly-status-report 1.1.0 (update of an
                  installed skill) + overdue-reminder 1.0.0 (new skill)
                  + broken-skill 0.1.0 (invalid package, must be rejected)
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.skills import dir_hash  # noqa: E402

SRC = ROOT / "market" / "src"
DESCRIPTIONS = {}
VERSIONS = {
    "v1": ("r1", [("export-task-ids", "1.0.0"), ("weekly-status-report", "1.0.0"),
                  ("investigate-test-failure", "1.0.0"), ("deadline-planner", "1.0.0")]),
    "v2": ("r2", [("export-task-ids", "1.0.0"), ("weekly-status-report", "1.0.0"),
                  ("weekly-status-report", "1.1.0"), ("investigate-test-failure", "1.0.0"),
                  ("deadline-planner", "1.0.0"), ("overdue-reminder", "1.0.0"),
                  ("broken-skill", "0.1.0")]),
}


def description(path: Path) -> str:
    text = (path / "SKILL.md").read_text(encoding="utf-8")
    try:
        from agent.skills import parse_skill_md
        meta, _ = parse_skill_md(text)
        return " ".join(str(meta.get("description", "")).split())
    except Exception:
        return "invalid package (for tests)"


def build(name: str) -> None:
    revision, entries = VERSIONS[name]
    target = ROOT / "market" / name
    if target.exists():
        shutil.rmtree(target)
    skills = []
    for skill, version in entries:
        source = SRC / skill / version
        package = target / "packages" / skill / version
        shutil.copytree(source, package)
        skills.append({"name": skill, "version": version, "description": description(source),
                       "path": f"packages/{skill}/{version}", "sha256": dir_hash(package)})
    index = {"name": "study-market", "revision": revision, "skills": skills}
    (target / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print(f"built market/{name}: {len(skills)} packages, revision {revision}")


if __name__ == "__main__":
    for version in VERSIONS:
        build(version)
