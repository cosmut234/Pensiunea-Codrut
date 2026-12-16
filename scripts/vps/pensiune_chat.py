"""Role-bound Codex RPC, short conversation history and on-demand visual context."""
import asyncio
import base64
import json
import os
import re
import socket
import unicodedata
from collections import deque
from pathlib import Path

if __package__:
    from . import photo_vault as vault
else:
    import photo_vault as vault

ROOT = Path(__file__).resolve().parents[1]
FACTS = (ROOT if (ROOT / "data/pensiune_facts.json").exists() else ROOT.parent) / "data/pensiune_facts.json"
SECRET = re.compile(r"\b(?:sk-|ghp_|github_pat_|gsk_)[\w-]{12,}|\b\d{6,}:[\w-]{25,}|"
                    r"\b[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:\+?\d[ .()-]*){10,}", re.I)
JARGON = re.compile(r"\b(?:git(?:hub)?|pr|pull request|json|seo|azure|api|codex|token\w*|"
                    r"commit\w*|server\w*|script\w*|prompt\w*|webhook|deploy\w*|html|model_reasoning_effort|"
                    r"backend|chat_id|gpt|openai|whisper|groq|photo_vault|copy_text)\b|(?:^|\s)/[a-z]", re.I)
PROMISE = re.compile(r"\b(?:avem (?:\d+ |o )?(?:locuri|camere?|camera) (?:liber\w*|disponibil\w*)|"
                     r"(?:va |iti )?(?:confirmam|confirm|garantam) (?:rezervarea|disponibilitatea)|"
                     r"(?:camera|camerele|locurile|pensiunea) (?:e|este|sunt) (?:liber\w*|disponibil\w*)|"
                     r"rezervarea (?:este |e )?confirmata|we have (?:rooms? )?available|"
                     r"your (?:booking|reservation) is confirmed|pentru verificarea disponibilitatii si rezervare)\b")


class CreditsExhausted(Exception):
    """Codex rejected the turn before generating a response."""


def identity(role):
    admin = os.environ.get("ADMIN_CHAT_ID", "")
    owner = os.environ.get("OWNER_CHAT_ID", "")
    if not re.fullmatch("[1-9][0-9]*", admin) or (owner and (
            owner == admin or not re.fullmatch("[1-9][0-9]*", owner))):
        raise ValueError("Invalid Telegram roles")
    uid = {"owner": owner, "admin": admin, "demo": admin}.get(role)
    if not uid:
        raise PermissionError("Inactive Telegram role")
    return uid


def load_facts():
    return json.loads(FACTS.read_bytes())


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


def checked(text, facts):
    phone = facts["direct_booking"]["display_phone"]
    digits = re.sub(r"\D", "", phone).lstrip("0")
    text = re.sub(r"(?<!\d)(?:\+?40|0)[ .()-]*" + r"[ .()-]*".join(digits) + r"(?!\d)", phone, text.strip())
    if not text or JARGON.search(text) or SECRET.search(text.replace(phone, "")) or PROMISE.search(normalize(text)):
        raise ValueError("Unsafe host text")
    return text


def ask_codex(role, task, context, files=()):
    packet = dict(user=identity(role), role=role, task=task, context=context)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(80)
        conn.connect("/run/codrut-chat.sock")
        # Send one file at a time under the 384 MiB limit, even with two simultaneous albums.
        conn.sendall(json.dumps(packet, ensure_ascii=False).encode()[:-1] + b',"images":[')
        for index, path in enumerate(files):
            conn.sendall(b',"' if index else b'"')
            conn.sendall(base64.b64encode(path.read_bytes()))
            conn.sendall(b'"')
        conn.sendall(b']}\n')
        with conn.makefile("rb") as stream:
            response = json.loads(stream.readline(100_000))
    if response.get("error") == "CreditsExhausted":
        raise CreditsExhausted
    if "result" not in response:
        raise ValueError("Worker rejected request")
    return response["result"]


class Conversation:
    def __init__(self, role):
        self.role = role
        self.history = deque(maxlen=6)

    async def ask(self, task, context, files=()):
        payload = dict(context, history=list(self.history))
        return await asyncio.to_thread(ask_codex, self.role, task, payload, files)

    def remember(self, text, reply, summaries=()):
        self.history.append({"user": text, "assistant": reply, "visual": list(summaries)})

    async def inspect(self, context, names):
        files = [vault.path_for(name, True) for name in names]
        result = await self.ask("vision", context, files)
        images = result["images"]
        if len(images) != len(names) or not images:
            raise ValueError("Incomplete classification")
        for image in images:
            if image["kind"] not in ("photo", "screenshot", "irrelevant"):
                raise ValueError("Unknown image")
            image["summary"] = SECRET.sub("[omis]", image["summary"].strip())[:3000]
            if not image["summary"]:
                raise ValueError("Empty summary")
        return images, result["cover"]
