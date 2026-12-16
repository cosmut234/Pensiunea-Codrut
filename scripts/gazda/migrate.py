"""Read the old installation once. Keep its files intact for rollback."""
import json
import re
from datetime import datetime
from pathlib import Path

from . import reports
from .calendar_ro import next_ping
from .photos import normalize
from .store import token


def read(path, default):
    if path.is_symlink():
        raise ValueError("Unexpected legacy link")
    return json.loads(path.read_bytes()) if path.exists() else default


def migrate(store, root: Path, admin, owner, inbox, now):
    if store.get("migrated"):
        return
    old = read(root / "state.json", {})
    if old and old.get("version") != 2:
        raise ValueError("Unknown legacy format")
    users = old.get("users", {})
    if any(v.get("queue") or v.get("scheduled") or v.get("analysis") for v in users.values()):
        raise RuntimeError("Drain legacy work before switching")
    if any(k not in (str(admin), str(owner)) and v.get("active") for k, v in users.items()):
        raise RuntimeError("Unrecognized active legacy user")
    if users.get(str(admin), {}).get("tasks"):
        raise RuntimeError("Review legacy administrator reminders before switching")
    with store.atomic():
        store.set("offset", int(old.get("offset", 0)))
        store.set("last_update", now)
        previous = users.get(str(admin), {})
        store.set("active:admin", bool(previous.get("active")))
        report = reports.latest(inbox)
        if report and report.day == previous.get("delivered") and not report.ref:
            store.set("report", report.key)
        personal = users.get(str(owner), {}) if owner else {}
        if personal.get("active"):
            store.set("active:owner", True)
        for task in personal.get("tasks", []):
            if task.get("notified"):
                continue
            if not task.get("due") or not task.get("title"):
                raise ValueError("Invalid old reminder")
            store.enqueue("clock", "owner", "remind", {"title": task["title"]}, float(task["due"]), token())
        data = root / "data"
        profile = read(data / "owner_profile.json", {})
        items = [profile.get("preferred_name", "")]
        for field in ("communication_style", "channels_used", "habits_and_notes"):
            items.extend(profile.get(field, []))
        profile = [value[:140] for value in items if isinstance(value, str) and value.strip()]
        vault = data / "photo_vault"
        images = read(vault / "index.json", [])
        if (images or profile) and not owner:
            raise RuntimeError("Bind the existing archive to its known owner before migrating")
        if owner:
            store.set("owner", owner)
            store.set("conversation:owner", dict(profile=profile[-20:],
                      next_ping=personal.get("next_ping") or next_ping(now)))
        for item in images:
            name = Path(item["file_path"]).name
            path = vault / name
            if (not re.fullmatch(r"(?:[a-f0-9]{32,64}|\d+_\d+)\.(?:png|jpg)", name)
                    or path.is_symlink() or vault.is_symlink() or path.stat().st_size > 2_000_000):
                raise ValueError("Invalid legacy archive")
            meta = dict(kind="photo", safe=True, summary=item["description"][:800],
                        season=item.get("season") or "oricand", tags=item.get("tags", [])[:10])
            used = item.get("last_used_at")
            store.archive("owner", normalize(path.read_bytes()), meta, now,
                          datetime.fromisoformat(used).timestamp() if used else None)
        store.set("migrated", True)
