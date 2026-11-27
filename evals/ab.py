"""A/B suite (A: no skills, B: skills) as a function, shared by CLI and web UI."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from agent import config as cfg
from agent.model import ChatModel, load_project_env

from .runner import ROOT, SuiteResult, Variant, load_cases, run_suite


def snapshot_skills(out_dir: Path) -> Path:
    """Freeze the installed skills for this suite (later updates do not leak in)."""
    target = out_dir / "skills_snapshot"
    if not target.exists():
        source = cfg.resolve(ROOT, cfg.load(ROOT), "skills")
        shutil.copytree(source, target, ignore=shutil.ignore_patterns(".versions", ".candidates",
                                                                      ".staging", "*.pyc"))
    return target


def model_factory() -> Any:
    load_project_env(ROOT)
    effort = os.environ.get("EVAL_REASONING_EFFORT")
    if effort is not None:
        os.environ["OPENAI_REASONING_EFFORT"] = effort
    return ChatModel()


def run_ab(*, cases: list[str] | None = None, trials: int | None = None, name: str | None = None,
           resume: Path | None = None, progress: Callable[[str], None] | None = None,
           factory: Callable[[], Any] | None = None,
           executor: Callable[..., dict[str, Any]] | None = None) -> SuiteResult:
    config = cfg.load(ROOT)
    if resume:
        out_dir = resume
        saved = json.loads((out_dir / "config.json").read_text(encoding="utf-8"))
        selected = load_cases(saved["cases"])
        trials = saved["trials"]
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = ROOT / "evals" / "results" / (name or f"ab-{stamp}")
        selected = load_cases(cases)
        trials = trials or config["evals"]["trials"]
    skills = snapshot_skills(out_dir)
    variants = [Variant("A", False, None, "агент без каталога скиллов, их инструкций и загрузчика"),
                Variant("B", True, skills, "тот же агент с поддержкой скиллов (замороженный снимок)")]
    factory = factory or model_factory
    describe = {"model": "executor"} if executor else factory().describe()
    return run_suite(selected, variants, trials=trials, out_dir=out_dir, model_factory=factory,
                     executor=executor, progress=progress, meta={"model": describe, "kind": "A/B skills"})
