"""Linux service entry point. Run with python -m gazda from the private release."""
import argparse
import asyncio
import json
import os
import signal
import time
from pathlib import Path

from . import broker, migrate, seeds
from .assistant import Assistant
from .service import Application
from .store import Store
from .telegram import Telegram

DATA = Path("/var/lib/codrut-gazda")
LEGACY = Path("/var/lib/codrut-notify")
IMAGES = Path(__file__).resolve().parents[2] / "img"


async def run(app):
    task = asyncio.create_task(app.run())
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Validate the installation without starting polling")
    parser.add_argument("--backup", type=Path, help="Create a new private SQLite backup with its photographs")
    args = parser.parse_args()
    os.umask(0o077)
    if args.backup:
        if not (DATA / "gazda.sqlite").is_file():
            raise SystemExit("No database")
        store = Store(DATA / "gazda.sqlite")
        try:
            store.backup(args.backup)
        finally:
            store.close()
        return
    import fcntl
    with (DATA / "bot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        admin = int(os.environ["ADMIN_CHAT_ID"])
        owner = int(os.environ.get("OWNER_CHAT_ID") or 0) or None
        api = Telegram()
        if not api.can_speak() or not os.environ.get("GROQ_API_KEY"):
            if args.check:
                raise RuntimeError("Missing voice support")
        photos = tuple(seeds.load(IMAGES))
        json.loads(broker.FACTS.read_bytes())
        store = Store(DATA / "gazda.sqlite")
        try:
            migrate.migrate(store, LEGACY, admin, owner, broker.REPORTS, time.time())
            app = Application(store, api, Assistant(), broker.Publisher(), admin_id=admin, owner_id=owner,
                              facts=broker.FACTS, inbox=broker.REPORTS, seeds=photos)
            if args.check:
                if store.db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Invalid database")
                print("Database and voice ready. Owner configured:", bool(app.owner))
                return
            asyncio.run(run(app))
        finally:
            store.close()


if __name__ == "__main__":
    main()
