"""GitHub transport for one repository. No shell, Git checkout or downloaded code execution."""
import base64
import hashlib
import os
import re
import tarfile
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import requests

from . import seo

REPO = "cosmut234/Pensiunea-Codrut"
API = f"https://api.github.com/repos/{REPO}/"
PUBLIC = re.compile(r"(?:[a-z0-9-]+\.html|llms\.txt|site\.js)")


class Conflict(Exception):
    """The reviewed and current versions disagree. Do not retry blindly."""


def _require(ok):
    if not ok:
        raise Conflict("Între timp s-a schimbat propunerea sau site-ul. Verifică din nou.")


def _sha(value):
    _require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value))
    return value


def _number(value):
    _require(type(value) is int and value > 0)
    return value


def _available(response):
    if response.status_code >= 500 or response.status_code in (403, 408, 429):
        raise OSError("Serviciul de publicare nu este disponibil.")


def _extract(raw, root):
    """Copy only flat public sources. Static assets need only exist for the link checker."""
    remaining = 128 * 1024 * 1024
    with tarfile.open(fileobj=raw, mode="r|gz") as archive:
        for member in archive:
            remaining -= member.size + 512
            _require(remaining >= 0)
            if not member.isfile():
                continue
            _, _, name = member.name.partition("/")
            asset = re.fullmatch(r"(?:img|fonts|vendor)/(?:[\w-]+/)*[\w.-]+", name)
            if not asset and not re.fullmatch(r"(?:[\w.-]+\.(?:html|css|js|txt|xml|png|ico|svg)|_redirects)", name):
                continue
            target = root / name
            _require(target.resolve().is_relative_to(root) and not target.exists())
            target.parent.mkdir(parents=True, exist_ok=True)
            if asset:
                target.touch()
            else:
                _require(0 < member.size <= 2 * 1024 * 1024)
                with archive.extractfile(member) as stream:
                    target.write_bytes(stream.read())


class GitHub(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False
        directory = Path(os.environ.get("CREDENTIALS_DIRECTORY", ""))
        if not directory.is_absolute():
            raise RuntimeError("Lipsește directorul de acces pentru publicare.")
        token = (directory / "github.token").read_text(encoding="utf-8").strip()
        if not token:
            raise RuntimeError("Lipsește accesul pentru publicare.")
        self.headers.update(Authorization="Bearer " + token, Accept="application/vnd.github+json")

    def api(self, method, path, *, missing=False, **body):
        with self.request(method, API + path, json=body or None, timeout=(5, 20), allow_redirects=False) as response:
            if missing and response.status_code == 404:
                return None
            if response.status_code in (409, 422):
                raise Conflict("Nu mai pot aplica această propunere în forma actuală.")
            _available(response)
            _require(200 <= response.status_code < 300)
            return response.json()

    def head(self, branch="master", *, missing=False):
        data = self.api("GET", "git/ref/heads/" + branch, missing=missing)
        if data is None and missing:
            return None
        _require(data["ref"] == "refs/heads/" + branch and data["object"]["type"] == "commit")
        return _sha(data["object"]["sha"])

    def snapshot(self, root, base):
        with self.get(API + "tarball/" + _sha(base), stream=True, timeout=(5, 60), allow_redirects=False) as result:
            _available(result)
            if result.status_code == 200:
                _extract(result.raw, root)
                return
            _require(result.status_code == 302)
            location = result.headers["Location"]
            url = urlsplit(location)
            _require(url.scheme == "https" and url.netloc == "codeload.github.com"
                     and url.path.lower().startswith("/" + REPO.lower() + "/") and url.path.endswith("/" + base))
        # A separate session keeps GitHub credentials off the signed download.
        with requests.Session() as download:
            download.trust_env = False
            with download.get(location, stream=True, timeout=(5, 60), allow_redirects=False) as result:
                _available(result)
                _require(result.status_code == 200)
                _extract(result.raw, root)

    def commit(self, sha, parents=None):
        commit = self.api("GET", "git/commits/" + _sha(sha))
        _require(commit["sha"] == sha)
        if parents is not None:
            _require([p["sha"] for p in commit["parents"]] == parents)
        return _sha(commit["tree"]["sha"])

    def _checks(self, sha):
        checks = self.api("GET", f"commits/{sha}/check-runs?per_page=100")
        status = self.api("GET", f"commits/{sha}/status")
        runs = checks["check_runs"]
        _require(checks["total_count"] == len(runs))
        if (any(run["status"] != "completed" for run in runs)
                or status["total_count"] and status["state"] == "pending"):
            raise TimeoutError("Verificările site-ului sunt în curs.")
        _require(all(run["conclusion"] in ("success", "neutral", "skipped") for run in runs)
                 and (not status["total_count"] or status["state"] == "success"))

    def finish(self, number, branch, base, sha, tree, approve):
        path = f"pulls/{_number(number)}"
        for attempt in range(3):
            pr = self.api("GET", path)
            head, target = pr["head"], pr["base"]
            _require(pr["number"] == number and head["ref"] == branch and head["sha"] == sha
                     and target["ref"] == "master"
                     and all((p.get("repo") or {}).get("full_name") == REPO for p in (target, head)))
            if pr["state"] == "closed":
                _require(pr["merged"] is approve)
                if approve:
                    _require(self.commit(pr["merge_commit_sha"], [base, sha]) == tree)
                    if branch.startswith("auto/facts-"):
                        _require(self.head() == pr["merge_commit_sha"])
                return
            _require(pr["state"] == "open" and not pr["merged"])
            if approve:
                _require(target["sha"] == base)
            if not approve or (pr.get("mergeable") is not None and pr.get("mergeable_state") != "unknown"):
                break
            if attempt == 2:
                raise TimeoutError("Propunerea este încă în verificare.")
            time.sleep(1)
        if approve:
            _require(pr.get("draft") is False and pr["mergeable"] is True)
            self._checks(sha)
            _require(pr.get("mergeable_state") in ("clean", "has_hooks"))
        # A rate change can advance master after a report. It invalidates
        # approval, but the admin may still close the unchanged proposal.
        _require(self.head(branch) == sha and self.head() == (base if approve else _sha(target["sha"])))
        if approve:
            result = self.api("PUT", path + "/merge", sha=sha, merge_method="merge")
            _require(result["merged"] is True)
            merged = _sha(result["sha"])
            _require(self.commit(merged, [base, sha]) == tree)
            current = self.head()
            if current == base:
                raise TimeoutError("Integrarea nu este încă vizibilă.")
            _require(current == merged)
        else:
            result = self.api("PATCH", path, state="closed")
            _require(result["number"] == number and result["state"] == "closed" and result["merged"] is False
                     and result["head"]["sha"] == sha and result["base"]["ref"] == "master")

    def integrate(self, base, changes, nonce):
        _require(re.fullmatch(r"[a-f0-9]{16}", nonce) and changes and all(PUBLIC.fullmatch(p) for p in changes))
        branch = "auto/facts-" + nonce
        existing = self.api("GET", f"pulls?state=all&base=master&head={REPO.split('/')[0]}:{branch}")
        _require(len(existing) < 2 and (not existing or existing[0]["state"] == "open"))
        entries = [dict(path=p, type="blob", mode="100644", content=changes[p]) for p in sorted(changes)]
        tree = _sha(self.api("POST", "git/trees", base_tree=self.commit(base), tree=entries)["sha"])
        sha = self.head(branch, missing=True)
        if sha is None:
            _require(not existing and self.head() == base)
            sha = _sha(self.api("POST", "git/commits", message="Actualizare tarife și condiții de cazare",
                                tree=tree, parents=[base])["sha"])
            self.api("POST", "git/refs", ref="refs/heads/" + branch, sha=sha)
        _require(self.commit(sha, [base]) == tree)
        pr = existing[0] if existing else self.api("POST", "pulls", head=branch, base="master",
                                                   title="Actualizare confirmată de gazdă")
        self.finish(pr["number"], branch, base, sha, tree, True)


def _check_file(github, sha, path, digest):
    item = github.api("GET", f"contents/{path}?ref={sha}")
    _require(item["type"] == "file" and item["encoding"] == "base64"
             and hashlib.sha256(base64.b64decode(item["content"])).hexdigest() == digest)


def _check_pages(github, sha, report, pages):
    """Compare the mobile review with the single, immutable commit before merging."""
    _require(seo.valid_pages(pages))
    commit = github.api("GET", f"commits/{sha}?per_page=100")
    files = commit.get("files")
    # Fail closed on a possibly paginated response rather than omit a page.
    _require(commit.get("sha") == sha and isinstance(files, list) and 0 < len(files) < 100)
    changed = set()
    for entry in files:
        _require(entry.get("status") in ("added", "modified"))
        name = entry.get("filename")
        if name in (report, "llms.txt", "_redirects", "sitemap.xml"):
            continue
        _require(name in pages)
        changed.add(name)
    _require(changed == set(pages))
    for name in sorted(changed):
        _check_file(github, sha, name, pages[name]["sha256"])


def decide(ref: dict, approve: bool) -> None:
    """Only weekly proposals whose report is exactly the one presented to the administrator."""
    _require(type(approve) is bool and isinstance(ref, dict) and isinstance(ref.get("branch"), str))
    branch = ref["branch"]
    _require(re.fullmatch(r"auto/seo-[0-9]{4}-[0-9]{2}-[0-9]{2}", branch))
    try:
        day = date.fromisoformat(branch.removeprefix("auto/seo-"))
    except ValueError as exc:
        raise Conflict("Data raportului nu este validă.") from exc
    sha, base, number = _sha(ref.get("sha")), _sha(ref.get("base")), _number(ref.get("number"))
    _require(sha != base and isinstance(ref.get("report"), str) and re.fullmatch(r"[a-f0-9]{64}", ref["report"]))
    with GitHub() as github:
        report = f"reports/weekly-{day}.md"
        _check_file(github, sha, report, ref["report"])
        tree = github.commit(sha, [base])
        if approve:
            _check_pages(github, sha, report, ref.get("pages", {}))
        github.finish(number, branch, base, sha, tree, approve)
