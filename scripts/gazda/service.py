"""Application boundary. Telegram, AI, publication and time are injectable ports."""
import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path

from . import admin, effects, intake, reports, ui
from .assistant import AssistantError
from .calendar_ro import daytime, next_daytime, next_ping
from .conversation import Conversation, trim
from .store import token
from .telegram import TelegramError

LANES = ("in:admin", "in:owner", "clock", "publish", "seo", "out:admin", "out:demo", "out:owner")


def diagnostic(action, error):
    # Exception strings from HTTP libraries may contain credentials, paths or private content.
    logging.warning("%s: %s (%s)", action, type(error).__name__, getattr(error, "code", 0))


class Application:
    def __init__(self, store, telegram, ai, publisher, *, admin_id, owner_id=None, facts, inbox,
                 seeds=(), clock=time.time, start_analysis=reports.start_analysis):
        self.store, self.telegram, self.ai, self.publisher = store, telegram, ai, publisher
        self.facts_path, self.inbox = Path(facts), Path(inbox)
        self.clock, self.admin, self.seeds = clock, admin_id, seeds
        self.start_analysis = start_analysis
        self.sent_at = {}
        self.next_maintenance = 0
        self.next_reports = 0
        if type(admin_id) is not int or admin_id <= 0 or (
                owner_id is not None and (type(owner_id) is not int or owner_id <= 0 or owner_id == admin_id)):
            raise ValueError("Invalid roles")
        with store.atomic():
            if store.get("admin", admin_id) != admin_id or self.owner == admin_id:
                raise ValueError("An explicit migration is required to change the administrator")
            store.set("admin", admin_id)
            if owner_id:
                if self.owner and self.owner != owner_id:
                    raise ValueError("Existing owner data must not be reassigned")
                store.set("owner", owner_id)
            if not store.get("seeded"):
                self.seed("owner")
                store.set("seeded", bool(seeds))

    @property
    def owner(self):
        return self.store.get("owner")

    def scope(self, user):
        return (self.store.get("demo") or "admin") if user == "admin" else "owner"

    def facts(self, scope):
        if scope.startswith("demo-"):
            value = self.store.get("facts:" + scope)
            if not value:
                raise ValueError("Inactive trial")
            return value
        return json.loads(self.facts_path.read_bytes())

    def seed(self, scope):
        for raw, meta in self.seeds:
            self.store.archive(scope, raw, meta, self.clock())

    def out(self, scope, message):
        lane = "demo" if scope.startswith("demo-") else scope
        self.store.enqueue("out:" + lane, scope, "send", message)

    def receive(self, update):
        return intake.receive(self, update)

    def maintain(self):
        now = self.clock()
        store = self.store
        if now >= self.next_maintenance:
            self.next_maintenance = now + 300
            with store.atomic():
                for scope in ("owner", store.get("demo")):
                    if not scope:
                        continue
                    key = "conversation:" + scope
                    state = store.get(key)
                    if state:
                        store.set(key, trim(state, now))
                if store.get("invitation", {}).get("expires", 0) <= now:
                    store.set("invitation", None)
                for key, raw in list(store.db.execute("SELECT key,value FROM state WHERE key LIKE 'retry:%'")):
                    if json.loads(raw)["expires"] <= now:
                        store.set(key, None)
        if now >= self.next_reports:
            self.next_reports = now + 30
            admin.check_reports(self, now)
        if self.owner and store.get("active:owner") and daytime(now):
            state = store.get("conversation:owner", {})
            due = store.get("ping") or state.get("next_ping")
            if (due and due <= now and not state.get("paused") and not state.get("pending")
                    and not store.jobs("WHERE lane IN ('in:owner','out:owner') LIMIT 1")):
                store.enqueue("in:owner", "owner", "turn", {"event": "proactive"}, name="ping")

    async def turn(self, job):
        store = self.store
        user = job.lane.split(":")[1]
        scope = self.scope(user)
        data = job.data
        if data.get("bound", scope) != scope:
            store.done(job)
            return
        if user == "admin" and await admin.handle(self, job):
            return
        if data.get("callback", "").startswith("retry:"):
            key = data["callback"]
            old = store.get(key, {})
            with store.atomic():
                if old.get("scope") == scope and old["expires"] > self.clock():
                    store.enqueue(job.lane, scope, "turn", old["data"])
                    store.set(key, None)
                else:
                    self.out(scope, ui.message(ui.EXPIRED))
                store.done(job)
            return
        proactive = scope == "owner" and data.get("event") == "proactive"
        if proactive and not daytime(self.clock()):
            with store.atomic():
                store.set("ping", next_daytime(self.clock()))
                store.done(job)
            return
        conversation = Conversation(self, scope)
        # A previous queued turn may have selected the private reply flow
        # after receipt. Keep this boundary through outages and manual retries.
        if data.get("parts") and conversation.state.get("mode") == "guest":
            data["private"] = True
        if job.name.startswith("album:"):
            data["frozen"] = True
        if data.get("private") or data.get("frozen"):
            store.reschedule(job, data, job.due)
        initial_pause = conversation.state.get("paused")
        await conversation.run(data)
        with store.atomic():
            if proactive and (not daytime(self.clock()) or store.jobs(
                    "WHERE lane='in:owner' AND name!=? LIMIT 1", (job.name,))):
                store.set("ping", next_daytime(self.clock() + 1800))
                store.done(job)
                return
            conversation.save()
            if scope == "owner" and initial_pause != conversation.state.get("paused"):
                store.set("ping", conversation.state.get("next_ping"))
            for msg in conversation.messages:
                if proactive:
                    msg["proactive"] = True
                self.out(scope, msg)
            store.done(job)

    def failed(self, job, error):
        store = self.store
        now = self.clock()
        diagnostic(job.kind, error)
        retry = max(getattr(error, "retry_after", 0), min(600, 3 * 2 ** min(job.attempts, 8)))
        transient = not getattr(error, "permanent", False) and isinstance(
            error, (OSError, TimeoutError, AssistantError, TelegramError))
        if not store.by_id(job.name):
            return
        if job.name == "ping":
            store.done(job)
            store.set("ping", next_daytime(now + 3600))
            self.alert_ai(error)
            return
        if job.kind == "send":
            if transient and (job.attempts < 8 or getattr(error, "retry_after", 0)):
                store.retry(job, now + retry)
                return
            if (job.data.get("photo") or job.data.get("voice") or job.data.get("markup")) and (
                    isinstance(error, ValueError) or getattr(error, "code", 0) == 400 or job.data.get("voice")):
                # A client rejecting rich media should still get the text in order.
                store.reschedule(job, ui.message(job.data["text"], proactive=bool(job.data.get("proactive"))), now)
                return
            if getattr(error, "code", 0) == 403:
                user = "owner" if job.scope == "owner" else "admin"
                store.set("active:" + user, False)
                store.set("blocked:" + user, job.name)
            elif getattr(error, "permanent", False) or isinstance(error, ValueError):
                # Telegram has rejected this payload permanently. Do not head-of-line
                # block reminders and future replies behind an invalid message.
                store.set("last_delivery_error:" + job.lane, {"time": now, "code": getattr(error, "code", 0)})
                if job.scope == "owner":
                    self.out("admin", ui.message("Telegram a refuzat un mesaj pentru gazdă. Verifică livrarea."))
                store.done(job)
                return
            if job.scope == "owner" and job.attempts == 8:
                self.out("admin", ui.message("Un mesaj pentru gazdă nu a putut fi livrat. Va fi reîncercat."))
            store.retry(job, now + 1800)
            return
        if job.kind == "turn":
            scope = self.scope(job.lane.split(":")[1])
            credit = getattr(error, "credits", False)
            if transient and not credit and job.attempts < 1:
                store.retry(job, now + retry)
                return
            self.alert_ai(error)
            if scope == "admin":
                self.out(scope, ui.message("Nu am reușit. Verifică serviciul și încearcă din nou.", ui.home(True, bool(self.owner))))
            else:
                key = "retry:" + token()
                store.set(key, {"scope": scope, "data": job.data, "expires": now+1800})
                label = ui.RETRY
                if isinstance(error, TelegramError) and any(p.get("voice") for p in job.data.get("parts", [])):
                    label = ui.INAUDIBLE
                elif credit:
                    label = "Acum nu pot pregăti textul. Încearcă puțin mai târziu."
                if not store.get("conversation:" + scope, {}).get("started"):
                    self.out(scope, ui.message("Pensiunea Codruț", ui.home()))
                self.out(scope, ui.message(label, ui.inline(scope, [("Mai încearcă", key)])))
        elif job.kind == "analysis":
            store.set("analysis", None)
            self.out("admin", ui.message("Analiza la cerere nu a putut porni. Verifică serviciul de analiză."))
        elif job.kind == "remind" or (transient and job.attempts < 5):
            store.retry(job, now + retry)
            return
        else:
            if job.scope != "admin" and effects.active(self, job.scope):
                self.out(job.scope, ui.message("Nu pot confirma schimbarea pe site. Mai verifică înainte de a încerca din nou."))
            if job.scope in ("owner", "admin"):
                self.out("admin", ui.message("Operația GitHub nu a fost confirmată. Verifică starea înainte de a o repeta."))
        store.done(job)

    def alert_ai(self, error):
        if not isinstance(error, AssistantError) or self.store.get("ai_alert", 0) > self.clock():
            return
        self.store.set("ai_alert", self.clock() + 3600)
        detail = "Contul ChatGPT de pe Azure nu mai are credite." if getattr(error, "credits", False) else (
            "Serviciul de conversație nu răspunde. Verifică autentificarea și serviciul de pe Azure.")
        self.out("admin", ui.message(detail))

    async def process(self, job):
        try:
            if job.kind == "turn":
                await self.turn(job)
            elif job.kind == "send":
                await effects.deliver(self, job)
            elif job.lane == "clock":
                await effects.alarm(self, job)
            elif job.lane == "publish":
                await effects.site(self, job)
            elif job.lane == "seo":
                await effects.index_page(self, job)
            else:
                raise RuntimeError("Unknown job")
        except Exception as exc:
            with self.store.atomic():
                self.failed(job, exc)

    async def typing(self, uid):
        while True:
            try:
                await asyncio.to_thread(self.telegram.call, "sendChatAction", chat_id=uid, action="typing")
            except Exception:
                return
            await asyncio.sleep(4)

    def ready(self, lane):
        if lane == "out:admin" and self.store.get("demo"):
            return None
        now = self.clock()
        if lane in self.sent_at and now - self.sent_at[lane] < 1.05:
            return None
        return self.store.next(lane, now)

    async def work(self, lane):
        while True:
            job = self.ready(lane)
            if not job:
                await asyncio.sleep(.25)
                continue
            indicator = None
            if job.kind == "turn" and job.data.get("event") != "proactive":
                uid = self.admin if lane == "in:admin" else self.owner
                indicator = asyncio.create_task(self.typing(uid))
            try:
                await self.process(job)
            finally:
                if indicator:
                    indicator.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await indicator

    async def poll(self):
        while True:
            try:
                updates = await asyncio.to_thread(
                    self.telegram.call, "getUpdates", offset=intake.offset(self.store, self.clock()),
                    timeout=20, allowed_updates=["message", "callback_query"])
                acks = []
                for item in updates:
                    result = self.receive(item)
                    if result:
                        acks.append(result)
                if acks:
                    await asyncio.gather(*(asyncio.to_thread(self.telegram.call, "answerCallbackQuery", **q)
                                           for q in acks), return_exceptions=True)
            except TelegramError as error:
                diagnostic("poll", error)
                if error.code in (401, 409):
                    raise  # Another poller or a revoked token requires operator attention.
                await asyncio.sleep(max(4, error.retry_after))

    async def housekeeping(self):
        cleared = set()
        next_menu = 0
        while True:
            now = self.clock()
            if now >= next_menu:
                next_menu = now + 300
                scopes = [("default",), ("all_private_chats",), ("chat", self.admin)]
                if self.owner:
                    scopes.append(("chat", self.owner))
                for item in scopes:
                    if item in cleared:
                        continue
                    scope = {"type": item[0]}
                    if len(item) > 1:
                        scope["chat_id"] = item[1]
                    try:
                        await asyncio.to_thread(self.telegram.call, "deleteMyCommands", scope=scope)
                        cleared.add(item)
                    except TelegramError as error:
                        diagnostic("commands", error)
            try:
                self.maintain()
            except (OSError, ValueError) as error:
                diagnostic("maintenance", error)
            await asyncio.sleep(2)

    async def run(self):
        async with asyncio.TaskGroup() as group:
            group.create_task(self.poll())
            group.create_task(self.housekeeping())
            for lane in LANES:
                group.create_task(self.work(lane))
