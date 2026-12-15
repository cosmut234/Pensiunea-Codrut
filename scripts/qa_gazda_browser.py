"""Run with python -B scripts/qa_gazda_browser.py and Playwright on NODE_PATH.

Exercise the trusted verifiers against public files only, in disposable copies.
Requires a local Git checkout, Node, and Edge (Windows) or Playwright Chromium.
"""
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import sync_site_facts as site


def snapshot(root, revision):
    assets = ("fonts", "img", "vendor")
    files = ("*.html", "*.css", "analytics.js", "motion.js", "site.js",
             "_redirects", "llms.txt", "sitemap.xml")
    if revision == "HEAD":
        archive = root.parent / "public.tar"
        names = subprocess.check_output(["git", "ls-tree", "--name-only", "HEAD"], cwd=site.ROOT).decode().splitlines()
        public = [name for name in names if any(Path(name).match(pattern) for pattern in files)]
        subprocess.run(["git", "archive", "--output", str(archive), "HEAD", "--", *assets, *public],
                       cwd=site.ROOT, check=True)
        with tarfile.open(archive) as source:
            source.extractall(root, filter="data")
    else:
        for folder in assets:
            shutil.copytree(site.ROOT / folder, root / folder)
        for pattern in files:
            for path in site.ROOT.glob(pattern):
                shutil.copyfile(path, root / path.name)


def verify(root, name):
    env = {key: os.environ[key] for key in ("PATH", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH",
           "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "USERPROFILE", "LOCALAPPDATA",
           "TEMP", "TMP", "HOME") if key in os.environ}
    subprocess.run(["node", str(Path(__file__).with_name(name).resolve()), str(root)],
                   cwd=root, env=env, check=True, timeout=150)


def run():
    for revision in ("HEAD", "working"):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / revision
            root.mkdir()
            snapshot(root, revision)
            if revision == "HEAD":
                print("Unmodified public checkout before the first tariff update", flush=True)
                verify(root, "verify-site.mjs")
                verify(root, "verify-analytics.cjs")
            for nights, d, f, arrival, departure, days in (
                (1, 1, 387, "16:30", "10:15", 1),
                (2, 315, 315, "12:00", "09:05", 14),
                (3, 520, 260, "14:45", "12:00", 3),
            ):
                print(f"{revision}, {nights} night minimum", flush=True)
                facts = {
                    "rooms": {"double": {"from_ron_per_room_night": d},
                              "family": {"from_ron_per_room_night": f}},
                    "whole_property": {"minimum_nights": nights},
                    "policies": {"check_in_after": arrival, "check_out_by": departure,
                                 "cancellation": f"Anunțați cu cel puțin {site.notice(days)} înainte de sosire."},
                }
                site.sync(root, facts, public_only=True)
                verify(root, "verify-site.mjs")
                verify(root, "verify-analytics.cjs")
                if nights == 1:  # Attribution only depends on the unchanged analytics.js.
                    verify(root, "verify-attribution.cjs")
                assert not (root / "data").exists()


if __name__ == "__main__":
    run()
