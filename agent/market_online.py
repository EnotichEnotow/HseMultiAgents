"""Online skill market: SkillsMP catalog + download from GitHub.

SkillsMP (https://skillsmp.com) is a public catalog of Agent Skills (SKILL.md).
It returns metadata only; the skill files themselves live in GitHub repos::

    GET {api_url}/skills/search?q=<query>&limit=<n>
      -> {"success": true, "data": {"skills": [{"id", "name", "author",
          "description", "githubUrl", "skillUrl", "stars", "updatedAt"}]}}

Version of an online skill = the commit SHA of the last change of its folder
on GitHub (SkillsMP skills have no semantic version). Files are downloaded
from that exact commit, so the content is pinned by the SHA.

Safety (the catalog and the files are untrusted data):
  * HTTPS only (plain http is allowed for 127.0.0.1/localhost, used by tests);
  * timeouts, a limit on response size, on the number of files and total bytes;
  * file paths from GitHub are checked: no absolute paths, no "..", no
    symlinks/submodules, everything stays inside the staging folder;
  * nothing is executed; the market code only writes files into staging,
    the caller verifies SKILL.md and installs atomically;
  * keys (SKILLSMP_API_KEY, GITHUB_TOKEN) come from .env / environment and are
    only sent to their own hosts; they never reach the model or MCP servers.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PART_RE = re.compile(r"^[A-Za-z0-9 ._@+-]+$")
GITHUB_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)"
                       r"(?:/tree/([^/]+)(?:/(.+?))?)?/?$")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
ENV_KEYS = ("SKILLSMP_API_KEY", "GITHUB_TOKEN")


class OnlineError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def read_keys(root: Path) -> dict[str, str]:
    """Optional keys from the environment or the project's .env (never logged)."""
    keys = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
    env_file = root / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.strip() in ENV_KEYS and value.strip() and key.strip() not in keys:
                keys[key.strip()] = value.strip().strip("\"'")
    return keys


def check_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS:
        return
    raise OnlineError(f"only https is allowed: {parsed.scheme}://{parsed.hostname}")


def parse_github_url(url: Any) -> tuple[str, str, str, str]:
    """https://github.com/<owner>/<repo>/tree/<ref>/<path> -> (owner, repo, ref, path)."""
    if not isinstance(url, str):
        raise OnlineError("githubUrl is missing")
    match = GITHUB_RE.match(url.strip())
    if not match:
        raise OnlineError(f"unsupported githubUrl: {url[:120]}")
    owner, repo, ref, path = match.groups()
    path = (path or "").strip("/")
    for part in path.split("/") if path else []:
        if part in {"", ".", ".."} or not PART_RE.match(part):
            raise OnlineError(f"unsafe path in githubUrl: {path[:120]}")
    return owner, repo, ref or "HEAD", path


class Http:
    def __init__(self, timeout: float = 20.0):
        self.timeout = timeout

    def get(self, url: str, headers: dict[str, str] | None = None, *, limit: int = 2_000_000) -> bytes:
        check_url(url)
        request = urllib.request.Request(url, headers={"User-Agent": "hw2-study-agent/market",
                                                       **(headers or {})})
        shown = url.split("?")[0][:160]
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = response.read(limit + 1)
        except urllib.error.HTTPError as exc:
            hint = " (rate limit? set GITHUB_TOKEN / SKILLSMP_API_KEY in .env)" if exc.code in (403, 429) else ""
            raise OnlineError(f"HTTP {exc.code} from {shown}{hint}", exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OnlineError(f"network error for {shown}: {getattr(exc, 'reason', exc)}") from exc
        if len(data) > limit:
            raise OnlineError(f"response from {shown} is larger than {limit} bytes")
        return data

    def get_json(self, url: str, headers: dict[str, str] | None = None, *, limit: int = 2_000_000) -> Any:
        try:
            return json.loads(self.get(url, headers, limit=limit).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise OnlineError(f"invalid JSON from {url.split('?')[0][:160]}") from exc


class SkillsMPSource:
    """One online source of type ``skillsmp`` from agent.json."""

    def __init__(self, config: dict[str, Any], keys: dict[str, str] | None = None):
        keys = keys or {}
        self.config = config
        self.api_url = str(config.get("api_url", "https://skillsmp.com/api/v1")).rstrip("/")
        self.github_api = str(config.get("github_api", "https://api.github.com")).rstrip("/")
        self.github_raw = str(config.get("github_raw", "https://raw.githubusercontent.com")).rstrip("/")
        self.max_files = int(config.get("max_files", 40))
        self.max_bytes = int(config.get("max_skill_bytes", 1_000_000))
        self.http = Http(float(config.get("timeout_seconds", 20)))
        self.api_headers = {"Accept": "application/json"}
        if keys.get("SKILLSMP_API_KEY"):
            self.api_headers["Authorization"] = f"Bearer {keys['SKILLSMP_API_KEY']}"
        self.github_headers = {"Accept": "application/vnd.github+json"}
        if keys.get("GITHUB_TOKEN"):
            self.github_headers["Authorization"] = f"Bearer {keys['GITHUB_TOKEN']}"

    # --------------------------------------------------------------- catalog
    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        url = f"{self.api_url}/skills/search?" + urllib.parse.urlencode({"q": query, "limit": int(limit)})
        data = self.http.get_json(url, self.api_headers)
        if not isinstance(data, dict) or data.get("success") is False:
            error = data.get("error") if isinstance(data, dict) else None
            raise OnlineError(f"SkillsMP search failed: {str(error)[:200]}")
        skills = (data.get("data") or {}).get("skills") if isinstance(data.get("data"), dict) else None
        if not isinstance(skills, list):
            raise OnlineError("SkillsMP response has no data.skills list")
        out = []
        for raw in skills:
            entry = self.entry(raw)
            if entry is not None:
                out.append(entry)
        return out

    @staticmethod
    def entry(raw: Any) -> dict[str, Any] | None:
        """Normalize one catalog record; anything malformed is skipped."""
        if not isinstance(raw, dict):
            return None
        name = raw.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
            return None
        try:
            owner, repo, ref, path = parse_github_url(raw.get("githubUrl"))
        except OnlineError:
            return None
        stars = raw.get("stars")
        return {"name": name, "id": str(raw.get("id") or "")[:200],
                "author": str(raw.get("author") or owner)[:100],
                "description": " ".join(str(raw.get("description") or "").split())[:1024],
                "stars": stars if isinstance(stars, int) else 0,
                "updated_at": raw.get("updatedAt") if isinstance(raw.get("updatedAt"), int) else None,
                "url": raw["githubUrl"], "skill_url": str(raw.get("skillUrl") or "")[:300],
                "owner": owner, "repo": repo, "ref": ref, "dir": path, "version": None}

    # --------------------------------------------------------------- version
    def commit_of(self, entry: dict[str, Any]) -> str:
        """Full SHA of the last commit that changed the skill folder."""
        params = {"per_page": 1, "sha": entry["ref"]}
        if entry["dir"]:
            params["path"] = entry["dir"]
        url = (f"{self.github_api}/repos/{entry['owner']}/{entry['repo']}/commits?"
               + urllib.parse.urlencode(params))
        data = self.http.get_json(url, self.github_headers)
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise OnlineError(f"no commits for {entry['owner']}/{entry['repo']}/{entry['dir']}")
        sha = str(data[0].get("sha") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise OnlineError("GitHub returned an invalid commit SHA")
        return sha

    # -------------------------------------------------------------- download
    def _list(self, entry: dict[str, Any], commit: str, rel: str, depth: int,
              found: list[tuple[str, int]]) -> None:
        path = "/".join(p for p in (entry["dir"], rel) if p)
        url = (f"{self.github_api}/repos/{entry['owner']}/{entry['repo']}/contents/"
               f"{urllib.parse.quote(path)}?ref={commit}")
        items = self.http.get_json(url, self.github_headers)
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            raise OnlineError("GitHub contents response is not a list")
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            if name in {"", ".", ".."} or "/" in name or "\\" in name or not PART_RE.match(name):
                raise OnlineError(f"unsafe file name in skill folder: {name[:80]!r}")
            child = f"{rel}/{name}" if rel else name
            kind = item.get("type")
            if kind == "file":
                found.append((child, int(item.get("size") or 0)))
            elif kind == "dir" and depth < 3:
                self._list(entry, commit, child, depth + 1, found)
            # symlinks, submodules and deeper folders are skipped on purpose
            if len(found) > self.max_files:
                raise OnlineError(f"skill folder has more than {self.max_files} files")

    def _file_via_api(self, entry: dict[str, Any], commit: str, remote: str) -> bytes:
        url = (f"{self.github_api}/repos/{entry['owner']}/{entry['repo']}/contents/"
               f"{urllib.parse.quote(remote)}?ref={commit}")
        item = self.http.get_json(url, self.github_headers, limit=self.max_bytes * 2)
        if not isinstance(item, dict) or item.get("encoding") != "base64" or not isinstance(item.get("content"), str):
            raise OnlineError(f"GitHub API did not return the content of {remote[-80:]}")
        try:
            return base64.b64decode(item["content"], validate=False)
        except ValueError as exc:
            raise OnlineError(f"invalid base64 content for {remote[-80:]}") from exc

    def download(self, entry: dict[str, Any], commit: str, target: Path) -> list[str]:
        """Download the skill folder at ``commit`` into ``target`` (staging)."""
        files: list[tuple[str, int]] = []
        self._list(entry, commit, "", 0, files)
        if not any(rel == "SKILL.md" for rel, _ in files):
            raise OnlineError("SKILL.md not found in the skill folder")
        if sum(size for _, size in files) > self.max_bytes:
            raise OnlineError(f"skill folder is larger than {self.max_bytes} bytes")
        base = target.resolve()
        total = 0
        written = []
        for rel, _size in files:
            destination = (target / rel).resolve()
            if base not in destination.parents:
                raise OnlineError(f"path escapes the staging folder: {rel}")
            remote = "/".join(p for p in (entry["dir"], rel) if p)
            url = (f"{self.github_raw}/{entry['owner']}/{entry['repo']}/{commit}/"
                   f"{urllib.parse.quote(remote)}")
            try:
                data = self.http.get(url, None, limit=self.max_bytes)
            except OnlineError as exc:
                if exc.code not in (403, 429):
                    raise
                data = self._file_via_api(entry, commit, remote)  # raw host rate-limited: use the API
            total += len(data)
            if total > self.max_bytes:
                raise OnlineError(f"skill folder is larger than {self.max_bytes} bytes")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            written.append(rel)
        return written
