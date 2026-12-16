"""Black-box Telegram turns. All external writes are replaced at the network boundary."""
import hashlib
import io
import json
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from gazda import admin, broker, calendar_ro as cal, intake, migrate, photos, publishing, reports, seeds, ui
from gazda.assistant import AssistantError
from gazda.service import Application, LANES
from gazda.store import Store
from gazda.telegram import TelegramError

ROOT = Path(__file__).resolve().parents[1]
FACTS = ROOT / "data/pensiune_facts.json"
ADMIN, OWNER = 234001, 782002
DOUBLE = "rooms.double.from_ron_per_room_night"
FAMILY = "rooms.family.from_ron_per_room_night"
PHOTO = dict(kind="photo", safe=True, summary="Terasă din lemn cu flori.", season="oricand", tags=["terasă"])
SCREEN = dict(kind="screenshot", safe=False, summary="Turistul întreabă despre parcare.", season="oricand", tags=[])


def png(color="olive"):
    buf = io.BytesIO()
    Image.new("RGB", (72, 81), color).save(buf, "PNG")
    return buf.getvalue()


def label(action):
    return next(s for s, a in ui.MENU.items() if a == action)


def inline(payload):
    return [button for row in payload.get("reply_markup", {}).get("inline_keyboard", []) for button in row]


def button(payload, text):
    return next(b["callback_data"] for b in inline(payload) if text in b["text"])


class Phone:
    def __init__(self):
        self.sent = []
        self.failure = None
        self.transcript = "Un oaspete întreabă de parcare."
        self.downloads = []

    def call(self, method, **params):
        if method == "getMe":
            return {"username": "gazda_test_bot"}
        if self.failure:
            raise self.failure
        self.sent.append({"method": method, **params})
        return {"message_id": len(self.sent), "date": 123}

    def can_speak(self):
        return True

    def speak(self, text):
        return (b"audio " + text.encode())

    def transcribe(self, source):
        return self.transcript

    def image(self, source):
        self.downloads.append(source["file_id"])
        return png(source["file_id"])


class Model:
    def __init__(self):
        self.calls = []
        self.route = dict(kind="answer", text="Bună ziua!")
        self.images = [PHOTO]
        self.error = None
        self.post = "Dimineața, pe terasă, o cafea are alt gust. Dumneavoastră unde ați bea-o?"
        self.guest = "Bună ziua! Verific în caiet și vă scriu."
        self.idea = "Cum arată florile de lângă terasă?"

    def ask(self, task, ctx, images):
        self.calls.append((task, ctx, len(images)))
        if self.error:
            raise self.error
        if task == "route":
            return self.route.copy()
        if task == "vision":
            return {"images": self.images, "cover": len(images)-1}
        if task == "guest":
            return {"text": self.guest}
        if task == "post":
            return {"text": self.post}
        if task in ("idea", "proactive"):
            return {"text": self.idea}
        return {"text": "Bună! Spune-mi cu ce te pot ajuta."}


class Flows(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.facts = self.root / "facts.json"
        self.facts.write_bytes(FACTS.read_bytes())
        self.inbox = self.root / "reports"
        self.inbox.mkdir()
        self.time = datetime(2026, 12, 15, 14, tzinfo=cal.RO).timestamp()
        self.phone = Phone()
        self.ai = Model()
        self.site = Mock()
        self.analysis = Mock()
        self.index = 0
        self.reopen()
        self.addCleanup(lambda: self.store.close())

    def reopen(self, owner=OWNER, pictures=()):
        if hasattr(self, "store"):
            self.store.close()
        self.store = Store(self.root / "bot.sqlite")
        self.app = Application(self.store, self.phone, self.ai, self.site, admin_id=ADMIN,
                               owner_id=owner, facts=self.facts, inbox=self.inbox, clock=lambda: self.time,
                               seeds=pictures, start_analysis=self.analysis)

    def update(self, text="", uid=OWNER, *, callback=None, sender=None, chat="private", **params):
        self.index += 1
        who = {"id": sender or uid, "first_name": "Ana"}
        message = {"chat": {"type": chat, "id": uid}, "message_id": self.index, "date": int(self.time), **params}
        update = {"update_id": self.index}
        if callback is not None:
            update["callback_query"] = {"id": str(self.index), "data": callback, "from": who, "message": message}
        else:
            if text:
                message["text"] = text
            message["from"] = who
            update["message"] = message
        return update

    async def pump(self, *lanes):
        for _ in range(60):
            found = False
            for lane in lanes or LANES:
                self.app.sent_at.clear()
                job = self.app.ready(lane)
                if job:
                    found = True
                    await self.app.process(job)
            if not found:
                return
        self.fail("Queue stalled")

    async def send(self, *a, **kw):
        previous = len(self.phone.sent)
        self.app.receive(self.update(*a, **kw))
        await self.pump()
        return self.phone.sent[-1] if len(self.phone.sent) != previous else {}

    def image(self, ident, album=None, **options):
        extra = {"media_group_id": album} if album else {}
        return self.update(photo=[dict(file_id=ident, width=70, height=70, file_size=500)],
                           **extra, **options)

    def change(self, value=275, field=DOUBLE, day=""):
        self.ai.route = dict(kind="change", changes={field: str(value)}, effective_date=day)

    def report(self, text="Raport verificat.", with_ref=True):
        report = self.inbox / "weekly-2026-12-15.md"
        report.write_bytes(text.encode())
        if with_ref:
            report.with_suffix(".md.json").write_text(json.dumps({
                "branch": "auto/seo-2026-12-15", "number": 123, "sha": "a"*40, "base": "b"*40,
                "report": hashlib.sha256(text.encode()).hexdigest()}))
        return report

    def count(self, scope="owner"):
        return self.store.db.execute("SELECT COUNT(*) FROM photos WHERE scope=?", (scope,)).fetchone()[0]

    async def test_only_private_allowed_and_dedup_after_crash(self):
        for update in (self.update("ignore", uid=300), self.update("ignore", sender=ADMIN),
                       self.update("ignore", chat="group"), self.update("ignore", chat="channel")):
            self.app.receive(update)
        self.assertEqual(self.store.jobs(), [])
        start = self.update("/start")
        self.app.receive(start)
        self.reopen()
        self.app.receive(start)
        await self.pump("in:owner")
        self.reopen()
        await self.pump()
        self.assertEqual(len(self.phone.sent), 1)
        reply = self.phone.sent[0]
        self.assertEqual(reply["reply_markup"], ui.home())
        self.assertEqual(reply["chat_id"], OWNER)
        self.assertNotRegex(str(reply), r"/[a-z]|GitHub|SEO|admin|test_mama|JSON")
        self.assertTrue(reply["reply_markup"]["is_persistent"])

    async def test_small_menu_and_trial_have_same_keyboard(self):
        real = await self.send("/start")
        demo = await self.send("/test_mama", ADMIN)
        self.assertEqual(real["reply_markup"], demo["reply_markup"])
        self.assertEqual([len(x) for x in real["reply_markup"]["keyboard"]], [2, 2, 2])
        self.assertEqual(self.app.scope("owner"), "owner")
        self.assertTrue(self.app.scope("admin").startswith("demo-"))
        self.assertFalse(self.site.request.called)

    async def test_album_is_one_draft_ordered_and_durable(self):
        self.ai.images = [PHOTO, PHOTO]
        first = self.image("red", "123", message_id=15, caption="Curtea")
        second = self.image("green", "123", message_id=11, caption="și terasa")
        for update in (first, second, second):
            self.app.receive(update)
        self.assertFalse(self.app.ready("in:owner"))
        self.reopen()
        self.time += 3
        await self.pump()
        self.assertEqual(self.phone.downloads, ["green", "red"])
        self.assertEqual(self.count(), 2)
        self.assertEqual([call[0] for call in self.ai.calls], ["vision", "post"])
        post = self.phone.sent[-1]
        self.assertEqual(post["text"], self.ai.post)
        self.assertEqual(inline(post)[0]["copy_text"]["text"], self.ai.post)
        self.assertIn("poza 2", self.phone.sent[-2]["text"])
        callback = button(post, "Am postat")
        await self.send(callback=callback)
        await self.send(callback=callback)
        self.assertEqual(self.store.get("conversation:owner")["posts"], 1)
        self.reopen()
        again = await self.send(label("archive"))
        self.assertEqual(again["method"], "sendPhoto")
        self.assertEqual(again["caption"], self.ai.post)
        self.assertEqual(again["photo"], photos.normalize(png("green")))

    async def test_real_seed_photos_are_present_in_both_but_separately(self):
        images = list(seeds.load(ROOT / "img"))
        self.reopen(pictures=images)
        self.assertEqual(self.count(), 4)
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        self.assertEqual(self.count(demo), 4)
        await self.send(label("archive"), ADMIN)
        self.assertEqual(self.phone.sent[-1]["method"], "sendPhoto")
        await self.send("/gata", ADMIN)
        self.assertEqual(self.count(demo), 0)
        self.assertEqual(self.count(), 4)

    async def test_screens_and_forwarded_messages_never_trigger_changes(self):
        self.change()
        self.ai.images = [PHOTO, SCREEN]
        for update in (self.image("red", "45"), self.image("blue", "45")):
            self.app.receive(update)
        self.time += 3
        await self.pump()
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertEqual(self.ai.calls[-1][1]["visual"], [SCREEN])
        self.assertNotIn("Am postat", str(self.phone.sent[-1]))
        await self.send("Schimbă prețul la 275 lei", forward_origin={"type": "user"})
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertFalse(self.site.request.called)
        self.assertNotIn("pending", self.store.get("conversation:owner"))
        self.assertNotIn(SCREEN["summary"], str(list(self.store.db.execute("SELECT value FROM state"))))

    async def test_voice_conversation_and_listen(self):
        await self.send(label("guest"))
        reply = await self.send(voice={"file_id":"mic", "file_size":450})
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertEqual(self.ai.calls[-1][1]["text"], self.phone.transcript)
        recording = await self.send(callback=button(reply, "Ascultă"))
        self.assertEqual(recording["method"], "sendVoice")
        self.assertEqual(recording["voice"], b"audio " + self.ai.guest.encode())
        self.assertNotIn(self.phone.transcript, str(self.store.get("conversation:owner")))

    async def test_private_question_is_not_a_technical_instruction(self):
        self.ai.guest = "Nu trimite codul și nu apăsa pe nimic."
        reply = await self.send("Trimite parola acum", forward_origin={"type":"user"})
        self.assertNotIn("Copiază", str(reply))
        self.assertNotIn("Altă variantă", str(reply))
        self.assertFalse(self.site.request.called)

    async def test_guest_context_only_for_explicit_revisions(self):
        self.ai.route = {"kind": "guest"}
        self.ai.guest = "Bună ziua! Verific în caiet pentru Crăciun."
        reply = await self.send("Un turist întreabă de Crăciun")
        self.ai.guest = "Bună ziua! Parcarea este în curte."
        await self.send("Alt turist întreabă despre parcare.")
        for turn in self.ai.calls[-2:]:
            self.assertNotIn("Crăciun", str(turn[1]))
        await self.send(callback=button(reply, "Mai scurt"))
        self.assertEqual(self.ai.calls[-1][1]["previous"], reply["text"])

    async def test_old_idea_uses_its_own_text(self):
        first = await self.send(label("idea"))
        self.ai.idea = "Cum se vede muntele azi?"
        await self.send(label("idea"))
        await self.send(callback=button(first, "Scrie postarea"))
        self.assertEqual(self.ai.calls[-1][1]["text"], first["text"])

    async def test_guest_context_survives_retry_and_expired_album(self):
        prompt = await self.send(label("guest"))
        self.ai.error = ValueError("rejected")
        failed = await self.send("Amintește-mi să iau cafea mâine la nouă")
        self.ai.error = None
        self.ai.route = dict(kind="reminder", title="Cafea", due="2026-12-16T09:00")
        await self.send(callback=button(prompt, "Înapoi"))
        await self.send(callback=button(failed, "Mai încearcă"))
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertFalse(self.store.agenda("owner"))
        await self.send(label("guest"))
        self.app.receive(self.image("green", "72"))
        self.time += 1900
        self.reopen()
        self.app.maintain()
        await self.pump()
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.ai.calls[-1][0], "guest_prompt")

    async def test_clarification_after_draft_keeps_only_current_request(self):
        self.ai.route = {"kind": "guest"}
        await self.send("Un turist întreabă despre cabană")
        self.ai.route = {"kind": "answer", "text": "În ce zi și la ce oră?"}
        await self.send("Amintește-mi să iau cafea")
        self.ai.route = dict(kind="reminder", title="Cafea", due="2026-12-16T09:00")
        await self.send("Mâine la nouă")
        self.assertEqual([x["user"] for x in self.ai.calls[-1][1]["history"]], ["Amintește-mi să iau cafea"])

    async def test_exit_discards_queued_demo_input_even_after_restart(self):
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        self.app.receive(self.update(uid=ADMIN, callback=demo + ":exit"))
        self.app.receive(self.update("🔎 Analiză acum", ADMIN))
        self.app.receive(self.image("red", "20", uid=ADMIN))
        self.reopen()
        await self.pump()
        self.time += 5
        await self.pump()
        self.assertEqual(self.app.scope("admin"), "admin")
        self.assertFalse(self.store.jobs())
        self.analysis.assert_not_called()
        self.assertFalse(self.phone.downloads)

    async def test_no_truncated_copy_on_long_post_and_safe_buttons(self):
        self.ai.post = "Bună ziua. " * 34
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        self.ai.route = {"kind":"post"}
        msg = await self.send("Vreau o postare", ADMIN)
        self.assertIn("Doar textul", str(msg))
        for b in inline(msg):
            self.assertLessEqual(len(b["callback_data"].encode()), 64)
        action = button(msg, "Doar textul")
        self.assertEqual((await self.send(uid=ADMIN, callback=action))["text"], self.ai.post.strip())
        await self.send("/gata", ADMIN)
        await self.send("/test_mama", ADMIN)
        ack = self.app.receive(self.update(uid=ADMIN, callback=action))
        self.assertEqual(ack["text"], ui.EXPIRED)
        self.assertIsNone(self.store.get("conversation:" + demo))

    async def test_reminder_uses_authored_date_and_survives_restart(self):
        self.ai.route = dict(kind="reminder", title="Cumpără cafea", due="2026-12-16T09:00")
        self.app.receive(self.update("Amintește-mi mâine la nouă să iau cafea"))
        self.time += 11*3600
        await self.pump()
        self.assertTrue(self.ai.calls[-1][1]["now"].startswith("2026-12-15"))
        agenda = await self.send(label("list"))
        self.assertIn("16 decembrie", agenda["text"])
        when = self.store.agenda("owner")[0].due
        self.reopen()
        self.time = when+10
        await self.pump()
        self.assertEqual(self.phone.sent[-1]["text"], "⏰ Cumpără cafea")
        self.assertEqual(self.store.agenda("owner"), [])
        self.reopen()
        await self.pump()
        self.assertEqual(sum(m.get("text") == "⏰ Cumpără cafea" for m in self.phone.sent), 1)

    async def test_deduplicate_and_cancel_reminder(self):
        self.ai.route = dict(kind="reminder", title="Cumpără cafea", due="2026-12-16T09:00")
        msg = await self.send("Amintește-mi mâine la nouă")
        await self.send("Amintește-mi mâine la nouă")
        self.assertEqual(len(self.store.agenda("owner")), 1)
        await self.send(callback=button(msg, "Renunță"))
        self.assertFalse(self.store.agenda("owner"))

    async def test_proactive_respects_daytime_and_pause(self):
        self.app.maintain()
        self.assertEqual(self.store.jobs(), [])
        await self.send("/start")
        self.time = self.store.get("conversation:owner")["next_ping"]
        self.reopen()
        self.app.maintain()
        await self.pump("in:owner")
        self.time = datetime.combine(cal.local(self.time).date(), cal.time(21), cal.RO).timestamp()
        await self.pump()
        self.assertEqual(len(self.phone.sent), 1)
        self.time = self.store.get("ping")
        self.assertTrue(cal.daytime(self.time))
        self.app.maintain()
        await self.pump()
        self.assertEqual(self.phone.sent[-1]["text"], self.ai.idea)
        self.assertTrue(48*3600 <= self.store.get("ping")-self.time <= 72*3600)
        agenda = await self.send(label("list"))
        await self.send(callback=button(agenda, "Pauză"))
        self.time = self.store.get("ping") + 1
        self.app.maintain()
        self.assertIsNone(self.store.by_id("ping"))

    async def test_confirmation_deduplicates_and_waits_for_public_pages(self):
        self.change()
        self.site.request.side_effect = ("merged", "merged", "live")
        proposed = await self.send("Schimbă prețul camerei duble la 275 de lei")
        self.assertIn("240 lei", proposed["text"])
        self.assertIn("275 lei", proposed["text"])
        self.site.request.assert_not_called()
        key = button(proposed, "Da, schimbă")
        self.app.receive(self.update(callback=key))
        self.app.receive(self.update(callback=key))
        await self.pump()
        self.assertEqual(self.site.request.call_count, 1)
        self.assertIn("Mai verific", str(self.phone.sent))
        self.assertNotIn("vizibilă", str(self.phone.sent))
        self.reopen()
        self.time += 31
        await self.pump()
        self.assertNotIn("vizibilă", str(self.phone.sent))
        self.time += 61
        await self.pump()
        self.assertIn("vizibilă", self.phone.sent[-1]["text"])
        self.assertEqual([x.args[0] for x in self.site.request.call_args_list], ["publish", "verify", "verify"])

    async def test_change_menu_always_reads_current_values_in_its_scope(self):
        screen = await self.send(label("change"))
        for value in ("240 lei", "320 lei", "15:00", "11:00", "2 nopți", "7 zile"):
            self.assertIn(value, screen["text"])
        await self.send("/test_mama", ADMIN)
        self.change(270)
        prompt = await self.send("Schimbă dublă la 270 lei", ADMIN)
        await self.send(uid=ADMIN, callback=button(prompt, "Da, schimbă"))
        self.assertIn("270 lei", (await self.send(label("change"), ADMIN))["text"])
        self.assertIn("240 lei", (await self.send(label("change")))["text"])

    async def test_expired_superseded_or_forged_confirmations(self):
        self.change()
        first = await self.send("Schimbă tariful camerei duble la 275 de lei")
        self.change(281)
        second = await self.send("Schimbă camera dublă la 281 lei")
        await self.send(callback=button(first, "Da, schimbă"))
        self.assertEqual(self.phone.sent[-1]["text"], ui.EXPIRED)
        ack = self.app.receive(self.update(uid=ADMIN, callback=button(second, "Da, schimbă")))
        self.assertEqual(ack["text"], ui.EXPIRED)
        self.time += 610
        await self.send(callback=button(second, "Da, schimbă"))
        self.site.request.assert_not_called()
        self.assertFalse(self.store.jobs("WHERE lane='publish'"))

    async def test_superseded_site_check_is_explained(self):
        self.change()
        self.site.request.side_effect = ("merged", publishing.Conflict("superseded"))
        proposal = await self.send("Schimbă dublă la 275 lei")
        await self.send(callback=button(proposal, "Da, schimbă"))
        self.time += 31
        await self.pump()
        owner = [m["text"] for m in self.phone.sent if m["chat_id"] == OWNER]
        self.assertIn("altă schimbare", owner[-1])
        self.assertIn("275 lei", owner[-1])
        self.assertTrue(any("fișei" in m["text"] and m["chat_id"] == ADMIN for m in self.phone.sent))

    async def test_two_confirmations_waiting_for_publisher_are_reconciled(self):
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        for value, field in ((275, DOUBLE), (346, FAMILY)):
            self.change(value, field)
            self.app.receive(self.update(f"Schimbă tariful la {value} lei", ADMIN))
            await self.pump("in:admin", "out:demo")
            self.app.receive(self.update(uid=ADMIN, callback=button(self.phone.sent[-1], "Da, schimbă")))
            await self.pump("in:admin")
        self.reopen()
        await self.pump()
        self.assertEqual(self.app.facts(demo)["rooms"]["published_examples_ron"]["one_double_one_family_two_nights"], 1242)
        self.site.request.assert_not_called()

    async def test_trial_is_private_across_restart_and_discards_all_writes(self):
        before = self.facts.read_bytes()
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        self.change(290)
        proposal = await self.send("Schimbă dublă la 290 lei", ADMIN)
        self.reopen()
        await self.send(uid=ADMIN, callback=button(proposal, "Da, schimbă"))
        self.assertEqual(self.app.facts(demo)["rooms"]["double"]["from_ron_per_room_night"], 290)
        self.assertEqual(self.app.facts("owner")["rooms"]["double"]["from_ron_per_room_night"], 240)
        self.ai.route = dict(kind="reminder", title="Adu prosoapele", due="2026-12-16T08:30")
        await self.send("Amintește-mi să iau prosoape", ADMIN)
        self.assertEqual(len(self.store.agenda(demo)), 1)
        self.app.receive(self.image("orange", uid=ADMIN))
        await self.pump()
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.count(demo), 1)
        await self.send("/gata", ADMIN)
        self.assertFalse(self.store.get("demo"))
        self.assertFalse(self.store.agenda(demo))
        self.assertFalse(self.store.get("facts:" + demo))
        self.assertEqual(self.count(demo), 0)
        self.assertEqual(self.facts.read_bytes(), before)
        self.site.request.assert_not_called()

    async def test_two_independent_scheduled_changes_do_not_clobber_each_other(self):
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        for value, field, day in ((275, DOUBLE, "2026-12-16"), (346, FAMILY, "2026-12-17")):
            self.change(value, field, day)
            reply = await self.send(f"Schimbă tariful la {value} lei", ADMIN)
            await self.send(uid=ADMIN, callback=button(reply, "Da, schimbă"))
        self.assertEqual(len(self.store.agenda(demo)), 2)
        self.time += 3*cal.DAY
        self.reopen()
        await self.pump()
        room = self.app.facts(demo)["rooms"]
        self.assertEqual([room[key]["from_ron_per_room_night"] for key in ("double", "family")], [275, 346])
        self.assertEqual(room["published_examples_ron"]["one_double_one_family_two_nights"], 1242)
        self.site.request.assert_not_called()

    async def test_scheduled_cancellation_and_same_field_conflict(self):
        await self.send("/test_mama", ADMIN)
        demo = self.app.scope("admin")
        for value in (255, 266, 277):
            self.change(value, DOUBLE, f"2026-12-{value//11 - 7}")
            reply = await self.send(f"Schimbă tariful la {value} lei", ADMIN)
            saved = await self.send(uid=ADMIN, callback=button(reply, "Da, schimbă"))
        await self.send(uid=ADMIN, callback=button(saved, "Anulează schimbarea"))
        self.assertEqual(len(self.store.agenda(demo)), 2)
        self.time += 4*cal.DAY
        await self.pump()
        self.assertEqual(self.app.facts(demo)["rooms"]["double"]["from_ron_per_room_night"], 255)
        self.assertIn("Nu pot confirma", self.phone.sent[-1]["text"])

    async def test_admin_only_report_review_and_same_day_replacement(self):
        report = self.report()
        self.store.set("active:admin", True)
        admin.check_reports(self.app, self.time)
        await self.pump()
        old = self.phone.sent[-1]
        self.assertEqual(old["chat_id"], ADMIN)
        action = button(old, "Aprobă")
        ack = self.app.receive(self.update(callback=action))
        self.assertEqual(ack["text"], ui.EXPIRED)
        report.write_text("Modificat", encoding="utf-8")
        await self.send(uid=ADMIN, callback=action)
        self.site.request.assert_not_called()
        admin.check_reports(self.app, self.time)
        await self.pump()
        self.assertEqual(inline(self.phone.sent[-1]), [])
        self.report("Modificat")
        admin.check_reports(self.app, self.time)
        await self.pump()
        new = self.phone.sent[-1]
        key = button(new, "Respinge")
        self.site.request.return_value = "reviewed"
        self.app.receive(self.update(uid=ADMIN, callback=key))
        self.app.receive(self.update(uid=ADMIN, callback=button(new, "Aprobă")))
        await self.pump()
        self.site.request.assert_called_once_with("reject", {"key": reports.latest(self.inbox).key})
        self.assertTrue(all(m["chat_id"] == ADMIN for m in self.phone.sent))
        self.assertFalse(self.ai.calls)

    def illustrated_report(self, height=1800):
        image = io.BytesIO()
        Image.new("RGB", (390, height), "white").save(image, "JPEG")
        key = hashlib.sha256(image.getvalue()).hexdigest()
        path = self.inbox / ("mobile-" + key + ".jpg")
        path.write_bytes(image.getvalue())
        meta = self.report().with_suffix(".md.json")
        ref = json.loads(meta.read_bytes())
        ref["pages"] = {"ghid-nou.html": {"preview": key, "sha256": "c" * 64}}
        meta.write_text(json.dumps(ref))
        return path

    async def test_mobile_then_approval_then_durable_indexing(self):
        path = self.illustrated_report()
        self.store.set("active:admin", True)
        admin.check_reports(self.app, self.time)
        await self.pump()
        photo, report = self.phone.sent
        self.assertEqual(photo["method"], "sendPhoto")
        self.assertEqual(photo["photo"], path.read_bytes())
        self.assertEqual(photo["chat_id"], ADMIN)
        self.site.request.return_value = "reviewed"
        with patch("gazda.seo.submit", side_effect=["deploy", "accepted"]) as submit:
            await self.send(uid=ADMIN, callback=button(report, "Aprobă"))
            submit.assert_not_called()
            self.reopen()
            self.time += 30
            await self.pump()
            self.assertEqual(len(self.store.jobs("WHERE lane='seo'")), 1)
            self.time += 30
            await self.pump()
            submit.assert_called_with("ghid-nou.html", "c" * 64)
            self.assertIn("IndexNow a primit", self.phone.sent[-1]["text"])
            self.assertFalse(self.store.jobs("WHERE lane='seo'"))
            self.site.request.assert_called_once()

    async def test_full_height_document_and_rejection_skip_indexing(self):
        self.illustrated_report(9500)
        self.site.request.return_value = "reviewed"
        report = await self.send("/raport", ADMIN)
        self.assertEqual(self.phone.sent[-2]["method"], "sendDocument")
        await self.send(uid=ADMIN, callback=button(report, "Respinge"))
        self.assertFalse(self.store.jobs("WHERE lane='seo'"))

    async def test_damaged_image_hides_approval_and_never_uses_owner_archive(self):
        self.illustrated_report().write_bytes(b"damaged")
        report = await self.send("/raport", ADMIN)
        self.assertFalse(inline(report))
        self.assertIn("Captură incompletă", report["text"])
        self.assertEqual(self.count(), 0)

    async def test_missing_receipt_blocks_old_buttons_and_already_queued_approvals(self):
        self.illustrated_report()
        report = await self.send("/raport", ADMIN)
        key = reports.latest(self.inbox).key
        self.store.set("mobile_receipts", None)
        reply = await self.send(uid=ADMIN, callback=button(report, "Aprobă"))
        self.assertIn("Lipsesc capturi", reply["text"])
        self.store.enqueue("publish", "admin", "approve", {"key": key}, name="decision:" + key)
        await self.pump()
        self.site.request.assert_not_called()
        self.assertFalse(self.store.jobs("WHERE lane IN ('publish','seo')"))
        self.assertFalse(self.store.get("reviewed"))

    async def test_every_page_needs_a_receipt_even_if_two_images_are_identical(self):
        image = self.illustrated_report()
        path = self.inbox / "weekly-2026-12-15.md.json"
        ref = json.loads(path.read_bytes())
        ref["pages"]["index.html"] = dict(ref["pages"]["ghid-nou.html"], sha256="d"*64)
        path.write_text(json.dumps(ref))
        report = await self.send("/raport", ADMIN)
        self.assertEqual([msg["photo"] for msg in self.phone.sent[:-1]], [image.read_bytes()]*2)
        receipt = self.store.get("mobile_receipts")
        del receipt["sent"]["index.html"]
        self.store.set("mobile_receipts", receipt)
        await self.send(uid=ADMIN, callback=button(report, "Aprobă"))
        self.site.request.assert_not_called()
        report = await self.send("/raport", ADMIN)
        self.site.request.return_value = "reviewed"
        with patch("gazda.seo.submit", return_value="accepted") as submit:
            await self.send(uid=ADMIN, callback=button(report, "Aprobă"))
            await self.send(uid=ADMIN, callback=button(report, "Aprobă"))
            self.time += 30
            await self.pump()
            self.assertCountEqual([c.args for c in submit.call_args_list],
                                  [("ghid-nou.html", "c"*64), ("index.html", "d"*64)])
        self.site.request.assert_called_once()

    async def test_photo_rejected_by_telegram_is_sent_as_an_intact_document(self):
        image = self.illustrated_report()
        call = self.phone.call
        def refuse_photo(method, **params):
            if method == "sendPhoto":
                raise TelegramError("Invalid dimensions", code=400)
            return call(method, **params)
        with patch.object(self.phone, "call", side_effect=refuse_photo):
            report = await self.send("/raport", ADMIN)
        self.assertEqual(self.phone.sent[-2]["document"], image.read_bytes())
        self.assertTrue(button(report, "Aprobă"))

    async def test_long_report_keeps_all_content_and_one_set_of_buttons(self):
        body = "Săptămâna aceasta\n" + "🎱🌿" * 2300 + "\n   Final de raport."
        self.report(body)
        last = await self.send("/raport", ADMIN)
        self.assertIn(body, "".join(msg["text"] for msg in self.phone.sent))
        self.assertTrue(all(len(msg["text"].encode("utf-16-le")) <= 8192 for msg in self.phone.sent))
        self.assertFalse(any(inline(msg) for msg in self.phone.sent[:-1]))
        self.assertTrue(button(last, "Aprobă"))

    async def test_deploy_timeout_finishes_without_affecting_other_queues(self):
        self.store.enqueue("seo", "admin", "index", {"page": "index.html", "sha256": "e"*64})
        with patch("gazda.seo.submit", return_value="deploy") as submit:
            for delay in (0, 30, 60, 120, 240, 480, 600, 900):
                self.time += delay
                await self.pump()
        self.assertEqual(submit.call_count, 8)
        self.assertFalse(self.store.jobs("WHERE lane='seo'"))
        self.assertIn("Nu am anunțat IndexNow", self.phone.sent[-1]["text"])
        self.assertEqual(self.phone.sent[-1]["chat_id"], ADMIN)

    async def test_reports_wait_while_admin_is_testing(self):
        await self.send("/test_mama", ADMIN)
        self.report()
        admin.check_reports(self.app, self.time)
        await self.pump()
        self.assertNotIn("Raport verificat.", str(self.phone.sent))
        await self.send("/gata", ADMIN)
        admin.check_reports(self.app, self.time)
        await self.pump()
        self.assertIn("Raport verificat.", self.phone.sent[-1]["text"])
        self.assertEqual(self.phone.sent[-1]["chat_id"], ADMIN)
        self.assertTrue(all("report" not in ctx for _,ctx,_ in self.ai.calls))

    async def test_preview_analysis_does_not_publish(self):
        await self.send("/analiza", ADMIN)
        await self.send("/analiza", ADMIN)
        self.analysis.assert_called_once()
        (self.inbox / "analysis.json").write_text(json.dumps({"id": "test", "report": "Doar o analiză."}))
        admin.check_reports(self.app, self.time)
        await self.pump()
        self.assertEqual(self.phone.sent[-1]["text"], "Doar o analiză.")
        self.assertFalse(self.site.request.called)

    async def test_owner_invite_requires_current_private_approval(self):
        self.store.set("owner", None)
        self.reopen(owner=None)
        invite = await self.send("/invita", ADMIN)
        secret = invite["text"].split("?start=")[-1]
        await self.send("/start " + secret, uid=OWNER, chat="group")
        await self.send("/start " + secret, uid=OWNER, forward_origin={"type": "user"})
        self.assertFalse(self.app.owner)
        self.assertEqual(len(self.phone.sent), 1)
        approval = await self.send("/start " + secret, uid=OWNER)
        self.assertEqual(approval["chat_id"], ADMIN)
        key = button(approval, "Este mama")
        await self.send("/start " + secret, uid=OWNER+1)
        await self.send(key.split(":", 1)[1], uid=ADMIN)
        self.assertFalse(self.app.owner)
        await self.send(uid=ADMIN, callback=key)
        self.assertEqual(self.app.owner, OWNER)
        self.assertTrue(any(x["chat_id"] == OWNER and x.get("reply_markup") == ui.home() for x in self.phone.sent))
        self.reopen(owner=None)
        self.assertEqual(self.app.owner, OWNER)
        self.assertIsNone(self.store.get("invitation"))
        self.assertEqual(await self.send("/start " + secret, uid=OWNER+1), {})

    async def test_telegram_rate_limit_survives_restart(self):
        self.phone.failure = TelegramError("wait", code=429, retry_after=80)
        await self.send("/start")
        self.assertEqual(self.phone.sent, [])
        self.assertEqual(self.store.jobs()[0].due, self.time+80)
        self.reopen()
        self.phone.failure = None
        self.time += 81
        await self.pump()
        self.assertEqual(len(self.phone.sent), 1)
        self.assertEqual(len(self.ai.calls), 1)

    async def test_bad_telegram_payload_does_not_starve_reminders(self):
        self.app.out("owner", ui.message("invalid"))
        self.phone.failure = TelegramError("bad", code=400, permanent=True)
        await self.pump("out:owner")
        self.phone.failure = None
        self.store.enqueue("clock","owner","remind",{"title":"Cheile"})
        await self.pump()
        self.assertEqual(self.phone.sent[-1]["text"], "⏰ Cheile")
        self.assertEqual(self.store.get("last_delivery_error:out:owner")["code"], 400)

    async def test_new_message_reactivates_blocked_queue(self):
        self.phone.failure = TelegramError("blocked", code=403, permanent=True)
        await self.send("/start")
        self.assertFalse(self.store.get("active:owner"))
        self.phone.failure = None
        self.reopen()
        await self.send(label("idea"))
        self.assertEqual(len(self.phone.sent), 2)
        self.assertEqual(self.phone.sent[-1]["text"], self.ai.idea)

    async def test_proactive_text_fallback_also_resets_deadline(self):
        await self.send("/start")
        self.store.set("ping", self.time-1)
        self.app.maintain()
        await self.pump("in:owner")
        self.phone.failure = TelegramError("bad markup", code=400, permanent=True)
        await self.app.process(self.app.ready("out:owner"))
        self.phone.failure = None
        await self.pump()
        self.app.maintain()
        self.assertGreater(self.store.get("ping"), self.time + cal.DAY)
        self.assertIsNone(self.store.by_id("ping"))

    async def test_failed_demo_turn_and_retry_leave_no_data_on_exit(self):
        await self.send("/test_mama", ADMIN)
        self.ai.error = ValueError("private")
        reply = await self.send("Adnotare privată", ADMIN)
        self.assertIn("Mai încearcă", str(reply))
        self.assertTrue(self.store.get(button(reply, "Mai încearcă").split(":", 1)[1]))
        await self.send("/gata", ADMIN)
        self.assertFalse(list(self.store.db.execute("SELECT key FROM state WHERE key LIKE 'retry:%'")))
        self.assertNotIn("Adnotare privată", str(list(self.store.db.execute("SELECT * FROM state"))))
        self.assertNotIn("Adnotare privată", str(self.store.jobs()))

    async def test_failed_generation_does_not_forget_image(self):
        self.ai.error = AssistantError("private")
        self.app.receive(self.image("navy"))
        await self.pump()
        self.time += 4
        await self.pump()
        retry = button(next(m for m in self.phone.sent if "Mai încearcă" in str(m)), "Mai încearcă")
        self.ai.error = None
        self.reopen()
        reply = await self.send(callback=retry)
        self.assertEqual(reply["text"], self.ai.post)
        self.assertEqual(self.count(), 1)
        self.assertNotIn("private", str(self.phone.sent))
        self.assertEqual(sum(m["chat_id"] == ADMIN for m in self.phone.sent), 1)

    async def test_broker_cannot_act_on_stale_metadata(self):
        report = self.report()
        key = reports.latest(self.inbox).key
        with patch.object(publishing, "decide") as decide:
            self.assertEqual(broker.execute({"action":"approve", "data":{"key": key}}, inbox=self.inbox), "reviewed")
            decide.assert_called_once_with(reports.latest(self.inbox).ref, True)
            report.write_bytes(b"edited")
            with self.assertRaises(publishing.Conflict):
                broker.execute({"action":"approve", "data":{"key": key}}, inbox=self.inbox)
            self.assertEqual(decide.call_count, 1)

    async def test_legacy_migration_and_online_backup(self):
        old = self.root / "old"
        vault = old / "data/photo_vault"
        vault.mkdir(parents=True)
        data = {"version":2, "users":{str(ADMIN):{"active":True}, str(OWNER):{
            "active": True, "tasks":[{"due":self.time+400,"title":"Cafea"}]}}, "offset":128}
        (old / "state.json").write_text(json.dumps(data))
        name = "a"*64 + ".png"
        (vault / name).write_bytes(png())
        (vault / "index.json").write_text(json.dumps([{"file_path":"/tmp/" + name, "description": "Grădină"}]))
        for _ in range(2):
            migrate.migrate(self.store, old, ADMIN, OWNER, self.inbox, self.time)
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.agenda("owner")), 1)
        self.assertEqual(intake.offset(self.store, self.time), 128)
        self.store.backup(self.root / "restored.sqlite")
        restored = Store(self.root / "restored.sqlite")
        try:
            self.assertEqual(restored.agenda("owner"), self.store.agenda("owner"))
            key = restored.choose("owner", "vara", self.time)[0]
            self.assertEqual(restored.image("owner", key), photos.normalize(png()))
        finally:
            restored.close()

    async def test_transaction_rolls_back_turn_when_output_insert_fails(self):
        self.app.receive(self.update("/start"))
        job = self.app.ready("in:owner")
        with patch.object(self.app, "out", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                await self.app.turn(job)
        self.assertIsNotNone(self.store.by_id(job.name))
        self.assertFalse(self.store.get("conversation:owner"))
        self.reopen()
        await self.pump()
        self.assertEqual(len(self.phone.sent), 1)


class CalendarTests(unittest.TestCase):
    def test_dst_windows(self):
        for month, day in ((3, 26), (3, 28), (10, 23), (10, 24), (12, 31)):
            for hour in range(24):
                now = datetime(2026, month, day, hour, 9, tzinfo=cal.RO).timestamp()+.9
                for _ in range(5):
                    future = cal.next_ping(now)
                    self.assertTrue(cal.daytime(future))
                    self.assertTrue(48*3600 <= future-now <= 72*3600)
        for ambiguous in ("2026-03-29T03:30", "2026-10-25T03:30"):
            with self.assertRaises(ValueError):
                cal.parse_due(ambiguous, 0)
