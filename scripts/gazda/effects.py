"""Recoverable effects. A committed turn never does a network write inline."""
import asyncio
import io

from PIL import Image

from . import changes, publishing, reports, seo, ui
from .calendar_ro import daytime, next_daytime, next_ping
from .telegram import TelegramError


def active(app, scope):
    return scope in ("owner", "admin") or scope == app.store.get("demo")


async def deliver(app, job):
    store = app.store
    if not active(app, job.scope):
        store.done(job)
        return
    data = job.data
    chat = app.owner if job.scope == "owner" else app.admin
    if not chat:
        raise RuntimeError("Missing chat")
    if data.get("proactive"):
        state = store.get("conversation:owner", {})
        if state.get("paused") or not daytime(app.clock()):
            with store.atomic():
                store.done(job)
                store.set("ping", next_daytime(app.clock()) if not state.get("paused") else None)
            return
    params = {"chat_id": chat}
    if data.get("markup"):
        params["reply_markup"] = data["markup"]
    text = data["text"]
    if data.get("requires") and not reports.delivered(store, data["review"], data["requires"]):
        params.pop("reply_markup", None)
        text += "\n\nCaptură incompletă. Redeschide raportul pentru a reîncerca."
    if data.get("preview"):
        if job.scope != "admin":
            raise ValueError("Administrator only")
        raw = reports.preview(app.inbox, data["preview"])
        try:
            with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
                w, h = image.size
                if w != 390 or h < 844:
                    raise ValueError("Invalid mobile viewport")
                image.load()
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Invalid mobile capture") from exc
        # Preserve the full resolution of long, narrow guides.
        document = w + h > 10000 or max(w, h) > 20 * min(w, h)
        if not document:
            try:
                await asyncio.to_thread(app.telegram.call, "sendPhoto", photo=raw, caption=text, **params)
            except TelegramError as error:
                if error.code != 400:
                    raise
                document = True
        if document:
            await asyncio.to_thread(app.telegram.call, "sendDocument", document=raw, caption=text, **params)
    elif data.get("voice"):
        voice = await asyncio.to_thread(app.telegram.speak, text)
        if not active(app, job.scope):
            store.done(job)
            return
        await asyncio.to_thread(app.telegram.call, "sendVoice", voice=voice, **params)
    elif data.get("photo"):
        photo = store.image(job.scope, data["photo"])
        await asyncio.to_thread(app.telegram.call, "sendPhoto", photo=photo, caption=text, **params)
    else:
        await asyncio.to_thread(app.telegram.call, "sendMessage", text=text,
                                link_preview_options={"is_disabled": True}, **params)
    with store.atomic():
        store.done(job)
        if data.get("preview"):
            receipts = store.get("mobile_receipts", {})
            if receipts.get("review") != data["review"] or not isinstance(receipts.get("sent"), dict):
                receipts = {"review": data["review"], "sent": {}}
            receipts["sent"][data["page"]] = data["preview"]
            store.set("mobile_receipts", receipts)
        if data.get("proactive"):
            store.set("ping", next_ping(app.clock()))
    app.sent_at[job.lane] = app.clock()


async def alarm(app, job):
    store = app.store
    if job.kind == "analysis":
        await asyncio.to_thread(app.start_analysis)
        with store.atomic():
            app.out("admin", ui.message("Analiza SEO a pornit. Îți trimit rezultatul aici."))
            store.done(job)
        return
    if job.kind != "remind":
        raise ValueError("Invalid clock event")
    with store.atomic():
        if active(app, job.scope):
            app.out(job.scope, ui.message("⏰ " + job.data["title"],
                    ui.inline(job.scope, [("Vezi lista", "list")])))
        store.done(job)


async def site(app, job):
    store = app.store
    scope = job.scope
    if not active(app, scope):
        store.done(job)
        return
    try:
        if job.kind in ("approve", "reject"):
            report = reports.latest(app.inbox)
            if scope != "admin" or not report or not report.ref or report.key != job.data["key"]:
                raise publishing.Conflict("Stale proposal")
            if job.kind == "approve" and not reports.delivered(store, report.key, report.previews):
                raise publishing.Conflict("Incomplete previews")
            status = await asyncio.to_thread(app.publisher.request, job.kind, job.data)
            if status != "reviewed":
                raise OSError("Unconfirmed review")
            with store.atomic():
                store.set("reviewed", report.key)
                if job.kind == "approve":
                    for name, entry in report.ref.get("pages", {}).items():
                        store.enqueue("seo", "admin", "index", {"page": name, "sha256": entry["sha256"]},
                                      app.clock() + 30, name="index:" + report.key + ":" + name)
                app.out("admin", ui.message("Propunerea a fost integrată în master." if job.kind == "approve"
                                            else "Propunerea a fost închisă fără integrare."))
                store.done(job)
            return
        if job.kind not in ("publish", "scheduled", "verify"):
            raise ValueError("Invalid publication")
        pending = job.data["pending"]
        if job.kind == "scheduled" or (job.kind == "publish" and not job.data.get("prepared")):
            # Reconcile independent edits only before the first network call.
            # Once submitted, a retry must reuse exactly the original proposal.
            pending = changes.scheduled(app.facts(scope), job.data)
            job.data["pending"] = pending
            job.data["prepared"] = True
            with store.atomic():
                store.reschedule(job, job.data, job.due)
                store.db.execute("UPDATE jobs SET kind='publish' WHERE name=?", (job.name,))
        if scope.startswith("demo-"):
            if publishing.digest(app.facts(scope)) != pending["original"]:
                raise publishing.Conflict("Stale trial")
            with store.atomic():
                store.set("facts:" + scope, pending["facts"])
                app.out(scope, ui.message("Schimbarea este vizibilă pe site.\n" + job.data["title"]))
                store.done(job)
            return
        if scope != "owner":
            raise publishing.Conflict("Invalid scope")
        operation = "verify" if job.kind == "verify" else "publish"
        status = await asyncio.to_thread(app.publisher.request, operation, pending)
        if status not in ("live", "merged"):
            raise OSError("Unconfirmed publication")
        with store.atomic():
            if status == "live":
                app.out(scope, ui.message("Schimbarea este vizibilă pe site.\n" + job.data["title"]))
                store.done(job)
            elif operation == "publish":
                app.out(scope, ui.message("Schimbarea este salvată. Mai verific dacă se vede pe site."))
                store.done(job)
                store.enqueue("publish", scope, "verify", job.data, app.clock()+30, name="check:" + job.name)
            elif job.attempts < 5:
                store.retry(job, app.clock() + min(60 * 2**job.attempts, 600))
            else:
                app.out(scope, ui.message("Am salvat schimbarea, dar încă nu o pot vedea pe site. Am cerut ajutor."))
                app.out("admin", ui.message("Modificarea este pe master, dar verificarea paginilor publice a eșuat."))
                store.done(job)
    except publishing.Conflict:
        with store.atomic():
            if scope == "admin":
                app.out(scope, ui.message("Propunerea sau verificările s-au schimbat. Verifică raportul și PR-ul."))
            elif job.kind == "verify":
                app.out(scope, ui.message("Între timp s-a făcut o altă schimbare. Nu mai pot verifica separat această modificare.\n"
                                          + job.data["title"]))
                app.out("admin", ui.message("Verificarea unei modificări a fost întreruptă de o nouă versiune a fișei. Verifică site-ul."))
            else:
                app.out(scope, ui.message("Nu pot confirma schimbarea. Verifică încă o dată tariful sau regula."))
                if scope == "owner":
                    app.out("admin", ui.message("Actualizarea site-ului necesită verificare. Fișa sau paginile diferă."))
            store.done(job)


async def index_page(app, job):
    if job.scope != "admin" or job.kind != "index":
        raise ValueError("Invalid SEO job")
    page = job.data["page"]
    status = await asyncio.to_thread(seo.submit, page, job.data["sha256"])
    delays = (30, 60, 120, 240, 480, 600, 900)
    if status not in ("accepted", "refused") and job.attempts < len(delays):
        app.store.retry(job, app.clock() + delays[job.attempts])
        return
    result = {
        "accepted": "Pagina publică a fost verificată. IndexNow a primit cererea.",
        "refused": "Pagina este publică. IndexNow a refuzat cererea. Verifică cheia și domeniul.",
        "deploy": "Versiunea aprobată nu a putut fi confirmată pe site. Nu am anunțat IndexNow.",
        "key": "Pagina este publică. Verifică fișierul indexnow.txt de pe domeniu.",
        "indexnow": "Pagina este publică. IndexNow nu a confirmat primirea cererii.",
    }[status]
    with app.store.atomic():
        app.out("admin", ui.message(result + "\n" + seo.url(page)))
        app.store.done(job)
