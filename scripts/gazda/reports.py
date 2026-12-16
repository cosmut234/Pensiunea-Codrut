"""Private weekly delivery. An invitation to decide is bound to the exact report."""
import hashlib
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path

from . import seo, ui

MAX_REPORT_BYTES = 64_000


@dataclass(frozen=True)
class Report:
    day: str
    body: str
    ref: dict | None

    @property
    def key(self):
        material = json.dumps([self.day, self.body, self.ref], sort_keys=True).encode()
        return hashlib.sha256(material).hexdigest()[:32]

    @property
    def previews(self):
        return {name: entry["preview"] for name, entry in (self.ref or {}).get("pages", {}).items()}

    def messages(self):
        text = f"Raport SEO · {self.day}\n\n{self.body.strip()}"
        markup = None
        if self.ref:
            text += "\n\nhttps://github.com/cosmut234/Pensiunea-Codrut/pull/" + str(self.ref["number"])
            markup = ui.inline("admin", [("Aprobă integrarea", "approve:" + self.key),
                                        ("Respinge", "reject:" + self.key)])
        parts = [ui.message(part) for part in ui.chunks(text)]
        parts[-1]["markup"] = markup
        images = [ui.message("Previzualizare mobilă · " + seo.url(name), page=name, preview=digest,
                             review=self.key) for name, digest in self.previews.items()]
        if images:
            parts[-1]["requires"] = self.previews
            parts[-1]["review"] = self.key
        return images + parts


def delivered(store, review, required):
    if not required:
        return True
    receipts = store.get("mobile_receipts", {})
    sent = receipts.get("sent")
    return (receipts.get("review") == review and isinstance(sent, dict) and isinstance(required, dict)
            and all(sent.get(name) == digest for name, digest in required.items()))


def preview(folder, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid preview reference")
    path = folder / ("mobile-" + digest + ".jpg")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 6 * 1024 * 1024:
        raise ValueError("Missing preview")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Preview mismatch")
    return data


def latest(folder: Path):
    paths = [p for p in folder.glob("weekly-*.md") if not p.is_symlink() and p.is_file()
             and re.fullmatch(r"weekly-\d{4}-\d\d-\d\d\.md", p.name)]
    if not paths:
        return None
    path = max(paths)
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise ValueError("Report too long")
    day, raw = path.stem[7:], path.read_bytes()
    if not raw.strip():
        return None
    ref = None
    sidecar = path.with_suffix(".md.json")
    if sidecar.is_file() and not sidecar.is_symlink() and sidecar.stat().st_size <= 64_000:
        try:
            candidate = json.loads(sidecar.read_bytes())
            if (isinstance(candidate, dict) and seo.valid_pages(candidate.get("pages", {}))
                    and candidate["branch"] == "auto/seo-" + day
                    and candidate["report"] == hashlib.sha256(raw).hexdigest()
                    and type(candidate["number"]) is int and candidate["number"] > 0
                    and all(re.fullmatch(r"[a-f0-9]{40}", candidate[k]) for k in ("base", "sha"))):
                ref = {k: candidate[k] for k in ("branch", "report", "number", "sha", "base")}
                if candidate.get("pages"):
                    ref["pages"] = candidate["pages"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return Report(day, raw.decode(), ref)


def analysis(folder: Path):
    path = folder / "analysis.json"
    try:
        # The JSON includes the report and a duplicate excerpt, with escaping.
        if path.is_symlink() or path.stat().st_size > 4 * MAX_REPORT_BYTES + 4096:
            return {}
        result = json.loads(path.read_bytes())
        if (isinstance(result, dict) and result.get("id")
                and isinstance(result.get("report", ""), str)
                and len(result.get("report", "").encode()) <= MAX_REPORT_BYTES):
            return result
        return {}
    except (ValueError, OSError):
        return {}


def start_analysis():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3)
        conn.connect("/run/codrut-analysis.sock")
