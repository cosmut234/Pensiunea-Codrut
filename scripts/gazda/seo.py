"""Verify the approved page on the public host before notifying IndexNow."""
import hashlib
import re
import time

import requests

HOST = "pensiuneacodrut.com"
ROOT = "https://" + HOST + "/"
KEY_URL = ROOT + "indexnow.txt"
ENDPOINT = "https://api.indexnow.org/indexnow"
PAGE = re.compile(r"(?!gdpr\.|vedere-)[a-z0-9-]+\.html")


def url(name):
    if not isinstance(name, str) or not PAGE.fullmatch(name):
        raise ValueError("Invalid public page")
    return ROOT + ("" if name == "index.html" else name[:-5])


def valid_pages(pages):
    if not isinstance(pages, dict):
        return False
    for name, entry in pages.items():
        if not isinstance(name, str) or not PAGE.fullmatch(name):
            return False
        if not isinstance(entry, dict) or set(entry) != {"sha256", "preview"} or not all(
                isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in entry.values()):
            return False
    return True


def _read(session, address, limit):
    deadline = time.monotonic() + 15
    with session.get(address, timeout=(3, 8), allow_redirects=False, stream=True,
                     headers={"Cache-Control": "no-cache"}) as response:
        if response.status_code != 200:
            return None
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > limit or time.monotonic() > deadline:
                return None
        return bytes(data)


def submit(name, expected):
    address = url(name)
    phase = "deploy"
    try:
        with requests.Session() as session:
            session.trust_env = False
            page = _read(session, address, 2 * 1024 * 1024)
            if not page or hashlib.sha256(page).hexdigest() != expected:
                return phase
            phase = "key"
            key = (_read(session, KEY_URL, 256) or b"").strip()
            if not re.fullmatch(rb"[A-Za-z0-9-]{8,128}", key):
                return phase
            phase = "indexnow"
            payload = dict(host=HOST, key=key.decode("ascii"), keyLocation=KEY_URL, urlList=[address])
            with session.post(ENDPOINT, json=payload, timeout=(3, 10), allow_redirects=False) as response:
                if response.status_code in (200, 202):
                    return "accepted"
                if response.status_code in (400, 403, 422):
                    return "refused"
                return phase
    except requests.RequestException:
        return phase
