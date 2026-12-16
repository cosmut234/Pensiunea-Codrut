"""Content-addressed originals. Only private session copies are used during a demo."""
import hashlib
import re
import secrets
from datetime import datetime
from pathlib import Path

if __package__:
    from . import owner_memory as memory
else:
    import owner_memory as memory

TTL = 7 * 86400
NAME = re.compile(r"(?:[a-f0-9]{32,64}|\d+_\d+)\.(?:png|jpg)")


def season(now):
    return ("iarna", "primavara", "vara", "toamna")[(now.month % 12) // 3]


def directory():
    return memory.DATA / "sessions/images"


def path_for(name, temporary):
    if not NAME.fullmatch(name):
        raise ValueError("Invalid image name")
    path = (directory() if temporary else memory.DATA / "photo_vault") / name
    if path.is_symlink():
        raise ValueError("Invalid image link")
    return path


def extension(raw):
    if raw.startswith(b"\xff\xd8"):
        return ".jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    raise ValueError("Invalid image")


def cache(raw):
    name = secrets.token_hex(16) + extension(raw)
    memory.write(path_for(name, True), raw)
    return name


def sweep(now):
    for path in directory().glob("*"):
        if (NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()
                and path.stat().st_mtime <= now.timestamp() - TTL):
            path.unlink(missing_ok=True)


class Vault:
    def __init__(self, demo=None):
        self.demo = demo
        self.index = memory.DATA / "photo_vault/index.json"

    def read(self):
        items = memory.read(self.index, []) if self.demo is None else self.demo.get("photos", [])
        if not isinstance(items, list):
            raise ValueError("Invalid photo index")
        return items

    def save(self, items):
        if self.demo is None:
            memory.save(self.index, items)
        else:
            self.demo["photos"] = items

    def path(self, name):
        return path_for(name, self.demo is not None)

    def store(self, temporary, meta, now):
        if meta["kind"] != "photo" or meta["safe"] is not True or not meta["summary"].strip():
            raise ValueError("Not a public photo")
        if self.demo is None:
            raw = path_for(temporary, True).read_bytes()
            name = hashlib.sha256(raw).hexdigest() + extension(raw)
            if not self.path(name).exists():
                memory.write(self.path(name), raw)
        else:
            name = temporary
        items = self.read()
        if not any(Path(i["file_path"]).name == name for i in items):
            items.append(dict(file_path=str(self.path(name)), description=meta["summary"][:1200],
                              season=meta["season"] or season(now), date_added=now.isoformat(),
                              last_used_at=None, tags=meta.get("tags", [])))
            self.save(items)
        return name

    def mark(self, names, now):
        if not names:
            return
        items = self.read()
        for item in items:
            if Path(item["file_path"]).name in names:
                item["last_used_at"] = now.isoformat()
        self.save(items)

    def choose(self, now, previous=None):
        eligible = {}
        for item in self.read():
            name = Path(item["file_path"]).name
            if item["season"] not in (season(now), "oricand") or not self.path(name).is_file():
                continue
            used = item.get("last_used_at")
            if used and now.timestamp() - datetime.fromisoformat(used).timestamp() < 14 * 86400:
                continue
            eligible[name] = item["description"]
        if len(eligible) > 1:
            eligible.pop(previous, None)
        return secrets.choice(list(eligible.items())) if eligible else (None, None)
