"""Offline editorial turns through intake, SQLite and the real model validators."""
import json
import unittest

import test_gazda_flow as flow
from gazda import guard, photos, worker
from gazda.conversation import telegram_parts


TABLE = dict(flow.PHOTO, summary="Masă de biliard cu postav verde.", tags=["biliard"])
BALLS = dict(flow.PHOTO, summary="Bile colorate pe masa de biliard.", tags=["biliard"])
FIRST = "Așezați tacul și urmăriți bila."
SECOND = "Cine pierde la biliard cere imediat revanșa."
FEEDBACK = "Pai ce postare e asta??? Cum sa postez asa cv"


class LocalModel(flow.Model):
    def ask(self, task, ctx, images):
        ctx = guard.prepare(task, ctx)
        result = super().ask(task, ctx, images)
        if task == "route":
            result = {"text": "", "due": "", "title": "", "changes": {},
                      "effective_date": "", "preference": "", **result}
        return worker.answer(task, ctx, images, generate=lambda *args: result)


class Editorial(unittest.IsolatedAsyncioTestCase):
    # Reuse the phone and database fixture without inheriting the flow tests.
    reopen = flow.Flows.reopen
    update = flow.Flows.update
    image = flow.Flows.image
    pump = flow.Flows.pump
    send = flow.Flows.send

    def setUp(self):
        flow.Flows.setUp(self)
        self.app.ai = self.ai = LocalModel()

    async def billiards(self, album=False):
        self.ai.post = FIRST
        self.ai.images = [TABLE]
        if album:
            self.ai.images = [BALLS, TABLE]  # The fixture picks the last frame as cover.
            self.app.receive(self.image("red", "pool"))
        self.app.receive(self.image("green", "pool" if album else None))
        self.time += 3
        await self.pump()
        draft = self.phone.sent[-1]
        self.assertEqual(draft["text"], FIRST)
        self.ai.calls.clear()
        self.ai.post = SECOND
        return draft

    def check_rewrite(self, reply, previous, visual, request=None):
        tasks = [task for task, _, _ in self.ai.calls]
        self.assertEqual(tasks, ["route", "post"] if request else ["post"])
        ctx = self.ai.calls[-1][1]
        if request:
            self.assertEqual(self.ai.calls[0][1]["text"], request)
            self.assertEqual(ctx["text"], request)
        self.assertEqual(reply["text"], self.ai.post)
        with self.subTest(field="previous"):
            self.assertEqual(ctx.get("previous"), previous)
        with self.subTest(field="visual"):
            self.assertEqual(ctx.get("visual"), visual)

    def used_photos(self):
        rows = self.store.db.execute("SELECT meta FROM photos WHERE scope='owner' AND used IS NOT NULL")
        return [json.loads(meta)["summary"] for (meta,) in rows]

    async def test_model_can_rewrite_immediately_on_negative_feedback(self):
        await self.billiards()
        self.ai.route = dict(kind="post")
        variant = await self.send(FEEDBACK)
        self.check_rewrite(variant, FIRST, [TABLE], FEEDBACK)
        self.assertEqual(self.ai.calls[0][1].get("previous"), FIRST)

    async def test_real_feedback_then_text_revision_after_restart(self):
        original = await self.billiards()
        self.ai.route = dict(kind="answer", text="Cum ai vrea să sune?")
        answer = await self.send(FEEDBACK)
        self.assertEqual(answer["text"], self.ai.route["text"])
        self.assertEqual([task for task, _, _ in self.ai.calls], ["route"])
        self.reopen()
        self.ai.calls.clear()
        self.ai.route = dict(kind="post")
        request = "Fa alta pt masa de biliard"
        variant = await self.send(request)
        self.check_rewrite(variant, FIRST, [TABLE], request)
        self.assertIn(FEEDBACK, str(self.ai.calls[-1][1]["history"]))
        await self.send(callback=flow.button(variant, "Am postat"))
        self.assertEqual(self.used_photos(), [TABLE["summary"]])
        await self.send(callback=flow.button(original, "Am postat"))
        self.assertEqual(self.store.get("conversation:owner")["posts"], 1)

    async def test_voice_rewrites_latest_variant_with_entire_album(self):
        first = await self.billiards(album=True)
        variant = await self.send(callback=flow.button(first, "Altă variantă"))
        self.assertEqual(variant["text"], SECOND)
        self.reopen()
        self.ai.calls.clear()
        self.ai.route = dict(kind="post")
        self.ai.post = "La masa de biliard, ultima partidă e mereu penultima."
        self.phone.transcript = "Parcă aș râde un pic mai mult citind-o."
        reply = await self.send(voice={"file_id": "mic", "file_size": 450})
        self.check_rewrite(reply, SECOND, [TABLE, BALLS], self.phone.transcript)
        await self.send(callback=flow.button(reply, "Am postat"))
        self.assertCountEqual(self.used_photos(), [TABLE["summary"], BALLS["summary"]])

    async def test_old_button_revises_and_marks_only_its_own_photos(self):
        first = await self.billiards(album=True)
        self.ai.images = [flow.PHOTO]
        self.ai.post = "Cafeaua de dimineață pe terasă."
        self.app.receive(self.image("blue"))
        await self.pump()
        self.assertEqual(self.phone.sent[-1]["text"], self.ai.post)
        self.reopen()
        self.ai.calls.clear()
        self.ai.post = SECOND
        variant = await self.send(callback=flow.button(first, "Altă variantă"))
        self.check_rewrite(variant, FIRST, [TABLE, BALLS])
        self.assertFalse(self.used_photos())
        await self.send(callback=flow.button(variant, "Am postat"))
        self.assertCountEqual(self.used_photos(), [TABLE["summary"], BALLS["summary"]])

    async def test_new_post_starts_without_previous_text_or_photos(self):
        await self.billiards()
        self.ai.route = dict(kind="new_post")
        self.ai.post = "O cafea pe terasă, cu muntele în depărtare."
        reply = await self.send("Acum scrie o postare despre cafeaua pe terasă.")
        self.assertEqual([task for task, _, _ in self.ai.calls], ["route", "post"])
        ctx = self.ai.calls[-1][1]
        self.assertFalse(ctx.get("previous"))
        self.assertFalse(ctx.get("visual"))
        self.assertNotIn(FIRST, str(ctx))
        self.assertNotIn("biliard", str({k: v for k, v in ctx.items() if k != "facts"}))
        self.assertEqual(reply["text"], self.ai.post)
        await self.send(callback=flow.button(reply, "Am postat"))
        self.assertEqual(self.store.get("conversation:owner")["posts"], 1)
        self.assertFalse(self.used_photos())

    async def test_forwarded_guest_request_and_reply_stay_private(self):
        await self.billiards()
        self.ai.route = dict(kind="post")
        private = "Scrie o postare despre aniversarea bunicii mele."
        self.ai.guest = "Ce dată ați ales pentru aniversare?"
        reply = await self.send(private, forward_origin={"type": "user"})
        self.assertEqual([task for task, _, _ in self.ai.calls], ["guest"])
        self.assertEqual(reply["text"], self.ai.guest)
        self.assertNotIn("Am postat", str(flow.inline(reply)))
        self.reopen()
        self.ai.calls.clear()
        post = await self.send("Scrie o postare despre biliard.")
        self.assertEqual([task for task, _, _ in self.ai.calls], ["route", "post"])
        self.assertEqual(post["text"], SECOND)
        for _, context, _ in self.ai.calls:
            self.assertNotIn("bunicii", str(context))
            self.assertNotIn("aniversare", str(context))

    async def test_post_can_use_weekend_and_hashtags(self):
        self.ai.route = dict(kind="post")
        self.ai.post = "Planuri de weekend? 🎱 O partidă de biliard la munte. Scorul e 2:1. #Moieciu"
        reply = await self.send("Scrie o postare despre biliard.")
        self.assertEqual(reply["text"], self.ai.post)

    async def test_casual_feedback_is_not_a_forwarded_request(self):
        await self.billiards()
        self.ai.route = dict(kind="post")
        self.ai.post = "Joacă cineva o partidă? 🎱 După biliard, stăm în curte sub stele."
        reply = await self.send("Fă-o mai jucăușă, întreabă dacă mai joacă cineva.")
        self.assertEqual(reply["text"], self.ai.post)
        self.assertTrue(self.ai.calls[-1][1]["visual"])
        for message in ("Cineva întreabă cât costă.", "Mi-a scris cineva, îi răspunzi?",
                        "Un turist mi-a trimis un mesaj.", "Oaspetele cere o cameră."):
            self.assertTrue(guard.reported(message))

    async def test_unrelated_answer_and_actions_end_the_active_post(self):
        for kind in ("new_topic", "list", "idea"):
            await self.billiards()
            self.ai.route = dict(kind=kind, text="Cum te pot ajuta?" if kind == "new_topic" else "")
            await self.send("Altceva acum.")
            self.ai.calls.clear()
            self.ai.route = dict(kind="post")
            await self.send("Scrie despre flori.")
            for task, ctx, _ in self.ai.calls:
                self.assertEqual(ctx.get("visual", []), [], task)
                self.assertNotIn(FIRST, str(ctx))

    async def test_inactive_or_posted_draft_is_not_sent_to_the_next_turn(self):
        first = await self.billiards()
        await self.send(callback=flow.button(first, "Am postat"))
        self.ai.route = dict(kind="post")
        await self.send("Scrie despre ceai.")
        self.assertNotIn(FIRST, str(self.ai.calls))
        self.time += 13 * 3600
        self.ai.calls.clear()
        await self.send("O postare nouă.")
        self.assertNotIn(SECOND, str(self.ai.calls))

    async def test_buttons_preserve_feedback_without_importing_another_topic(self):
        original = await self.billiards()
        self.ai.route = dict(kind="answer", text="Cum ai vrea să sune?")
        await self.send(FEEDBACK)
        self.ai.route = dict(kind="new_post")
        await self.send("Scrie despre lalele galbene.")
        self.ai.calls.clear()
        await self.send(callback=flow.button(original, "Mai scurt"))
        context = self.ai.calls[-1][1]
        self.assertIn(FEEDBACK, str(context))
        self.assertNotIn("lalele", str(context))
        self.assertNotRegex(str(context), r"235|245|persoana întâi|detaliu concret")
        self.assertEqual(context["visual"], [TABLE])

    async def test_private_screenshot_and_new_tourist_are_never_post_material(self):
        await self.billiards()
        private = "Oaspetele întreabă despre o aniversare."
        self.ai.images = [dict(flow.SCREEN, summary=private)]
        self.ai.guest = "În ce zi va avea loc aniversarea?"
        self.app.receive(self.image("red"))
        await self.pump()
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertNotIn(FIRST, str(self.ai.calls[-1][1]))
        self.assertNotIn(private, str(self.store.get("conversation:owner")))
        self.reopen()
        self.ai.calls.clear()
        self.ai.route = dict(kind="guest")
        self.ai.guest = "Parcarea este în curte."
        await self.send("Alt turist întreabă despre parcare.")
        self.assertNotIn("aniversare", str(self.ai.calls))
        self.ai.route = dict(kind="new_post")
        await self.send("Scrie despre terasă.")
        self.assertNotIn("aniversare", str(self.ai.calls))
        self.assertNotIn(self.ai.guest, str(self.ai.calls[-2:]))
        self.site.request.assert_not_called()

    async def test_explicit_private_revision_has_no_original_tourist_input_or_album(self):
        await self.billiards()
        self.ai.guest = "Îmi spuneți în ce perioadă vă gândiți să veniți?"
        reply = await self.send("Vrem o petrecere.", forward_origin={"type": "user"})
        self.ai.route = dict(kind="revise_guest")
        self.ai.calls.clear()
        self.ai.guest = "Când doriți să veniți?"
        edited = await self.send("Scurtează ultimul răspuns.")
        self.assertEqual(edited["text"], self.ai.guest)
        self.assertNotIn(reply["text"], str(self.ai.calls[0]))
        self.assertEqual(self.ai.calls[1][1]["previous"], reply["text"])
        self.assertNotIn("petrecere", str(self.ai.calls))
        self.assertNotIn(FIRST, str(self.ai.calls))

    async def test_a_new_guest_cannot_inherit_the_last_reply_even_if_misclassified(self):
        self.ai.guest = "Verific în caiet pentru 12 mai."
        await self.send("Ne interesează 12 mai.", forward_origin={"type": "user"})
        self.ai.calls.clear()
        self.ai.route = dict(kind="revise_guest")
        self.ai.guest = "Bună ziua! Ce perioadă vă interesează?"
        reply = await self.send("Alt turist, alte date. Reformulează pentru el.")
        self.assertEqual(reply["text"], self.ai.guest)
        self.assertEqual(self.ai.calls[-1][0], "guest")
        self.assertNotIn("12 mai", str(self.ai.calls))
        self.assertFalse(self.ai.calls[-1][1].get("previous"))
        self.assertFalse(self.store.get("conversation:owner").get("history"))

    async def test_party_and_dates_pass_the_same_checks_at_delivery(self):
        self.ai.guest = ("O cameră dublă pentru doi adulți pornește de la 240 lei pe noapte. "
                         "Verific în caiet disponibilitatea pentru 20–22 decembrie.")
        reply = await self.send("Ne interesează 20-22 decembrie pentru 2 adulți.", forward_origin={"type": "user"})
        self.assertEqual(reply["text"], self.ai.guest)
        self.assertFalse(self.store.get("conversation:owner").get("history"))

    async def test_archive_descriptions_are_bound_to_the_correct_scope(self):
        await self.billiards()
        key = self.store.archive("demo-example", photos.normalize(flow.png("green")), BALLS, self.time)
        self.assertEqual(self.store.photo_context("owner", [key]), [TABLE])
        self.assertEqual(self.store.photo_context("demo-example", [key]), [BALLS])
        self.assertEqual(self.store.photo_context("demo-other", [key]), [])
        self.store.db.execute("UPDATE photos SET meta=? WHERE scope='demo-example'", (json.dumps(flow.SCREEN),))
        self.assertFalse(self.store.photo_context("demo-example", [key]))

    async def test_long_archive_caption_and_copy_are_split_without_truncation(self):
        await self.billiards()
        self.phone.sent.clear()
        self.ai.post = ("O partidă în familie 👨‍👩‍👧‍👦 🎱\n\n" * 215).strip() + " #Weekend"
        last = await self.send(flow.label("archive"))
        photo, *messages = self.phone.sent
        self.assertEqual(photo["method"], "sendPhoto")
        self.assertFalse(photo["caption"])
        self.assertGreater(len(messages), 1)
        self.assertEqual("".join(m["text"] for m in messages), self.ai.post)
        self.assertTrue(all(len(m["text"].encode("utf-16-le")) <= 8192 for m in messages))
        self.assertFalse(any(flow.inline(m) for m in messages[:-1]))
        self.phone.sent.clear()
        await self.send(callback=flow.button(last, "Doar textul"))
        self.assertEqual("".join(m["text"] for m in self.phone.sent), self.ai.post)
        self.ai.calls.clear()
        await self.send(callback=flow.button(last, "Altă variantă"))
        self.assertEqual(self.ai.calls[-1][1]["previous"], self.ai.post)

    def test_no_split_in_joined_emoji_or_combining_mark(self):
        for emoji in ("🎱", "👨‍👩‍👧‍👦", "👋🏽", "a\u0306", "☀️"):
            text = "a" * 4095 + emoji + "b" * 5000
            parts = list(telegram_parts(text))
            self.assertEqual("".join(parts), text)
            self.assertTrue(any(emoji in part for part in parts))
            self.assertTrue(all(len(part.encode("utf-16-le")) <= 8192 for part in parts))

    def test_public_copy_still_checks_claims_and_privacy(self):
        for claim in ("Avem camere libere.", "Rezervarea este confirmată.", "Vă păstrăm camera.",
                      "Camera e disponibilă.", "Avem locuri pentru weekend.", "Avem piscină.",
                      "Avem loc pentru voi.", "Este liberă o dublă.", "Mai este o cameră.",
                      "Sunt disponibile camere în weekend.", "Avem o cameră pentru weekend.",
                      "Vă putem găzdui în weekend.", "Am publicat pe Facebook.",
                      "Confirmăm disponibilitatea pentru weekend.", "Weekendul acesta este liber!",
                      "Camera dublă costă 999 pe noapte.", "Cazare de la 999.",
                      "Camera dublă, 999/noapte.", "Am programat postarea pentru mâine.",
                      "Am schimbat tariful pe site.", "Pensiunea are douăzeci de camere.",
                      "Pensiune de cinci stele.",
                      "Dublă de la 125 lei.", "Dublă de la cinci sute de lei.", "Bună, Ion Ionescu!",
                      "Scrie la test@example.com", "Sunați la 0712 123 000."):
            with self.subTest(claim=claim), self.assertRaises(ValueError):
                guard.checked(claim, self.app.facts("owner"), task="post")
        for copy in ("Un weekend liber? 🎱 Cine joacă o partidă?",
                     "În weekend avem timp liber pentru o revanșă. Scorul e 2:1.",
                     "Rezervă direct și întreabă-ne despre disponibilitate. #Moieciu"):
            self.assertEqual(guard.checked(copy, {}, task="post"), copy)


if __name__ == "__main__":
    unittest.main()
