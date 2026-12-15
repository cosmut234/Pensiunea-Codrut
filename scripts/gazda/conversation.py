"""The same phone conversation runs for the host and for the isolated trial."""
import asyncio
import re
from datetime import date

from . import photos, publishing, ui
from .assistant import checked
from .calendar_ro import DAY, describe, local, next_ping, parse_due, season
from .guard import PERSONAL, fold, suspicious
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
    return state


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

    def send(self, body, markup=None, **options):
        self.messages.append(ui.message(body, markup, **options))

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
                       text=text, mode=state.get("mode", ""), history=state.get("history", []),
                       profile=state.get("profile", []), recent=state.get("recent", []))
        context.update(extra)
        return await asyncio.to_thread(self.app.ai.ask, task, context, tuple(images))

    async def write(self, task, text="", **extra):
        result = await self.ask(task, text, **extra)
        return checked(result["text"], self.facts)

    def remember(self, text, body):
        history = self.state.get("history", [])
        history.append(dict(user=PERSONAL.sub("…", text)[:450], assistant=body[:500]))
        self.state.update(history=history[-6:], expires=self.now+12*3600)

    def remember_idea(self, body):
        self.state["recent"] = (self.state.get("recent", []) + [body[:230]])[-6:]

    async def welcome(self):
        self.state["started"] = True
        self.state.setdefault("next_ping", next_ping(self.now))
        body = await self.write("welcome", hint="Poate trimite direct o poză, un mesaj sau poate vorbi. O singură frază.")
        self.send(body, ui.home())

    async def prompt(self, action):
        self.state.update(mode=action, expires=self.now + 1800)
        self.state.pop("last", None)
        self.state.pop("history", None)
        hint = ""
        if action == "guest":
            hint = "Poate vorbi, scrie sau trimite poza conversației. Invit-o să ascundă numele și numerele."
        if action == "change":
            hint = ("Gazda vede deja valorile din fișă. Întreab-o într-o frază ce schimbăm și de când. "
                    "Poate să îți spună prin voce. Nu enumera reguli sau cifre.")
        body = await self.write(action + "_prompt", hint=hint)
        if action == "change":
            body = publishing.current_terms(self.facts) + "\n\n" + body
        self.answer(body, [("Înapoi", "back")], listen=True)

    async def idea(self, proactive=False):
        if proactive:
            body = await self.write("proactive", hint="O singură întrebare sau provocare ușoară, potrivită orei.")
        else:
            body = await self.write("idea")
        self.remember_idea(body)
        key = token()
        self.state["ideas"][key] = dict(body=body, expires=self.now + 2*DAY)
        self.answer(body, [("Altă idee", "idea"), ("Scrie postarea", "fromidea:" + key)],
                    [("Din pozele mele", "archive")], listen=True)
        if proactive:
            self.state["next_ping"] = next_ping(self.app.clock())

    async def draft(self, kind, text="", *, visual=(), keys=(), previous="", photo=None,
                    group=None, forwarded=False, hint=""):
        if kind == "guest":
            # Never include an older tourist's question in a new private reply.
            extra = dict(history=[], mode="guest", forwarded=forwarded, recent=[])
            hint += " Răspuns politicos pentru turist. Verificarea se face în caiet. Dacă se poate, sub 240 de caractere."
        else:
            extra = dict(history=[])
            hint += " Gazda vorbește firesc la persoana întâi. Pleacă de la un detaliu concret, fără clișee."
        body = await self.write(kind, text, visual=list(visual), previous=previous, hint=hint.strip(), **extra)
        if kind == "guest" and suspicious({"text": text, "visual": visual}):
            self.state.update(mode="", history=[])
            return self.answer(body, listen=True)
        key = token()
        draft = dict(kind=kind, body=body, keys=list(keys), group=group or key,
                     expires=self.now + (2*DAY if kind == "post" else 12*3600))
        self.state["drafts"][key] = draft
        self.state.update(last=key, mode="", history=[])
        self.remember("" if kind == "guest" else text, body)
        if kind == "post":
            self.remember_idea(body)
            self.shown.extend(keys)
        self.send(body, ui.compose_controls(self.scope, key, draft, self.voice), photo=photo)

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
        await self.draft("post", text, visual=[items[i] for i in order], keys=keys,
                         hint="Scrie o singură postare pentru toate cadrele potrivite, fără să le enumeri.")

    def agenda(self, page=0):
        self.messages.append(ui.agenda(self.scope, self.store.agenda(self.scope),
                                       self.state.get("paused", False), page))

    async def reminder(self, result, text):
        try:
            when = parse_due(result["due"], self.app.clock())
            title = checked(result["title"], self.facts)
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
        mode = self.state.get("mode")
        if mode == "guest":
            return await self.draft("guest", text, forwarded=True)
        last = self.state.get("drafts", {}).get(self.state.get("last"))
        # A previous visitor's details cannot inform a new tourist's answer.
        revision = bool(last and re.search(
            r"\b(?:rescrie|reformuleaza|scurteaza|mai (?:scurt\w*|cald\w*|politicos\w*|simpl\w*|natural\w*)|"
            r"alta varianta|textul (?:acesta|anterior)|raspunsul (?:acesta|anterior)|adauga|scoate)\b", fold(text))
            and not re.search(r"\b(?:alt\w* (?:turist\w*|oaspete|client\w*)|intreaba|tocmai mi)\b", fold(text)))
        if last and not revision:
            self.state.pop("history", None)
            self.state.pop("last", None)
        result = await self.ask("route", text, previous=last["body"] if revision else "")
        kind = result["kind"]
        pref = result.get("preference", "").strip()
        if (kind == "answer" and pref and pref in text and len(pref) <= 140 and pref.isprintable()
                and not PERSONAL.search(pref) and not re.search(r"@|https?:|\d{3}|\blei\b", pref, re.I)):
            profile = self.state.get("profile", [])
            self.state["profile"] = [s for s in profile if s != pref][-19:] + [pref]
        if kind == "answer":
            body = checked(result["text"], self.facts)
            self.remember(text, body)
            return self.answer(body, listen=True)
        if kind in ("post", "guest"):
            if revision and last["kind"] == kind:
                return await self.draft(kind, text, previous=last["body"], keys=last["keys"],
                                        group=last["group"])
            return await self.draft(kind, text)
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
        if action in ("list", "idea", "archive", "fromidea"):
            self.state.pop("mode", None)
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
                hint = ("Scurtează textul păstrând sensul, până la 235 de caractere." if action == "short"
                        else "Schimbă perspectiva și începutul, păstrează faptele.")
                return await self.draft(draft["kind"], previous=draft["body"], group=draft["group"],
                                        keys=draft["keys"], hint=hint)
            if action == "posted" and draft["kind"] == "post":
                self.posted = draft["keys"]
                self.state["drafts"] = {k: v for k, v in self.state["drafts"].items()
                                        if v["group"] != draft["group"]}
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
