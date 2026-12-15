"""Exercise the installed Linux sandbox on private sockets without polling or publishing."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

OPS = Path(__file__).resolve().parent
RELEASE = OPS.parents[1]
RUNTIME = Path("/run/systemd/system")
PYTHON = "/opt/codrut-gazda/env/bin/python"


def systemctl(*args, check=True):
    subprocess.run(["systemctl", *args], check=check, timeout=220)


def unit(name, prefix):
    source = (OPS / name).read_text().replace("/opt/codrut-gazda/current", str(RELEASE))
    for kind in ("ai", "site"):
        source = source.replace("codrut-gazda-" + kind, prefix + "-" + kind)
    if name == "codrut-gazda-site@.service":
        source = source.replace("ReadWritePaths=", "ReadOnlyPaths=")
    if name == "codrut-gazda.service":
        source = source.split("[Install]")[0]
        source = re.sub(r"^(?:ExecStart(?:Pre)?|Conflicts|Restart(?:Sec)?|StateDirectory(?:Mode)?)=.*\n",
                        "", source, flags=re.M)
        source = source.replace("Type=exec", "Type=oneshot")
        source += (f"RuntimeDirectory={prefix}\nRuntimeDirectoryMode=0700\n"
                   "ReadOnlyPaths=/var/lib/codrut-notify\nTimeoutStartSec=200\n"
                   f"ExecStart={PYTHON} -B {OPS}/preflight.py --probe {prefix}\n")
        if any(s in source for s in ("-m gazda\n", "Conflicts=", "StateDirectory=", "ExecStartPre=")):
            raise RuntimeError("Unexpected polling unit configuration")
    return source


def supervise():
    manifest = RELEASE / "SHA256SUMS"
    version = hashlib.sha256(manifest.read_bytes()).hexdigest()[:16]
    if os.geteuid() != 0 or RELEASE != Path("/opt/codrut-gazda/releases") / version:
        raise SystemExit("Use the installed private release as root")
    subprocess.run(["sha256sum", "--quiet", "-c", manifest], cwd=RELEASE, check=True)
    prefix = "codrut-probe-" + secrets.token_hex(5)
    installed = []
    try:
        for path in sorted((*OPS.glob("*.service"), *OPS.glob("*.socket"))):
            target = RUNTIME / path.name.replace("codrut-gazda", prefix)
            content = unit(path.name, prefix)
            with target.open("x") as stream:
                installed.append(target)
                stream.write(content)
            target.chmod(0o644)
        subprocess.run(["systemd-analyze", "verify", *installed], check=True, timeout=30)
        systemctl("daemon-reload")
        try:
            systemctl("start", prefix + ".service")
        finally:
            subprocess.run(["journalctl", "--no-pager", "-o", "cat", "-u", prefix + ".service", "-n", "25"],
                           check=False, timeout=10)
    finally:
        systemctl("stop", prefix + ".service", prefix + "-ai.socket", prefix + "-site.socket", check=False)
        for target in installed:
            target.unlink(missing_ok=True)
        systemctl("daemon-reload", check=False)
    print("PREFLIGHT_OK", version)


def probe(prefix):
    from gazda import assistant, broker, migrate, seeds
    from gazda.calendar_ro import local
    from gazda.service import Application
    from gazda.store import Store
    from gazda.telegram import Telegram

    if (os.geteuid() == 0 or not re.fullmatch("codrut-probe-[a-f0-9]{10}", prefix)
            or os.environ.get("RUNTIME_DIRECTORY") != "/run/" + prefix):
        raise SystemExit("Use the temporary service only")
    root = Path("/run") / prefix
    assistant.SOCKET = str(root) + "-ai.sock"
    broker.SOCKET = str(root) + "-site.sock"
    api = Telegram()
    if not api.call("getMe").get("is_bot") or api.call("getWebhookInfo").get("url"):
        raise RuntimeError("Polling is unavailable")
    print("Telegram read-only OK", flush=True)
    if not api.can_speak() or not os.environ.get("GROQ_API_KEY"):
        raise RuntimeError("Missing voice support")
    sound = api.speak("Bună ziua! Îmi spuneți, vă rog, când ați dori să veniți?")
    if not sound.startswith(b"OggS"):
        raise RuntimeError("Missing voice data")
    print("Romanian voice OK", flush=True)
    admin = int(os.environ["ADMIN_CHAT_ID"])
    owner = int(os.environ.get("OWNER_CHAT_ID") or 0) or None
    store = Store(root / "test.sqlite")
    try:
        migrate.migrate(store, Path("/var/lib/codrut-notify"), admin, owner, broker.REPORTS, time.time())
        app = Application(store, api, assistant.Assistant(), broker.Publisher(), admin_id=admin, owner_id=owner,
                          facts=broker.FACTS, inbox=broker.REPORTS, seeds=tuple(seeds.load(RELEASE / "img")))
        store.backup(root / "backup.sqlite")
        print("Private migration, album, reports and backup OK. Paired:", bool(app.owner), flush=True)
        context = dict(facts=app.facts("owner"), now=local(time.time()).isoformat(timespec="seconds"), text="")
        if not app.ai.ask("welcome", context)["text"]:
            raise RuntimeError("Missing AI answer")
        print("AI socket OK", flush=True)
        # Verification is read-only. A legacy site can legitimately require the first sync.
        status = app.publisher.request("verify", {"facts": context["facts"]})
        if status != "live" and not broker.publishing.live({"facts": context["facts"]}, allow_original=True):
            raise RuntimeError("Public rates do not match the application")
        print("Public pages OK", "original form" if status != "live" else "current form", flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        supervise()
    elif len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(sys.argv[2])
    else:
        raise SystemExit("Use --check")
