"""Agent Skills: discovery, validation and on-demand loading.

A skill is a folder with ``SKILL.md``: YAML frontmatter (``name``,
``description``, optional ``metadata.version``) followed by Markdown
instructions. Progressive disclosure:

1. at run start the model receives only ``name: description`` of every enabled
   valid skill (the *catalog*);
2. the model decides itself whether to call ``load_skill(name)``;
3. only then the full instructions enter the context.

A broken ``SKILL.md`` produces a readable error and does not prevent the other
skills from loading. Skills never change runtime permissions: ``load_skill`` is a
read-only tool that only returns text.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # PyYAML is a declared dependency; the fallback keeps the loader usable.
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class SkillError(ValueError):
    pass


@dataclass
class Skill:
    name: str
    description: str
    version: str
    path: Path
    body: str
    sha256: str
    files: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "version": self.version,
                "sha256": self.sha256, "path": str(self.path)}


def _simple_yaml(text: str) -> dict[str, Any]:
    """Tiny fallback parser: ``key: value``, ``key: >-`` folded blocks, one nested map."""
    data: dict[str, Any] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if line.startswith(" "):
            raise SkillError(f"unexpected indentation in frontmatter line {i + 1}")
        key, sep, value = line.partition(":")
        if not sep:
            raise SkillError(f"frontmatter line {i + 1} is not 'key: value'")
        key, value = key.strip(), value.strip()
        i += 1
        if value in {">", ">-", "|", "|-"} or value == "":
            block = []
            while i < len(lines) and (lines[i].startswith(" ") or not lines[i].strip()):
                block.append(lines[i])
                i += 1
            if value == "" and block and ":" in block[0]:
                nested = {}
                for item in block:
                    if item.strip():
                        k, _, v = item.strip().partition(":")
                        nested[k.strip()] = v.strip().strip("\"'")
                data[key] = nested
            else:
                joiner = "\n" if value.startswith("|") else " "
                data[key] = joiner.join(x.strip() for x in block if x.strip())
        else:
            data[key] = value.strip("\"'")
    return data


def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        raise SkillError("SKILL.md must start with '---' YAML frontmatter")
    parts = text.split("\n")
    try:
        end = next(i for i in range(1, len(parts)) if parts[i].strip() == "---")
    except StopIteration:
        raise SkillError("frontmatter is not closed with '---'") from None
    raw = "\n".join(parts[1:end])
    body = "\n".join(parts[end + 1:]).strip()
    try:
        meta = yaml.safe_load(raw) if yaml is not None else _simple_yaml(raw)
    except Exception as exc:
        raise SkillError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        raise SkillError("frontmatter must be a mapping")
    return meta, body


def dir_hash(path: Path) -> str:
    """sha256 over relative paths and contents of every file in a skill folder."""
    digest = hashlib.sha256()
    for item in sorted(p for p in path.rglob("*") if p.is_file()):
        digest.update(item.relative_to(path).as_posix().encode("utf-8") + b"\0")
        digest.update(item.read_bytes() + b"\0")
    return digest.hexdigest()


def load_skill_dir(path: Path) -> Skill:
    file = path / "SKILL.md"
    if not file.is_file():
        raise SkillError("SKILL.md not found")
    try:
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SkillError("SKILL.md is not UTF-8") from exc
    meta, body = parse_skill_md(text)
    name = meta.get("name")
    description = meta.get("description")
    if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
        raise SkillError("field 'name' must be 1-64 chars: lowercase letters, digits, hyphens")
    if name != path.name:
        raise SkillError(f"field 'name' ({name}) must match folder name ({path.name})")
    if not isinstance(description, str) or not description.strip():
        raise SkillError("field 'description' is required")
    if len(description) > 1024:
        raise SkillError("field 'description' must be at most 1024 characters")
    if not body:
        raise SkillError("SKILL.md has no instructions after the frontmatter")
    metadata = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    version = str(metadata.get("version") or meta.get("version") or "0.0.0")
    files = sorted(p.relative_to(path).as_posix() for p in path.rglob("*")
                   if p.is_file() and p.name != "SKILL.md")
    return Skill(name=name, description=" ".join(description.split()), version=version,
                 path=path, body=body, sha256=dir_hash(path), files=files)


class SkillCatalog:
    """Skills installed in one directory plus the enabled/disabled switches."""

    def __init__(self, directory: Path, state_file: Path | None = None):
        self.directory = directory
        self.state_file = state_file or directory / "skills_state.json"

    # ---------------------------------------------------------------- switches
    def switches(self) -> dict[str, bool]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        return {k: bool(v) for k, v in data.get("enabled", {}).items()}

    def set_enabled(self, name: str, enabled: bool) -> None:
        data = {"enabled": self.switches()}
        data["enabled"][name] = enabled
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _installed_versions(self) -> dict[str, str]:
        """Versions from installed.json for skills whose SKILL.md has no version."""
        try:
            data = json.loads((self.directory / "installed.json").read_text(encoding="utf-8"))
            return {k: str(v.get("version")) for k, v in data.get("skills", {}).items()}
        except (OSError, ValueError, AttributeError):
            return {}

    # --------------------------------------------------------------- discovery
    def discover(self, *, include_disabled: bool = False) -> tuple[list[Skill], list[dict[str, str]]]:
        skills: list[Skill] = []
        errors: list[dict[str, str]] = []
        if not self.directory.is_dir():
            return skills, errors
        switches = self.switches()
        installed = self._installed_versions()
        for folder in sorted(self.directory.iterdir()):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue
            try:
                skill = load_skill_dir(folder)
            except (SkillError, OSError) as exc:
                errors.append({"path": str(folder / "SKILL.md"), "error": str(exc)})
                continue
            if not include_disabled and switches.get(skill.name, True) is False:
                continue
            if skill.version == "0.0.0" and installed.get(skill.name):
                skill.version = installed[skill.name]  # online skills: version = commit SHA
            skills.append(skill)
        return skills, errors


def catalog_prompt(skills: list[Skill]) -> str:
    if not skills:
        return ""
    lines = ["Available skills (instructions for specific kinds of work). Only names and "
             "descriptions are shown. If one clearly fits the user's task, call load_skill "
             "with its name BEFORE doing the work and follow its steps. If none fits, work "
             "without a skill. Skills never grant extra permissions."]
    lines += [f"- {s.name}: {s.description}" for s in skills]
    return "\n".join(lines)


LOAD_SKILL_DEF = {
    "type": "function",
    "function": {
        "name": "load_skill",
        "description": "Load the full instructions of one skill from the catalog by its exact name.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                       "required": ["name"], "additionalProperties": False},
    },
}
