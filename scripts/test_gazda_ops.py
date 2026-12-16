"""Rehearse release generation and same-day delivery recovery without GitHub or Telegram."""
import hashlib
import base64
import io
import importlib.util
import json
import os
import subprocess
from contextlib import chdir
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from gazda import reports
from gazda_ops import build
from check_weekly import HEADINGS, prepare


class PrivateRelease(unittest.TestCase):
    def test_artifact_is_reproducible_and_contains_only_expected_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            path, digest = build.release(Path(temp))
            self.assertEqual((path, digest), build.release(Path(temp)))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
            with tarfile.open(path) as archive:
                listing = archive.extractfile("SHA256SUMS").read().decode().splitlines()
                entries = {line[66:]: line[:64] for line in listing}
                self.assertEqual(set(entries) | {"SHA256SUMS"}, set(archive.getnames()))
                self.assertEqual(sum(name.endswith(".webp") for name in entries), 4)
                self.assertIn("scripts/vps/weekly.sh", entries)
                self.assertIn("scripts/seo-mobile.cjs", entries)
                self.assertIn("scripts/gazda/seo.py", entries)
                self.assertTrue({"scripts/check_weekly.py", "scripts/collect_data.py", "scripts/serp_trends.py",
                                 "scripts/vps/codrut-trends.service", "scripts/vps/codrut-trends.timer",
                                 "scripts/vps/SKILL.md"} <= entries.keys())
                skill = archive.extractfile("scripts/vps/SKILL.md").read().decode()
                self.assertEqual(skill, build.SKILL.read_text(encoding="utf-8"))
                self.assertNotIn("250", skill)
                self.assertNotIn(b"250", archive.extractfile("scripts/vps/editorial.py").read())
                timer = archive.extractfile("scripts/vps/codrut-trends.timer").read()
                self.assertIn(b"OnCalendar=Mon,Thu *-*-* 07:30:00 Europe/Bucharest", timer)
                self.assertEqual(timer.count(b"OnCalendar="), 1)
                for name, checksum in entries.items():
                    self.assertTrue(name.startswith(("scripts/", "img/")))
                    self.assertNotRegex(name, r"(^|/)\.\.|\.(json|env|token|sqlite)$|^scripts/test_")
                    raw = archive.extractfile(name).read()
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), checksum)
                    if name.endswith(".sh"):
                        self.assertNotIn(b"\r", raw)
            with self.assertRaises(ValueError):
                build.release(build.ROOT / "public")


class WeeklyDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        for folder in ("scripts", "delivery", "data", "reports", "site/reports"):
            (base / folder).mkdir(parents=True)
        (base / "data/pensiune_facts.json").write_text("{}")
        module = base / "scripts/editorial.py"
        module.write_bytes((build.ROOT / "scripts/vps/editorial.py").read_bytes())
        spec = importlib.util.spec_from_file_location("editorial_probe", module)
        job = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"fcntl": Mock()}):
            spec.loader.exec_module(job)
        job.STATE, job.HISTORY, job.DATA, job.SITE = base, base / "reports", base / "data", base / "site"
        job.validate_report = Mock()
        self.job = job
        self.journal = job.DATA / "submission.json"
        self.journal.write_text(json.dumps(dict(sha="a"*40, base="b"*40, branch=job.BRANCH, text="Raport original.")))

    def test_warmer_requests_only_one_anchor_batch_and_skips_duplicate_days(self):
        collector = Mock(TERMS=["cazare bran", "cazare moieciu"])
        collector.trends.return_value = dict(status="partial", parts={}, resume_utc=None, errors=[])
        collector.trending_now.return_value = dict(status="ok", items=[])
        with patch.dict(sys.modules, {"collect_data": collector}), patch("builtins.print"):
            self.job.collect(warm=True)
            self.job.collect(warm=True)
        collector.seasonal.assert_not_called()
        collector.trends.assert_called_once_with(self.job.datetime.fromisoformat(self.job.DAY).date(),
                                                 ["cazare bran", "cazare moieciu"], limit=1)
        collector.trending_now.assert_called_once()

    def test_on_demand_delivery_accepts_long_reports_in_the_json_envelope(self):
        path = self.job.STATE / "delivery" / "analysis.json"
        body = "ș" * 24_000
        def write(text):
            path.write_bytes(json.dumps(dict(id="test", status="ok", report=text, proposal=text),
                                        ensure_ascii=False).encode())
        write(body)
        self.assertGreater(path.stat().st_size, 64_000)
        self.assertEqual(reports.analysis(path.parent)["report"], body)
        write(body * 2)
        self.assertFalse(reports.analysis(path.parent))

    def test_artifacts_match_the_page_and_survive_github_recovery(self):
        job = self.job
        page = job.SITE / "nou.html"
        page.write_bytes(b"approved")
        job.changed_pages = Mock(return_value=[page.name])
        job.git = Mock(return_value="")
        raw = b"\xff\xd8\xffimage\xff\xd9"
        images = {page.name: dict(jpeg=base64.b64encode(raw).decode(), sha256=hashlib.sha256(b"approved").hexdigest())}
        with patch.dict(os.environ, MODE="publish"), patch.object(sys, "stdin") as stream:
            stream.buffer = io.BytesIO(b"{}")
            with self.assertRaises(ValueError):
                job.previews()
            page.write_bytes(b"edited-during-capture")
            stream.buffer = io.BytesIO(json.dumps(images).encode())
            with self.assertRaisesRegex(ValueError, "match the page"):
                job.previews()
            page.write_bytes(b"approved")
            stream.buffer = io.BytesIO(json.dumps(images).encode())
            job.previews()
        pages = job.verified_pages()
        page.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            job.verified_pages()
        text = "Raportul săptămânii\n\nO propunere pentru gazdă.\n"
        self.journal.write_text(json.dumps({**json.loads(self.journal.read_bytes()), "pages": pages, "text": text}))
        job.record_proposal(42, "a"*40, self.journal)
        folder = job.STATE / "delivery"
        report = reports.latest(folder)
        self.assertEqual((folder / job.REPORT).read_bytes(), text.encode())
        self.assertEqual(report.ref["pages"], pages)
        self.assertEqual(reports.preview(folder, report.messages()[0]["preview"]), raw)

    def test_only_the_validated_public_report_is_staged_with_private_folders_ignored(self):
        job = self.job
        with chdir(job.SITE):
            def git(*args):
                return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], text=True)
            git("init", "-q")
            Path(".gitignore").write_bytes((build.ROOT / ".gitignore").read_bytes())
            git("add", ".gitignore")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
            Path("data").mkdir()
            Path("data/owner_profile.json").write_text("private")
            Path("reports/audit.md").write_text("private")
            body = "".join(f"## {title}\nbody\n" for title in HEADINGS[:2])
            body += f"## {HEADINGS[2]}\nimg/buc.webp\n## {HEADINGS[3]}\n1. A\n2. B\n3. C\n"
            (Path("reports") / job.REPORT).write_text(body, encoding="utf-8")
            facts = {
                "photos": {"kitchen": ["img/buc.webp"]},
                "rooms": {"double": {"from_ron_per_room_night": 200}, "family": {"from_ron_per_room_night": 300},
                          "published_examples_ron": {}},
                "location": {"bran_castle_driving_km_range": [7, 8], "bucharest_route": {"approx_km": 180}},
                "nearby": {"driving_estimates": [], "zarnesti_gorge_length_km": 2},
            }
            prepare(job.DAY, facts)
            self.assertEqual(git("diff", "--cached", "--name-only").strip(), "reports/" + job.REPORT)
            self.assertEqual(job.changed_pages(), [])
            Path("nou.html").write_text("page")
            git("add", "nou.html")
            self.assertEqual(job.changed_pages(), ["nou.html"])

    def test_restart_after_github_creation_recovers_only_the_pinned_report(self):
        with self.assertRaises(ValueError):
            self.job.record_proposal(42, "c"*40, self.journal)
        self.assertIsNone(reports.latest(self.job.STATE / "delivery"))
        self.job.record_proposal(42, "a"*40, self.journal)
        self.assertFalse(self.journal.exists())
        report = reports.latest(self.job.STATE / "delivery")
        self.assertEqual(report.ref["number"], 42)
        self.assertEqual(report.body, "Raport original.")
        self.assertTrue(self.job.delivered_proposal())
        self.job.publish_checked = Mock()
        with patch.dict(os.environ, {"MODE": "publish"}):
            self.job.publish()
        self.job.publish_checked.assert_not_called()
        self.assertEqual(report, reports.latest(self.job.STATE / "delivery"))

    def test_preview_cannot_overwrite_the_weekly_proposal(self):
        self.job.record_proposal(42, "a"*40, self.journal)
        self.job.publish_checked = Mock()
        with patch.dict(os.environ, {"MODE": "preview"}):
            self.job.publish()
        self.job.publish_checked.assert_called_once()
        self.assertTrue(self.job.delivered_proposal())

    def test_github_outage_delivers_report_without_approval(self):
        (self.job.SITE / "reports" / self.job.REPORT).write_text("Raport verificat.")
        self.job.publish_checked = Mock(side_effect=TimeoutError)
        with patch.dict(os.environ, {"MODE": "publish"}), self.assertRaises(TimeoutError):
            self.job.publish()
        report = reports.latest(self.job.STATE / "delivery")
        self.assertIsNone(report.ref)
        self.assertEqual(report.body, "Raport verificat.")
