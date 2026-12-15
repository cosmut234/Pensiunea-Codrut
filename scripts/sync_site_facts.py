"""Render and check public pages. The publisher never stages the private facts file."""
import copy
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACTS = "data/pensiune_facts.json"
TIME = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
CANCELLATION = r"(?<=cel puțin )(?:o|[1-9][0-9]{0,4}) (?:zi|zile)(?= înainte de (?:data )?sosir)"
SCRIPT = re.compile(r"""<script\b[^>]*\bsrc=["']/?(site\.js(?:\?v=[a-zA-Z0-9._-]+)?)["']""")


def examples(d, f):
    return dict(double_two_nights=2*d, double_three_nights=3*d,
                family_two_nights=2*f, family_three_nights=3*f,
                one_double_one_family_two_nights=2*(d+f), two_family_rooms_two_nights=4*f)


def english_time(value):
    hour, minutes = map(int, value.split(":"))
    return str(hour % 12 or 12) + (f":{minutes:02}" if minutes else "") + (" pm" if hour >= 12 else " am")


def cancellation_days(policy):
    matches = re.findall(CANCELLATION, policy)
    if len(matches) != 1:
        raise ValueError("Termenul de anulare nu este clar.")
    value = matches[0].split()[0]
    return 1 if value == "o" else int(value)


def notice(days):
    return "o zi" if days == 1 else f"{days} zile"


def values(facts):
    d, f = (facts["rooms"][k]["from_ron_per_room_night"] for k in ("double", "family"))
    n = facts["whole_property"]["minimum_nights"]
    arrival, departure = (facts["policies"][key] for key in ("check_in_after", "check_out_by"))
    if (any(type(x) is not int or not 1 <= x <= 99999 for x in (d, f, n))
            or not all(isinstance(t, str) and re.fullmatch(TIME, t) for t in (arrival, departure))):
        raise ValueError("Verifică tarifele, numărul de nopți și orele de sosire și plecare.")
    return d, f, arrival, departure, n, cancellation_days(facts["policies"]["cancellation"])


def upgrade_form(text, d, f, nights):
    """Migrate the original calculator and booking dialog on old snapshots only."""
    text = text.replace('${total.toLocaleString("ro-RO")} lei`',
                        '${total.toLocaleString("ro-RO")} ${total === 1 ? "leu" : "lei"}`')
    for slug, rate in (("dubla", d), ("familie", f)):
        text = text.replace(f'getElementById("tarif-{slug}").textContent);',
                            f'getElementById("tarif-{slug}")?.textContent) || {rate};')
    if "const wholeMinimumNights =" not in text and "const bookingCopy = isEnglish" in text:
        nl = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("const bookingCopy = isEnglish",
                            f"const wholeMinimumNights = {nights};{nl}  const bookingCopy = isEnglish")
        text = text.replace('stay.value === "whole" ? 2 : 1', 'stay.value === "whole" ? wholeMinimumNights : 1')
        text = text.replace("wholeNote.hidden = nights === 1;", 'wholeNote.hidden = stay.value !== "whole";')
        text = text.replace('"Whole guesthouse bookings have a two-night minimum."',
                            '`Whole guesthouse bookings require at least ${wholeMinimumNights} '
                            '${wholeMinimumNights === 1 ? "night" : "nights"}.`')
        text = re.sub(r'"Pentru pensiunea întreagă, sejurul minim este de (?:două|\d+) (?:nopți|noapte)\."',
                      '`Pentru pensiunea întreagă, sejurul minim este de ${wholeMinimumNights} '
                      '${wholeMinimumNights === 1 ? "noapte" : "nopți"}.`', text)
    return text


def render(text, d, f, arrival, departure, nights, days=None):
    # Match the role of each number, even when two rates or examples coincide.
    def replace(prefix, pattern, value):
        nonlocal text
        text = re.sub(f"({prefix}){pattern}", lambda m: m[1] + str(value), text)

    for room, slug, rate in (("double", "dubla", d), ("family", "familie", f)):
        replace(rf'<article id="{room}"[^>]*>(?:(?!</article>)[\s\S])*?<p>(?:De la|From) <strong>', r'\d+', rate)
        replace(rf'/#{room}"\s*\}},\s*"priceSpecification":\s*\{{[^}}]*?"minPrice":\s*', r'\d+', rate)
        replace(rf'<td id="tarif-{slug}">', r'\d+</td><td>\d+</td><td>\d+',
                "</td><td>".join(str(rate*i) for i in (1, 2, 3)))
    text = upgrade_form(text, d, f, nights)
    for slug, rate in (("dubla", d), ("familie", f)):
        replace(rf'getElementById\("tarif-{slug}"\)\?\.textContent\) \|\| ', r'\d+', rate)
    replace("const wholeMinimumNights = ", r"\d+", nights)

    prices = [
        (r'"priceRange": "(?:De la|From)|Jos \| De la', min(d, f)),
        (r'double room starts at|dublă pornește de la|'
         r'dublă(?: cu balcon)? de la|duble de la|acoperă tariful de la|'
         r'pe noapte pornește de la <strong>', d),
        (r'familie de la|[Tt]ariful pornește de la|Rates start at|2 copii, de la|'
         r'aceeași cameră, de la|și de la <strong>', f),
        (r'două nopți, cazarea pornește de la|Jos\? De la|de cazare pornesc de la <strong>|'
         r'dublă pornește de la <strong>', 2*d),
        (r'în doi sau|pentru doi sau|sau <strong>|toți patru pornesc de la|'
         r'copii, două nopți pornesc de la|familie pornește de la <strong>', 2*f),
        (r'trei nopți, cazarea pornește de la', 3*f),
        (r'ambele camere, două nopți pornesc de la <strong>', f"{2*(d+f):,}".replace(",", ".")),
        (r'camere de familie pornesc de la <strong>', f"{4*f:,}".replace(",", ".")),
    ]
    for prefix, price in prices:
        replace(rf"(?:{prefix})[ ]*", r"[\d.]+(?= (?:lei|leu|RON))", price)
    text = re.sub(r"\b([0-9][0-9.]*) (?:lei|leu)\b",
                  lambda m: m[1] + (" leu" if m[1] == "1" else " lei"), text)

    for key, prefix, english, value in (
        ("checkinTime", "după ora", "Check in after", arrival),
        ("checkoutTime", "până la(?: ora)?", "check out by", departure),
    ):
        replace(rf'"{key}": "|{prefix} ', r'\d\d:\d\d', value)
        replace(english + " ", r'\d+(?::\d\d)? [ap]m', english_time(value))
    ro = "1 noapte" if nights == 1 else f"{nights} nopți"
    replace(r'Minimum |Închiriere integrală de la ', r'\d+ (?:nopți|noapte)', ro)
    replace(r'minimum |sejurul minim este de |ofertă separată, de la ',
            r'(?:o|două|\d+) (?:nopți|noapte)', {1: "o noapte", 2: "două nopți"}.get(nights, ro))
    en = {1: "one", 2: "two", 3: "three"}.get(nights, str(nights))
    replace("A ", r'(?:one|two|three|\d+)-night minimum(?= applies to whole-house stays\.)',
            f"{en}-night minimum" if nights <= 3 else f"minimum of {nights} nights")
    replace("minimum of ", r'(?:one|two|three|\d+) nights?', en + (" night" if nights == 1 else " nights"))
    if days is not None:
        text = re.sub(CANCELLATION, notice(days), text)
        replace(r"at least ", r"\d+ days?(?= before arrival)", f"{days} day" + ("s" if days > 1 else ""))
    return text


def sources(root):
    files = [*sorted(root.glob("*.html")), root / "llms.txt", root / "site.js"]
    return {p.name: p.read_bytes().decode() for p in files}


def check_public(pages, facts, *, legacy=False):
    """Prove that the snapshot still matches the reviewed facts, including secondary guides."""
    d, f, arrival, departure, n, days = fields = values(facts)
    prices = {d, f, *examples(d, f).values()}
    if legacy:
        pages = {name: text.replace("sejurul minim este de 2 nopți", "sejurul minim este de două nopți")
                 for name, text in pages.items()}
        pages["site.js"] = upgrade_form(pages["site.js"], d, f, n)
    for name, text in pages.items():
        if render(text, *fields) != text:
            raise ValueError(f"{name} nu corespunde fișei.")
        for amount in re.findall(r"\b([0-9][0-9.]*) (?:lei|leu|RON)\b", text):
            if int(amount.replace(".", "")) not in prices:
                raise ValueError(f"{name} conține un tarif necunoscut.")
    ro = {1: "o noapte", 2: "două nopți"}.get(n, f"{n} nopți")
    en = {1: "one night", 2: "two nights", 3: "three nights"}.get(n, f"{n} nights")
    required = {
        "index.html": [f"minimum {ro}", f"după ora {arrival}", f"până la ora {departure}"],
        "en.html": [f"minimum of {en}", f"Check in after {english_time(arrival)}",
                    f"check out by {english_time(departure)}", f"{days} day" + ("s" if days > 1 else "") + " before arrival"],
        "site.js": [f"const wholeMinimumNights = {n};", 'stay.value === "whole" ? wholeMinimumNights : 1',
                    'wholeMinimumNights === 1 ? "night" : "nights"', 'wholeMinimumNights === 1 ? "noapte" : "nopți"'],
        "inchiriere-integrala-pensiune-moieciu.html": [f'Minimum {n} {"noapte" if n == 1 else "nopți"}'],
        "intrebari-frecvente.html": [f"sejurul minim este de {ro}"],
        "llms.txt": [f"minimum {ro}", f"după ora {arrival}", f"până la ora {departure}"],
        "tarife-cazare-moieciu.html": [f"ofertă separată, de la {ro}"],
    }
    for slug, price in (("dubla", d), ("familie", f)):
        required["index.html"].append(f'<strong>{price} {"leu" if price == 1 else "lei"}</strong>')
        required["en.html"].append(f"<strong>{price} RON</strong>")
        required["site.js"].append(f'getElementById("tarif-{slug}")?.textContent) || {price};')
        required["tarife-cazare-moieciu.html"].append(
            f'<td id="tarif-{slug}">{price}</td><td>{2*price}</td><td>{3*price}</td>')
    for name in ("index.html", "en.html"):
        required[name].extend([f'"checkinTime": "{arrival}:00"', f'"checkoutTime": "{departure}:00"',
                               f'"minPrice": {d},', f'"minPrice": {f},'])
    for name in ("index.html", "intrebari-frecvente.html", "tarife-cazare-moieciu.html", "llms.txt"):
        required[name].append(f"cel puțin {notice(days)} înainte de")
    for name, snippets in required.items():
        if not all(s in pages[name] for s in snippets):
            raise ValueError(f"Lipsește o informație din {name}.")


def verify(root, facts, public_only):
    # Never run scripts downloaded with the snapshot or pass private facts to Node.
    d, f, arrival, departure, nights, _ = values(facts)
    public = {"rooms": {"double": {"from_ron_per_room_night": d}, "family": {"from_ron_per_room_night": f}},
              "whole_property": {"minimum_nights": nights},
              "policies": {"check_in_after": arrival, "check_out_by": departure}}
    args = ["node", str(Path(__file__).with_name("verify-site.mjs")), str(root)]
    if public_only:
        args.append("--published")
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
    env.update(NODE_OPTIONS="--v8-pool-size=1", UV_THREADPOOL_SIZE="1")
    subprocess.run(["node", "--check", str(root / "site.js")], cwd=root, env=env, check=True, timeout=15,
                   capture_output=True)
    subprocess.run(args, cwd=root, env=env, check=True, timeout=60, capture_output=True,
                   input=json.dumps(public).encode() if public_only else None)


def sync(root=ROOT, candidate=None, *, public_only=None):
    root = Path(root).resolve()
    path = root / FACTS
    if public_only is None:
        # Backwards compatibility for local edits, without ever creating a private file in a clean clone.
        public_only = not path.is_file()
    original = json.loads(path.read_bytes()) if not public_only and path.exists() else None
    facts = copy.deepcopy(candidate if candidate is not None else original)
    if not isinstance(facts, dict):
        raise ValueError("Lipsește fișa pensiunii.")
    fields = values(facts)
    changes = {}
    facts["rooms"].setdefault("published_examples_ron", {}).update(examples(*fields[:2]))
    if not public_only and facts != original:
        changes[path] = json.dumps(facts, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    before = sources(root)
    pages = {name: render(text, *fields) for name, text in before.items()}
    versions = {src for name, text in pages.items() if name.endswith(".html") for src in SCRIPT.findall(text)}
    if pages["site.js"] != before["site.js"] or (public_only and len(versions) > 1):
        # A browser with a cached booking dialog must also receive the new minimum.
        version = hashlib.sha256(pages["site.js"].encode()).hexdigest()[:12]
        for name, text in pages.items():
            if name.endswith(".html"):
                pages[name] = SCRIPT.sub(lambda m: m[0].replace(m[1], "site.js?v=" + version), text)
    for name, new in pages.items():
        old = before[name]
        if old != new:
            changes[root / name] = new
    check_public(pages, facts)
    backups = {p: p.read_bytes() if p.exists() else None for p in changes}
    try:
        for file, text in changes.items():
            file.write_bytes(text.encode())
        verify(root, facts, public_only)
    except Exception:
        for file, data in backups.items():
            if data is None:
                file.unlink(missing_ok=True)
            else:
                file.write_bytes(data)
        raise
    return {p.relative_to(root).as_posix(): text for p, text in changes.items()}


if __name__ == "__main__":
    print("Updated", sorted(sync()))
