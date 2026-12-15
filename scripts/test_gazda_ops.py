"""Rehearse release generation and same-day delivery recovery without GitHub or Telegram."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from gazda import reports
from gazda_ops import build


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
