"""Private weekly delivery. An invitation to decide is bound to the exact report."""
import hashlib
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path

from . import ui


@dataclass(frozen=True)
class Report:
    day: str
    body: str
    ref: dict | None

    @property
    def key(self):
        material = json.dumps([self.day, self.body, self.ref], sort_keys=True).encode()
        return hashlib.sha256(material).hexdigest()[:32]

    def messages(self):
        text = f"Raport SEO · {self.day}\n\n{self.body.strip()}"
        markup = None
        if self.ref:
            text += "\n\nhttps://github.com/cosmut234/Pensiunea-Codrut/pull/" + str(self.ref["number"])
            markup = ui.inline("admin", [("Aprobă integrarea", "approve:" + self.key),
                                        ("Respinge", "reject:" + self.key)])
        parts = [ui.message(part) for part in ui.chunks(text)]
        parts[-1]["markup"] = markup
        return parts


def latest(folder: Path):
    paths = [p for p in folder.glob("weekly-*.md") if not p.is_symlink() and p.is_file()
             and re.fullmatch(r"weekly-\d{4}-\d\d-\d\d\.md", p.name)]
    if not paths:
        return None
    path = max(paths)
    if path.stat().st_size > 64_000:
        raise ValueError("Report too long")
    day, raw = path.stem[7:], path.read_bytes()
    if not raw.strip():
        return None
    ref = None
    sidecar = path.with_suffix(".md.json")
    if sidecar.is_file() and not sidecar.is_symlink() and sidecar.stat().st_size < 4096:
        try:
            candidate = json.loads(sidecar.read_bytes())
            if (candidate["branch"] == "auto/seo-" + day
                    and candidate["report"] == hashlib.sha256(raw).hexdigest()
                    and type(candidate["number"]) is int and candidate["number"] > 0
                    and all(re.fullmatch(r"[a-f0-9]{40}", candidate[k]) for k in ("base", "sha"))):
                ref = {k: candidate[k] for k in ("branch", "report", "number", "sha", "base")}
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return Report(day, raw.decode(), ref)


def analysis(folder: Path):
    path = folder / "analysis.json"
    try:
        if path.is_symlink() or path.stat().st_size > 64000:
            return {}
        result = json.loads(path.read_bytes())
        return result if isinstance(result, dict) and result.get("id") else {}
    except (ValueError, OSError):
        return {}


def start_analysis():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3)
        conn.connect("/run/codrut-analysis.sock")
