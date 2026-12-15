"""Private Telegram gateway and verified GitHub changes, without external writes."""
import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, AsyncMock, patch

import requests

from vps import pensiune_chat as chat, telegram_reports as bot, owner


class GithubTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    @patch.object(bot.github, "request")
    def test_exact_merge(self, request):
        github = bot.github
        ref = dict(number=4, sha="a"*40, base="b"*40, branch="auto/seo-2026-12-21")
        repo = {"full_name": github.REPO}
        pr = dict(base=dict(repo=repo, ref="master", sha=ref["base"]),
                  head=dict(repo=repo, ref=ref["branch"], sha="bad"), state="open")
        request.return_value = pr
        with self.assertRaises(github.Conflict):
            github.decide(ref, True)
        request.assert_called_once()
        pr["head"]["sha"] = ref["sha"]
        request.side_effect = [pr, {"merged": True}, pr, {"state": "closed"}]
        github.decide(ref, True)
        request.assert_called_with("PUT", "pulls/4/merge", sha=ref["sha"], merge_method="merge")
        github.decide(ref, False)
        request.assert_called_with("PATCH", "pulls/4", state="closed")

    @patch.object(bot.github, "request")
    @patch.object(bot.github, "site_changes")
    def test_confirmed_sync_and_retry(self, changes, request):
        github = bot.github
        facts = chat.load_facts()
        proposal, _ = bot.github.proposal(facts, {"policies.check_out_by": "10:30"}, "10:30")
        path = self.root / "facts.json"
        path.write_text(json.dumps(facts))
        base = {"object": {"sha": "base"}}
        repo = {"full_name": github.REPO}
        branch = "auto/facts-" + proposal["nonce"]
        pr = dict(base=dict(repo=repo, ref="master", sha="base"),
                  head=dict(repo=repo, ref=branch, sha="commit"), state="open")
        remote = dict(type="file", encoding="base64", sha="blob",
                      content=github.base64.b64encode(json.dumps(proposal["facts"]).encode()).decode())
        changes.side_effect = [{github.FILE: json.dumps(proposal["facts"]), "index.html": "updated"}, {}]
        request.side_effect = [base, None, {"tree": {"sha": "old"}}, {"sha": "new"}, None,
                               {"sha": "commit"}, {}, {"parents": [{"sha": "base"}], "tree": {"sha": "new"}},
                               [], {"number": 7}, pr, {"merged": True}, requests.Timeout()]
        with self.assertRaises(requests.Timeout):
            github.sync_facts(path, proposal)
        self.assertEqual([x["path"] for x in request.call_args_list[3].kwargs["tree"]],
                         [github.FILE, "index.html"])
        self.assertEqual(json.loads(path.read_text()), facts)
        request.reset_mock()
        request.side_effect = [base, remote]
        github.sync_facts(path, proposal)
        self.assertTrue(all(call.args[0] == "GET" for call in request.call_args_list))
        self.assertEqual(json.loads(path.read_text(encoding="utf8")), proposal["facts"])


    def test_rate_policy_validation(self):
        facts = chat.load_facts()
        p, summary = bot.github.proposal(facts, {"rooms.double.from_ron_per_room_night": "260",
                                                "policies.cancellation": "9"}, "260 lei și 9 zile")
        self.assertIn("260", summary)
        self.assertNotIn("rooms.", summary)
        self.assertEqual(p["facts"]["rooms"]["published_examples_ron"]["double_two_nights"], 520)
        self.assertIn("9 zile", p["facts"]["policies"]["cancellation"])
        for key in ["name", "direct_booking.email", "policies.check_in_after",
                    "rooms.double.from_ron_per_room_night"]:
            with self.assertRaises(ValueError):
                bot.github.proposal(facts, {key: "999"}, "260")


class FakeTelegram:
    def __init__(self):
        self.calls = []
        self.download = AsyncMock(return_value=b"\xff\xd8sample")

    async def __call__(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if method.startswith("send"):
            return {"message_id": 1000 + len(self.calls), "date": int(time.time())}
        return True

    def sent(self):
        return [v for k, v in self.calls if k == "sendMessage"]


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for setting in (patch.dict(os.environ, {"ADMIN_CHAT_ID": "1", "OWNER_CHAT_ID": "2"}),
                        patch.object(bot.memory, "DATA", self.root / "data"),
                        patch.object(bot, "STATE", self.root / "state.json"),
                        patch.object(bot.reports, "INBOX", self.root)):
            setting.start()
            self.addCleanup(setting.stop)
        self.api = FakeTelegram()
        self.bot = bot.Bot(self.api)
        self.ai = Mock(return_value={"kind": "answer", "answer": "Bună!"})
        model = patch.object(chat, "ask_codex", self.ai)
        model.start()
        self.addCleanup(model.stop)

    def update(self, uid, text="", mid=1, **fields):
        return {"message": {"chat": {"type": "private", "id": uid}, "from": {"id": uid},
                            "text": text, "message_id": mid, **fields}}

    async def drain(self):
        self.bot.tick()
        if self.bot.background:
            await asyncio.gather(*list(self.bot.background.values()))

    async def send(self, uid, text="", **fields):
        await self.bot.receive(self.update(uid, text, **fields))
        await self.drain()

    async def click(self, uid, data):
        await self.bot.receive(dict(callback_query={"from": {"id": uid}, "id": "test", "data": data,
                                                  "message": self.update(uid)["message"]}))
        await self.drain()

    async def test_roles_and_menus(self):
        await self.bot.commands()
        scopes = {k["scope"].get("chat_id"): k["commands"] for _, k in self.api.calls}
        self.assertEqual(scopes["2"], [])
        self.assertEqual([x["command"] for x in scopes["1"]], list(bot.COMMANDS))
        await self.send(3, "/start invitation")
        await self.send(1, "/raport", chat={"id": 1, "type": "group"})
        await self.send(1, "/test_mama", **{"from": {"id": 2}})
        self.assertFalse(self.bot.users)
        await self.send(2, "/raport")
        self.assertEqual(self.api.sent()[0]["reply_markup"], owner.keyboard())
        self.assertEqual(len(owner.keyboard()["keyboard"]), 4)
        self.assertNotIn("raport", self.api.sent()[-1]["text"])
        self.ai.assert_not_called()

    async def test_demo_session_and_exit(self):
        await self.send(1, "tehnic")
        await self.send(1, "/test_mama")
        self.assertEqual(self.api.sent()[-1]["reply_markup"], owner.keyboard(True))
        await self.send(1, "Bună")
        self.assertEqual(self.ai.call_args.args[0], "demo")
        self.assertEqual(self.ai.call_args.args[2]["history"], [])
        self.assertNotIn("report", self.ai.call_args.args[2])
        await self.click(1, "owner:reset")
        self.assertTrue(self.bot.sessions["demo"].history)
        await self.click(1, "demo:reset")
        self.assertNotIn("demo", self.bot.sessions)
        self.assertTrue(self.bot.sessions["admin"].history)
        await self.send(1, owner.EXIT)
        self.assertEqual(self.api.sent()[-1]["reply_markup"], {"remove_keyboard": True})
        self.assertEqual(self.bot.role("1"), "admin")

    async def test_reports_only_admin_and_stale_buttons(self):
        day = "2026-12-15"
        ref = dict(number=4, sha="a"*40, base="b"*40, branch="auto/seo-"+day,
                   report=hashlib.sha256(b"R").hexdigest())
        report = self.root / f"weekly-{day}.md"
        report.write_text("R")
        report.with_suffix(".md.json").write_text(json.dumps(ref))
        self.bot.users.update({"1":{"active":True}, "2":{"active":True}})
        await self.drain()
        await self.bot.report(automatic=True)
        self.assertEqual([p["chat_id"] for p in self.api.sent()], ["1"])
        buttons = self.api.sent()[0]["reply_markup"]["inline_keyboard"][0]
        with patch.object(bot.github, "decide") as decide:
            for index in (0, 1):
                key = buttons[index]["callback_data"]
                await self.click(2, key)
                await self.click(2, key.replace("admin:", "owner:"))
                report.write_text("changed")
                await self.click(1, key)
                decide.assert_not_called()
                report.write_text("R")
                await self.click(1, key)
                decide.assert_called_once_with(ref, index == 0)
                decide.reset_mock()

    async def test_analysis_trigger_only_admin(self):
        with patch.object(bot.reports, "start_analysis") as start:
            await self.send(2, "/analiza")
            await self.send(1, "/analiza", forward_origin=True)
            start.assert_not_called()
            await self.send(1, "/analiza")
            await self.send(1, "/analiza")
            start.assert_called_once()

    async def test_album_persists_debounces_and_orders(self):
        photo = [dict(width=100, height=200, file_id="x")]
        for mid in (8, 3, 3):
            await self.send(2, "", mid=mid, photo=photo, media_group_id="g")
        self.ai.assert_not_called()
        self.bot = bot.Bot(self.api)
        job = self.bot.users["2"]["queue"][0]
        self.assertAlmostEqual(job["due"] - time.time(), 2, delta=0.6)
        self.assertEqual([p["id"] for p in job["parts"]], [3, 8])
        job["due"] = 0
        self.ai.side_effect = [{"images": [dict(kind="screenshot", summary="Turist")] * 2, "cover": 0},
                               {"kind": "guest", "copy_text": "Vă așteptăm la telefon."}]
        await self.drain()
        self.assertEqual(self.api.sent()[-1]["text"], "Vă așteptăm la telefon.")
        self.assertEqual(len(self.ai.call_args_list[0].args[3]), 2)
        self.assertFalse((bot.memory.DATA / "photo_vault").exists())
        self.assertFalse(self.bot.users["2"]["queue"])

    async def test_reset_after_restart(self):
        await self.send(1, "a")
        await self.send(2, "b")
        self.bot.users["2"]["recent_messages"].update({str(i): time.time() for i in range(250)})
        self.bot.users["2"]["tasks"] = [{"id":1, "due":time.time()+300, "title":"Test"}]
        self.bot.save()
        self.bot = bot.Bot(self.api)
        await self.click(2, "owner:reset")
        deleted = [v for k,v in self.api.calls if k == "deleteMessages"]
        self.assertEqual(len(deleted), 3)
        self.assertTrue(all(v["chat_id"] == "2" and len(v["message_ids"]) <= 100 for v in deleted))
        self.assertTrue(self.bot.users["1"]["recent_messages"])
        self.assertTrue(self.bot.users["2"]["tasks"])

    async def test_reminders_independent_of_model(self):
        self.bot.users["2"] = dict(active=True, tasks=[dict(id="x", title="Cafea", due=time.time()-1)])
        self.bot.save()
        self.bot = bot.Bot(self.api)
        self.bot.background["turn:2"] = asyncio.create_task(asyncio.sleep(0))
        await self.drain()
        self.assertEqual(self.api.sent()[-1]["text"], "⏰ Cafea")
        self.assertEqual(bot.Bot(self.api).users["2"]["tasks"], [])

    async def test_voice_and_recovery(self):
        self.api.download.return_value = "Salut din Moieciu"
        self.ai.side_effect = [chat.CreditsExhausted(), {"kind":"answer", "answer":"Bună!"}]
        await self.send(2, voice={"file_id":"x"})
        self.assertEqual(self.ai.call_args.args[2]["message"], "Salut din Moieciu")
        self.assertFalse(chat.JARGON.search(self.api.sent()[-1]["text"]))
        await self.send(2, "Salut")
        self.assertEqual(self.api.sent()[-1]["text"], "Bună!")

    async def test_schedule_and_late_generation(self):
        self.bot.users["2"] = dict(active=True, next_ping=1)
        inside = bot.datetime(2026, 12, 21, 18, 29, tzinfo=owner.RO)
        late = inside.replace(minute=31)
        with patch.object(bot, "now", side_effect=[inside, inside, late]):
            self.ai.return_value = {"kind": "challenge", "answer": "O provocare!"}
            await self.bot.process("2", {"event": "proactive"})
        self.assertFalse(self.api.sent())
        with patch.object(bot, "now", return_value=inside):
            await self.bot.process("2", {"event":"proactive"})
        self.assertEqual(self.api.sent()[-1]["chat_id"], "2")
        self.assertGreater(self.bot.users["2"]["next_ping"], inside.timestamp())

    async def test_repeated_callback_cannot_publish_twice(self):
        self.ai.return_value = dict(kind="change", changes=[dict(
            field="rooms.double.from_ron_per_room_night", value="290")], effective_date="")
        with patch.object(bot.github, "sync_facts") as sync:
            await self.send(2, "Modifică tariful dublei la 290")
            key = self.api.sent()[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
            await self.click(1, key)
            await self.click(2, key + "x")
            sync.assert_not_called()
            await self.click(2, key)
            await self.click(2, key)
            sync.assert_called_once()



    async def test_forwarded_media_cannot_be_a_command(self):
        image = [{"width":100, "height":100, "file_id":"x"}]
        await self.send(1, "/test_mama", photo=image, media_group_id="g")
        self.bot.users["1"]["queue"][0]["due"] = 0
        self.ai.side_effect = [dict(images=[dict(kind="irrelevant", summary="Cerc")], cover=0),
                               dict(kind="answer", answer="un cerc")]
        await self.drain()
        self.assertEqual(self.bot.role("1"), "admin")
        self.assertEqual(self.api.sent()[-1]["text"], "un cerc")

    async def test_quoted_old_photo_and_reset_do_not_cross_users(self):
        image = [{"width":100, "height":100, "file_id":"x"}]
        vision = dict(images=[dict(kind="screenshot", summary="Întrebare")], cover=0)
        draft = dict(kind="guest", copy_text="Bună ziua!")
        self.ai.side_effect = [vision, draft, vision, draft, dict(kind="detail"), vision,
                               dict(kind="answer", answer="În stânga.")]
        await self.send(2, photo=image, mid=14)
        await self.send(2, photo=image, mid=15)
        await self.send(2, "Ce apare în colț?", reply_to_message={"message_id":14})
        original = self.ai.call_args_list[0].args[3][0]
        self.assertEqual(original, self.ai.call_args_list[-2].args[3][0])
        other = bot.vault.cache(b"\xff\xd8other")
        await self.click(2, "owner:reset")
        self.assertFalse(original.exists())
        self.assertTrue(bot.vault.path_for(other, True).exists())

    async def test_legacy_state_and_outage_retry(self):
        bot.memory.save(bot.STATE, {"offset":123, "users":{"1":{"active":True, "delivered":"2026-12-15",
            "demo":{"drafts":{"old":{}}}}, "2":{"active":True, "tasks":[{"title":"Flori","due":1,"id":2}]}}})
        self.bot = bot.Bot(self.api)
        self.assertEqual(self.bot.role("1"),"admin")
        self.assertEqual(self.bot.state["offset"],123)
        self.assertNotIn("demo", self.bot.users["1"])
        with patch.object(self.bot, "send", side_effect=requests.Timeout()):
            with self.assertRaises(requests.Timeout):
                await self.bot.reminders("2", "owner")
        self.assertGreater(self.bot.users["2"]["tasks"][0]["retry"], time.time())
