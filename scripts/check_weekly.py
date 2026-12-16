"""Validate and stage only the editorial changes from a clean weekly checkout."""
import json
import re
import subprocess
import sys
from datetime import date
from html import unescape
from pathlib import Path
from xml.etree import ElementTree

HEADINGS = [
    "Ce arată datele săptămâna asta",
    "Ce am modificat în site și de ce",
    "Postare gata de copy-paste pentru Google Business Profile (Google Maps)",
    "3 idei scurte de TikTok / Instagram Reels",
]


def git(*args):
    return subprocess.check_output(["git", *args]).decode("utf-8").rstrip("\n")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_claims(text, facts):
    """Reject unknown numeric claims. Context and wording still need human review."""
    rooms = facts["rooms"]
    prices = {rooms[k]["from_ron_per_room_night"] for k in ("double", "family")}
    prices.update(rooms["published_examples_ron"].values())
    distances = {item["km"] for item in facts["nearby"]["driving_estimates"]}
    distances.update(facts["location"]["bran_castle_driving_km_range"])
    distances.add(facts["location"]["bucharest_route"]["approx_km"])
    distances.add(facts["nearby"]["zarnesti_gorge_length_km"])
    plain = unescape(re.sub(r"<[^>]+>", " ", text))
    for number, unit in re.findall(r"\b(\d+(?:[.,]\d+)?)\s*(lei|ron|km)\b", plain, re.I):
        if unit.lower() == "km":
            require(float(number.replace(",", ".")) in distances, "Unconfirmed distance")
        else:
            require(float(re.sub(r"[.,](?=\d{3}$)", "", number).replace(",", ".")) in prices,
                    "Unconfirmed rate")
    for price in re.findall(r'"(?:minPrice|maxPrice|price)"\s*:\s*"?([\d.]+)', text):
        require(float(price) in prices, "Unconfirmed structured price")
    require(not re.search(r'"@type"\s*:\s*"(?:Review|AggregateRating)"', text), "No generated review schema")


def validate_report(text, facts):
    # Match the Telegram inbox capacity. An editorial length target is advisory.
    require(len(text.encode("utf-8")) <= 64_000, "Report exceeds delivery size")
    headings = re.findall(r"^#+ .+$", text, re.M)
    require(headings == ["## " + heading for heading in HEADINGS], "Expected four report headings")
    sections = re.split(r"^## .+$", text, flags=re.M)
    require(not sections[0].strip() and all(s.strip() for s in sections[1:]), "Empty or extra section")
    require(re.findall(r"^(\d+)\. ", sections[-1], re.M) == ["1", "2", "3"], "Expected three videos")
    require(any(p in sections[3] for paths in facts["photos"].values() for p in paths), "Missing real photo")
    check_claims("\n".join(sections[3:]), facts)
    require(not re.search(r"PRIVATE KEY|sk-[A-Za-z0-9_-]{20,}|@.*gserviceaccount\.com", text), "Sensitive data")


def validate_site(files, new, facts):
    require(len(new) <= 1, "Only one new page per run")
    pages = [p for p in files if p.endswith(".html")]
    require(pages or files.isdisjoint({"_redirects", "sitemap.xml", "llms.txt"}), "Metadata-only churn")
    if "_redirects" in files:
        old = git("show", "HEAD:_redirects").splitlines()
        rules = Path("_redirects").read_text(encoding="utf-8").splitlines()
        require(new and rules[:len(old)] == old and len(rules) == len(old) + 1, "Only append a new redirect")
    for page in pages:
        text = Path(page).read_text(encoding="utf-8")
        check_claims(text, facts)
        require('type="application/ld+json"' in text and "data-booking" in text, "Missing schema or booking")
        for phone in re.findall(r'href=["\x27]tel:([^"\x27]+)', text):
            require(phone == facts["direct_booking"]["phone"], "Unexpected phone number")
        for number in re.findall(r'wa\.me/(\d+)', text):
            require("https://wa.me/" + number == facts["direct_booking"]["whatsapp"], "Unexpected WhatsApp")
    if new:
        slug = "/" + Path(new[0]).stem
        require({"sitemap.xml", "_redirects"} <= files, "Missing new route metadata")
        locations = ElementTree.parse("sitemap.xml").findall("./{*}url/{*}loc")
        require(sum(x.text == facts["url"].rstrip("/") + slug for x in locations) == 1, "Missing canonical")
        link = re.compile(r'<a\b[^>]*\bhref=["\x27]' + re.escape(slug) + r'([#?][^"\x27]*)?["\x27]', re.I)
        require(any(link.search(Path(p).read_text(encoding="utf-8")) for p in pages if p not in new),
                "New page needs an inbound link from an existing page")


def prepare(day, facts=None):
    require(date.fromisoformat(day).isoformat() == day, "Invalid run date")
    report = f"reports/weekly-{day}.md"
    tracked = set(git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"))
    untracked = set(git("ls-files", "--others", "--exclude-standard", "-z").split("\0"))
    files = (tracked | untracked) - {""}
    if facts is None:
        facts = json.loads(Path("data/pensiune_facts.json").read_text(encoding="utf-8"))
    require(Path(report).is_file() and not Path("reports").is_symlink(), "Missing report")
    # Only the dated editorial output is eligible in this isolated checkout.
    # All other files in reports/ stay ignored, including private audits.
    if report not in set(git("ls-files", "--", report).splitlines()):
        files.add(report)
    for name in files:
        require(name in {report, "_redirects", "sitemap.xml", "llms.txt"} or
                re.fullmatch(r"(?!gdpr\.|vedere-)[a-z0-9-]+\.html", name), "Unexpected file in weekly run")
        require(Path(name).is_file() and not Path(name).is_symlink(), "Deletion or symlink")
    validate_report(Path(report).read_text(encoding="utf-8"), facts)
    if not files:
        return
    existing = set(git("ls-tree", "--name-only", "HEAD").splitlines())
    new = [name for name in files - existing if name.endswith(".html")]
    validate_site(files, new, facts)
    if files - {report}:
        git("add", "--", *sorted(files - {report}))
    if report in files:
        git("add", "--force", "--", report)
    git("diff", "--cached", "--check")


if __name__ == "__main__":
    prepare(sys.argv[1])
