"""The same phone conversation runs for the host and for the isolated trial."""
import asyncio
import re
import unicodedata
from datetime import date

from . import photos, publishing, ui
from .assistant import checked
from .calendar_ro import DAY, describe, local, next_ping, parse_due, season
from .guard import PERSONAL, redact, reported, suspicious
from .changes import delta, scheduled
from .store import token


def trim(state, now):
    if state.get("expires", 0) <= now:
        for key in ("history", "mode", "last", "context"):
            state.pop(key, None)
    if state.get("pending", {}).get("expires", 0) <= now:
        state.pop("pending", None)
    for name in ("drafts", "listen", "ideas"):
        current = [(k, v) for k, v in state.get(name, {}).items() if v["expires"] > now]
        state[name] = dict(current[-12:])
    if "last" in state and state["last"] not in state["drafts"]:
        state.pop("last")
        state.pop("history", None)
    if state["drafts"].get(state.get("last"), {}).get("kind") == "guest":
        # Older versions included the last private answer in general history.
        state.pop("history", None)
    return state


def telegram_parts(body, limit=4096):
    """Split at a natural boundary when possible, preserving all whitespace and emoji."""
    while len(body.encode("utf-16-le")) > 2 * limit:
        # Never cut a surrogate pair, a combining sequence or a joined emoji in half.
        prefix = body.encode("utf-16-le")[:2 * limit].decode("utf-16-le", errors="ignore")
        end = len(prefix)
        boundary = max(prefix.rfind("\n"), prefix.rfind(" "))
        if boundary > end // 2:
            end = boundary + 1
        else:
            while end > 0 and (body[end - 1] == "\u200d" or body[end] in "\u200d\ufe0f"
                               or "\U0001f3fb" <= body[end] <= "\U0001f3ff"
                               or unicodedata.combining(body[end])):
                end -= 1
            end = end or len(prefix)
        yield body[:end]
        body = body[end:]
    yield body


class Conversation:
    """One serialized turn. No writes during inference except safe image ingestion.

    The caller commits save(), outgoing messages and the input receipt in one transaction.
    """
    def __init__(self, app, scope):
        self.app, self.scope, self.store = app, scope, app.store
        self.now = app.clock()
        self.sent_at = self.now
        self.key = "conversation:" + scope
        self.state = trim(self.store.get(self.key, {}), self.now)
        self.facts = app.facts(scope)
        self.messages = []
        self.new_jobs = []
        self.cancel = None
        self.posted = []
        self.shown = []
        self.voice = app.telegram.can_speak()

    def save(self):
        if self.cancel:
            job = self.store.by_id(self.cancel)
            if job and job.scope == self.scope and job.kind in ("scheduled", "remind"):
                self.store.done(job)
        for job in self.new_jobs:
            self.store.enqueue(*job)
        self.store.mark(self.scope, self.shown, self.now)
        self.store.mark(self.scope, self.posted, self.now, posted=True)
        self.store.set(self.key, trim(self.state, self.app.clock()))

    def send(self, body, markup=None, *, photo=None, voice=False):
        if photo and len(body.encode("utf-16-le")) <= 2 * 1024:
            self.messages.append(ui.message(body, markup, photo=photo))
            return
        if photo:
            self.messages.append(ui.message("", photo=photo))
        parts = list(telegram_parts(body))
        for i, part in enumerate(parts):
            self.messages.append(ui.message(part, markup if i == len(parts)-1 else None, voice=voice))

    def buttons(self, *rows):
        return ui.inline(self.scope, *rows)

    def answer(self, body, *rows, listen=False):
        rows = list(rows)
        if listen and self.voice:
            key = token()
            self.state["listen"][key] = dict(body=body, expires=self.now + DAY)
            rows.append([("🔊 Ascultă", "listen:" + key)])
        self.send(body, self.buttons(*rows))

    async def ask(self, task, text="", *, images=(), **extra):
        state = self.state
        context = dict(now=local(self.sent_at).isoformat(timespec="seconds"), facts=self.facts,
                       text=text, mode=state.get("mode", ""), history=[],
                       profile=[] if task in ("guest", "vision") else state.get("profile", []),
                       recent=state.get("recent", []) if task in ("idea", "proactive") else [])
        context.update(extra)
        return await asyncio.to_thread(self.app.ai.ask, task, context, tuple(images))

    async def write(self, task, text="", **extra):
        result = await self.ask(task, text, **extra)
        return checked(result["text"], self.facts, task=task, context=dict(text=text, **extra))

    def clear_topic(self):
        for field in ("last", "history", "mode", "context"):
            self.state.pop(field, None)

    def remember(self, text, body):
        exchange = dict(user=redact(text)[:500], assistant=redact(body)[:500])
        self.state.update(history=(self.state.get("history", []) + [exchange])[-6:], expires=self.now+12*3600)

    def remember_idea(self, body):
        self.state["recent"] = (self.state.get("recent", []) + [body[:230]])[-6:]

    async def welcome(self):
        self.clear_topic()
        self.state["started"] = True
        self.state.setdefault("next_ping", next_ping(self.now))
        body = await self.write("welcome")
        self.send(body, ui.home())

    async def prompt(self, action):
        self.clear_topic()
        self.state.update(mode=action, expires=self.now + 1800)
        hint = ""
        if action == "guest":
            hint = "Poate vorbi, scrie sau trimite poza conversației. Invit-o să ascundă numele și numerele."
        if action == "change":
            hint = "Gazda vede deja valorile din fișă și poate răspunde prin voce."
        body = await self.write(action + "_prompt", hint=hint)
        if action == "change":
            body = publishing.current_terms(self.facts) + "\n\n" + body
        self.answer(body, [("Înapoi", "back")], listen=True)

    async def idea(self, proactive=False):
        body = await self.write("proactive" if proactive else "idea")
        self.remember_idea(body)
        key = token()
        self.state["ideas"][key] = dict(body=body, expires=self.now + 2*DAY)
        self.answer(body, [("Altă idee", "idea"), ("Scrie postarea", "fromidea:" + key)],
                    [("Din pozele mele", "archive")], listen=True)
        if proactive:
            self.state["next_ping"] = next_ping(self.app.clock())

    async def draft(self, kind, text="", *, visual=(), keys=(), previous="", photo=None,
                    group=None, forwarded=False, hint="", history=()):
        self.clear_topic()
        history = list(history) if kind == "post" else []
        body = await self.write(kind, text, visual=list(visual), previous=previous, hint=hint,
                                history=history, mode=kind, forwarded=forwarded)
        if kind == "guest" and suspicious({"text": text, "visual": visual}):
            return self.answer(body, listen=True)
        key = token()
        draft = dict(kind=kind, body=body, keys=list(keys), group=group or key,
                     expires=self.now + (2*DAY if kind == "post" else 12*3600))
        self.state["drafts"][key] = draft
        self.state.update(last=key, expires=self.now + 12*3600)
        if kind == "post":
            self.state["history"] = history
            self.remember(text or hint, body)
            draft["history"] = self.state["history"]
            self.remember_idea(body)
            self.shown.extend(keys)
        self.send(body, ui.compose_controls(self.scope, key, draft, self.voice), photo=photo)

    async def revise(self, draft, text="", hint=""):
        visual, history = [], []
        if draft["kind"] == "post":
            visual = self.store.photo_context(self.scope, draft["keys"])
            active = self.state["drafts"].get(self.state.get("last"))
            history = (self.state if active is draft else draft).get("history", [])
        return await self.draft(draft["kind"], text, previous=draft["body"], group=draft["group"],
                                keys=draft["keys"], visual=visual, history=history, hint=hint)

    async def archive(self, text=""):
        key, meta = self.store.choose(self.scope, season(self.now), self.now, self.state.get("last_photo"))
        if not key:
            body = await self.write("empty", hint="Încă nu avem fotografii în album. Propune-i o poză ușor de făcut.")
            self.answer(body, [("Am o poză", "photo"), ("Vreau o idee", "idea")], listen=True)
            return
        self.state["last_photo"] = key
        await self.draft("post", text, visual=[meta], keys=[key], photo=key,
                         hint="Poza este din album. Evită indicații despre vremea sau momentul de acum.")

    async def receive_photos(self, parts, text, guest):
        self.clear_topic()
        try:
            if len(parts) > 10 or not all(p.get("image") for p in parts):
                raise ValueError("Invalid album")
            raw = []
            for part in parts:
                image = await asyncio.to_thread(self.app.telegram.image, part["image"])
                raw.append(await asyncio.to_thread(photos.normalize, image))
        except ValueError:
            return self.answer(ui.UNREADABLE)
        assessment = await self.ask("vision", images=raw)
        items = assessment["images"]
        if len(items) != len(raw):
            raise ValueError("Incomplete album")
        shots = [m for m in items if m["kind"] == "screenshot"]
        if shots or guest:
            if shots:
                # A mixed album belongs to the private exchange, never to the vault.
                return await self.draft("guest", text, visual=shots, forwarded=True,
                                        hint="Citește capturile în ordinea primită. Răspunde numai la ce mai întreabă omul.")
            return await self.prompt("guest")
        good = [i for i, meta in enumerate(items) if photos.safe(meta)]
        if not good:
            body = await self.write("clarify", hint="Poza nu e potrivită pentru o postare publică. Cere una fără oameni sau date personale.")
            return self.answer(body, [("Altă poză", "photo"), ("Din album", "archive")], listen=True)
        cover = assessment["cover"] if assessment["cover"] in good else good[0]
        order = [cover] + [i for i in good if i != cover]
        with self.store.atomic():
            keys = [self.store.archive(self.scope, raw[i], items[i], self.now) for i in order]
        self.state["last_photo"] = keys[0]
        if len(items) > 1:
            self.send(f"📷 Pentru început aș alege poza {cover+1}. Am păstrat {len(set(keys))} din {len(items)} în album.")
        await self.draft("post", text, visual=[items[i] for i in order], keys=keys)

    def agenda(self, page=0):
        self.messages.append(ui.agenda(self.scope, self.store.agenda(self.scope),
                                       self.state.get("paused", False), page))

    async def reminder(self, result, text):
        try:
            when = parse_due(result["due"], self.app.clock())
            title = checked(result["title"], self.facts, task="reminder")
            if len(title) > 250 or "\n" in title:
                raise ValueError("Invalid reminder")
        except (ValueError, KeyError, TypeError):
            body = await self.write("clarify", text, hint="Ora e neclară, trecută sau nu există la schimbarea orei. Cere ziua și ora.")
            self.remember(text, body)
            return self.answer(body, listen=True)
        key = token()
        for other in self.store.agenda(self.scope):
            if other.kind == "remind" and other.due == when and other.data["title"].casefold() == title.casefold():
                key = other.name
                break
        else:
            self.new_jobs.append(("clock", self.scope, "remind", {"title": title}, when, key))
        self.state["mode"] = ""
        self.answer(f"⏰ {describe(when)}\n{title}", [("Renunță", "cancel:" + key), ("Vezi lista", "list")],
                    listen=True)

    async def change(self, result, text):
        try:
            pending, summary = publishing.prepare(self.facts, result["changes"], text)
            day = result.get("effective_date")
            when = 0
            if day and date.fromisoformat(day) != local(self.now).date():
                when = parse_due(day + "T00:00", self.now)
        except (ValueError, TypeError, KeyError, publishing.Conflict):
            body = await self.write("clarify", text, hint="Nu se poate stabili precis schimbarea. Cere valoarea și regula exactă.")
            self.remember(text, body)
            return self.answer(body, listen=True)
        if when:
            summary += "\nDin " + describe(when)
        self.state.update(mode="", pending=dict(pending=pending, title=summary, when=when,
                                               delta=delta(self.facts, pending["facts"]),
                                               expires=self.app.clock() + 600))
        key = pending["nonce"]
        self.answer("Schimbăm pe site?\n\n" + summary,
                    [("Da, schimbă pe site", "save:" + key)], [("Renunță", "drop:" + key)], listen=True)

    def confirm(self, action, key):
        current = self.state.get("pending")
        if (not current or current["expires"] <= self.app.clock()
                or current["pending"]["nonce"] != key):
            return self.answer(ui.EXPIRED)
        self.state.pop("pending")
        if action == "drop":
            return self.answer(ui.CANCELLED)
        try:
            current["pending"] = scheduled(self.app.facts(self.scope), current)
        except publishing.Conflict:
            return self.answer("Între timp s-au schimbat datele. Verifică din nou ce vrei să modifici.")
        when = current["when"]
        self.new_jobs.append(("publish", self.scope, "scheduled" if when else "publish",
                              current, when, key))
        if when:
            self.answer("Am programat schimbarea.\n" + current["title"],
                        [("Anulează schimbarea", "cancel:" + key)])
        else:
            self.answer("Verific schimbarea pe site. Îți scriu când e gata.")

    async def route(self, text):
        if self.state.get("mode") == "guest":
            return await self.draft("guest", text, forwarded=True)
        last = self.state["drafts"].get(self.state.get("last"))
        private = reported(text)
        context = dict(history=[] if private else self.state.get("history", []))
        if last and not private:
            if last["kind"] == "post":
                context.update(previous=last["body"], visual=self.store.photo_context(self.scope, last["keys"]))
            else:
                # The router may choose an explicit edit without ever reading a visitor's reply.
                context.update(mode="guest_draft", history=[])
        result = await self.ask("route", text, **context)
        kind = result["kind"]
        pref = result.get("preference", "").strip()
        if (kind in ("answer", "new_topic") and not private and pref and pref in text
                and len(pref) <= 140 and pref.isprintable()
                and not PERSONAL.search(pref) and not re.search(r"@|https?:|\d{3}|\blei\b", pref, re.I)):
            profile = self.state.get("profile", [])
            self.state["profile"] = [s for s in profile if s != pref][-19:] + [pref]
        if kind in ("answer", "new_topic"):
            body = checked(result["text"], self.facts, task="answer")
            if private or kind == "new_topic" or (last and last["kind"] == "guest"):
                self.clear_topic()
            if not private:
                self.remember(text, body)
                if last and self.state.get("last"):
                    last["history"] = self.state["history"]
            return self.answer(body, listen=True)
        if kind == "guest":
            return await self.draft("guest", text)
        if not private and last and ((kind == "post" and last["kind"] == "post")
                                    or (kind == "revise_guest" and last["kind"] == "guest")):
            return await self.revise(last, text)
        self.clear_topic()
        if kind in ("post", "new_post") and not private:
            return await self.draft("post", text)
        if kind == "reminder":
            return await self.reminder(result, text)
        if kind == "change":
            return await self.change(result, text)
        if kind == "archive":
            return await self.archive(text)
        if kind in ("pause", "resume", "list", "cancel", "idea"):
            return await self.click("back" if kind == "cancel" else kind)
        raise ValueError("Unknown intent")

    async def click(self, data):
        action, _, key = data.partition(":")
        if action in ("list", "idea", "archive", "fromidea", "pause", "resume"):
            self.clear_topic()
        if action in ("photo", "guest", "change", "reminder"):
            return await self.prompt(action)
        if action == "archive":
            return await self.archive()
        if action == "idea":
            return await self.idea()
        if action == "fromidea" and key in self.state["ideas"]:
            return await self.draft("post", self.state["ideas"][key]["body"])
        if action == "list" or (action == "page" and key.isdecimal()):
            return self.agenda(int(key or 0) if action == "page" else 0)
        if action == "cancel":
            item = self.store.by_id(key)
            if item and item.scope == self.scope and item.kind in ("remind", "scheduled"):
                self.cancel = key
                return self.answer("Am scos din listă.\n" + item.data["title"], [("Vezi lista", "list")])
            return self.answer(ui.EXPIRED)
        if action in ("save", "drop"):
            return self.confirm(action, key)
        if action in ("pause", "resume"):
            self.state.update(paused=action == "pause", next_ping=next_ping(self.now))
            if action == "pause":
                return self.answer("Am oprit ideile din când în când. Mementourile rămân active.",
                                   [("Reia ideile", "resume")])
            return self.answer("Îți voi mai scrie peste două sau trei zile, în timpul zilei.",
                               [("Pauză de la idei", "pause")])
        if action in ("back", "reset"):
            for name in ("mode", "history", "last", "pending", "context"):
                self.state.pop(name, None)
            if action == "reset":
                self.state.update(drafts={}, listen={}, ideas={})
            return self.send(ui.CANCELLED if action == "back" else "Începem o discuție nouă.", ui.home())
        if action == "listen":
            item = self.state["listen"].get(key) or self.state["drafts"].get(key)
            if item and self.voice:
                return self.send(item["body"], voice=True)
            return self.answer(ui.EXPIRED)
        draft = self.state["drafts"].get(key)
        if draft:
            if action == "plain":
                return self.send(draft["body"])
            if action in ("short", "again"):
                hint = "Mai scurt, te rog." if action == "short" else "Scrie o altă variantă."
                return await self.revise(draft, hint=hint)
            if action == "posted" and draft["kind"] == "post":
                self.posted = draft["keys"]
                self.state["drafts"] = {k: v for k, v in self.state["drafts"].items()
                                        if v["group"] != draft["group"]}
                if self.state.get("last") not in self.state["drafts"]:
                    self.clear_topic()
                self.state["posts"] = self.state.get("posts", 0) + 1
                return self.answer("Am notat că ai postat. 🌿")
        self.answer(ui.EXPIRED)

    async def run(self, data):
        self.sent_at = data.get("sent_at", self.now)
        if data.get("event") == "welcome":
            return await self.welcome()
        if data.get("event") == "proactive":
            return await self.idea(proactive=True)
        if "callback" in data:
            return await self.click(data["callback"])
        parts = data["parts"]
        forwarded = any(p.get("forwarded") for p in parts)
        text = " ".join(p["text"] for p in parts if p["text"]).strip()
        plain = len(parts) == 1 and not any(k in parts[0] for k in ("image", "invalid", "voice"))
        if any(p.get("unsupported") for p in parts):
            return self.answer(await self.write("help"), [("Înapoi", "back")], listen=True)
        private = forwarded or data.get("private") or self.state.get("mode") == "guest"
        if not private and plain and (text.startswith("/") or not text):
            return await self.welcome()
        if not self.state.get("started"):
            self.state.update(started=True, next_ping=next_ping(self.now))
            self.send("Pensiunea Codruț", ui.home())
        if any(p.get("invalid") for p in parts):
            return self.answer(ui.UNREADABLE)
        if any(p.get("image") for p in parts):
            return await self.receive_photos(parts, text, private)
        if parts[0].get("voice"):
            text = (await asyncio.to_thread(self.app.telegram.transcribe, parts[0]["voice"])).strip()
            if not text:
                return self.answer(ui.INAUDIBLE)
        if plain and not forwarded and text in ui.MENU:
            return await self.click(ui.MENU[text])
        if private:
            return await self.draft("guest", text, forwarded=True)
        await self.route(text)
