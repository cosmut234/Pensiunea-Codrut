"""Private, atomic storage. Demo preferences live only in its own state."""
import json
import os
import re
import tempfile
from datetime import date, timedelta
from pathlib import Path

DATA = Path("/var/lib/codrut-notify/data")
LISTS = ("communication_style", "channels_used", "habits_and_notes")


def write(path, content):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def save(path, value):
    write(path, (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode())


def read(path, default):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def profile(demo=None):
    value = (read(DATA / "owner_profile.json", {}) if demo is None
             else demo.get("preferences", {}))
    if not isinstance(value, dict) or any(not isinstance(value.get(k, []), list) for k in LISTS):
        raise ValueError("Invalid owner profile")
    return {"preferred_name": "", **{k: [] for k in LISTS}, "weekly_posts_count": 0,
            "streak_weeks": 0, "last_post_week": None, **value}


def persist(data, demo=None):
    if demo is None:
        save(DATA / "owner_profile.json", data)
    else:
        demo["preferences"] = data


def learn(data, preference, source):
    """Only keep a literal preference stated by the host, never model notes or quotations."""
    field = preference.get("field")
    value = preference.get("value", "").strip()
    if (field not in (*LISTS, "preferred_name") or not value or value not in source
            or len(value) > 140 or not value.isprintable()
            or re.search(r"@|https?:|[0-9]{3}|\b(?:lei|ron|iban|parolă|token)\b", value, re.I)):
        return False
    if field == "preferred_name":
        if len(value) > 48 or not re.fullmatch(r"[^\W\d_]+(?:[ '’-][^\W\d_]+)*", value):
            return False
        data[field] = value
    elif value not in data[field]:
        data[field].append(value)
    while sum(len(data[k]) for k in LISTS) + bool(data["preferred_name"]) > 25:
        max((data[k] for k in LISTS), key=len).pop(0)
    return True


def progress(data, today, confirmed=False):
    monday = today - timedelta(days=today.weekday())
    last = date.fromisoformat(data["last_post_week"]) if data.get("last_post_week") else None
    if last != monday:
        data["weekly_posts_count"] = 0
        if last != monday - timedelta(days=7):
            data["streak_weeks"] = 0
        if confirmed:
            data["streak_weeks"] += 1
            data["last_post_week"] = str(monday)
    if confirmed:
        data["weekly_posts_count"] += 1
