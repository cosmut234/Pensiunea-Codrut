"""SQLite is the single source of truth for receipts, conversations and pending effects.

All writes are made by one event loop, with no network calls or awaits in a
transaction. An item remains in the queue until its results are committed.
"""
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .photos import safe


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def token():
    return secrets.token_hex(8)


@dataclass(frozen=True)
class Job:
    name: str
    lane: str
    scope: str
    kind: str
    due: float
    attempts: int
    data: dict


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink():
            raise ValueError("Invalid database path")
        self.path = path
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        os.chmod(path, 0o600)
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.close()
            raise ValueError("Unsupported database version")
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            PRAGMA secure_delete=ON;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS state(
              key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs(
              seq INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
              lane TEXT NOT NULL, scope TEXT NOT NULL, kind TEXT NOT NULL,
              due REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
              data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS by_lane ON jobs(lane, due);
            CREATE TABLE IF NOT EXISTS photos(
              scope TEXT NOT NULL, id TEXT NOT NULL, meta TEXT NOT NULL,
              added REAL NOT NULL, shown REAL, used REAL, image BLOB NOT NULL,
              PRIMARY KEY(scope,id));
            CREATE INDEX IF NOT EXISTS photo_age ON photos(scope,used,shown);
            PRAGMA user_version=1;
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def atomic(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        if value is None:
            self.db.execute("DELETE FROM state WHERE key=?", (key,))
        else:
            self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, encode(value)))

    def enqueue(self, lane, scope, kind, data, due=0, name=None):
        name = name or token()
        self.db.execute("""INSERT INTO jobs(name,lane,scope,kind,due,data) VALUES(?,?,?,?,?,?)
                        ON CONFLICT(name) DO NOTHING""", (name, lane, scope, kind, due, encode(data)))
        return name

    def jobs(self, clause="", params=()):
        rows = self.db.execute(
            "SELECT name,lane,scope,kind,due,attempts,data FROM jobs " + clause, params)
        return [Job(*row[:-1], json.loads(row[-1])) for row in rows]

    def by_id(self, name):
        rows = self.jobs("WHERE name=?", (name,))
        return rows[0] if rows else None

    def next(self, lane, now):
        # A late album or an interrupted turn must keep its place before a follow-up.
        if lane.startswith(("in:", "out:")):
            rows = self.jobs("WHERE lane=? ORDER BY seq LIMIT 1", (lane,))
        else:
            rows = self.jobs("WHERE lane=? ORDER BY due,seq LIMIT 1", (lane,))
        return rows[0] if rows and rows[0].due <= now else None

    def done(self, job):
        self.db.execute("DELETE FROM jobs WHERE name=?", (job.name,))

    def retry(self, job, due):
        self.db.execute("UPDATE jobs SET due=?, attempts=attempts+1 WHERE name=?", (due, job.name))

    def reschedule(self, job, data, due):
        self.db.execute("UPDATE jobs SET data=?, due=? WHERE name=?", (encode(data), due, job.name))

    def agenda(self, scope):
        return self.jobs("WHERE scope=? AND kind IN ('remind','scheduled') ORDER BY due,seq", (scope,))

    def drop_demo(self, scope):
        if not scope.startswith("demo-"):
            raise ValueError("Refusing to erase real data")
        self.set("conversation:" + scope, None)
        self.set("facts:" + scope, None)
        self.db.execute("""DELETE FROM state WHERE key LIKE 'retry:%'
                        AND json_extract(value,'$.scope')=?""", (scope,))
        self.db.execute("DELETE FROM photos WHERE scope=?", (scope,))
        self.db.execute("DELETE FROM jobs WHERE scope=?", (scope,))

    def archive(self, scope, image, meta, now, used=None):
        if meta["kind"] != "photo" or meta["safe"] is not True:
            raise ValueError("Only eligible photos may be archived")
        key = sha256(image).hexdigest()
        self.db.execute("""INSERT INTO photos(scope,id,meta,added,used,image) VALUES(?,?,?,?,?,?)
                        ON CONFLICT(scope,id) DO NOTHING""",
                        (scope, key, encode(meta), now, used, image))
        return key

    def image(self, scope, key):
        row = self.db.execute("SELECT image FROM photos WHERE scope=? AND id=?", (scope, key)).fetchone()
        if not row or sha256(row[0]).hexdigest() != key:
            raise ValueError("Photo missing or damaged")
        return row[0]

    def photo_context(self, scope, keys):
        """Recover only this draft's eligible descriptions, cover first, without loading pixels."""
        visual = []
        for key in keys:
            row = self.db.execute("SELECT meta FROM photos WHERE scope=? AND id=?", (scope, key)).fetchone()
            if row:
                meta = json.loads(row[0])
                if safe(meta):
                    visual.append(meta)
        return visual

    def choose(self, scope, season, now, previous=None):
        # Prefer fresh seasonal photos, then any previously saved picture. Never
        # describe an older picture as today's weather. Rotate even in a tiny archive.
        row = self.db.execute("""
            SELECT id,meta FROM photos WHERE scope=?
            ORDER BY (id IS ?) ASC, (used IS NOT NULL AND used>?) ASC,
                json_extract(meta,'$.season') IN (?, 'oricand') DESC,
                coalesce(shown,0), random() LIMIT 1""",
            (scope, previous, now - 14 * 86400, season)).fetchone()
        return (row[0], json.loads(row[1])) if row else (None, None)

    def mark(self, scope, keys, now, posted=False):
        column = "used" if posted else "shown"
        self.db.executemany(f"UPDATE photos SET {column}=? WHERE scope=? AND id=?",
                            [(now, scope, key) for key in keys])

    def backup(self, destination: Path):
        """Use SQLite's online backup API so the WAL and photos are included."""
        with destination.open("xb"):
            pass
        os.chmod(destination, 0o600)
        copy = sqlite3.connect(destination)
        try:
            self.db.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Backup integrity failed")
        finally:
            copy.close()
