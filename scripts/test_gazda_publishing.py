"""Local, deterministic publication tests. No credentials, remote writes or network traffic."""
import base64
import copy
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

import sync_site_facts as site
from gazda import publishing as pub, remote

BASE, HEAD, MERGED, OLD_TREE, TREE = [c * 40 for c in "abcde"]
REPORT = "Raportul săptămânii\n".encode()
REF = {"branch": "auto/seo-2026-12-15", "number": 15, "base": BASE, "sha": HEAD,
       "report": hashlib.sha256(REPORT).hexdigest()}


def facts():
    return json.loads((site.ROOT / site.FACTS).read_bytes())


class PrepareTests(unittest.TestCase):
    def test_supplementary_examples_survive_non_price_edits(self):
        source = facts()
        source["rooms"]["published_examples_ron"]["manual"] = 750
        proposal, _ = pub.prepare(source, {pub.ARRIVAL: "16:00"}, "sosire la 16:00")
        self.assertEqual(proposal["facts"]["rooms"]["published_examples_ron"]["manual"], 750)

    def test_spoken_values_summary_and_round_trip(self):
        source = facts()
        changes = {pub.DOUBLE: "255", pub.FAMILY: "375 lei", pub.ARRIVAL: "16:30", pub.DEPARTURE: "10:15",
                   pub.NIGHTS: "1", pub.CANCELLATION: "10"}
        proposal, summary = pub.prepare(source, changes,
            "Dublă două sute cincizeci și cinci de lei, de familie trei sute șaptezeci și cinci de lei. "
            "Sosire după ora patru și jumătate după-amiaza, plecare la zece și un sfert, "
            "minimum o noapte, anulare cu zece zile înainte.")
        self.assertEqual(source, facts())
        self.assertEqual(proposal["original"], pub.digest(source))
        self.assertEqual(json.loads(json.dumps(proposal)), proposal)
        self.assertRegex(proposal["nonce"], r"^[a-f0-9]{16}$")
        self.assertEqual(site.values(proposal["facts"]), (255, 375, "16:30", "10:15", 1, 10))
        self.assertEqual(proposal["facts"]["rooms"]["published_examples_ron"], site.examples(255, 375))
        self.assertNotIn("singură noapte", str(proposal["facts"]["excluded_or_unconfirmed"]))
        self.assertNotIn("rooms.", summary)
        self.assertIn("240 lei pe noapte → de la 255 lei pe noapte", summary)
        self.assertIn("7 zile → 10 zile", summary)
        self.assertEqual(summary.count("→"), 6)
        restored, _ = pub.prepare(proposal["facts"], {pub.NIGHTS: "2"}, "minimum două nopți")
        self.assertEqual(restored["facts"]["excluded_or_unconfirmed"], source["excluded_or_unconfirmed"])

    def test_normalization(self):
        for raw, spoken, expected in (
                ("1250", "O mie două sute cincizeci de lei", 1250),
                ("1.250 lei", "1 250 de lei", 1250),
                ("două sute nouăzeci și nouă", "299 lei", 299),
                ("300", "Începând cu 2027-01-03, trei sute de lei.", 300),
                ("260", "De la 240 la 260 lei", 260)):
            with self.subTest(raw=raw):
                proposal, _ = pub.prepare(facts(), {pub.DOUBLE: raw}, spoken)
                self.assertEqual(site.values(proposal["facts"])[0], expected)
        proposal, _ = pub.prepare(facts(), {pub.DEPARTURE: "9", pub.CANCELLATION: "1"},
                                  "plecare la ora nouă, anulare cu o zi înainte")
        self.assertEqual(site.values(proposal["facts"])[3:], ("09:00", 2, 1))

    def test_unverified_numbers_are_not_proposed(self):
        for key, raw, text in (
            ("name", "3", "3"), (pub.DOUBLE, "two", "2"), (pub.DOUBLE, "2", "două sute cincizeci"),
            (pub.NIGHTS, "0", "0 nopți"), (pub.DOUBLE, "-1", "-1"), (pub.DOUBLE, "240", "240 lei"),
            (pub.DOUBLE, "260", "2.600 lei"), (pub.DOUBLE, "260", "260,90 lei"),
            (pub.DOUBLE, "260", "260 sau 280 lei"), (pub.DOUBLE, "260", "260–280 lei"),
            (pub.DOUBLE, "260", "Camera de familie 260 lei"), (pub.DOUBLE, "260", "260 euro"),
            (pub.CANCELLATION, "3", "trei nopți"), (pub.NIGHTS, "3", "2027-03-03"),
            (pub.NIGHTS, "3", "Din trei decembrie camera dublă două sute optzeci."),
            (pub.DOUBLE, "2027", "De la 1 martie 2027 dublă trei sute."),
            (pub.DOUBLE, "3", "pentru 3 persoane la 280 lei"),
            (pub.NIGHTS, "15", "ora 15:00"), (pub.ARRIVAL, "24:00", "24:00"),
            (pub.ARRIVAL, "16:30", "16:00"), (pub.DEPARTURE, "12", "12 lei"),
        ):
            with self.subTest(raw=raw, text=text), self.assertRaises(ValueError):
                pub.prepare(facts(), {key: raw}, text)


def _response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result.raw = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    return result


class Server:
    """Stateful GitHub and CDN substitutes, including the archive redirect."""
    def __init__(self):
        self.files = {p.name: p.read_bytes() for p in site.ROOT.iterdir() if p.is_file()
                      and (p.suffix in (".html", ".js", ".css", ".txt", ".xml") or p.name == "_redirects")}
        for folder in ("img", "fonts", "vendor"):
            for path in (site.ROOT / folder).rglob("*"):
                if path.is_file():
                    self.files[path.relative_to(site.ROOT).as_posix()] = b""
        self.files[site.FACTS] = b"NOT PUBLIC"
        self.files["scripts/verify-site.mjs"] = b"throw Error('untrusted')"
        self.files["../outside"] = b"ignored"
        self.deployed = dict(self.files)
        self.branch = REF["branch"]
        self.master, self.tip, self.pr = BASE, None, None
        self.writes, self.queries = [], []
        self.entries = {}
        self.weekly_pages = {}
        self.checks = []
        self.status = {"total_count": 0, "state": "pending"}
        self.tree = TREE
        self.after_merge = lambda: None

    def proposal(self):
        self.tip = HEAD
        repo = {"full_name": remote.REPO}
        self.pr = dict(number=15, state="open", merged=False, draft=False, mergeable=True, mergeable_state="clean",
                       head=dict(ref=self.branch, sha=HEAD, repo=repo), base=dict(ref="master", sha=BASE, repo=repo))
        return self.pr

    def archive(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            for name, content in self.files.items():
                item = tarfile.TarInfo("snapshot/" + name)
                item.size = len(content)
                archive.addfile(item, io.BytesIO(content))
        return _response(data.getvalue())

    def request(self, session, method, url, **options):
        assert options["allow_redirects"] is False
        self.queries.append((method, url))
        if not url.startswith(remote.API):
            assert "Authorization" not in session.headers
            assert method == "GET"
            if url == "https://codeload.github.com/" + remote.REPO + "/legacy.tar.gz/" + self.master:
                return self.archive()
            assert url.startswith(pub._DOMAIN)
            route = url.removeprefix(pub._DOMAIN).split("?", 1)[0]
            name = route if "." in route else (route or "index") + ".html"
            return _response(self.deployed[name])
        assert session.headers["Authorization"] == "Bearer test-only"
        path, body = url.removeprefix(remote.API), options.get("json")
        if method != "GET":
            self.writes.append((method, path, body))
        if path == "tarball/" + self.master:
            result = _response(b"", 302)
            result.headers["Location"] = "https://codeload.github.com/" + remote.REPO + "/legacy.tar.gz/" + self.master
            return result
        if path == f"contents/reports/weekly-2026-12-15.md?ref={HEAD}":
            return _response(dict(type="file", encoding="base64", content=base64.b64encode(REPORT).decode()))
        if path == f"commits/{HEAD}?per_page=100":
            files = [dict(filename="reports/weekly-2026-12-15.md", status="added")]
            files.extend(dict(filename=name, status="modified") for name in self.weekly_pages)
            return _response(dict(sha=HEAD, files=files))
        for name, html in self.weekly_pages.items():
            if path == f"contents/{name}?ref={HEAD}":
                return _response(dict(type="file", encoding="base64", content=base64.b64encode(html).decode()))
        if path.startswith("git/ref/heads/"):
            branch = path[len("git/ref/heads/"):]
            assert branch in ("master", self.branch)
            tip = self.master if branch == "master" else self.tip
            return _response({"ref": "refs/heads/" + branch, "object": {"type": "commit", "sha": tip}}, 200 if tip else 404)
        if path.startswith("git/commits/"):
            sha = path.split("/")[-1]
            parents = {BASE: [], HEAD: [BASE], MERGED: [BASE, HEAD]}[sha]
            return _response({"sha": sha, "tree": {"sha": OLD_TREE if sha == BASE else self.tree},
                              "parents": [{"sha": p} for p in parents]})
        if path == "git/trees":
            assert body["base_tree"] == OLD_TREE
            self.entries = {e["path"]: e["content"].encode() for e in body["tree"]}
            return _response({"sha": TREE})
        if path == "git/commits":
            assert body["parents"] == [BASE] and body["tree"] == TREE
            return _response({"sha": HEAD})
        if path == "git/refs":
            assert self.tip is None and body["ref"] == "refs/heads/" + self.branch
            self.tip = body["sha"]
            return _response({})
        if path == f"pulls?state=all&base=master&head=cosmut234:{self.branch}":
            return _response([self.pr] if self.pr else [])
        if path == "pulls":
            assert not self.pr and body["head"] == self.branch and body["base"] == "master"
            return _response(self.proposal())
        if path == "pulls/15":
            if method == "PATCH":
                assert body == {"state": "closed"}
                self.pr.update(state="closed")
            return _response(self.pr)
        if path == f"commits/{HEAD}/check-runs?per_page=100":
            return _response(dict(check_runs=self.checks, total_count=len(self.checks)))
        if path == f"commits/{HEAD}/status":
            return _response(self.status)
        if path == "pulls/15/merge":
            assert body == dict(sha=HEAD, merge_method="merge")
            self.master = MERGED
            self.files.update(self.entries)
            self.pr.update(merged=True, state="closed", merge_commit_sha=MERGED)
            self.after_merge()
            return _response({"merged": True, "sha": MERGED})
        raise AssertionError((method, path))


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.path = folder / "private.json"
        self.current = facts()
        self.current["internal"] = "FIȘĂ STRICT PRIVATĂ"
        self.path.write_bytes(json.dumps(self.current).encode())
        self.path.chmod(0o600)
        self.pending, _ = pub.prepare(self.current, {pub.DOUBLE: "271", pub.FAMILY: "356", pub.NIGHTS: "3"},
                                      "dublă 271 lei, de familie 356 lei, minimum 3 nopți")
        self.server = Server()
        self.server.branch = "auto/facts-" + self.pending["nonce"]
        (folder / "github.token").write_text("test-only", encoding="utf-8")
        for p in (patch.dict(os.environ, CREDENTIALS_DIRECTORY=temp.name, GITHUB_TOKEN="not-allowed"),
                  patch.object(requests.Session, "request", autospec=True, side_effect=self.server.request)):
            p.start()
            self.addCleanup(p.stop)

    def test_publication_then_real_page_verification(self):
        server = self.server
        self.assertEqual(pub.publish(self.path, self.pending), "merged")
        self.assertEqual(json.loads(self.path.read_bytes()), self.pending["facts"])
        self.assertNotIn(site.FACTS, server.entries)
        self.assertNotIn("FIȘĂ STRICT PRIVATĂ", str(server.writes))
        self.assertIn("en.html", server.entries)
        self.assertIn("site.js", server.entries)
        self.assertFalse(pub.live(self.pending))
        server.deployed = dict(server.files)
        server.deployed["weekend.html"] = (site.ROOT / "weekend.html").read_bytes()
        self.assertFalse(pub.live(self.pending))
        server.deployed.update(server.entries)
        self.assertTrue(pub.live(self.pending))
        version = hashlib.sha256(server.entries["site.js"]).hexdigest()[:12]
        self.assertIn(("GET", pub._DOMAIN + "site.js?v=" + version), server.queries)
        server.deployed["site.js"] = (site.ROOT / "site.js").read_bytes()
        self.assertFalse(pub.live(self.pending))
        server.deployed.update(server.entries)
        # A new guide with the correct JavaScript but a stale visible price must also fail.
        server.deployed["sitemap.xml"] = server.files["sitemap.xml"].replace(
            b"</urlset>", b"<url><loc>https://pensiuneacodrut.com/ghid-nou</loc></url></urlset>")
        server.deployed["ghid-nou.html"] = server.files["weekend.html"].replace(
            b"pensiuneacodrut.com/weekend", b"pensiuneacodrut.com/ghid-nou").replace(b"542 lei", b"480 lei")
        self.assertFalse(pub.live(self.pending))
        server.deployed = dict(server.files)
        server.writes.clear()
        self.assertEqual(pub.publish(self.path, self.pending), "live")
        self.assertFalse(server.writes)
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_lost_merge_response_recovers_with_reads_only(self):
        def disconnected():
            raise requests.Timeout()
        self.server.after_merge = disconnected
        with self.assertRaises(requests.Timeout):
            pub.publish(self.path, self.pending)
        self.assertEqual(json.loads(self.path.read_bytes()), self.current)
        self.server.writes.clear()
        self.server.deployed.update(self.server.files)
        self.assertEqual(pub.publish(self.path, self.pending), "live")
        self.assertFalse(self.server.writes)
        self.assertEqual(json.loads(self.path.read_bytes()), self.pending["facts"])

    def test_failed_replace_and_restart(self):
        with patch.object(pub.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                pub.publish(self.path, self.pending)
        self.assertEqual(json.loads(self.path.read_bytes()), self.current)
        self.assertFalse(list(self.path.parent.glob(".gazda-*")))
        self.server.writes.clear()
        self.assertEqual(pub.publish(self.path, self.pending), "merged")
        self.assertFalse(self.server.writes)

    def test_existing_pr_is_reused_and_wrong_tree_is_blocked(self):
        self.server.proposal()
        self.server.tree = "f"*40
        with self.assertRaises(pub.Conflict):
            pub.publish(self.path, self.pending)
        self.server.tree = TREE
        self.assertEqual(pub.publish(self.path, self.pending), "merged")
        self.assertEqual([path for _, path, _ in self.server.writes], ["git/trees", "git/trees", "pulls/15/merge"])

    def test_existing_branch_after_crash_before_pr(self):
        self.server.tip = HEAD
        self.server.after_merge = lambda: self.server.deployed.update(self.server.files)
        self.assertEqual(pub.publish(self.path, self.pending), "live")
        self.assertEqual([path for _, path, _ in self.server.writes], ["git/trees", "pulls", "pulls/15/merge"])

    def test_failed_merge_verification_never_updates_private_file(self):
        self.server.after_merge = lambda: setattr(self.server, "tree", "f"*40)
        with self.assertRaises(pub.Conflict):
            pub.publish(self.path, self.pending)
        self.assertEqual(json.loads(self.path.read_bytes()), self.current)

    def test_invalid_archive_redirect_does_not_forward_credentials(self):
        response = _response(b"", 302)
        response.headers["Location"] = "https://invalid.example/" + remote.REPO + "/legacy.tar.gz/" + BASE
        with remote.GitHub() as github, patch.object(github, "get", return_value=response):
            with self.assertRaises(pub.Conflict):
                github.snapshot(self.path.parent, BASE)
        self.assertFalse(self.server.queries)

    def test_no_environment_token_fallback(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": "should-not-be-used"}, clear=True):
            with self.assertRaises(RuntimeError):
                remote.GitHub()
        self.assertFalse(self.server.queries)

    @unittest.skipUnless(os.name == "posix", "POSIX private group and advisory lock")
    def test_group_readers_and_overlapping_workers(self):
        import fcntl
        self.path.chmod(0o640)
        group = self.path.stat().st_gid
        directory = os.open(self.path.parent, os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                pub.publish(self.path, self.pending)
        finally:
            os.close(directory)
        self.assertFalse(self.server.queries)
        pub.publish(self.path, self.pending)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.path.stat().st_gid, group)

    def test_remote_and_local_conflicts_before_writes(self):
        tampered = copy.deepcopy(self.pending)
        tampered["facts"]["internal"] = "new"
        for payload in (tampered, dict(self.pending, nonce="../master"), dict(self.pending, original="0"*64)):
            with self.assertRaises(pub.Conflict):
                pub.publish(self.path, payload)
        self.assertFalse(self.server.queries)
        self.server.files["index.html"] = self.server.files["index.html"].replace(b"240 lei", b"275 lei")
        with self.assertRaises(pub.Conflict):
            pub.publish(self.path, self.pending)
        self.assertFalse(self.server.writes)

    def test_local_edit_during_merge_is_preserved(self):
        changed = dict(self.current, internal="Actualizat între timp")
        self.server.after_merge = lambda: self.path.write_bytes(json.dumps(changed).encode())
        with self.assertRaises(pub.Conflict):
            pub.publish(self.path, self.pending)
        self.assertEqual(json.loads(self.path.read_bytes()), changed)

    def test_private_paths_never_go_to_git(self):
        with remote.GitHub() as github:
            for name in (site.FACTS, "../index.html", "scripts/check.js", ".env"):
                with self.assertRaises(pub.Conflict):
                    github.integrate(BASE, {name: "private"}, self.pending["nonce"])
        self.assertFalse(self.server.queries)

    def test_approve_close_and_repeat_weekly_decision(self):
        self.server.branch = REF["branch"]
        self.server.proposal()
        pub.decide(REF, False)
        pub.decide(REF, False)
        with self.assertRaises(pub.Conflict):
            pub.decide(REF, True)
        self.server.proposal()
        pub.decide(REF, True)
        pub.decide(REF, True)
        with self.assertRaises(pub.Conflict):
            pub.decide(REF, False)
        self.assertEqual([method for method, _, _ in self.server.writes], ["PATCH", "PUT"])

    def test_master_advanced_rejection_still_allowed_approval_blocked(self):
        self.server.branch = REF["branch"]
        self.server.proposal()["base"]["sha"] = self.server.master = MERGED
        with self.assertRaises(pub.Conflict):
            pub.decide(REF, True)
        pub.decide(REF, False)
        self.assertEqual([method for method, _, _ in self.server.writes], ["PATCH"])

    def test_mobile_review_matches_every_changed_page_of_the_pinned_commit(self):
        self.server.branch = REF["branch"]
        self.server.proposal()
        self.server.weekly_pages = {"ghid-nou.html": b"guide", "index.html": b"link"}
        pages = {name: dict(sha256=hashlib.sha256(raw).hexdigest(), preview="f"*64)
                 for name, raw in self.server.weekly_pages.items()}
        for wrong in ({}, {"index.html": pages["index.html"]},
                      {**pages, "extra.html": pages["index.html"]},
                      {**pages, "ghid-nou.html": pages["index.html"]}):
            with self.subTest(pages=list(wrong)), self.assertRaises(pub.Conflict):
                pub.decide(dict(REF, pages=wrong), True)
        self.assertFalse(self.server.writes)
        pub.decide(dict(REF, pages=pages), True)
        self.assertEqual([method for method, _, _ in self.server.writes], ["PUT"])

    def test_legacy_report_cannot_approve_unseen_html_but_can_be_closed(self):
        self.server.branch = REF["branch"]
        self.server.proposal()
        self.server.weekly_pages = {"index.html": b"unreviewed"}
        with self.assertRaises(pub.Conflict):
            pub.decide(REF, True)
        pub.decide(REF, False)
        self.assertEqual([method for method, _, _ in self.server.writes], ["PATCH"])

    def test_only_exact_verified_weekly_refs(self):
        self.server.branch = REF["branch"]
        self.server.proposal()
        for change in ({"number": True}, {"branch": "auto/seo-2025-02-29"}, {"sha": "not-a-sha"},
                       {"branch": "auto/facts-" + "0"*16}, {"report": "f"*64}):
            with self.assertRaises(pub.Conflict):
                pub.decide(dict(REF, **change), True)
        for field in ("head", "base"):
            for change in ({"repo": None}, {"ref": "wrong"}, {"sha": "f"*40}):
                self.server.proposal()[field].update(change)
                with self.assertRaises(pub.Conflict):
                    pub.decide(REF, False)
        for change in ({"number": 16}, {"draft": True}, {"mergeable": False}, {"mergeable_state": "blocked"}):
            self.server.proposal().update(change)
            with self.assertRaises(pub.Conflict):
                pub.decide(REF, True)
        self.server.proposal()
        self.server.checks = [{"status": "in_progress"}]
        with self.assertRaises(TimeoutError):
            pub.decide(REF, True)
        self.server.checks = [{"status": "completed", "conclusion": "failure"}]
        with self.assertRaises(pub.Conflict):
            pub.decide(REF, True)
        self.assertFalse(self.server.writes)
