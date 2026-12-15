"""Prepare a private proposal and apply a confirmed proposal to a pinned public snapshot."""
import copy
import hashlib
import json
import os
import re
import secrets
import subprocess
import tarfile
import tempfile
import time
import unicodedata
from contextlib import ExitStack
from pathlib import Path

import requests
import sync_site_facts as site

from . import remote
from .remote import Conflict, decide

__all__ = ["FIELDS", "Conflict", "digest", "prepare", "publish", "live", "decide"]

DOUBLE = "rooms.double.from_ron_per_room_night"
FAMILY = "rooms.family.from_ron_per_room_night"
ARRIVAL = "policies.check_in_after"
DEPARTURE = "policies.check_out_by"
NIGHTS = "whole_property.minimum_nights"
CANCELLATION = "policies.cancellation"
FIELDS = {
    DOUBLE: "Cameră dublă",
    FAMILY: "Cameră de familie",
    ARRIVAL: "Sosire după ora",
    DEPARTURE: "Plecare până la ora",
    NIGHTS: "Închiriere integrală",
    CANCELLATION: "Anulare înainte de sosire",
}


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


_NUMBERS = {word: str(i) for i, word in enumerate(
    "zero unu doi trei patru cinci sase sapte opt noua zece unsprezece doisprezece treisprezece "
    "paisprezece cincisprezece saisprezece saptesprezece optsprezece nouasprezece".split())}
_NUMBERS.update(una="1", doua="2", douasprezece="12", patrusprezece="14", sasesprezece="16")
_NUMBERS.update({word: str(i * 10) for i, word in enumerate(
    "douazeci treizeci patruzeci cincizeci saizeci saptezeci optzeci nouazeci".split(), 2)})
_WORDS = re.compile(r"\b(?:" + "|".join(_NUMBERS) + r")\b")
_UNITS = {DOUBLE: "lei|leu|ron", FAMILY: "lei|leu|ron", NIGHTS: "noapte|nopti", CANCELLATION: "zi|zile"}
_UNIT = re.compile(r" (?:de )?(lei|leu|ron|zi|zile|noapte|nopti|ore|adulti|copii|persoane|oameni|camere|euro|ani|minute)\b")
_NUMBER = r"(?<![\w+/-])(?<!\d[.,:])([0-9]{1,5})(?!\w|[.,:]\d)"
_CLOCK = r"(?<![\w+/-])(?<!\d[.,:])([01]?[0-9]|2[0-3])(?:[:.]([0-5][0-9]))?(?!\w|[.,:]\d)"
_DATE = re.compile(r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|"
                   r"(?:\d{1,2} )?(?:ianuarie|februarie|martie|aprilie|mai|iunie|iulie|august|septembrie|"
                   r"octombrie|noiembrie|decembrie)(?: \d{4})?|anul \d{4})\b")


def _spoken(text):
    """Collapse complete Romanian cardinals before matching, never their individual parts."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Lipsește valoarea pe care vrei să o schimb.")
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    text = " ".join(text.split())
    text = re.sub(r"\b(?:un|o)(?= (?:leu|noapte|zi|suta|mie)\b)", "unu", text)
    text = re.sub(r"\b([1-9][0-9]?)[. ]([0-9]{3})\b", r"\1\2", text)
    text = _WORDS.sub(lambda m: _NUMBERS[m[0]], text)
    text = re.sub(r"\b([2-9])0 si ([1-9])\b", r"\1\2", text)
    for scale, unit, width in ((100, "suta|sute", 2), (1000, "mie|mii", 3)):
        text = re.sub(rf"\b([1-9][0-9]{{0,{width-2}}}) (?:de )?(?:{unit})\b(?: (?:si )?([0-9]{{1,{width}}})\b)?",
                      lambda m: str(int(m[1]) * scale + int(m[2] or 0)), text)
    text = re.sub(r"\b(\d{1,2}) si (?:jumatate|30)\b", r"\1:30", text)
    text = re.sub(r"\b(\d{1,2}) si (?:un sfert|15)\b", r"\1:15", text)
    return re.sub(r"\b(1[0-2]|[1-9])(:[0-5][0-9])? (dupa[ -]?amiaza|seara|pm|dimineata|am)\b",
                  lambda m: str(int(m[1]) % 12 + (0 if m[3] in ("am", "dimineata") else 12)) + (m[2] or ":00"), text)


def _time(m):
    return f"{int(m[1]):02}:{m[2] or '00'}"


def _number(key, raw, instruction):
    value = _spoken(raw)
    if key in (ARRIVAL, DEPARTURE):
        desired = re.fullmatch(r"(?:ora )?" + _CLOCK, value)
        if desired:
            for m in re.finditer(_CLOCK, instruction):
                if _time(m) == _time(desired) and not _UNIT.match(instruction, m.end()):
                    return _time(m)
        raise ValueError("Spune-mi ora exactă de sosire sau de plecare.")
    unit = _UNITS[key]
    desired = re.fullmatch(_NUMBER + rf"(?: (?:de )?(?:{unit}))?", value)
    if desired and int(desired[1]) > 0:
        for m in re.finditer(_NUMBER, instruction):
            attached = _UNIT.match(instruction, m.end())
            if int(m[1]) != int(desired[1]) or (attached and not re.fullmatch(unit, attached[1])):
                continue
            prefix = instruction[:m.start()]
            if re.search(r"(?:\bora|minus|-)\s*$", prefix):
                continue
            room = re.search(r"\b(dubla|dublei|familie|familiala)(?: de la| la| sa fie)?[ :]*$", prefix)
            if room and key in (DOUBLE, FAMILY) and room[1].startswith("dubl") != (key == DOUBLE):
                continue
            return int(m[1])
    raise ValueError(f"{FIELDS[key]} · spune-mi valoarea exactă.")


def _label(key, value):
    if key in (DOUBLE, FAMILY):
        return "de la 1 leu pe noapte" if value == 1 else f"de la {value} lei pe noapte"
    if key == NIGHTS:
        return "minimum o noapte" if value == 1 else f"minimum {value} nopți"
    if key == CANCELLATION:
        return site.notice(value)
    return value


def current_terms(facts):
    """Render the actual six editable values, even if the AI asks just one question."""
    values = dict(zip(FIELDS, site.values(facts), strict=True))
    return "\n".join(f"{name} · {_label(key, values[key])}" for key, name in FIELDS.items())


def _apply(facts, values):
    candidate, lines = copy.deepcopy(facts), []
    for key, value in values.items():
        *parents, field = key.split(".")
        target = candidate
        for name in parents:
            target = target[name]
        old = site.cancellation_days(target[field]) if key == CANCELLATION else target[field]
        if old == value:
            continue
        target[field] = re.sub(site.CANCELLATION, site.notice(value), target[field]) if key == CANCELLATION else value
        if key == NIGHTS:
            excluded = candidate.get("excluded_or_unconfirmed", {}).get("excluded")
            one = "închiriere integrală pentru o singură noapte"
            if isinstance(excluded, list):
                if value == 1 and one in excluded:
                    excluded.remove(one)
                elif value > 1 and old == 1 and one not in excluded:
                    excluded.append(one)
        lines.append(f"{FIELDS[key]} · {_label(key, old)} → {_label(key, value)}")
    if not lines:
        raise ValueError("Valorile acestea sunt deja în fișa pensiunii.")
    candidate["rooms"].setdefault("published_examples_ron", {}).update(site.examples(*site.values(candidate)[:2]))
    return candidate, "\n".join(lines)


def prepare(facts: dict, changes: dict[str, str], instruction: str) -> tuple[dict, str]:
    if not isinstance(changes, dict) or not changes or not changes.keys() <= FIELDS.keys():
        raise ValueError("Pot schimba tarifele, orele, șederea minimă și termenul de anulare.")
    words = _DATE.sub("", _spoken(instruction))
    if (re.search(r"\b\d+(?::\d\d)?\s*(?:de )?(?:lei|ron|nopti|zile)?\s*(?:sau|ori|[-–—/])\s*\d+\b", words)
            or re.search(r"\bintre \d+ si \d+\b", words)
            or len(changes) == 1 and re.search(r"\b\d+ si \d+ (?:de )?(?:lei|ron)\b", words)):
        raise ValueError("Am nevoie de o singură valoare pentru fiecare schimbare.")
    values = {key: _number(key, raw, words) for key, raw in changes.items()}
    candidate, summary = _apply(facts, values)
    return {"original": digest(facts), "facts": candidate, "nonce": secrets.token_hex(8)}, summary


def _validate(current, pending):
    """Rebuild the allowed delta. Never accept unrelated edits via a queued payload."""
    try:
        candidate = pending["facts"]
        if not re.fullmatch(r"[a-f0-9]{16}", pending["nonce"]) or not re.fullmatch(r"[a-f0-9]{64}", pending["original"]):
            raise ValueError
        fields = dict(zip(FIELDS, site.values(candidate), strict=True))
        if digest(current) == digest(candidate):
            return True
        if digest(current) != pending["original"]:
            raise Conflict("Fișa pensiunii s-a schimbat după confirmare.")
        expected, _ = _apply(current, fields)
        if digest(expected) != digest(candidate):
            raise ValueError
        return False
    except (ValueError, KeyError, TypeError) as exc:
        raise Conflict("Propunerea nu mai corespunde fișei pensiunii.") from exc


def _save(path, pending):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".gazda-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            # Keep the existing private readers' group across the atomic replacement.
            previous = path.stat()
            if os.name == "posix" and previous.st_mode & 0o040:
                if os.fstat(fd).st_gid != previous.st_gid:
                    os.fchown(fd, -1, previous.st_gid)
                os.fchmod(fd, 0o640)
            json.dump(pending["facts"], file, indent=2, ensure_ascii=False, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        if _validate(json.loads(path.read_bytes()), pending):
            return
        os.replace(name, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def _reconcile(path, pending):
    current = json.loads(path.read_bytes())
    saved = _validate(current, pending)
    candidate = pending["facts"]
    with remote.GitHub() as github, tempfile.TemporaryDirectory() as work:
        root = Path(work)
        base = github.head()
        try:
            github.snapshot(root, base)
            before = site.sources(root)
            try:
                site.check_public(before, candidate)
            except ValueError:
                if saved:
                    raise Conflict("Site-ul s-a schimbat după această actualizare.")
                site.check_public(before, current, legacy=True)
                changes = site.sync(root, candidate, public_only=True)
                if not any(name.endswith(".html") for name in changes):
                    raise Conflict("Lipsesc modificările din paginile site-ului.")
                if digest(json.loads(path.read_bytes())) != pending["original"]:
                    raise Conflict("Fișa pensiunii s-a schimbat în timpul verificării.")
                github.integrate(base, changes, pending["nonce"])
            else:
                # The merge can have succeeded just before a worker crash or a lost HTTP response.
                site.verify(root, candidate, public_only=True)
                if github.head() != base:
                    raise Conflict("Site-ul s-a schimbat în timpul verificării.")
        except (ValueError, KeyError, FileNotFoundError, tarfile.TarError, subprocess.SubprocessError) as exc:
            raise Conflict("Paginile și fișa pensiunii nu corespund. Verifică înainte de a continua.") from exc
    if not saved:
        _save(path, pending)


def publish(path: Path, pending: dict) -> str:
    """Reconcile the pinned public pages, the reviewed proposal and the private file."""
    path = path.resolve(strict=True)
    with ExitStack() as stack:
        if os.name == "posix":
            # A socket worker can outlive its caller. Lock a stable inode across os.replace.
            import fcntl
            directory = os.open(path.parent, os.O_DIRECTORY)
            stack.callback(os.close, directory)
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _reconcile(path, pending)
    return "live" if live(pending) else "merged"


_DOMAIN = "https://pensiuneacodrut.com/"


def _download(session, route, deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError
    with session.get(_DOMAIN + route, headers={"Cache-Control": "no-cache"}, allow_redirects=False,
                     timeout=(3, 5), stream=True) as response:
        if response.status_code != 200:
            raise ValueError
        content = bytearray()
        for chunk in response.iter_content(64 * 1024):
            content.extend(chunk)
            if len(content) > 2 * 1024 * 1024 or time.monotonic() >= deadline:
                raise ValueError
        return content.decode()


def live(pending: dict, *, allow_original=False) -> bool:
    """Check what guests get on canonical URLs. No credentials, private data or redirects."""
    try:
        facts = pending["facts"]
        fields = site.values(facts)
        deadline = time.monotonic() + 20
        with requests.Session() as session:
            session.trust_env = False
            home = _download(session, "", deadline)
            if site.render(home, *fields) != home:
                return False
            script, = site.SCRIPT.findall(home)
            pages = {"site.js": _download(session, script, deadline), "llms.txt": _download(session, "llms.txt", deadline)}
            # Only the read-only installation check may recognise the original
            # script with its old cache keys. A publication always requires the
            # new form and the same script version on all public pages.
            legacy = (allow_original and fields[4] == 2 and
                      hashlib.sha256(pages["site.js"].replace("\r\n", "\n").encode()).hexdigest() ==
                      "5b9eca3fe25daec19621e5145c23f071504fc1797b31e83fb782bba43ef4a80d")
            scripts = {script: pages["site.js"]}
            sitemap = _download(session, "sitemap.xml", deadline)
            # Follow new guides automatically, never arbitrary URLs supplied by a response.
            routes = re.findall(r"<loc>" + re.escape(_DOMAIN) + r"([a-z0-9-]*)</loc>", sitemap)
            if len(routes) != len(set(routes)) or len(routes) > 100 or "" not in routes:
                return False
            for route in routes:
                text = _download(session, route, deadline) if route else home
                current, = site.SCRIPT.findall(text)
                if f'rel="canonical" href="{_DOMAIN}{route}"' not in text:
                    return False
                if current != script:
                    if not legacy:
                        return False
                    if current not in scripts:
                        scripts[current] = _download(session, current, deadline)
                    if scripts[current] != pages["site.js"]:
                        return False
                pages[(route or "index") + ".html"] = text
        site.check_public(pages, facts, legacy=legacy)
        return True
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
        return False
