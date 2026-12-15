"""Private Telegram gateway. The event loop is the only writer of persistent state."""
import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

if __package__:
    from . import bot_actions as reports, github_sync as github, owner, owner_memory as memory
    from . import pensiune_chat as chat, photo_vault as vault, telegram_tools as tools
else:
    import bot_actions as reports
    import github_sync as github
    import owner
    import owner_memory as memory
    import pensiune_chat as chat
    import photo_vault as vault
    import telegram_tools as tools

STATE = Path("/var/lib/codrut-notify/state.json")
COMMANDS = {"raport": "Ultimul raport SEO", "analiza": "Pornește analiza SEO",
            "nou": "Discuție nouă", "test_mama": "Încearcă meniul proprietarei"}


def now():
    return datetime.now(owner.RO)


def chunks(text):
    while len(text) > 3500:
        cut = text.rfind("\n", 0, 3500)
        if cut <= 0:
            cut = 3500
        yield text[:cut]
        text = text[cut:].lstrip()
    if text:
        yield text


def log_failure(action, error):
    # A request exception may contain a bot token or private chat data.
    logging.warning("%s: %s", action, type(error).__name__)


def message_job(message):
    job = dict(id=message["message_id"], text=message.get("text") or message.get("caption", ""),
               forwarded=any(k.startswith("forward_") for k in message),
               quoted=message.get("reply_to_message", {}).get("message_id"))
    if message.get("voice"):
        job["voice"] = message["voice"]
    elif message.get("photo") or message.get("document"):
        try:
            job["file"] = tools.select_image(message)
        except (ValueError, KeyError):
            job["invalid"] = True
    return job


class Bot:
    def __init__(self, api):
        self.api = api
        self.admin = chat.identity("admin")
        self.roles = {self.admin: "admin"}
        if os.getenv("OWNER_CHAT_ID"):
            self.roles[chat.identity("owner")] = "owner"
        self.state = memory.read(STATE, {"users": {}, "offset": 0})
        self.users = self.state["users"]
        self.sessions = {}
        self.background = {}
        self.sync_lock = asyncio.Lock()
        self.sweep_at = 0
        self.report_at = 0
        self.commands_at = 0
        if self.state.get("version") != 2:
            self.migrate()

    def migrate(self):
        for uid, role in self.roles.items():
            if uid not in self.users:
                continue
            old = self.users[uid]
            keep = ("active", "delivered", "progress", "sent", "recent_messages",
                    "tasks", "analysis", "next_ping")
            profile = {k: old[k] for k in keep if k in old}
            profile["tasks"] = [t for t in old.get("tasks", []) if not t.get("notified")]
            if role == "admin" and old.get("demo", {}).get("tasks"):
                profile["demo"] = {"tasks": old["demo"].get("tasks", [])}
            self.users[uid] = profile
        self.state.pop("invites", None)
        self.state["version"] = 2
        self.save()

    def save(self):
        memory.save(STATE, self.state)

    def role(self, uid):
        if uid == self.admin and "demo" in self.users[uid]:
            return "demo"
        return self.roles[uid]

    def profile(self, uid, role):
        user = self.users[uid]
        return user["demo"] if role == "demo" else user

    def engine(self, uid, role):
        if role not in self.sessions:
            self.sessions[role] = chat.Conversation(role)
        return owner.Engine(role, self.profile(uid, role), self.sessions[role], now())

    async def commands(self):
        for scope in ("default", "all_private_chats"):
            await self.api("setMyCommands", scope={"type": scope}, commands=[])
        for uid, role in self.roles.items():
            commands = [dict(command=k, description=v) for k, v in COMMANDS.items()] if role == "admin" else []
            await self.api("setMyCommands", scope={"type": "chat", "chat_id": uid}, commands=commands)

    def track(self, uid, role, message):
        recent = self.profile(uid, role).setdefault("recent_messages", {})
        recent[str(message["message_id"])] = message.get("date", int(time.time()))
        for key in list(recent):
            if recent[key] <= time.time() - 48 * 3600:
                del recent[key]

    async def send(self, uid, role, text, reply_markup=None, photo=None):
        if role != "admin":
            text = chat.checked(text, chat.load_facts())
        if photo and len(text) > 950:
            sent = await self.api("sendPhoto", chat_id=uid, photo=photo)
            self.track(uid, role, sent)
            photo = None
        parts = list(chunks(text))
        for index, part in enumerate(parts):
            params = dict(chat_id=uid)
            if reply_markup and index == len(parts)-1:
                params["reply_markup"] = reply_markup
            if photo:
                sent = await self.api("sendPhoto", photo=photo, caption=part, **params)
            else:
                sent = await self.api("sendMessage", text=part, **params)
            self.track(uid, role, sent)
            self.save()

    async def menu(self, uid, role):
        demo = role == "demo"
        await self.send(uid, role, "Mod de probă · salvările sunt simulate." if demo else "Meniul pensiunii",
                        reply_markup=owner.keyboard(demo))
        self.profile(uid, role)["keyboard"] = True

    async def reset(self, uid, role):
        profile = self.profile(uid, role)
        self.sessions.pop(role, None)
        owner.clear_session(profile)
        recent = profile.setdefault("recent_messages", {})
        ids = [int(k) for k, stamp in recent.items() if stamp > time.time() - 48 * 3600]
        self.save()
        batches = [ids[i:i+100] for i in range(0, len(ids), 100)]
        while batches:
            batch = batches.pop()
            try:
                if await self.api("deleteMessages", chat_id=uid, message_ids=batch):
                    for key in batch:
                        recent.pop(str(key), None)
            except requests.RequestException as error:
                if error.response is None or error.response.status_code != 400:
                    break
                if len(batch) > 1:
                    mid = len(batch) // 2
                    batches.extend([batch[:mid], batch[mid:]])
        text = "Discuție nouă."
        if any(str(i) in recent for i in ids):
            text += " Unele mesaje nu au putut fi șterse."
        return dict(text=text, reply_markup=owner.inline(role, [[owner.RESET]]))

    async def report(self, automatic=False):
        user = self.users[self.admin]
        day, body, ref = reports.latest()
        if automatic and (not body or day <= user.get("delivered", "")):
            return
        rows = []
        if ref:
            key = github.digest(ref)[:32]
            rows.append([("✅ Aprobă și publică", "yes:" + key), ("❌ Respinge", "no:" + key)])
        rows.append([owner.RESET])
        parts = list(chunks(reports.formatted(day, body, ref)))
        for index, part in enumerate(parts):
            if automatic and user.get("progress") == day and index < user.get("sent", 0):
                continue
            markup = owner.inline("admin", rows) if index == len(parts)-1 else None
            await self.send(self.admin, "admin", part, reply_markup=markup)
            if automatic:
                user.update(progress=day, sent=index+1)
                self.save()
            if index < len(parts)-1:
                await asyncio.sleep(1.05)
        if body:
            user["delivered"] = day
            self.save()

    async def review(self, job):
        ref = reports.latest()[2]
        action, _, key = job["callback"].partition(":")
        if not ref or key != github.digest(ref)[:32]:
            return dict(text=owner.EXPIRED)
        async with self.sync_lock:
            await asyncio.to_thread(github.decide, ref, action == "yes")
        try:
            await self.api("editMessageReplyMarkup", chat_id=self.admin, message_id=job["id"],
                           reply_markup={"inline_keyboard": []})
        except requests.RequestException as exc:
            log_failure("Remove review buttons", exc)
        return dict(text="PR integrat în master." if action == "yes" else "PR închis fără publicare.")

    async def dispatch(self, uid, job):
        role = self.role(uid)
        profile = self.profile(uid, role)
        if "callback" in job:
            if job["role"] != role:
                return
            data = job["callback"]
            if data == "reset":
                return await self.reset(uid, role)
            if role == "admin" and data.startswith(("yes:", "no:")):
                return await self.review(job)
            if data.startswith("save:"):
                async with self.sync_lock:
                    return await self.engine(uid, role).click(data)
            return await self.engine(uid, role).click(data)
        text = job.get("text", "").strip()
        typed = not any(k in job for k in ("file", "parts", "voice", "invalid"))
        command = text.split(" ", 1)[0] if typed and not job.get("forwarded") else ""
        if uid == self.admin and command == "/test_mama":
            self.users[uid].setdefault("demo", {})
            await self.menu(uid, "demo")
            return
        if uid == self.admin and command == "/nou":
            return await self.reset(uid, role)
        if role == "demo" and command and (text == owner.EXIT or command.startswith("/")):
            self.sessions.pop("demo", None)
            owner.clear_session(profile, discard_demo=True)
            del self.users[uid]["demo"]
            role, profile = "admin", self.users[uid]
            await self.send(uid, role, "Administrare activă.", reply_markup={"remove_keyboard": True})
            if text == owner.EXIT:
                return
        if role == "admin" and command.startswith("/"):
            if command == "/raport":
                return await self.report()
            if command == "/analiza":
                if "analysis" in profile:
                    return dict(text="Analiza este deja în curs.")
                previous = reports.analysis_status().get("id")
                await asyncio.to_thread(reports.start_analysis)
                profile["analysis"] = dict(started=time.time(), previous=previous)
                return dict(text="Analiză SEO pornită. Rezultatul va apărea aici.")
            if command == "/rezultat":
                return dict(text=reports.analysis_status().get("report", "Nicio analiză finalizată."))
            return dict(text="\n".join(f"/{k} · {v}" for k, v in COMMANDS.items()),
                        reply_markup=owner.inline("admin", [[owner.RESET]]))
        if role != "admin" and not job.get("event"):
            if not profile.get("keyboard") or command == "/start":
                await self.menu(uid, role)
            if command.startswith("/"):
                return
        parts = job.get("parts", [job])
        if any(p.get("invalid") for p in parts):
            return dict(text="Trimite fotografii în format de poză, de cel mult 2 MB fiecare.")
        if job.get("voice"):
            text = await self.api.download(job["voice"], voice=True)
        names, ids = [], []
        for part in parts:
            if "file" in part:
                names.append(vault.cache(await self.api.download(part["file"])))
                ids.append(part["id"])
        if not names and not text and not job.get("event"):
            return
        report = reports.latest()[1] if role == "admin" else ""
        return await self.engine(uid, role).turn(text, names=names, ids=ids, report=report,
                                                 event=job.get("event"), forwarded=job.get("forwarded"),
                                                 quoted=job.get("quoted"))

    async def process(self, uid, job):
        proactive = job.get("event") == "proactive"
        try:
            if proactive and not owner.in_window(now()):
                return
            result = await self.dispatch(uid, job)
            self.save()
            if proactive and not owner.in_window(now()):
                return
            if result:
                await self.send(uid, self.role(uid), **result)
            if proactive:
                self.users[uid]["next_ping"] = owner.next_ping(now())
        except Exception as error:
            log_failure("Telegram turn", error)
            if proactive:
                self.users[uid]["next_ping"] = time.time() + 900
                return
            role = self.role(uid)
            if role == "admin" and isinstance(error, github.Conflict):
                message = str(error)
            elif job.get("callback", "").startswith("save:"):
                message = "Nu pot confirma salvarea. Verifică informațiile înainte de a încerca din nou."
            elif isinstance(error, chat.CreditsExhausted) and role == "admin":
                message = "Codex nu mai are credite în contul de pe server."
            else:
                message = "Nu am putut termina acum. Mai încearcă puțin mai târziu."
            await self.send(uid, role, message, reply_markup=owner.inline(role, [[owner.RESET]]))
        finally:
            self.save()

    async def receive(self, update):
        await self.enqueue(update)
        if "update_id" in update:
            self.state["offset"] = update["update_id"] + 1
        self.save()

    async def enqueue(self, update):
        query = update.get("callback_query")
        message = query.get("message", {}) if query else update.get("message", {})
        private = message.get("chat", {})
        uid = str(private.get("id"))
        sender = (query or message).get("from", {}).get("id")
        if uid not in self.roles or private.get("type") != "private" or str(sender) != uid:
            return
        user = self.users.setdefault(uid, {"active": True})
        if not user.get("active"):
            if query or message.get("text") != "/start":
                return
            user["active"] = True
        role = self.role(uid)
        queue = user.setdefault("queue", [])
        if query:
            prefix, _, data = query.get("data", "").partition(":")
            answer = {}
            if prefix == role and data:
                queue.append(dict(role=role, callback=data, id=message["message_id"]))
            elif role == "demo" and prefix == "admin":
                answer = {"text": "Revino la administrare pentru această acțiune."}
            else:
                answer = {"text": owner.EXPIRED}
            self.launch("ack:" + query["id"], self.api("answerCallbackQuery", callback_query_id=query["id"], **answer))
            return
        self.track(uid, role, message)
        item = message_job(message)
        group = message.get("media_group_id")
        if group and ("file" in item or "invalid" in item):
            album = next((j for j in queue if j.get("album") == group), None)
            if album is None:
                album = {"album": group, "parts": []}
                queue.append(album)
            if not any(p["id"] == item["id"] for p in album["parts"]):
                album["parts"].append(item)
            album["parts"].sort(key=lambda p: p["id"])
            album.update(due=time.time()+2, text=" ".join(p["text"] for p in album["parts"]).strip(),
                         forwarded=any(p["forwarded"] for p in album["parts"]))
        else:
            queue.append(item)

    def launch(self, key, work):
        async def run():
            try:
                await work
            except Exception as error:
                log_failure(key.split(":")[0], error)
            finally:
                self.background.pop(key, None)
        self.background[key] = asyncio.create_task(run())

    async def reminders(self, uid, role):
        profile = self.profile(uid, role)
        for task in list(profile.get("tasks", [])):
            if not task.get("due") or task["due"] > time.time() or task.get("retry", 0) > time.time():
                continue
            try:
                await self.send(uid, role, "⏰ " + task["title"], reply_markup=owner.inline(role, [[owner.RESET]]))
            except Exception:
                task["retry"] = time.time() + 30
                raise
            if task in profile["tasks"]:
                profile["tasks"].remove(task)
            self.save()

    async def scheduled(self, role, profile):
        pending = profile["scheduled"]
        try:
            if role == "demo":
                profile["trial_facts"] = pending["facts"]
            else:
                async with self.sync_lock:
                    await asyncio.to_thread(github.sync_facts, chat.FACTS, pending)
            del profile["scheduled"]
            self.save()
        except Exception:
            pending["retry"] = time.time() + 900
            self.save()
            raise

    async def admin_reports(self):
        await self.report(automatic=True)
        user = self.users[self.admin]
        pending = user.get("analysis")
        if pending:
            last = reports.analysis_status()
            if last.get("id") and last["id"] != pending["previous"]:
                answer = last.get("report") or last["status"]
            elif time.time() - pending["started"] > 1900:
                answer = "Analiza a depășit 30 de minute. Verifică /rezultat."
            else:
                return
            await self.send(self.admin, "admin", answer)
            user.pop("analysis")
            self.save()

    async def handle(self, uid, job):
        try:
            await self.process(uid, job)
        finally:
            if job.get("event") != "proactive":
                self.users[uid]["queue"].pop(0)
            self.save()

    def tick(self):
        stamp = time.time()
        if stamp >= self.commands_at and "commands" not in self.background:
            self.commands_at = stamp + 3600
            self.launch("commands", self.commands())
        if stamp >= self.sweep_at:
            self.sweep_at = stamp + 3600
            vault.sweep(now())
            for uid in self.roles.keys() & self.users.keys():
                user = self.users[uid]
                owner.cleanup(user, now())
                if "demo" in user:
                    owner.cleanup(user["demo"], now())
            self.save()
        for uid in self.roles.keys() & self.users.keys():
            user = self.users[uid]
            if not user.get("active"):
                continue
            role = self.role(uid)
            profile = self.profile(uid, role)
            for current in {role, self.roles[uid]}:
                target = self.profile(uid, current)
                key = "reminders:" + current
                if key not in self.background and any(t.get("due") and max(t["due"], t.get("retry", 0)) <= stamp
                                                      for t in target.get("tasks", [])):
                    self.launch(key, self.reminders(uid, current))
                scheduled = target.get("scheduled")
                key = "scheduled:" + current
                if scheduled and key not in self.background and max(scheduled["scheduled"], scheduled.get("retry", 0)) <= stamp:
                    self.launch(key, self.scheduled(current, target))
            key = "turn:" + uid
            if key in self.background:
                continue
            if user.get("queue"):
                job = user["queue"][0]
                if job.get("due", 0) <= stamp:
                    self.launch(key, self.handle(uid, job))
            elif uid == self.admin and stamp >= self.report_at:
                self.report_at = stamp + 30
                self.launch(key, self.admin_reports())
            elif role == "owner":
                if "next_ping" not in profile:
                    profile["next_ping"] = owner.next_ping(now())
                    self.save()
                elif stamp >= profile["next_ping"] and owner.in_window(now()):
                    self.launch(key, self.handle(uid, {"event": "proactive"}))

    async def poll(self):
        while True:
            try:
                updates = await self.api("getUpdates", offset=self.state["offset"], timeout=20,
                                         allowed_updates=["message", "callback_query"])
                for update in updates:
                    await self.receive(update)
            except Exception as error:
                log_failure("Telegram polling", error)
                await asyncio.sleep(3)

    async def run(self):
        # Leave room for the installed Node verifier under systemd TasksMax=12.
        os.environ.update(NODE_OPTIONS="--v8-pool-size=1", UV_THREADPOOL_SIZE="1")
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=5))
        self.launch("poll", self.poll())
        while True:
            self.tick()
            await asyncio.sleep(0.25)


if __name__ == "__main__":
    try:
        asyncio.run(Bot(tools.Telegram()).run())
    except Exception as error:
        log_failure("Startup", error)
        raise SystemExit(1)
