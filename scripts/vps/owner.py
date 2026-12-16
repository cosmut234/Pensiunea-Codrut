"""A single host experience shared by the real owner and a private admin demo."""
import asyncio
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

if __package__:
    from . import github_sync as github, owner_memory as memory, pensiune_chat as chat, photo_vault as vault
else:
    import github_sync as github
    import owner_memory as memory
    import pensiune_chat as chat
    import photo_vault as vault

RO = ZoneInfo("Europe/Bucharest")
MENU = {"🎰 Dă-mi o postare rapidă": "wheel", "📸 Postare din poză": "photo_prompt",
        "💬 Răspuns WhatsApp": "guest_prompt", "⏰ Mementourile mele": "agenda"}
EXIT = "Înapoi la administrare"
RESET = ("🗑 Discuție nouă", "reset")
ROLL = ("🎲 Altă idee / poză", "wheel")
EXPIRED = "Acest buton a expirat."


def keyboard(demo=False):
    return {"keyboard": [[label] for label in [*MENU, *([EXIT] if demo else [])]],
            "resize_keyboard": True, "is_persistent": True}


def in_window(now):
    local = now.astimezone(RO)
    return (10, 0) <= (local.hour, local.minute) < (18, 30)


def next_ping(now):
    while True:
        stamp = now.timestamp() + 48 * 3600 + secrets.randbelow(24 * 3600 + 1)
        if in_window(datetime.fromtimestamp(stamp, RO)):
            return stamp


def local_due(value, now):
    due = datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=RO)
    if due.timestamp() <= now.timestamp() or due.utcoffset() != due.replace(fold=1).utcoffset():
        raise ValueError("Invalid or ambiguous local time")
    return int(due.timestamp())


def inline(prefix, rows):
    return {"inline_keyboard": [[{"text": label, "callback_data": prefix + ":" + data}
                                 for label, data in row] for row in rows]}


def cleanup(profile, now):
    stamp = now.timestamp()
    for key, draft in list(profile.get("drafts", {}).items()):
        if draft["expires"] <= stamp:
            del profile["drafts"][key]
    if profile.get("pending", {}).get("expires", 0) <= stamp:
        profile.pop("pending", None)
    if "visuals" in profile:
        profile["visuals"] = [v for v in profile["visuals"] if v["expires"] > stamp]
    if "photos" in profile:
        profile["photos"] = [v for v in profile["photos"]
                             if datetime.fromisoformat(v["date_added"]).timestamp() + vault.TTL > stamp]


def clear_session(profile, discard_demo=False):
    protected = set() if discard_demo else {p["file_path"] for p in profile.get("photos", [])}
    for visual in profile.pop("visuals", []):
        for name in visual["names"]:
            path = vault.path_for(name, True)
            if str(path) not in protected:
                path.unlink(missing_ok=True)
    for key in ("drafts", "pending", "last_photo"):
        profile.pop(key, None)


class Engine:
    def __init__(self, role, profile, conversation, now):
        self.role, self.state, self.ai, self.now = role, profile, conversation, now
        self.demo = profile if role == "demo" else None
        self.host = role != "admin"
        self.vault = vault.Vault(self.demo) if self.host else None
        self.facts = profile.get("trial_facts") if self.demo is not None else None
        self.facts = self.facts or chat.load_facts()
        self.preferences = memory.profile(self.demo) if self.host else {}
        if self.host:
            memory.progress(self.preferences, now.date())
        cleanup(profile, now)

    def reply(self, text, *rows, photo=None):
        if self.host:
            text = chat.checked(text, self.facts)
        result = dict(text=text, reply_markup=inline(self.role, [*rows, [RESET]]))
        if photo:
            result["photo"] = self.vault.path(photo)
        return result

    def context(self, text):
        return dict(message=text, facts=self.facts, profile=self.preferences,
                    local_time=self.now.isoformat(timespec="seconds"), season=vault.season(self.now))

    def agenda(self, page=0):
        tasks = sorted(self.state.get("tasks", []), key=lambda t: t.get("due") or float("inf"))
        page = min(page, max(0, (len(tasks) - 1) // 6))
        rows, lines = [], ["⏰ Mementourile mele" if tasks else "Nu ai mementouri active."]
        for i, t in enumerate(tasks[page*6:page*6+6], 1):
            stamp = datetime.fromtimestamp(t["due"], RO).strftime("%d.%m.%Y la %H:%M") if t.get("due") else ""
            lines.append(f"{i}. {stamp} · {t['title']}")
            rows.append([(f"Anulează {i}", f"cancel:{t['id']}")])
        nav = []
        if page:
            nav.append(("Înapoi", f"page:{page-1}"))
        if (page + 1) * 6 < len(tasks):
            nav.append(("Mai departe", f"page:{page+1}"))
        return self.reply("\n\n".join(lines), *rows, *([nav] if nav else []))

    def reminder(self, result):
        try:
            due = local_due(result["due"], self.now)
        except ValueError:
            return self.reply("Mementoul nu a fost salvat. Verifică data și ora.")
        title = chat.checked(result["title"], self.facts)
        if len(title) > 350:
            raise ValueError("Long reminder")
        key = secrets.token_hex(6)
        answer = self.reply(f"⏰ {datetime.fromtimestamp(due, RO):%d.%m.%Y la %H:%M} · {title}",
                            [("Anulează mementoul", "cancel:" + key)])
        self.state.setdefault("tasks", []).append(dict(id=key, title=title, due=due))
        return answer

    def change(self, result, text):
        changes = {item["field"]: item["value"] for item in result["changes"]}
        pending, summary = github.proposal(self.facts, changes, text)
        day = result["effective_date"]
        if day and day != str(self.now.date()):
            pending["scheduled"] = local_due(day + "T00:00", self.now)
            summary += "\nÎncepând cu " + datetime.fromtimestamp(pending["scheduled"], RO).strftime("%d.%m.%Y")
        pending["expires"] = self.now.timestamp() + 600
        key = pending["nonce"]
        answer = self.reply("Verifică schimbarea pe site\n\n" + summary,
                            [("✅ Salvează modificarea", "save:" + key)], [("Renunță", "drop:" + key)])
        self.state["pending"] = pending
        return answer

    async def confirm(self, pending):
        if "scheduled" in pending:
            if self.state.get("scheduled"):
                return self.reply("Mai există o schimbare programată.")
            self.state["scheduled"] = pending
            message = "Modificare programată."
        else:
            if self.demo is not None:
                self.state["trial_facts"] = pending["facts"]
            else:
                await asyncio.to_thread(github.sync_facts, chat.FACTS, pending)
            message = "Modificare salvată."
        self.state.pop("pending", None)
        return self.reply(("Probă. " if self.demo is not None else "") + message)

    def draft(self, body, kind, *, names=(), cover=0, photo=None, wheel=False, group=None):
        if not body.strip() or len(body) > 1000:
            raise ValueError("Invalid draft")
        key = secrets.token_hex(8)
        rows = [[ROLL]] if wheel else []
        rows.extend([[("✂️ Mai scurt", "short:" + key), ("🔄 Altă variantă", "again:" + key)],
                     [("📋 Text curat (Copy)", "copy:" + key)], [("✅ Am postat!", "posted:" + key)]])
        text = (f"Copertă · fotografia {cover}\n\n" if cover else "") + body
        reply = self.reply(text, *rows, photo=photo)
        drafts = self.state.setdefault("drafts", {})
        drafts[key] = dict(body=body, kind=kind, names=list(names), group=group or key,
                           wheel=wheel, expires=self.now.timestamp() + 48 * 3600)
        while len(drafts) > 24:
            del drafts[next(iter(drafts))]
        return reply

    async def compose(self, task, context, *, names=(), cover=0, wheel=False, photo=None, group=None):
        for attempt in range(2):
            result = await self.ai.ask(task, context)
            kind = result["kind"]
            body = result.get("copy_text", "").strip()
            try:
                if kind in ("post", "guest") and body and task in ("post", "guest", "offer", "proactive"):
                    if (kind == "post") != (task in ("post", "proactive")) or (task == "proactive" and not photo):
                        raise ValueError("Wrong draft type")
                    body = chat.checked(body, self.facts)
                    if self.host:
                        return self.draft(body, kind, names=names, cover=cover, wheel=wheel, photo=photo, group=group)
                    return self.reply(body)
                if (task == "post" or (task == "proactive" and kind not in ("challenge", "checkin"))
                        or (task in ("guest", "offer") and kind not in ("spam", "answer"))
                        or (task == "challenge" and kind != "challenge")):
                    raise ValueError("Missing deliverable")
                return self.reply(result["answer"], *([[ROLL]] if wheel else []))
            except ValueError:
                if attempt:
                    raise
                context = dict(context, correction="Refă rezultatul acum conform regulilor, fără promisiuni sau jargon.")

    async def photos(self, context, names, ids):
        images, cover = await self.ai.inspect(context, names)
        summaries = [i["summary"] for i in images]
        self.state.setdefault("visuals", []).append(dict(names=names, ids=ids, summaries=summaries,
                                                          expires=self.now.timestamp() + vault.TTL))
        eligible = [n for n, i in enumerate(images, 1) if i["kind"] == "photo" and i["safe"] is True]
        screenshots = [i["summary"] for i in images if i["kind"] == "screenshot"]
        if not self.host:
            return await self.compose("detail", dict(context, visual=summaries))
        if eligible:
            selected = [self.vault.store(names[n-1], images[n-1], self.now) for n in eligible]
            if len(names) > 1:
                cover = cover if cover in eligible else eligible[0]
            else:
                cover = 0
            return await self.compose("post", dict(context, visual=[summaries[n-1] for n in eligible],
                                                   cover=cover), names=selected, cover=cover)
        if screenshots:
            return await self.compose("guest", dict(context, conversation=screenshots))
        return await self.compose("detail", dict(context, visual=summaries, irrelevant=True))

    async def text(self, context, forwarded=False, quoted=None):
        visuals = self.state.get("visuals", [])
        visual = next((v for v in reversed(visuals) if quoted in v["ids"]), None) if quoted else None
        if not quoted and visuals:
            visual = visuals[-1]
        if visual:
            context["visual"] = visual["summaries"]
        if forwarded and self.host:
            return await self.compose("guest", context)
        result = await self.ai.ask("route", dict(context, editable_fields=github.FIELDS))
        kind = result["kind"]
        text = context["message"]
        if kind == "answer":
            answer = self.reply(result["answer"])
            if self.host and memory.learn(self.preferences, result.get("preference", {}), text):
                memory.persist(self.preferences, self.demo)
            return answer
        if kind == "reminder":
            return self.reminder(result)
        if kind == "change":
            return self.change(result, text)
        if kind == "detail":
            if not visual:
                return await self.compose("photo_prompt", context)
            indices = list(range(len(visual["names"])))
            if quoted in visual["ids"]:
                indices = [visual["ids"].index(quoted)]
            images, _ = await self.ai.inspect(context, [visual["names"][n] for n in indices])
            for n, image in zip(indices, images):
                visual["summaries"][n] = image["summary"]
            context["visual"] = visual["summaries"]
        if kind not in ("post", "guest", "offer", "detail"):
            raise ValueError("Invalid intent")
        return await self.compose(kind, context)

    async def turn(self, text="", *, names=(), ids=(), forwarded=False, quoted=None, report="", event=None):
        text = chat.SECRET.sub("[omis]", text.strip())
        context = self.context(text)
        if not self.host:
            context["report"] = report[:12000]
        if self.host and not forwarded and not names:
            event = event or MENU.get(text)
        if names:
            reply = await self.photos(context, names, ids)
        elif event == "agenda":
            return self.agenda()
        elif event in ("wheel", "proactive"):
            photo, description = self.vault.choose(self.now, self.state.get("last_photo"))
            task = "proactive" if event == "proactive" else ("post" if photo else "challenge")
            reply = await self.compose(task, dict(context, archive_photo=description), wheel=event == "wheel",
                                       names=[photo] if photo else [], photo=photo)
            if reply.get("photo"):
                self.state["last_photo"] = photo
        elif event:
            reply = await self.compose(event, context)
        else:
            reply = await self.text(context, forwarded, quoted)
        self.ai.remember(text or event or "", reply["text"], self.state["visuals"][-1]["summaries"] if names else ())
        return reply

    async def click(self, data):
        action, _, key = data.partition(":")
        if action == "wheel" and self.host:
            return await self.turn(event="wheel")
        if action == "page" and key.isdecimal():
            return self.agenda(int(key))
        if action == "cancel":
            self.state["tasks"] = [t for t in self.state.get("tasks", []) if str(t["id"]) != key]
            return self.agenda()
        pending = self.state.get("pending")
        if pending and pending["nonce"] == key:
            if action == "drop":
                del self.state["pending"]
                return self.reply("Modificare anulată.")
            if action == "save":
                return await self.confirm(pending)
        draft = self.state.get("drafts", {}).get(key)
        if not self.host or not draft:
            return self.reply(EXPIRED)
        body = chat.checked(draft["body"], self.facts)
        if action == "copy":
            return {"text": body}
        if action in ("short", "again"):
            request = "Scurtează textul." if action == "short" else "Scrie o altă variantă."
            reply = await self.compose(draft["kind"], dict(self.context(request), draft=body),
                                       names=draft["names"], wheel=draft["wheel"], group=draft["group"])
            self.ai.remember(request, reply["text"])
            return reply
        if action == "posted":
            self.vault.mark(draft["names"], self.now)
            memory.progress(self.preferences, self.now.date(), confirmed=True)
            memory.persist(self.preferences, self.demo)
            self.state["drafts"] = {k: d for k, d in self.state["drafts"].items() if d["group"] != draft["group"]}
            return self.reply(f"✅ Postări săptămâna aceasta · {self.preferences['weekly_posts_count']}\n"
                              f"Săptămâni consecutive · {self.preferences['streak_weeks']}")
        return self.reply(EXPIRED)
