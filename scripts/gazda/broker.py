"""Narrow Unix socket between the conversation service and the GitHub credential."""
import json
import os
import socket
from pathlib import Path

from . import publishing, reports
from .store import encode

FACTS = Path("/opt/codrut-seo/app/facts/pensiune_facts.json")
REPORTS = Path("/run/codrut-gazda-reports")
SOCKET = "/run/codrut-gazda-site.sock"
MAX_PAYLOAD = 128 * 1024


class Publisher:
    def request(self, action, data):
        payload = encode({"action": action, "data": data}).encode()
        if len(payload) >= MAX_PAYLOAD:
            raise ValueError("Invalid publication size")
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(235)
            conn.connect(SOCKET)
            conn.sendall(payload + b"\n")
            with conn.makefile("rb") as response:
                result = response.readline(100)
        if result == b"conflict\n":
            raise publishing.Conflict("Another change or a failed check prevented publication")
        if result not in (b"reviewed\n", b"live\n", b"merged\n"):
            raise OSError("Unconfirmed publication")
        return result.strip().decode()


def execute(packet, facts=FACTS, inbox=REPORTS):
    action, data = packet["action"], packet["data"]
    if action in ("approve", "reject"):
        report = reports.latest(inbox)
        if not report or not report.ref or report.key != data["key"]:
            raise publishing.Conflict("Stale report")
        publishing.decide(report.ref, action == "approve")
        return "reviewed"
    if action == "publish":
        return publishing.publish(facts, data)
    if action == "verify":
        if publishing.digest(json.loads(facts.read_bytes())) != publishing.digest(data["facts"]):
            raise publishing.Conflict("Superseded")
        return "live" if publishing.live(data) else "merged"
    raise ValueError("Bad operation")


def serve(connection):
    # Reconciliation must finish even if the notification service restarts.
    try:
        connection.settimeout(5)
        with connection.makefile("rb") as stream:
            raw = stream.readline(MAX_PAYLOAD)
        if not raw.endswith(b"\n"):
            raise ValueError("Incomplete publication")
        status = execute(json.loads(raw))
    except publishing.Conflict:
        status = "conflict"
    except Exception:
        status = "failed"
    try:
        connection.sendall((status + "\n").encode())
    except OSError:
        pass


if __name__ == "__main__":
    if not os.environ.get("CREDENTIALS_DIRECTORY"):
        raise SystemExit("Missing service credentials")
    with socket.socket(fileno=0) as client:
        serve(client)
