"""Verified weekly reviews and confirmed site changes against a pinned master snapshot."""
import base64
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import requests

if __package__ and "." in __package__:
    from .. import sync_site_facts
else:
    import sync_site_facts

REPO = "cosmut234/Pensiunea-Codrut"
URL = "https://github.com/" + REPO
FILE = sync_site_facts.FACTS
FIELDS = {
    "rooms.double.from_ron_per_room_night": "Cameră dublă, de la (lei/noapte)",
    "rooms.family.from_ron_per_room_night": "Cameră de familie, de la (lei/noapte)",
    "policies.check_in_after": "Sosire după ora",
    "policies.check_out_by": "Plecare până la ora",
    "whole_property.minimum_nights": "Închiriere integrală, minim de nopți",
    "policies.cancellation": "Anulare, număr minim de zile înainte de sosire",
}


class Conflict(Exception):
    """The reviewed and current versions disagree."""


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def proposal(facts, changes, instruction):
    if not changes or not changes.keys() <= FIELDS.keys():
        raise ValueError("Unsupported change")
    candidate, lines = copy.deepcopy(facts), []
    for key, raw in changes.items():
        *parents, field = key.split(".")
        target = candidate
        for parent in parents:
            target = target[parent]
        old = target[field]
        if field.startswith("check_"):
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", raw):
                raise ValueError("Invalid time")
            value = raw
        else:
            if not re.fullmatch(r"[1-9]\d{0,4}", str(raw)) or not re.search(rf"\b{raw}\b", instruction):
                raise ValueError("Unconfirmed number")
            value = int(raw)
        if field == "cancellation":
            match = re.search(r"\b(\d+) zile\b", old)
            if not match or value < 2:
                raise ValueError("Invalid cancellation period")
            target[field] = old.replace(match[0], f"{value} zile")
            old = int(match[1])
        else:
            target[field] = value
        if value == old:
            raise ValueError("No change")
        lines.append(f"{FIELDS[key]} · {old} → {value}")
    rooms = candidate["rooms"]
    rooms["published_examples_ron"] = sync_site_facts.examples(
        *(rooms[k]["from_ron_per_room_night"] for k in ("double", "family")))
    return dict(original=digest(facts), facts=candidate, nonce=secrets.token_hex(8)), "\n".join(lines)


def token():
    return os.getenv("GITHUB_TOKEN") or (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "github.token").read_text().strip()


def request(method, path, *, missing=False, **body):
    result = requests.request(method, f"https://api.github.com/repos/{REPO}/{path}",
                              headers={"Authorization": "Bearer " + token()},
                              json=body or None, timeout=(5, 20), allow_redirects=False)
    if missing and result.status_code == 404:
        return None
    if not 200 <= result.status_code < 300:
        raise Conflict(f"GitHub HTTP {result.status_code}")
    return result.json()


def decide(ref, approve):
    path = f"pulls/{int(ref['number'])}"
    pr = request("GET", path)
    base, head = pr["base"], pr["head"]
    if (any((p.get("repo") or {}).get("full_name") != REPO for p in (base, head))
            or base["ref"] != "master" or head["ref"] != ref["branch"] or head["sha"] != ref["sha"]
            or not re.fullmatch(r"auto/(seo-\d{4}-\d\d-\d\d|facts-[a-f0-9]{16})", head["ref"])):
        raise Conflict("Propunerea a fost modificată.")
    if pr["state"] != "open":
        if pr["merged"] == approve:
            return
        raise Conflict("Propunerea este deja închisă.")
    if approve:
        if base["sha"] != ref["base"] or pr.get("draft") or pr.get("mergeable") is False:
            raise Conflict("Verifică baza și conflictele propunerii.")
        if not request("PUT", path + "/merge", sha=head["sha"], merge_method="merge").get("merged"):
            raise Conflict("Integrare neconfirmată.")
    elif request("PATCH", path, state="closed")["state"] != "closed":
        raise Conflict("Închidere neconfirmată.")


def remote_facts(ref):
    obj = request("GET", f"contents/{FILE}?ref={ref}", missing=True)
    if obj is None:
        return None
    if obj.get("type") != "file" or obj.get("encoding") != "base64":
        raise Conflict("Fișă invalidă.")
    return json.loads(base64.b64decode(obj["content"]))


def snapshot(root, base):
    url = f"https://api.github.com/repos/{REPO}/tarball/{base}"
    with requests.get(url, headers={"Authorization": "Bearer " + token()},
                      stream=True, timeout=(5, 60)) as response:
        response.raise_for_status()
        with tarfile.open(fileobj=response.raw, mode="r|gz") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                parts = Path(member.name).parts[1:]
                if not parts or ".." in parts:
                    continue
                target = root.joinpath(*parts)
                if not target.resolve().is_relative_to(root):
                    raise Conflict("Cale invalidă.")
                if len(parts) == 1:
                    if target.suffix not in (".html", ".js", ".css", ".txt", ".xml", ".ico", ".svg", ".png") and target.name != "_redirects":
                        continue
                elif parts[0] not in ("img", "fonts", "vendor") and "/".join(parts) != FILE:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)


def site_changes(base, candidate):
    """Extend cancellation wording only inside the snapshot, before the installed verifier runs."""
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "data").mkdir()
        snapshot(root, base)
        extra = set()
        days = re.search(r"\b(\d+) zile\b", candidate["policies"]["cancellation"])
        if days:
            for page in [*root.glob("*.html"), root / "llms.txt"]:
                old = page.read_bytes().decode()
                new = re.sub(r"(cel puțin |at least )\d+(?= zile înainte de (?:data )?sosir| days before arrival)",
                             lambda m: m[1] + days[1], old)
                if new != old:
                    page.write_bytes(new.encode())
                    extra.add(page)
        try:
            changes = sync_site_facts.sync(root, candidate)
        except (tarfile.TarError, subprocess.SubprocessError) as error:
            raise Conflict("Verificarea site-ului a eșuat.") from error
        changes.update({file.name: file.read_bytes().decode() for file in extra})
        return changes


def publish(base, changes, nonce):
    branch = "auto/facts-" + nonce
    parent = request("GET", "git/commits/" + base)
    entries = [dict(path=name, mode="100644", type="blob", content=content)
               for name, content in sorted(changes.items())]
    tree = request("POST", "git/trees", base_tree=parent["tree"]["sha"], tree=entries)["sha"]
    existing = request("GET", "git/ref/heads/" + branch, missing=True)
    if existing:
        sha = existing["object"]["sha"]
    else:
        sha = request("POST", "git/commits", message="Actualizare fișă și site",
                      parents=[base], tree=tree)["sha"]
        request("POST", "git/refs", ref="refs/heads/" + branch, sha=sha)
    commit = request("GET", "git/commits/" + sha)
    if [p["sha"] for p in commit["parents"]] != [base] or commit["tree"]["sha"] != tree:
        raise Conflict("Ramura conține alte modificări.")
    found = request("GET", f"pulls?state=all&base=master&head={REPO.split('/')[0]}:{branch}")
    pr = found[0] if found else request("POST", "pulls", head=branch, base="master",
                                       title="Actualizare fișă și pagini confirmată în Telegram")
    decide(dict(number=pr["number"], sha=sha, base=base, branch=branch), True)


def sync_facts(path, pending):
    path = path.resolve()
    candidate = pending["facts"]
    allowed = (pending["original"], digest(candidate))
    if digest(json.loads(path.read_bytes())) not in allowed:
        raise Conflict("Fișa locală s-a schimbat.")
    base = request("GET", "git/ref/heads/master")["object"]["sha"]
    remote = remote_facts(base)
    if remote is not None and digest(remote) not in allowed:
        raise Conflict("Fișa de pe master s-a schimbat.")
    changes = site_changes(base, candidate)
    if changes:
        if remote != candidate and (FILE not in changes or not any(p.endswith(".html") for p in changes)):
            raise Conflict("Fișa și paginile nu au putut fi sincronizate împreună.")
        publish(base, changes, pending["nonce"])
        if remote_facts("master") != candidate:
            raise Conflict("Integrare neconfirmată.")
    elif remote != candidate:
        raise Conflict("Verificare incompletă.")
    tmp = path.with_suffix(".pending")
    try:
        tmp.write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
