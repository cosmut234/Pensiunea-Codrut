"""Admin-only operations against the verified report inbox and fixed analysis socket."""
import hashlib
import json
import re
import socket
from pathlib import Path

if __package__:
    from . import github_sync as github
else:
    import github_sync as github

INBOX = Path("/run/codrut-notify/reports")


def latest():
    files = [p for p in INBOX.glob("weekly-*.md")
             if re.fullmatch(r"weekly-\d{4}-\d\d-\d\d\.md", p.name) and not p.is_symlink()]
    if not files:
        return "", "", None
    path = max(files)
    day, report = path.stem[7:], path.read_text(encoding="utf-8")
    try:
        ref = json.loads(path.with_suffix(".md.json").read_bytes())
        if (ref["branch"] == "auto/seo-" + day
                and ref["report"] == hashlib.sha256(report.encode()).hexdigest()
                and type(ref["number"]) is int and ref["number"] > 0
                and all(re.fullmatch("[0-9a-f]{40}", ref[k]) for k in ("base", "sha"))):
            return day, report, ref
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return day, report, None


def formatted(day, report, ref):
    if not report:
        return "Nu există încă un raport săptămânal."
    link = f"\n\n{github.URL}/pull/{ref['number']}" if ref else ""
    return f"Pensiunea Codruț · {day}\n\n{report.strip()}{link}"


def analysis_status():
    try:
        return json.loads((INBOX / "analysis.json").read_bytes())
    except (OSError, ValueError):
        return {}


def start_analysis():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3)
        conn.connect("/run/codrut-analysis.sock")
