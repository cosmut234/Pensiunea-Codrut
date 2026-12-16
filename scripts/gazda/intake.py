"""Acknowledge Telegram only after atomically persisting authorized work."""
import hashlib
import hmac
import re
import secrets

from . import ui
from .store import token
from .telegram import select_image


def media_id(item):
    return {k: item[k] for k in ("file_id", "file_size") if k in item}


def part(message):
    entry = dict(id=message["message_id"], text=(message.get("text") or message.get("caption") or "")[:6000],
                 forwarded=any(k.startswith("forward_") for k in message))
    if message.get("voice"):
        entry["voice"] = media_id(message["voice"])
    elif message.get("photo") or message.get("document"):
        try:
            entry["image"] = media_id(select_image(message))
        except (ValueError, KeyError, TypeError):
            entry["invalid"] = True
    elif not entry["text"]:
        entry["unsupported"] = True
    return entry


def invite(store, username, now):
    if not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", username):
        raise ValueError("Invalid bot username")
    secret = secrets.token_urlsafe(24)
    store.set("invitation", {"hash": hashlib.sha256(secret.encode()).hexdigest(), "expires": now + 900})
    url = f"https://t.me/{username}?start={secret}"
    return ui.message("Trimite-i acest link doar mamei tale. Este valabil 15 minute și îl poți folosi o singură dată.\n\n" + url,
                      ui.inline("admin", [("Copiază invitația", {"copy_text": {"text": url}})]))


def accept_invitation(app, uid, message):
    if app.owner or any(k.startswith("forward_") for k in message):
        return
    match = re.fullmatch(r"/start ([A-Za-z0-9_-]{32})", message.get("text", ""))
    invitation = app.store.get("invitation", {})
    if not match or invitation.get("expires", 0) <= app.clock() or "hash" not in invitation:
        return
    if not hmac.compare_digest(invitation["hash"], hashlib.sha256(match[1].encode()).hexdigest()):
        return
    key = token()
    sender = message["from"]
    name = " ".join(str(sender.get(x, "")) for x in ("first_name", "last_name", "username"))
    name = re.sub(r"[^\w .-]", "", name).strip()[:90]
    app.store.set("invitation", {"uid": uid, "expires": app.clock()+900, "key": key})
    app.out("admin", ui.message(f"Cerere de acces de la {name} · {uid}.\nVerifică împreună cu mama ta înainte să confirmi.",
        ui.inline("admin", [("Este mama mea", "allow:" + key), ("Refuză", "deny:" + key)])))


def identified(update):
    query = update.get("callback_query")
    message = query.get("message", {}) if query else update.get("message", {})
    chat = message.get("chat", {})
    sender = (query or message).get("from", {})
    uid = chat.get("id")
    if (type(uid) is not int or uid <= 0 or chat.get("type") != "private"
            or sender.get("id") != uid or sender.get("is_bot") or not message.get("message_id")):
        return None
    return uid, message, query


def offset(store, now):
    # After a week of inactivity Telegram may choose a new random update id.
    return store.get("offset", 0) if now - store.get("last_update", now) < 6*86400 else 0


def receive(app, update):
    store = app.store
    now = app.clock()
    sequence = update["update_id"]
    answer = None
    with store.atomic():
        if sequence < offset(store, now):
            return None
        store.set("offset", sequence + 1)
        store.set("last_update", now)
        found = identified(update)
        if not found:
            return None
        uid, message, query = found
        if uid not in (app.admin, app.owner):
            if not query:
                accept_invitation(app, uid, message)
            return None
        user = "admin" if uid == app.admin else "owner"
        scope = app.scope(user)
        blocked = store.get("blocked:" + user)
        if blocked:
            # A new private message proves Telegram can reach us again. Do not
            # change Retry-After deadlines on unrelated rate-limited messages.
            store.db.execute("UPDATE jobs SET due=0 WHERE name=? AND kind='send'", (blocked,))
            store.set("blocked:" + user, None)
        store.set("active:" + user, True)
        if query:
            origin, _, action = query.get("data", "").partition(":")
            answer = {"callback_query_id": query["id"]}
            if not action or origin != scope:
                answer.update(text=ui.EXPIRED)
                return answer
            data = {"callback": action, "bound": scope}
        else:
            item = part(message)
            data = {"parts": [item], "bound": scope}
            sent_at = message.get("date")
            if type(sent_at) is int and 0 < sent_at <= now + 60:
                data["sent_at"] = sent_at
            state = store.get("conversation:" + scope, {})
            if state.get("mode") == "guest" and state.get("expires", 0) > data.get("sent_at", now):
                data["private"] = True
            group = message.get("media_group_id")
            if group and re.fullmatch(r"[\w-]{1,80}", str(group)):
                name = f"album:{scope}:{group}"
                album = store.by_id(name)
                # Frozen means processing has begun. Never append to the copy being processed.
                if album and not album.data.get("frozen"):
                    parts = album.data["parts"]
                    if not any(p["id"] == item["id"] for p in parts) and len(parts) < 11:
                        parts.append(item)
                        parts.sort(key=lambda p: p["id"])
                        if data.get("private"):
                            album.data["private"] = True
                        store.reschedule(album, album.data, now + 2.2)
                else:
                    store.enqueue("in:" + user, scope, "turn", data, now + 2.2,
                                  name=None if album else name)
                return None
        store.enqueue("in:" + user, scope, "turn", data)
    return answer
