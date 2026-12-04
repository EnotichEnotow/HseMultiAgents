"""Online market (SkillsMP + GitHub) without network: a fake HTTP server plays both APIs."""

from __future__ import annotations

import base64
import json
import shutil
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent.market import Market, MarketError, MarketTools
from agent.market_online import OnlineError, check_url, parse_github_url
from agent.skills import SkillCatalog

ROOT = Path(__file__).resolve().parents[1]
SHA1 = "1" * 40
SHA2 = "2" * 40


def skill_md(name: str, description: str, body: str = "1. Do the thing.\n") -> bytes:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n{body}".encode()


class FakeWeb:
    """SkillsMP search + GitHub commits/contents/raw, all served from memory."""

    def __init__(self) -> None:
        self.catalog: list[dict] = []
        # (owner, repo, dir) -> {"commit": sha, "files": {commit: {rel: bytes}}}
        self.repos: dict[tuple[str, str, str], dict] = {}
        self.fail: str | None = None  # "search" | "github" | None
        self.extra_entries: dict[tuple[str, str, str], list[dict]] = {}
        self.requests: list[str] = []
        web = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # silence
                pass

            def send(self, code: int, payload: bytes, kind: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self) -> None:  # noqa: N802
                web.requests.append(self.path)
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                parts = [urllib.parse.unquote(p) for p in parsed.path.split("/") if p]
                if parts[:4] == ["api", "v1", "skills", "search"]:
                    if web.fail == "search":
                        return self.send(503, b'{"success":false,"error":"down"}')
                    q = query.get("q", [""])[0].lower()
                    hits = [s for s in web.catalog if any(w in (s["id"] + " " + s["name"] + " " + s["description"]).lower()
                                                           for w in q.split())]
                    return self.send(200, json.dumps({"success": True, "data": {"skills": hits}}).encode())
                if web.fail == "github":
                    return self.send(500, b"{}")
                if parts[:2] == ["gh", "repos"] and len(parts) == 5 and parts[4] == "commits":
                    repo = web.repos.get((parts[2], parts[3], query.get("path", [""])[0]))
                    return self.send(200, json.dumps([{"sha": repo["commit"]}] if repo else []).encode())
                if parts[:2] == ["gh", "repos"] and len(parts) >= 5 and parts[4] == "contents":
                    owner, name = parts[2], parts[3]
                    ref = query.get("ref", [""])[0]
                    path = "/".join(parts[5:])
                    for (o, r, d), repo in web.repos.items():
                        if (o, r) != (owner, name) or not (path == d or path.startswith(d + "/")):
                            continue
                        files = repo["files"].get(ref, {})
                        rel = path[len(d):].strip("/")
                        if rel in files:  # a single file: GitHub returns its base64 content
                            item = {"name": rel.split("/")[-1], "type": "file", "size": len(files[rel]),
                                    "encoding": "base64", "content": base64.b64encode(files[rel]).decode()}
                            return self.send(200, json.dumps(item).encode())
                        listing, dirs = [], set()
                        for fname, data in files.items():
                            if rel and not fname.startswith(rel + "/"):
                                continue
                            rest = fname[len(rel) + 1:] if rel else fname
                            head = rest.split("/")[0]
                            if "/" in rest:
                                dirs.add(head)
                            else:
                                listing.append({"name": head, "type": "file", "size": len(data)})
                        listing += [{"name": x, "type": "dir"} for x in sorted(dirs)]
                        listing += web.extra_entries.get((o, r, d), [])
                        return self.send(200, json.dumps(listing).encode())
                    return self.send(404, b"{}")
                if parts[:1] == ["raw"] and web.fail == "raw":
                    return self.send(429, b"Too Many Requests", "text/plain")
                if parts[:1] == ["raw"]:
                    owner, name, ref = parts[1], parts[2], parts[3]
                    path = "/".join(parts[4:])
                    for (o, r, d), repo in web.repos.items():
                        if (o, r) == (owner, name) and path.startswith(d + "/"):
                            data = repo["files"].get(ref, {}).get(path[len(d) + 1:])
                            if data is not None:
                                return self.send(200, data, "text/plain")
                    return self.send(404, b"not found", "text/plain")
                return self.send(404, b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def publish(self, owner: str, repo: str, directory: str, name: str, description: str,
                files: dict[str, bytes], commit: str, sid: str | None = None, stars: int = 10) -> None:
        key = (owner, repo, directory)
        entry = self.repos.setdefault(key, {"commit": commit, "files": {}})
        entry["commit"] = commit
        entry["files"][commit] = files
        record = {"id": sid or f"{owner}-{repo}-{name}", "name": name, "author": owner,
                  "description": description, "stars": stars, "updatedAt": 1796000000,
                  "githubUrl": f"https://github.com/{owner}/{repo}/tree/main/{directory}",
                  "skillUrl": f"https://skillsmp.com/x/{name}"}
        self.catalog = [s for s in self.catalog if s["id"] != record["id"]] + [record]


class OnlineMarketCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        (self.tmp / "skills").mkdir()
        self.web = FakeWeb()
        self.addCleanup(self.web.close)
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes",
                         "Weekly status report and standup notes for a task tracker",
                         {"SKILL.md": skill_md("standup-notes", "Weekly status report and standup notes"),
                          "references/format.md": b"# format\n"}, SHA1)
        self.source = {"id": "skillsmp", "type": "skillsmp", "api_url": self.web.url + "/api/v1",
                       "github_api": self.web.url + "/gh", "github_raw": self.web.url + "/raw",
                       "watch_queries": ["status report"], "results_per_query": 5,
                       "check_enabled": True, "auto_update": True, "check_interval_minutes": 60,
                       "max_files": 10, "max_skill_bytes": 50_000}
        self.events: list[tuple[str, dict]] = []
        self.market = self.make("eval")

    def make(self, gate: str, sources: list[dict] | None = None) -> Market:
        return Market(self.tmp, self.tmp / "skills", self.tmp / "state", sources or [self.source],
                      emit=lambda kind, data: self.events.append((kind, data)),
                      update_policy={"gate": gate})

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]


class OnlineMarketTest(OnlineMarketCase):
    def test_search_returns_online_skills_with_author_and_url(self) -> None:
        found = self.market.search("status report")
        self.assertEqual([f["name"] for f in found], ["standup-notes"])
        self.assertEqual(found[0]["source"], "skillsmp")
        self.assertEqual(found[0]["author"], "acme")
        self.assertTrue(found[0]["url"].startswith("https://github.com/acme/skills/tree/main/"))

    def test_install_downloads_pinned_commit_and_records_origin(self) -> None:
        info = self.market.install("standup-notes")
        self.assertEqual(info["version"], SHA1[:12])
        self.assertEqual(info["source"], "skillsmp")
        self.assertEqual(info["origin"]["commit"], SHA1)
        self.assertEqual(info["origin"]["author"], "acme")
        self.assertEqual(len(info["sha256"]), 64)
        folder = self.tmp / "skills" / "standup-notes"
        self.assertTrue((folder / "references" / "format.md").is_file())
        skills = {s.name: s for s in SkillCatalog(self.tmp / "skills").discover()[0]}
        self.assertEqual(skills["standup-notes"].version, SHA1[:12])  # version from installed.json
        self.assertTrue(any(r.startswith(f"/raw/acme/skills/{SHA1}/") for r in self.web.requests))
        self.assertIn("skill_installed", self.kinds())

    def test_raw_rate_limit_falls_back_to_github_api(self) -> None:
        self.web.fail = "raw"
        info = self.market.install("standup-notes")
        self.assertEqual(info["version"], SHA1[:12])
        self.assertTrue((self.tmp / "skills" / "standup-notes" / "references" / "format.md").is_file())
        self.assertTrue(any("/contents/skills/standup-notes/SKILL.md" in r for r in self.web.requests))

    def test_install_by_id_when_names_collide(self) -> None:
        self.web.publish("other", "pack", "standup-notes", "standup-notes", "Another status report skill",
                         {"SKILL.md": skill_md("standup-notes", "Another status report skill")}, SHA2,
                         sid="other-pack-standup")
        with self.assertRaises(MarketError) as ctx:
            self.market.install("standup-notes")
        self.assertIn("install one by id", str(ctx.exception))
        info = self.market.install("other-pack-standup")
        self.assertEqual(info["origin"]["author"], "other")

    def test_refresh_reports_new_skills_once(self) -> None:
        first = self.market.refresh()[0]
        self.assertEqual([s["name"] for s in first["new_skills"]], ["standup-notes"])
        second = self.market.refresh()[0]
        self.assertEqual(second["new_skills"], [])
        self.assertEqual(second["updates"], [])
        catalog = self.market.catalog()
        self.assertEqual(catalog[0]["name"], "standup-notes")
        self.assertEqual(catalog[0]["version"], "latest")

    def test_new_commit_becomes_candidate_under_eval_gate(self) -> None:
        self.market.install("standup-notes")
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes",
                         "Weekly status report and standup notes for a task tracker",
                         {"SKILL.md": skill_md("standup-notes", "Weekly status report and standup notes",
                                               "1. Do the thing.\n2. Re-read the file.\n")}, SHA2)
        report = self.market.refresh()[0]
        self.assertEqual(report["updates"], [{"name": "standup-notes", "old_version": SHA1[:12],
                                              "new_version": SHA2[:12]}])
        self.assertEqual(len(report["candidates"]), 1)
        self.assertEqual(report["candidates"][0]["origin"]["commit"], SHA2)
        self.assertEqual(self.market.installed()["standup-notes"]["version"], SHA1[:12])  # not applied yet
        again = self.market.refresh()[0]
        self.assertEqual(again["updates"], [])  # no duplicate candidate

    def test_validate_gate_applies_update_and_rollback_restores(self) -> None:
        market = self.make("validate")
        market.install("standup-notes")
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes", "Weekly status report",
                         {"SKILL.md": skill_md("standup-notes", "Weekly status report v2")}, SHA2)
        report = market.refresh()[0]
        self.assertEqual(len(report["applied"]), 1)
        self.assertEqual(market.installed()["standup-notes"]["version"], SHA2[:12])
        self.assertEqual(market.installed()["standup-notes"]["origin"]["commit"], SHA2)
        market.rollback("standup-notes")
        self.assertEqual(market.installed()["standup-notes"]["version"], SHA1[:12])

    def test_same_commit_with_different_content_is_refused(self) -> None:
        self.market.install("standup-notes")
        self.web.repos[("acme", "skills", "skills/standup-notes")]["files"][SHA1]["SKILL.md"] = \
            skill_md("standup-notes", "tampered")
        shutil.rmtree(self.tmp / "skills" / "standup-notes")
        data = json.loads((self.tmp / "skills" / "installed.json").read_text(encoding="utf-8"))
        data["skills"].pop("standup-notes")
        (self.tmp / "skills" / "installed.json").write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(MarketError) as ctx:
            self.market.install("standup-notes")
        self.assertIn("differs", str(ctx.exception))

    def test_unsafe_file_name_is_refused_and_nothing_installed(self) -> None:
        self.web.extra_entries[("acme", "skills", "skills/standup-notes")] = [
            {"name": "..", "type": "file", "size": 3}]
        with self.assertRaises(MarketError):
            self.market.install("standup-notes")
        self.assertFalse((self.tmp / "skills" / "standup-notes").exists())
        self.assertEqual(self.market.installed(), {})

    def test_too_many_files_or_bytes_are_refused(self) -> None:
        files = {"SKILL.md": skill_md("standup-notes", "Weekly status report")}
        files.update({f"f{i}.md": b"x" for i in range(15)})
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes", "Weekly status report",
                         files, SHA2)
        with self.assertRaises(MarketError) as ctx:
            self.market.install("standup-notes")
        self.assertIn("more than 10 files", str(ctx.exception))
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes", "Weekly status report",
                         {"SKILL.md": skill_md("standup-notes", "Weekly status report", "x" * 60_000)}, SHA1)
        with self.assertRaises(MarketError) as ctx:
            self.market.install("standup-notes")
        self.assertIn("larger than", str(ctx.exception))

    def test_invalid_skill_md_is_refused(self) -> None:
        self.web.publish("acme", "skills", "skills/standup-notes", "standup-notes", "Weekly status report",
                         {"SKILL.md": b"no frontmatter here"}, SHA2)
        with self.assertRaises(MarketError) as ctx:
            self.market.install("standup-notes")
        self.assertIn("invalid SKILL.md", str(ctx.exception))
        self.assertEqual(self.market.installed(), {})

    def test_unavailable_market_keeps_installed_skills(self) -> None:
        self.market.install("standup-notes")
        before = (self.tmp / "skills" / "standup-notes" / "SKILL.md").read_bytes()
        self.web.fail = "github"
        report = self.market.refresh()[0]
        self.assertTrue(report["errors"])
        self.assertIn("market_error", self.kinds())
        self.assertEqual((self.tmp / "skills" / "standup-notes" / "SKILL.md").read_bytes(), before)
        self.web.fail = "search"
        self.assertEqual(self.market.search("status report"), [])  # error is an event, not a crash

    def test_name_taken_by_local_skill_is_not_overwritten(self) -> None:
        local = {"id": "study", "path": "market/current", "check_enabled": True}
        shutil.copytree(ROOT / "market" / "v1", self.tmp / "market" / "current")
        market = self.make("eval", [local, self.source])
        market.install("weekly-status-report", source_id="study")
        self.web.publish("acme", "skills", "skills/weekly-status-report", "weekly-status-report",
                         "Weekly status report", {"SKILL.md": skill_md("weekly-status-report", "Weekly")}, SHA2,
                         sid="acme-weekly")
        with self.assertRaises(MarketError) as ctx:
            market.install("acme-weekly", source_id="skillsmp")
        self.assertIn("already installed from study", str(ctx.exception))
        report = market.refresh("skillsmp")[0]
        self.assertEqual(report["updates"], [])  # a same-named online skill is not "our" update

    def test_model_tools_search_and_install_online(self) -> None:
        tools = MarketTools(self.market)
        found = tools.execute("market_search", {"query": "status report"}, run_id="r1")
        self.assertEqual(found["results"][0]["source"], "skillsmp")
        result = tools.execute("market_install", {"name": found["results"][0]["id"]}, run_id="r1")
        self.assertEqual(result["version"], SHA1[:12])
        self.assertEqual(result["installed"], "standup-notes")  # skill name, not the catalog id
        self.assertTrue(tools.is_side_effect("market_install"))


class OnlineHelpersTest(unittest.TestCase):
    def test_only_https_or_localhost(self) -> None:
        check_url("https://skillsmp.com/api/v1/skills/search")
        check_url("http://127.0.0.1:9000/x")
        for bad in ("http://skillsmp.com/x", "file:///etc/passwd", "ftp://x"):
            with self.assertRaises(OnlineError):
                check_url(bad)

    def test_github_url_parsing_rejects_traversal(self) -> None:
        self.assertEqual(parse_github_url("https://github.com/a/b/tree/main/skills/x"),
                         ("a", "b", "main", "skills/x"))
        self.assertEqual(parse_github_url("https://github.com/a/b"), ("a", "b", "HEAD", ""))
        for bad in ("https://github.com/a/b/tree/main/../x", "https://evil.com/a/b", None):
            with self.assertRaises(OnlineError):
                parse_github_url(bad)


if __name__ == "__main__":
    unittest.main()
