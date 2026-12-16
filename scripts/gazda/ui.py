"""Telegram controls and factual receipts. The model writes all editorial content."""
from .calendar_ro import describe

MENU = {
    "📷 Am o poză": "photo",
    "🖼 Din pozele mele": "archive",
    "💬 Răspund unui turist": "guest",
    "💡 Vreau o idee": "idea",
    "⏰ De ținut minte": "list",
    "🏡 Tarife și reguli": "change",
}
ADMIN = {
    "📊 Raport săptămânal": "report", "🧪 Probează meniul": "demo",
    "🔎 Analiză acum": "analysis", "📄 Rezultatul analizei": "result",
    "🔗 Invită gazda": "pair",
}
ADMIN_COMMANDS = {"/raport": "report", "/test_mama": "demo", "/analiza": "analysis",
                  "/rezultat": "result", "/invita": "pair", "/start": "home"}
EXPIRED = "Butonul acesta nu mai e valabil. Alege din nou din meniul de jos."
CANCELLED = "Am lăsat lucrurile așa cum erau."
RETRY = "Nu mi-a ieșit de data asta. Mai încercăm?"
UNREADABLE = "Nu am putut citi poza. O poți trimite din nou ca fotografie?"
INAUDIBLE = "Nu am înțeles bine. Îmi mai spui o dată sau îmi scrii?"


def home(admin=False, paired=False):
    labels = [x for x, name in (ADMIN if admin else MENU).items() if not (paired and name == "pair")]
    return {"keyboard": [[{"text": text} for text in labels[i:i+2]] for i in range(0, len(labels), 2)],
            "is_persistent": True, "resize_keyboard": True,
            "input_field_placeholder": "Alege o opțiune" if admin else "Scrie-mi sau ține apăsat pe microfon"}


def inline(scope, *rows):
    buttons = []
    for row in rows:
        result = []
        for label, action in row:
            if isinstance(action, dict):
                result.append({"text": label, **action})
            else:
                value = scope + ":" + action
                if len(value.encode()) > 64:
                    raise ValueError("Invalid callback length")
                result.append({"text": label, "callback_data": value})
        if result:
            buttons.append(result)
    return {"inline_keyboard": buttons} if buttons else None


def message(text, markup=None, **options):
    return {"text": text, "markup": markup, **options}


def compose_controls(scope, key, draft, voice):
    body = draft["body"]
    # Longer messages are already separate Telegram messages, never truncated.
    copy = ({"copy_text": {"text": body}} if len(body.encode("utf-16-le")) <= 512
            else "plain:" + key)
    rows = [[("📋 Copiază" if isinstance(copy, dict) else "📃 Doar textul", copy)]]
    if voice:
        rows[0].append(("🔊 Ascultă", "listen:" + key))
    rows.append([("Mai scurt", "short:" + key), ("Altă variantă", "again:" + key)])
    if draft["kind"] == "post":
        rows.append([("Altă poză", "archive"), ("Am postat", "posted:" + key)])
    return inline(scope, *rows)


def agenda(scope, tasks, paused, page=0):
    page = max(0, min(page, (len(tasks) - 1) // 5))
    lines = ["De ținut minte" if tasks else "Nu ai nimic de ținut minte acum."]
    rows = [[("➕ Amintește-mi ceva", "reminder")]]
    for i, task in enumerate(tasks[page*5:page*5+5], 1):
        title = task.data["title"]
        lines.append(f"{i}. {title}\n{describe(task.due)}")
        rows.append([(f"Renunță la {i}", "cancel:" + task.name)])
    nav = []
    if page:
        nav.append(("Înapoi", "page:" + str(page-1)))
    if (page+1)*5 < len(tasks):
        nav.append(("Mai departe", "page:" + str(page+1)))
    rows.extend([nav, [("Reia ideile" if paused else "Pauză de la idei", "resume" if paused else "pause"),
                       ("Discuție nouă", "reset")]])
    return message("\n\n".join(lines), inline(scope, *rows))


def chunks(text, size=3500):
    # Keep room for the review link or delivery notice, including with emoji.
    while len(text.encode("utf-16-le")) > 2 * size:
        prefix = text.encode("utf-16-le")[:2 * size].decode("utf-16-le", errors="ignore")
        end = prefix.rfind("\n") + 1
        if not prefix[:end].strip():
            end = len(prefix)
        yield text[:end]
        text = text[end:]
    if text:
        yield text
