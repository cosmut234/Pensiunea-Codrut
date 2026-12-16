"""Only the administrator's input lane can enter this module."""
import asyncio

from . import intake, reports, ui
from .store import token


def action(data):
    if "callback" in data:
        return data["callback"]
    if len(data.get("parts", [])) == 1:
        part = data["parts"][0]
        if not part["forwarded"] and set(part) == {"id", "text", "forwarded"}:
            text = part["text"].strip()
            return ui.ADMIN_COMMANDS.get(text) or ui.ADMIN.get(text) or text
    return ""


def dashboard(app):
    return ui.message("Administrare · Pensiunea Codruț", ui.home(admin=True, paired=bool(app.owner)))


def queue_report(app, report):
    if not report:
        app.out("admin", ui.message("Nu există încă un raport săptămânal."))
        return
    for msg in report.messages():
        app.out("admin", msg)
    app.store.set("report", report.key)


async def handle(app, job):
    store = app.store
    command = action(job.data)
    current = app.scope("admin")
    if current != "admin":
        if command in ("/gata", "/admin", "exit") and ("callback" in job.data or command.startswith("/")):
            with store.atomic():
                store.drop_demo(current)
                store.set("demo", None)
                app.out("admin", dashboard(app))
                store.done(job)
            return True
        if command in ("/provocare", "simulate") and ("callback" in job.data or command.startswith("/")):
            job.data.clear()
            job.data["event"] = "proactive"
        return False

    kind, _, key = command.partition(":")
    if "callback" not in job.data and kind in ("allow", "deny", "approve", "reject"):
        kind = "home"
    if kind == "pair" and not app.owner:
        username = (await asyncio.to_thread(app.telegram.call, "getMe"))["username"]
    now = app.clock()
    with store.atomic():
        if kind == "demo":
            demo = "demo-" + token()
            store.set("demo", demo)
            store.set("facts:" + demo, app.facts("owner"))
            app.seed(demo)
            app.out(demo, ui.message("Probă privată. Datele de aici dispar la ieșire. Site-ul rămâne neschimbat.",
                        ui.inline(demo, [("Simulează o provocare", "simulate"), ("Încheie proba", "exit")])))
            store.enqueue("in:admin", demo, "turn", {"event": "welcome", "bound": demo})
        elif kind == "report":
            queue_report(app, reports.latest(app.inbox))
        elif kind in ("approve", "reject"):
            report = reports.latest(app.inbox)
            if not report or not report.ref or report.key != key:
                app.out("admin", ui.message("Propunerea nu mai este actuală. Deschide ultimul raport."))
            elif store.get("reviewed") == key or store.by_id("decision:" + key):
                app.out("admin", ui.message("Această decizie a fost deja înregistrată."))
            elif kind == "approve" and not reports.delivered(store, key, report.previews):
                app.out("admin", ui.message("Lipsesc capturi. Redeschide raportul înainte de aprobare."))
            else:
                store.enqueue("publish", "admin", kind, {"key": key}, name="decision:" + key)
        elif kind == "analysis":
            if store.get("analysis"):
                app.out("admin", ui.message("Analiza este deja în curs."))
            else:
                previous = reports.analysis(app.inbox).get("id")
                store.set("analysis", {"previous": previous, "started": now})
                store.enqueue("clock", "admin", "analysis", {})
        elif kind == "result":
            result = reports.analysis(app.inbox)
            for part in ui.chunks(result.get("report") or result.get("status") or "Nu există încă o analiză."):
                app.out("admin", ui.message(part))
        elif kind == "pair" and not app.owner:
            app.out("admin", intake.invite(store, username, now))
        elif kind in ("allow", "deny") and not app.owner:
            invitation = store.get("invitation", {})
            if not key or key != invitation.get("key") or invitation.get("expires", 0) <= now:
                app.out("admin", ui.message("Invitația a expirat."))
            else:
                store.set("invitation", None)
                if kind == "allow":
                    store.set("owner", invitation["uid"])
                    store.set("active:owner", True)
                    store.enqueue("in:owner", "owner", "turn", {"event": "welcome"})
                    app.out("admin", ui.message("Contul mamei tale este asociat.", ui.home(admin=True, paired=True)))
                else:
                    app.out("admin", ui.message("Acces refuzat."))
        else:
            app.out("admin", dashboard(app))
        store.done(job)
    return True


def check_reports(app, now):
    store = app.store
    if not store.get("active:admin") or store.get("demo"):
        return
    report = reports.latest(app.inbox)
    if report and report.key != store.get("report"):
        with store.atomic():
            queue_report(app, report)
    pending = store.get("analysis")
    if pending:
        latest = reports.analysis(app.inbox)
        if latest and latest["id"] != pending["previous"]:
            text = latest.get("report") or latest.get("status") or "Analiza s-a încheiat."
        elif now - pending["started"] > 1900:
            text = "Analiza a depășit 30 de minute. Verifică rezultatul din meniu."
        else:
            return
        with store.atomic():
            for part in ui.chunks(text):
                app.out("admin", ui.message(part))
            store.set("analysis", None)
