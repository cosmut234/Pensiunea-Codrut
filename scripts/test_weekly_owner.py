"""Exercise the same engine for the owner and the sandbox, with typed Codex responses."""
import base64
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from vps import chat_worker as worker, owner, owner_memory as memory, pensiune_chat as chat
from vps import photo_vault as vault, telegram_tools as transport

MON = datetime(2026, 12, 21, 12, tzinfo=owner.RO)
POST = dict(kind="post", answer="", copy_text="Un răgaz la munte. Ne auzim la +40 742 599 860.")
PHOTO = dict(kind="photo", safe=True, season="iarna", summary="Pomi albi lângă pensiune.")
SHOT = dict(kind="screenshot", safe=False, season="", summary="Întreabă despre camere.")
GREETING = dict(kind="answer", answer="Cu ce te ajut?", copy_text="")
JPEG = b"\xff\xd8sample"


def actions(reply):
    return {b["callback_data"].split(":")[1]: b["callback_data"].split(":", 1)[1]
            for row in reply["reply_markup"]["inline_keyboard"] for b in row}


class HostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        data = patch.object(memory, "DATA", Path(temp.name))
        data.start()
        self.addCleanup(data.stop)
        self.state = {}
        self.ai = chat.Conversation("owner")
        self.ai.ask = AsyncMock()
        self.engine = owner.Engine("owner", self.state, self.ai, MON)

    def simulate(self):
        self.engine = owner.Engine("demo", self.state, self.ai, MON)

    async def photo(self, images, result=POST, cover=1):
        self.ai.ask.side_effect = [dict(images=images, cover=cover), result]
        names = [vault.cache(JPEG+bytes([i])) for i in range(len(images))]
        return await self.engine.turn(names=names, ids=list(range(len(images))))

    async def test_publish_album_direct_and_once(self):
        reply = await self.photo([PHOTO, PHOTO], cover=2)
        self.assertIn("fotografia 2", reply["text"])
        self.assertIn("0742 599 860", reply["text"])
        self.assertEqual(len(self.engine.vault.read()), 2)
        self.assertEqual(set(actions(reply)), {"short","again","copy","posted","reset"})
        clean = await self.engine.click(actions(reply)["copy"])
        self.assertEqual(clean, {"text": "Un răgaz la munte. Ne auzim la 0742 599 860."})
        self.ai.ask.side_effect = [POST]
        variant = await self.engine.click(actions(reply)["short"])
        await self.engine.click(actions(variant)["posted"])
        self.assertEqual((await self.engine.click(actions(reply)["posted"]))["text"], owner.EXPIRED)
        self.assertEqual(memory.profile()["weekly_posts_count"], 1)
        self.assertTrue(all(i["last_used_at"] for i in self.engine.vault.read()))

    async def test_mixed_album_excludes_screenshots(self):
        reply = await self.photo([SHOT, PHOTO, dict(PHOTO, safe=False)], cover=1)
        self.assertIn("fotografia 2", reply["text"])
        self.assertEqual(len(self.engine.vault.read()), 1)
        self.assertEqual(self.ai.ask.call_args.args[1]["visual"], [PHOTO["summary"]])

    async def test_visual_recheck_only_for_new_detail(self):
        await self.photo([SHOT, SHOT], dict(kind="guest", copy_text="Sunați-ne când puteți."))
        self.ai.ask.side_effect = [GREETING, dict(kind="detail"), dict(images=[SHOT], cover=0), GREETING]
        await self.engine.turn("Reformulează")
        self.assertEqual(len(self.ai.ask.call_args.args), 2)
        self.assertEqual(len(self.ai.history[0]["visual"]), 2)
        await self.engine.turn("Ce apare în colț?", quoted=1)
        tasks = [c.args[0] for c in self.ai.ask.call_args_list]
        self.assertEqual(tasks, ["vision","guest","route","route","vision","detail"])
        self.assertEqual(len(self.ai.ask.call_args_list[-2].args[2]), 1)
        self.assertFalse(self.engine.vault.read())

    async def test_spam_and_irrelevant(self):
        for img, kind in [(SHOT, "spam"), (dict(SHOT, kind="irrelevant"), "answer")]:
            result = await self.photo([img], dict(kind=kind, answer="Verifică expeditorul.", copy_text=""))
            self.assertEqual(set(actions(result)), {"reset"})
        self.assertFalse(self.engine.vault.read())

    async def test_copy_only_for_real_draft(self):
        self.ai.ask.side_effect = [dict(GREETING, copy_text="un salut"), dict(kind="guest"),
                                   dict(GREETING, copy_text="  ")]
        for request in ("Salut", "Ce răspund?"):
            self.assertEqual(set(actions(await self.engine.turn(request))), {"reset"})

    async def test_output_guard_and_repair(self):
        for phrase in ("GitHub", "PR", "JSON", "SEO", "Azure", "API", "Codex", "token", "/raport",
                       "Avem camere libere", "Vă confirmăm rezervarea"):
            with self.assertRaises(ValueError):
                self.engine.reply(phrase)
        self.ai.ask.side_effect = [dict(kind="post"), dict(POST, copy_text=" "), POST]
        self.assertIn("copy", actions(await self.engine.turn("Scrie o postare")))

    async def test_demo_cannot_write_real_files_or_github(self):
        self.simulate()
        reply = await self.photo([PHOTO])
        self.assertTrue(actions(reply)["copy"].startswith("copy:"))
        await self.engine.click(actions(reply)["posted"])
        self.assertEqual(self.state["preferences"]["streak_weeks"], 1)
        with patch.object(owner.github, "sync_facts") as sync:
            result = self.engine.change(dict(changes=[dict(field="policies.check_out_by", value="10:30")],
                                             effective_date=""), "plecare 10:30")
            await self.engine.click(actions(result)["save"])
            sync.assert_not_called()
        self.assertEqual(self.state["trial_facts"]["policies"]["check_out_by"], "10:30")
        self.assertFalse((memory.DATA / "owner_profile.json").exists())
        self.assertFalse((memory.DATA / "photo_vault").exists())

    async def test_wheel_and_proactive(self):
        wheel = next(iter(owner.MENU))
        self.ai.ask.side_effect = [dict(kind="challenge", answer="30 de secunde", copy_text="")]
        empty = await self.engine.turn(wheel)
        self.assertEqual(set(actions(empty)), {"wheel","reset"})
        for i in range(2):
            self.engine.vault.store(vault.cache(JPEG+bytes([i])), PHOTO, MON)
        self.ai.ask.side_effect = [POST, POST, POST]
        reply = await self.engine.turn(wheel)
        other = await self.engine.click("wheel")
        self.assertNotEqual(reply["photo"], other["photo"])
        await self.engine.click(actions(reply)["posted"])
        self.assertEqual(self.engine.vault.choose(MON)[0], other["photo"].name)
        await self.engine.click(actions(other)["posted"])
        self.assertEqual(self.engine.vault.choose(MON+timedelta(days=13)), (None, None))
        self.assertTrue(self.engine.vault.choose(MON+timedelta(days=14))[0])
        self.assertEqual(self.engine.vault.choose(MON.replace(month=8)), (None,None))
        self.engine.now = MON+timedelta(days=15)
        self.assertTrue((await self.engine.turn(event="proactive"))["photo"].exists())

    async def test_reminders_are_persistent_and_cancellable(self):
        reply = self.engine.reminder(dict(due="2026-12-22T09:30", title="Sună furnizorul"))
        self.assertIn("09:30", reply["text"])
        self.assertEqual(datetime.fromtimestamp(self.state["tasks"][0]["due"], owner.RO).hour, 9)
        self.assertIn("Sună", self.engine.agenda()["text"])
        await self.engine.click(actions(reply)["cancel"])
        self.assertFalse(self.state["tasks"])
        for stamp in ("2026-12-21T11:00", "2027-03-28T03:30", "2027-10-31T03:30"):
            with self.assertRaises(ValueError):
                owner.local_due(stamp, MON)

    async def test_preference_and_last_six_pairs(self):
        self.ai.ask.return_value = dict(GREETING, preference=dict(field="preferred_name",value="Ana"))
        for i in range(8):
            await self.engine.turn(f"Spune-mi Ana {i}")
        self.assertEqual(memory.profile()["preferred_name"], "Ana")
        self.assertEqual(len(self.ai.history), 6)
        self.assertTrue(self.ai.history[0]["user"].endswith("2"))
        self.assertFalse(memory.learn(self.engine.preferences, dict(field="preferred_name",value="Elena"), "Salut"))

    def test_expiry_preserves_archive(self):
        cached = vault.cache(JPEG)
        path = vault.path_for(cached, True)
        permanent = self.engine.vault.store(cached, PHOTO, MON)
        os.utime(path, (MON.timestamp(), MON.timestamp()))
        vault.sweep(MON + timedelta(days=7))
        self.assertFalse(path.exists())
        self.assertTrue(self.engine.vault.path(permanent).exists())
        with self.assertRaises(ValueError):
            vault.path_for("../other.png", True)

    def test_weekly_rollover_and_gap(self):
        p = memory.profile()
        for delta, streak, posts in ((0,1,1),(3,1,2),(7,2,1),(21,1,1)):
            memory.progress(p, MON.date()+timedelta(days=delta), True)
            self.assertEqual((p["streak_weeks"],p["weekly_posts_count"]), (streak,posts))

    def test_elapsed_schedule_across_dst(self):
        for date in ((2026,3,27),(2026,10,23),(2026,12,25)):
            for hour in range(24):
                start = datetime(*date, hour, tzinfo=owner.RO)
                stamp = owner.next_ping(start)
                self.assertTrue(48*3600 <= stamp - start.timestamp() <= 72*3600)
                self.assertTrue(owner.in_window(datetime.fromtimestamp(stamp, owner.RO)))


class WorkerTests(unittest.TestCase):
    @patch.dict(os.environ, {"GROQ_API_KEY":"test"})
    @patch.object(transport.requests, "post")
    def test_groq_only_romanian(self, post):
        post.return_value.json.return_value = {"text":"  Bună  "}
        self.assertEqual(transport.transcribe(b"audio"), "Bună")
        self.assertEqual(post.call_args.kwargs["data"], {"model":"whisper-large-v3-turbo","language":"ro"})
        self.assertIn("api.groq.com", post.call_args.args[0])

    @patch.dict(os.environ, {"ADMIN_CHAT_ID":"1", "OWNER_CHAT_ID":"2", "CHAT_MODEL":"test"})
    @patch.object(worker.subprocess, "run")
    def test_effort_skill_selection_and_images(self, run):
        packet = dict(role="demo", user="1", context={"message":"test"})
        run.return_value = subprocess.CompletedProcess([], 0, stdout="{}")
        for task in ("vision","route","post","guest","offer","challenge","proactive"):
            images = [base64.b64encode(JPEG).decode()] if task == "vision" else []
            worker.answer(dict(packet, task=task, images=images))
            args, prompt = run.call_args.args[0], run.call_args.kwargs["input"]
            self.assertEqual("--image" in args, task == "vision")
            effort = "low" if task in ("route","guest") else "medium"
            self.assertIn(f'model_reasoning_effort="{effort}"', args)
            self.assertIn("--ephemeral", args)
            self.assertIn("--output-schema", args)
            self.assertEqual("# Postări și oferte" in prompt, task in ("post","offer","proactive"))
            self.assertEqual("# Mesaj pentru turist" in prompt, task in ("guest","offer"))
            self.assertEqual("# Citirea imaginilor" in prompt, task == "vision")
        for role, uid in (("admin","2"),("owner","1"),("demo","2"),("unknown","1")):
            with self.assertRaises(PermissionError):
                worker.build_prompt(dict(packet, task="route", user=uid, role=role))
        run.return_value = subprocess.CompletedProcess([], 1, stderr="Your workspace is out of credits.")
        with self.assertRaises(chat.CreditsExhausted):
            worker.answer(dict(packet, task="route"))


    @patch.dict(os.environ, {"ADMIN_CHAT_ID":"1", "OWNER_CHAT_ID":"2"})
    @patch.object(chat.socket, "AF_UNIX", 1, create=True)
    @patch.object(chat.socket, "socket")
    def test_wire_format_for_two_images(self, socket):
        import io
        connection = socket.return_value.__enter__.return_value
        connection.makefile.return_value = io.BytesIO(b'{"result":{"cover":1}}\n')
        with tempfile.TemporaryDirectory() as work:
            photo = Path(work)/"photo.jpg"
            photo.write_bytes(JPEG)
            result = chat.ask_codex("demo", "vision", {"q":"În poză?"}, [photo,photo])
        packet = json.loads(b"".join(c.args[0] for c in connection.sendall.call_args_list))
        self.assertEqual(result["cover"], 1)
        self.assertEqual(packet["user"], "1")
        self.assertEqual(packet["role"], "demo")
        self.assertEqual([base64.b64decode(v) for v in packet["images"]], [JPEG, JPEG])
