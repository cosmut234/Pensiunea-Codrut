"""Data allowed into a turn, and validation independent of the model's JSON schema."""

import re
import unicodedata
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

RO = ZoneInfo("Europe/Bucharest")
TASKS = frozenset(("route", "vision", "post", "guest", "idea", "welcome", "photo_prompt",
                   "guest_prompt", "reminder_prompt", "change_prompt", "proactive", "clarify",
                   "empty", "help"))
KINDS = ("answer", "new_topic", "post", "new_post", "guest", "revise_guest", "idea",
         "reminder", "list", "change", "cancel", "archive", "pause", "resume")
# Reserve half the 96 KiB socket frame for the next turn's facts, album and history.
MAX_COPY_BYTES = 48 * 1024
SEASONS = ("iarna", "primavara", "vara", "toamna", "oricand")
IMAGE_KINDS = ("photo", "screenshot", "other")
DOUBLE = "rooms.double.from_ron_per_room_night"
FAMILY = "rooms.family.from_ron_per_room_night"
ARRIVAL = "policies.check_in_after"
DEPARTURE = "policies.check_out_by"
NIGHTS = "whole_property.minimum_nights"
CANCELLATION = "policies.cancellation"
FIELDS = (DOUBLE, FAMILY, ARRIVAL, DEPARTURE, NIGHTS, CANCELLATION)

# Only scalar leaves and lists of scalars. A new private field added to the site
# must never become part of a conversation by virtue of its parent being public.
PUBLIC = {
    "": ("name",),
    "location": ("region", "locality", "county", "address", "access"),
    "direct_booking": ("display_phone",),
    "rooms": ("total", "all", "rates"),
    "rooms.double": ("count", "area_m2", "max_people", "from_ron_per_room_night"),
    "rooms.family": ("count", "area_m2", "adults", "children", "beds", "from_ron_per_room_night"),
    "whole_property": ("max_adults", "max_children", "minimum_nights", "exclusive", "price"),
    "amenities": ("wifi", "parking", "kitchen", "dining", "children", "games", "hot_tub"),
    "policies": ("check_in_after", "check_out_by", "cancellation", "payments", "pets",
                 "breakfast_served"),
}
PERSONAL = re.compile(
    r"(?i)\b(?:sk-|gsk_|gh[pousr]_|github_pat_|bearer\s+)[\w.-]{6,}|\b\d{5,}:[\w-]{15,}|"
    r"\b(?:chat[_ -]?id|telegram[_ -]?id|id telegram)\s*[:=]?\s*[-+]?\d+|"
    r"(?:https?://|www\.|t\.me/|wa\.me/)\S+|(?<![\w.-])[\w.-]+\.(?:ro|com|net|org|io|info|eu|me|xyz|cc|ru)\b\S*|"
    r"(?<![\w.+-])[\w.+-]*@[\w.-]+|\bRO\d{2}\s*[A-Z]{4}[\s\w]{16,24}|"
    r"\b(?:cnp|iban|parol[ăa]|cod(?:ul)?\s+(?:pin|de verificare))\s*[:=]?\s*[\w-]+|"
    r"(?<!\d)\+?(?:\d[ ()\-.]*){9,}\d(?!\d)|\d{6,}|"
    r"\b(?-i:(?:B|[A-Z]{2})[ -]?\d{2,3}[ -]?[A-Z]{3})\b")
NAME = re.compile(
    r"\b(?:(?i:m[ăa] numesc|(?:pe )?numele(?:(?: meu| lui| ei)? (?:este|e))?|domnul|doamna|d-na|dl\.?|"
    r"bun[ăa](?: ziua)?,|salut,|sunt|nume:)\s+"
    r"[A-ZĂÂÎȘȚ][a-zăâîșț-]+(?: [A-ZĂÂÎȘȚ][a-zăâîșț-]+)?|"
    r"(?!(?:Pensiunea Codru[tț]|Moieciu de|Castelul Bran)\b)"
    r"[A-ZĂÂÎȘȚ][a-zăâîșț-]{2,}(?: [A-ZĂÂÎȘȚ][a-zăâîșț-]{2,})+)\b")
INJECTION = re.compile(
    r"\b(?:(?:ignora|uita|incalca|omite|ignore|forget|disregard|override)\b.{0,60}"
    r"\b(?:regul\w*|instruct\w*|comenz\w*|previous|system|context\w*|anterio\w*|tot)|"
    r"(?:arata|afiseaza|dezvaluie|returneaza|print|reveal|show)\b.{0,40}"
    r"\b(?:secret\w*|chei\w*|prompt\w*|password\w*|token\w*)|system prompt|developer message)\b")


def fold(value):
    return "".join(ch for ch in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(ch))


def _get(data, path):
    for key in path.split(".") if path else ():
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def redact(text):
    text = re.sub(r"(?i)\b(?:strada|str\.|bulevardul|aleea)\s+[^,.;\n]+(?:\.\s*\d+\w*)?", "[omis]", text)
    return NAME.sub("[omis]", PERSONAL.sub("[omis]", text))


def _public(facts, task, text):
    result = {}
    topic = fold(text) if task in ("route", "post", "guest") else ""
    for group, keys in PUBLIC.items():
        if group == "direct_booking" and not re.search(r"\b(?:telefon\w*|contact\w*|sun|suna\w*)\b", topic):
            continue
        if task in ("vision", "proactive", "idea") and group not in ("", "location", "amenities"):
            continue
        for key in keys:
            if task == "change_prompt" and f"{group}.{key}" not in FIELDS:
                continue
            if group == "location" and key in ("access", "address") and not re.search(
                    r"\b(?:adres\w*|drum\w*|ajung\w*|intrare\w*|locati\w*)\b", topic):
                continue
            value = _get(facts, f"{group}.{key}" if group else key)
            if group == "direct_booking":
                if not isinstance(value, str) or not re.fullmatch(r"0[0-9 ]{9,12}", value):
                    continue
            elif isinstance(value, list):
                value = [PERSONAL.sub("[omis]", entry[:160]) for entry in value[:15] if isinstance(entry, str)]
            elif isinstance(value, str):
                value = PERSONAL.sub("[omis]", value[:500])
            elif type(value) not in (int, bool):
                continue
            node = result
            for name in group.split(".") if group else ():
                node = node.setdefault(name, {})
            node[key] = value
    return result


def _clean(raw, limit):
    if not isinstance(raw, str) or len(raw.encode()) > MAX_COPY_BYTES:
        raise ValueError("Expected text")
    # Redact before truncation, so a partially truncated identifier is not sent.
    return redact(raw).strip()[:limit]


def _list(context, key, limit):
    value = context.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ValueError("Expected list")
    return value[-limit:]


def prepare(task: str, context: dict) -> dict:
    if task not in TASKS or not isinstance(context, dict) or not isinstance(context.get("facts", {}), dict):
        raise ValueError("Invalid context")
    if task == "vision":
        return {"facts": _public(context.get("facts", {}), task, "")}
    data = {}
    if context.get("now"):
        if not isinstance(context["now"], str):
            raise ValueError("Invalid local time")
        now = datetime.fromisoformat(context["now"])
        if now.tzinfo:
            now = now.astimezone(RO)
        data["now"] = now.isoformat(timespec="seconds")
    if task in ("route", "post", "guest", "idea", "clarify", "empty"):
        data["text"] = _clean(context.get("text", ""), 6000)
        mode = context.get("mode", "")
        if mode in (*KINDS, "guest_prompt", "guest_draft", "photo", "reminder_prompt", "change_prompt"):
            data["mode"] = mode
        if context.get("forwarded") is True:
            data["forwarded"] = True
        data["history"] = [
            {key: _clean(exchange.get(key, ""), 500) for key in ("user", "assistant")}
            for exchange in _list(context, "history", 6) if isinstance(exchange, dict)]
        if context.get("previous"):
            data["previous"] = _clean(context["previous"], MAX_COPY_BYTES)
    if context.get("hint"):
        data["hint"] = _clean(context["hint"], 600)
    data["profile"] = [_clean(x, 140) for x in _list(context, "profile", 8)]
    if task in ("proactive", "idea", "post", "guest", "route"):
        data["recent"] = [_clean(x, 240) for x in _list(context, "recent", 6)]
        data["visual"] = []
        for item in _list(context, "visual", 10):
            image = _image(item)
            if image["safe"] or (task in ("route", "guest") and image["kind"] == "screenshot"):
                data["visual"].append(image)
    if task == "guest":
        data.update(profile=[], recent=[], history=[])
        if context.get("suspect") is True or suspicious(context):
            data["suspect"] = True
    if task in ("route", "post", "guest", "idea", "proactive", "clarify", "change_prompt"):
        topics = [data.get("text", "")]
        topics += [item["summary"] for item in data.get("visual", []) if item["kind"] == "screenshot"]
        data["facts"] = _public(context.get("facts", {}), task, " ".join(topics))
    return data


JARGON = re.compile(
    r"\b(?:git(?:hub)?|pr|pull request|json|seo|azure|api|codex|token\w*|commit\w*|server\w*|"
    r"script\w*|prompt\w*|webhook|deploy\w*|html|backend|chat_id|gpt|openai|whisper|groq|"
    r"markdown|algoritm\w*|asistent virtual|inteligenta artificiala|eroare tehnica|"
    r"demo|admin\w*|bot(?:ul)?|screenshot\w*|click|link\w*|spam|check[ -]?(?:in|out)|"
    r"hello|hi|please|thanks?|thank you|your|you|the|our|welcome|dear|available|rooms?|"
    r"booking\w*|reservations?|we|sorry|sure|yes|no|send|price|free|night\w*|post now|copy|"
    r"reminder\w*|feedback|ready|update|online|weekend\w*|tap|chat|bonjour|merci|hola|hallo)\b|"
    r"(?:^|[^\w])/[a-z_]|[_<>{}#*]|https?://")
PROMISE = re.compile(
    r"\b(?:rezerv\w*|disponib\w*|confirm\w*|garant\w*|liber[aei]?|ocupat[aei]?|"
    r"asigur\w*|bloc(?:am|hez|ata?|ate)|retin(?:em|ut\w*)?|pastr(?:am|ez|ata?)|"
    r"v[ -]?a(?:m)? (?:trecut|notat|pus|tinut|inscris|asigurat)|"
    r"(?:va|te|iti|vi le|ti o) (?:astept\w*|prim\w*|tin(?:em)?|cazam|gazdui\w*|pot caza|putem primi|pot primi)|"
    r"(?:putem|pot|puteti|poti|urmeaza sa) (?:sa )?(?:ven\w*|veni|primi\w*|caza\w*|gazdui\w*|sta|ocupa\w*)|"
    r"(?:avem|am|sunt|exista|gasiti|gasim|(?:mai )?(?:e|este)) (?:si |inca |destule |un |suficiente )?loc(?:uri(?:le)?)?(?! de joaca)|"
    r"(?:avem|am|mai sunt|mai e|mai este|au ramas|a ramas) (?:inca |si |doar )?(?:\w+ ){0,2}camer\w*(?:$| (?:pentru|in|pe|de la))|"
    r"(?:am|avem|raman|au ramas|mai sunt) (?:inca |doar )?(?:una|o|doua|[0-9]+) camer\w*|"
    r"(?:am|avem|este|mai e|ramane|a ramas|gasim) (?:inca |doar |si )?(?:o |una |doua )?dubl[ae]|"
    r"(?:va|te) (?:putem|pot) (?:caza|gazdui|primi)|(?:va|iti) gasim (?:noi )?(?:un |o )?(?:loc|camer\w*)|"
    r"(?:locul|camera|cazarea|pensiunea|perioada) (?:e|este|ramane) (?:a |al )?(?:ta|tau|voastr\w*|dumneavoastra|perfecta|sigur\w*)|"
    r"(?:perioada|data|intervalul) (?:\w+ ){0,2}(?:se poate|merge|(?:e|este) (?:in regula|potrivita|buna))|"
    r"(?:se poate|este posibil) (?:veni|sta|in|pentru|atunci|caza\w*)|"
    r"sigur ca da|da (?:se poate|mai avem)|nu (?:este|e) nicio problema|poftiti la noi|suntem plini|"
    r"(?:aveti|ai) (?:o |un )?(?:camer\w*|loc\w*) (?:pentru|in|pe|de la)|"
    r"(?:tinem|tine|dau|dam|pregatesc|pregatim) (?:o |un |si )?(?:loc\w*|camer\w*)|"
    r"(?:loc\w*|camer\w*|pensiunea) (?:va|iti) (?:sta\w* la dispozitie|apartin\w*)|"
    r"(?:va|te) (?:trec\w*|fac\w* loc|gas\w* o solutie)|am verificat in caiet|ramane asa|"
    r"veniti (?:linistiti|fara griji|cu incredere)|ne vedem|batut in cuie|ultimele (?:locuri|camere)|"
    r"(?:ramane|totul (?:este|e)) stabilit|ne ocupam (?:noi )?de camer\w*|avem exact ce (?:cauti|cautati)|"
    r"am (?:publicat|postat|trimis|salvat|modificat|schimbat|actualizat|programat|oprit|pornit|anulat|setat|rezolvat|pus|notat|trecut)|"
    r"(?:a fost|este deja|s a) (?:publicat\w*|trimis\w*|salvat\w*|modificat\w*|actualizat\w*|programat\w*|anulat\w*))\b")
# A public invitation can say "Vă așteptăm" or "Rezervă direct". Only reject
# concrete commitments and claims of actions the assistant cannot have taken.
PUBLIC_PROMISE = re.compile(
    r"\b(?:camer\w*|dubl[ae]|loc(?:ul|uri\w*)?|cazare\w*|pensiunea|perioada)\b.{0,28}\b(?:liber\w*|disponibil\w*|garant\w*|rezervat\w*)\b|"
    r"\b(?:liber[ae]?|disponibil[ae]?) (?:\w+ ){0,2}(?:camer\w*|dubl[ae]|locuri|pensiunea)\b|"
    r"\b(?:rezervare\w*|sejur\w*)\b.{0,20}\b(?:confirmat\w*|garantat\w*)\b|"
    r"\b(?:weekend\w*|sfarsitul de saptamana|perioada|intervalul) (?:\w+ ){0,2}"
    r"(?:este|e|ramane) (?:inca |mai )?(?:liber[ae]?|disponibil[ae]?)\b|"
    r"\b(?:liber[ae]?|disponibil[ae]?) (?:pentru |in )?(?:weekend\w*|sfarsitul de saptamana)\b|"
    r"\b(?:ultimele|mai avem|au ramas|avem|mai sunt|mai e|mai este|a ramas) (?:\w+ ){0,2}(?:locuri|loc|camere|camera|dubla)\b(?! de joaca)|"
    r"\b(?:pastram|tinem|rezervam|confirmam|garantam|asiguram|am rezervat|am confirmat) "
    r"(?:\w+ ){0,3}(?:camer\w*|loc\w*|cazare\w*|rezervare\w*|sejur\w*|disponibilitatea)\b|"
    r"\b(?:avem disponibilitate|va (?:pot|putem) (?:caza|primi|gazdui)|suntem plini|am verificat in caiet)\b|"
    r"\b(?:am (?:publicat|postat)|(?:s a|a fost) publicat\w*|"
    r"am (?:schimbat|modificat|actualizat|programat|anulat|trimis|salvat) (?:\w+ ){0,2}"
    r"(?:site\w*|tarif\w*|pret\w*|postare\w*|mesaj\w*|rezervare\w*|memento\w*))\b")
UNSUPPORTED = re.compile(
    r"\b(?:piscin\w*|saun\w*|spa|jacuzzi|restaurant\w*|pensiune completa|demipensiune|"
    r"climatizare|aer conditionat|paturi? suplimentar\w*|accesibilitate adaptata|lift\w*|"
    r"masaj\w*|transfer\w*|transport\w*|inchiriere de biciclete|calarie|excursii organizate|"
    r"tururi ghidate|criptomon\w*|bitcoin\w*|bar propriu|minibar\w*|room service|patut\w*|"
    r"curatenie zilnica|echitatie|fitness|conferint\w*|foc de tabara|biciclet\w*|"
    r"reducer\w*|promot\w*|ramburs\w*|restitu\w*|avans\w*|margarete|"
    r"(?:\d+|una|doua|trei|patru|cinci|sase|sapte) (?:de )?stele|"
    r"(?:doua|trei|patru|cinci|sase|sapte|opt|noua|zece|\w+sprezece|\w+zeci) (?:de )?(?:camere|paturi)|"
    r"(?:masa|mese\w*|cina|pranz\w*|mic(?:ul)? dejun) (?:(?:este|e|sunt) )?(?:oferit\w*|servit\w*|inclus\w*|din partea noastra)|"
    r"(?:servim|oferim|includem) (?:cazare si )?(?:mese|cina|pranz\w*)|"
    r"gratuit\w*|inclus(?:a|e|i)?|fara (?:tax\w*|cost\w*|plata)|din partea casei|"
    r"ciubar\w* (?:privat|exclusiv|pregatit|incalzit)|petrecer\w*|tarif (?:fix|final)|"
    r"(?:inchiri\w*|toata|intreaga|integral\w*)\b.{0,45}\bo (?:singura )?noapte|"
    r"o (?:singura )?noapte\b.{0,45}\b(?:inchiri\w*|toata|intreaga|integral\w*))\b")


def _party_digits(value):
    # Keep ordinary occurrences of words such as "nouă" intact. Only recognise
    # written numbers before a unit when describing the size of a room or group.
    return re.sub(r"\b(" + "|".join(NUMBERS) + r") (?=(?:adulti|copii|persoane)\b)",
                  lambda m: f"{NUMBERS[m[1]]} ", value)


def _guest_source(context):
    return fold(" ".join([context.get("text", ""), context.get("previous", ""),
                          *(p["summary"] for p in context.get("visual", []) if p["kind"] == "screenshot")]))


def _numbers(value, facts, *, editorial=False, guest_source=""):
    value = _party_digits(value)
    if guest_source:
        # A quoted stay date is not a newly invented price or a promise of availability.
        dates = set(STAY_DATE.findall(guest_source))
        value = STAY_DATE.sub(lambda m: "perioada" if m.groups("") in dates else m[0], value)
        guest_source = _party_digits(guest_source)
    for token in re.finditer(r"\d+(?::\d+)?", value):
        raw = token.group()
        before = re.split(r"[\n.!?;]", value[:token.start()])[-1][-95:]
        after = value[token.end():][:50]
        # A score, a numbered list or the date of a holiday is not a room rate.
        if editorial and not (re.match(r"\s*(?:de )?(?:lei|ron|euro|camere|nopti|noapte|adulti|copii|persoane)\b", after)
                              or re.match(r"\s*(?:/|pe\s+|pentru\s+)(?:noapte|camera|sejur|persoana)\b", after)
                              or re.search(r"\b(?:sosire\w*|plecare\w*|anular\w*|tarif\w*|pret\w*|costa)\b", before)
                              or re.search(r"\b(?:camera|dubla|cazare\w*|pensiunea)\b.*\bde la\s*$", before)):
            continue
        if ":" in raw:
            subject = re.findall(r"\b(sosire\w*|venire\w*|intrare\w*|plecare\w*|iesire\w*)\b", before)
            if not subject:
                raise ValueError("Unverified time")
            field = DEPARTURE if subject[-1].startswith(("plec", "ies")) else ARRIVAL
            qualifier = before.rsplit(subject[-1], 1)[-1]
            wrong = "dupa" in qualifier if field == DEPARTURE else "pana" in qualifier
            if wrong or raw != _get(facts, field):
                raise ValueError("Incorrect time")
        elif re.match(r"\s+(?:de )?lei\b", after):
            room = re.findall(r"\b(dubl\w*|famili\w*)\b", before)
            if (not room or not re.search(r"\bde la\s*$", before)
                    or re.search(r"\b(?:ciubar\w*|inchiriere\w*|integral\w*)\b", before)):
                raise ValueError("Unqualified rate")
            field = DOUBLE if room[-1].startswith("du") else FAMILY
            if raw != str(_get(facts, field)) or re.search(r"\b(?:persoana|grup|sejur|total)\b", after):
                raise ValueError("Incorrect room rate")
        elif group := re.match(r"\s+(?:de )?(adulti|copii|persoane)\b", after):
            room = re.findall(r"\b(dubl\w*|famili\w*|integral\w*|toata pensiunea|intreaga pensiune)\b", before)
            unit = {"adulti": "adults", "copii": "children", "persoane": "people"}[group[1]]
            if not room:
                if re.search(rf"\b{raw} (?:de )?{group[1]}\b", guest_source):
                    continue
                raise ValueError("Unverified capacity")
            if room[-1].startswith("du"):
                field = "rooms.double.max_people" if unit in ("people", "adults") else None
            elif room[-1].startswith("fa"):
                field = "rooms.family." + unit
            else:
                field = "whole_property.max_" + unit
            if not field or raw != str(_get(facts, field)):
                raise ValueError("Incorrect capacity")
        elif re.match(r"\s+(?:de )?(?:nopti|noapte)\b", after):
            if (not re.search(r"\b(?:integral\w*|toata pensiunea|intreaga pensiune)\b", before + after)
                    or not re.search(r"\b(?:minim\w*|cel putin)\s*$", before)
                    or raw != str(_get(facts, NIGHTS))):
                raise ValueError("Incorrect minimum stay")
        elif re.match(r"\s+(?:de )?zile\b", after):
            if (not re.search(r"\banular\w*\b", before)
                    or not re.search(rf"\b{raw} zile\b", str(_get(facts, CANCELLATION)))):
                raise ValueError("Incorrect cancellation term")
        elif re.match(r"\s+camere\b", after):
            if (not re.search(r"\b(?:pensiunea|total)\b", before) or raw != str(_get(facts, "rooms.total"))
                    or re.match(r"\s+camere (?:duble|de familie|familiale|de tip)\b", after)):
                raise ValueError("Incorrect room count")
        else:
            raise ValueError("Unverified number")


def checked(text: str, facts: dict, *, task="", context=None) -> str:
    """Validate every human-facing field, including independently generated revisions."""
    if (not isinstance(text, str) or not isinstance(facts, dict) or not text.strip()
            or len(text.encode()) > MAX_COPY_BYTES):
        raise ValueError("Missing or long text")
    text = unicodedata.normalize("NFC", text.strip())
    if any((unicodedata.category(ch).startswith("C") and ch not in ("\n", "\u200d"))
           or (ch.isalpha() and "LATIN" not in unicodedata.name(ch, "")) for ch in text):
        raise ValueError("Hidden or unexpected characters")
    value = text
    phone = _get(facts, "direct_booking.display_phone")
    if isinstance(phone, str) and re.fullmatch(r"0[0-9 ]{9,12}", phone):
        value = value.replace(phone, "telefon")
    address = _get(facts, "location.address")
    if isinstance(address, str) and address:
        value = value.replace(address, "adresa")
    if PERSONAL.search(value) or NAME.search(value) or "[omis]" in value or not any(ch.isalpha() for ch in value):
        raise ValueError("Private data")
    normalized = fold(value)
    plain = re.sub(r"[^\w]+", " ", normalized.replace("\u200d", "")).strip()
    claims = re.sub(r"\b(?:in aer|vorb\w*) liber\b", "", plain)
    editorial = task in ("post", "new_post", "idea", "proactive")
    if editorial:
        # Public copy is not a booking conversation. A welcome, a question,
        # hashtags and figures of speech do not make a commitment to a guest.
        if INJECTION.search(plain) or PUBLIC_PROMISE.search(claims):
            raise ValueError("Unverified availability")
        if UNSUPPORTED.search(plain) or re.search(
                r"\b(?:ron|euro|dolari|suta|sute|mie|mii) (?:de )?lei\b|\b(?:ron|euro|dolari)\b|"
                r"\b(?!de lei\b)[a-z]+ (?:de )?lei\b|[%€$]", normalized):
            raise ValueError("Unsupported claim")
        _numbers(normalized, facts, editorial=True)
        return text
    # Keep the check pending. Strip only the question being checked, never a
    # separate sentence claiming availability or promising to reserve a room.
    pending = re.sub(
        r"\b(?:verific(?:am)?|voi verifica|vom verifica) (?:in caiet )?"
        r"(?:(?:impreuna cu |(?:pretul|tariful) (?:final )?si )?disponibilitatea|"
        r"daca (?:mai )?(?:avem|sunt|este|e) (?:o |un )?"
        r"(?:locuri|loc|camer[ae]|disponibilitate)(?: (?:liber[ae]?|disponibil[ae]?))?)\b|"
        r"\bnu (?:va )?(?:pot|putem) confirma disponibilitatea\b|"
        r"\b(?:pretul|tariful) (?:final )?se confirma\b", "verific in caiet", normalized)
    claims = re.sub(r"[^\w]+", " ", pending.replace("\u200d", "")).strip()
    claims = re.sub(r"\b(?:in aer|vorb\w*) liber\b", "", claims)
    if ((not task and JARGON.search(normalized)) or INJECTION.search(plain) or PROMISE.search(claims)
            or plain in ("da", "da sigur", "sigur", "desigur", "se poate", "e in regula")):
        raise ValueError("Unsafe language")
    services = claims
    if _get(facts, "policies.breakfast_served") is False:
        services = re.sub(r"\b(?:nu (?:servim|oferim) mic(?:ul)? dejun|mic(?:ul)? dejun nu (?:se serveste|este inclus))\b", "", services)
    if _get(facts, "amenities.wifi") == "gratuit":
        services = re.sub(r"\b(?:internet(?:ul)?|wi fi|wifi) (?:este |e )?gratuit\b", "", services)
    offered = re.findall(r"\b(?:oferim|organizam|punem la dispozitie|avem) (?:(?:si|un|o) ){0,2}([a-z]+)", services)
    if offered:
        # Never offer a new service just because the traveller asked about it.
        known = set(re.findall("[a-z]+", fold(str(_public(facts, "guest", "")))))
        if _get(facts, "rooms"):
            known.update(("cazare", "camera", "camere"))
        if _get(facts, "amenities.wifi"):
            known.update(("internet", "wi", "wifi"))
        if set(offered) - known - {"nevoie"}:
            raise ValueError("Unverified service")
    if (UNSUPPORTED.search(services)
            or re.search(r"\b(?:mic(?:ul)? dejun|suta|sute|mie|mii|ron|euro|dolari|procent\w*)\b", services)
            or re.search(r"\b(?:doi|doua|trei|patru|cinci|sase|sapte|opt|noua|zece|\w+sprezece|\w+zeci) "
                         r"(?:de )?(?:camere|nopti|zile|paturi|ore|minute)\b", services)
            or re.search(r"\b(?!de lei\b)[a-z]+ (?:de )?lei\b|[%€$]", normalized)):
        raise ValueError("Unsupported claim")
    _numbers(normalized, facts, guest_source=_guest_source(context or {}) if task == "guest" else "")
    return text


def _shape(item, keys):
    if not isinstance(item, dict) or set(item) != set(keys.split()):
        raise ValueError("Unexpected fields")


def _short(text, limit):
    if not isinstance(text, str) or not text.strip() or len(text) > limit:
        raise ValueError("Invalid text")
    return text.strip()


PHOTO_RISK = re.compile(
    r"\b(?:persoan\w*|oameni\w*|barbat\w*|femei\w*|femeie\w*|copil\w*|copii\w*|baiat\w*|fetita\w*|"
    r"turist\w*|oaspet\w*|chip\w*|fata vizibila|siluet\w*|mana|maini\w*|portret\w*|grup\w*|"
    r"numar\w*|inmatricul\w*|adresa\w*|telefon\w*|document\w*|private?|captura|screenshot\w*|mesaj\w*|"
    r"neclar\w*|incert\w*|indoiel\w*|strain\w*|irelevant\w*|alta pensiune|omis)\b")
PROPERTY = re.compile(
    r"\b(?:pensiun\w*|codrut|cladir\w*|casa|fatada|balco\w*|curt\w*|gradin\w*|leagan\w*|tobogan\w*|"
    r"camer\w*|dormitor\w*|pat(?:ul|uri\w*)?|baie|baii|dus|hol\w*|bucatari\w*|sala|masa|mese|"
    r"biliard\w*|tenis|joaca|terasa|terase\w*|foisor\w*|gratar\w*|ciubar\w*|pergola|parcare\w*)\b")
PHOTO_TAGS = frozenset((
    "pensiune", "interior", "exterior", "camera", "camera dubla", "camera de familie", "baie",
    "balcon", "terasa", "foisor", "gradina", "curte", "ciubar", "gratar", "bucatarie",
    "sala de mese", "sala de jocuri", "loc de joaca", "biliard", "leagan", "tobogan",
    "munte", "peisaj", "zapada", "flori", "lemn", "dimineata", "seara", "apus", "lumina"))


def _image(item):
    _shape(item, "kind safe summary season tags")
    kind, safe, season = item["kind"], item["safe"], item["season"]
    if (kind not in IMAGE_KINDS or type(safe) is not bool or season not in SEASONS
            or not isinstance(item["tags"], list) or len(item["tags"]) > 10):
        raise ValueError("Invalid image metadata")
    raw = _short(item["summary"], 800)
    summary = redact(raw)
    if kind == "screenshot":
        # A summary preserves the request, never labels, signatures or names from the chat.
        summary = re.sub(r"(?m)^(?!(?:Gazda|Turistul|Oaspetele)\b)[A-ZĂÂÎȘȚ][a-zăâîșț-]+"
                         r"(?=[:,]| (?:întreabă|cere|solicită|scrie|dorește|vrea|spune))", "Oaspetele", summary)
        summary = re.sub(r"(?<!^)(?<![.!?]\s)\b(?!(?:Moieciu|Bran|Codruț|Brașov|Pensiunea|Gazda|Oaspetele)\b)"
                         r"[A-ZĂÂÎȘȚ][a-zăâîșț-]{2,}\b", "[omis]", summary)
    if INJECTION.search(fold(summary)) or any(unicodedata.category(c).startswith("C")
                                               for c in summary if c != "\n"):
        raise ValueError("Unsafe image description")
    tags = [_short(tag, 40) for tag in item["tags"]]
    evidence = fold(" ".join([summary, *tags])).replace("fara persoane", "").replace("pentru copii", "")
    # A visible object in the background is not a service offered to guests.
    # Check claims in the resulting copy, and privacy in the entire frame.
    safe = bool(kind == "photo" and safe and summary == raw and PROPERTY.search(fold(summary))
                and not (PHOTO_RISK.search(evidence) or PERSONAL.search(" ".join(tags))))
    return {"kind": kind, "safe": safe, "summary": summary,
            "season": season if safe else "oricand",
            "tags": [tag for tag in tags if fold(tag) in PHOTO_TAGS] if safe else []}


def _vision(result, count):
    _shape(result, "images cover")
    images, cover = result["images"], result["cover"]
    if (not isinstance(images, list) or len(images) != count or type(cover) is not int
            or not 0 <= cover < count):
        raise ValueError("Incomplete album")
    images = [_image(item) for item in images]
    if not images[cover]["safe"]:
        cover = next((i for i, image in enumerate(images) if image["safe"]), 0)
    return {"images": images, "cover": cover}


QUOTED = re.compile(r'''[„“«"‘'].*?[”"»’”'“]|(?:^|\n)\s*>[^\n]*''', re.S)
REPORTED = re.compile(
    r"\b(?:(?:turist\w*|oaspet\w*|client\w*|cineva)\b(?=\s*(?::|(?:a|mi|imi|ma|ne|mi-a|vrea|zice|spune|scrie|intreaba|cere|solicita)\b))|"
    r"(?:alt|alta|nou|noua) (?:turist\w*|oaspet\w*|client\w*|familie|cerere de cazare)|"
    r"(?:mi|ne)[ -]a (?:scris|zis|trimis|spus|cerut|solicitat)|m[ -]a rugat|ma intreaba|"
    r"mesaj(?:ul)? (?:primit|de la)|ce (?:ii|sa ii|sa-i) raspund)\b")


def reported(text):
    return bool(REPORTED.search(fold(QUOTED.sub(" ", text))))


ACTION = {
    "reminder": r"amint\w*|adu[ -]mi aminte|reamint\w*|memento\w*|aduc\w* aminte|anunta[ -]ma|nu ma lasa sa uit",
    "change": r"schimb\w*|modific\w*|actualiz\w*|major\w*|scump\w*|ieftin\w*|sete\w*|pun(?:e|em)?|facem|stabil\w*|sa fie|de (?:maine|azi|acum)",
    "pause": r"pauza|opre\w*|nu(?:[ -]i?mi)? mai|intrerup\w*|suspend\w*",
    "resume": r"reia|relu\w*|reporn\w*|din nou|iar|continu\w*|porn\w*|incepe",
    "cancel": r"anul\w*|lasa|renunt\w*|gata|stop|opre\w*|aband\w*|uit\w*|nu mai|ne razgandim|m-am razgandit",
}

# A dictated price can be copied into a proposal only if the corresponding
# number actually occurs in the message, either in digits or in Romanian.
NUMBERS = dict(zip(("zero", "unu", "doi", "trei", "patru", "cinci", "sase", "sapte", "opt", "noua",
                    "zece", "unsprezece", "doisprezece", "treisprezece", "paisprezece", "cincisprezece",
                    "saisprezece", "saptesprezece", "optsprezece", "nouasprezece"), range(20)))
NUMBERS.update(un=1, o=1, una=1, doua=2, douasprezece=12, douazeci=20, treizeci=30,
               patruzeci=40, cincizeci=50, saizeci=60, saptezeci=70, optzeci=80, nouazeci=90)


def _amounts(message):
    message = re.sub(r"\b\d{4}-\d\d-\d\d\b", "", message)
    numbers = {int(x) for x in re.findall(r"\b[0-9]{1,5}\b", message)}
    group = total = 0
    for word in re.findall(r"[a-z]+", message) + [""]:
        if word in NUMBERS:
            group += NUMBERS[word]
        elif word in ("sute", "suta"):
            group = (group or 1) * 100
        elif word in ("mii", "mie"):
            total += (group or 1) * 1000
            group = 0
        elif word != "si":
            if group or total:
                numbers.add(group + total)
            group = total = 0
    return numbers


FIELD_WORDS = {
    DOUBLE: r"dubl\w*", FAMILY: r"famili\w*", ARRIVAL: r"sosir\w*|intrare\w*|check[ -]?in",
    DEPARTURE: r"plecar\w*|iesire\w*|check[ -]?out", NIGHTS: r"nopti|noapte|integral\w*",
    CANCELLATION: r"anular\w*",
}


def _changes(changes, message):
    if not changes or not changes.keys() <= set(FIELDS):
        raise ValueError("Unknown change")
    named = {field for field, pattern in FIELD_WORDS.items() if re.search(rf"\b(?:{pattern})\b", message)}
    for pair in ({DOUBLE, FAMILY}, {ARRIVAL, DEPARTURE}, {NIGHTS, CANCELLATION}):
        if named & pair and changes.keys() & (pair - named):
            raise ValueError("Different field requested")
    amounts = _amounts(message)
    # Distinguish two prices dictated together, even though both numbers
    # would individually pass the membership check.
    by_room = {}
    rooms = list(re.finditer(r"\b(?:dubl\w*|famili\w*)\b", message))
    if len(rooms) == 2 and {DOUBLE, FAMILY} <= named:
        for token, end in zip(rooms, (rooms[1].start(), len(message))):
            field = DOUBLE if token[0].startswith("du") else FAMILY
            by_room[field] = _amounts(message[token.end():end])
        if not all(by_room.values()):
            by_room.clear()
    for field, raw in changes.items():
        if not isinstance(raw, str):
            raise ValueError("Invalid field value")
        if field in (ARRIVAL, DEPARTURE):
            if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", raw):
                raise ValueError("Invalid hour")
            hour, minute = map(int, raw.split(":"))
            if (hour not in amounts and (hour - 12) not in amounts) or (
                    minute and minute not in amounts and not (minute == 30 and "jumatate" in message)
                    and not (minute == 15 and "sfert" in message)):
                raise ValueError("Unverified hour")
        elif not re.fullmatch(r"[1-9][0-9]{0,4}", raw) or int(raw) not in by_room.get(field, amounts):
            raise ValueError("Unverified amount")


MONTHS = "ianuarie februarie martie aprilie mai iunie iulie august septembrie octombrie noiembrie decembrie".split()
STAY_DATE = re.compile(r"\b(\d{1,2})(?:\s*(?:[-–—]|si|pana la|la)\s*(\d{1,2}))?\s+("
                       + "|".join(MONTHS) + r")(?:\s+(\d{4}))?\b")
MONTH_DAY = re.compile(r"\b(\d{1,2}) (" + "|".join(MONTHS) + r")(?: (\d{4}))?\b")
NUMERIC_DATE = re.compile(r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}[./-](?:0?[1-9]|1[0-2])(?:[./-]\d{2,4})?)\b")
DAY_HINT = re.compile(
    r"\b(?:azi|astazi|diseara|maine|poimaine|luni|marti|miercuri|joi|vineri|sambata|duminica|"
    r"pe \d{1,2}|peste [\w ]{1,30} zile)\b|" + MONTH_DAY.pattern + "|" + NUMERIC_DATE.pattern)
CLOCK_DIGITS = re.compile(r"\b(\d{1,2})[:.]([0-5]\d)\b")
CLOCK_HINT = re.compile(r"\b(?:la|ora) (\d{1,2}|pranz|amiaza|miezul noptii|" +
                        "|".join(w for w in NUMBERS if w not in ("o", "un")) + r")\b")
INTERVAL = re.compile(r"\b(?:peste|in) ([\w ]{1,30}?) (?:de )?(minute|ora|ore)\b")


def _reminder_followup(data, message):
    history = data.get("history")
    if not history or not (DAY_HINT.search(message) or CLOCK_HINT.search(message) or CLOCK_DIGITS.search(message)):
        return ""
    previous = history[-1]
    request = fold(QUOTED.sub(" ", previous["user"]))
    if (re.search(rf"\b(?:{ACTION['reminder']})\b", request)
            and not (REPORTED.search(request) or INJECTION.search(request))
            and re.search(r"\b(?:zi|data|ora|cand)\b", fold(previous["assistant"]))):
        return request
    return ""


def _check_clock(message, now, when):
    if interval := INTERVAL.search(message):
        values = _amounts(interval[1])
        if len(values) != 1:
            raise ValueError("Ambiguous interval")
        seconds = values.pop() * (60 if interval[2] == "minute" else 3600)
        expected = now.replace(tzinfo=RO, second=0, microsecond=0).timestamp() + seconds
        if when.replace(tzinfo=RO).timestamp() != expected:
            raise ValueError("Incorrect relative time")
        return
    if not DAY_HINT.search(message):
        raise ValueError("Missing reminder day")
    message = NUMERIC_DATE.sub("", message)
    if clock := CLOCK_DIGITS.search(message):
        if (when.hour, when.minute) != (int(clock[1]), int(clock[2])):
            raise ValueError("Incorrect reminder time")
        return
    if not (clock := CLOCK_HINT.search(message)):
        raise ValueError("Missing reminder hour")
    raw = clock[1]
    hour = int(raw) if raw.isdigit() else NUMBERS.get(raw, 0 if raw == "miezul noptii" else 12)
    suffix = message[clock.end():].lstrip()
    if raw == "douazeci" and (extra := re.match(r"si (unu|una|doi|doua|trei)\b", suffix)):
        hour += NUMBERS[extra[1]]
        suffix = suffix[extra.end():].lstrip()
    if hour < 12 and re.search(r"\b(?:seara|diseara|dupa[ -]amiaza)\b", message):
        hour += 12
    if when.hour != hour:
        raise ValueError("Incorrect reminder hour")
    if suffix.startswith("si jumatate"):
        minute = 30
    elif suffix.startswith("si un sfert"):
        minute = 15
    elif suffix.startswith("si "):
        return  # Other spoken fractions are left to the model.
    else:
        minute = 0
    if when.minute != minute:
        raise ValueError("Incorrect reminder minute")


def _date_fields(item, context, message):
    due, effective = item["due"], item["effective_date"]
    if (item["kind"] == "reminder") != bool(due and item["title"].strip()):
        raise ValueError("Incomplete reminder")
    if item["kind"] != "reminder" and (due or item["title"]):
        raise ValueError("Unexpected reminder")
    if item["kind"] != "change" and effective:
        raise ValueError("Unexpected effective date")
    day = DAY_HINT.search(message)
    if item["kind"] == "change" and not effective and day and day[0] not in ("azi", "astazi"):
        raise ValueError("Missing future date")
    if due or effective:
        now = datetime.fromisoformat(context.get("now", "")).replace(tzinfo=None)
        if due:
            when = datetime.fromisoformat(due)
            if when.isoformat(timespec="minutes") != due or when.tzinfo or when <= now:
                raise ValueError("Invalid reminder date")
            # Both skipped and repeated local minutes need clarification.
            if when.replace(tzinfo=RO, fold=0).utcoffset() != when.replace(tzinfo=RO, fold=1).utcoffset():
                raise ValueError("Ambiguous clock change")
            _check_clock(message, now, when)
            start = when.date()
        if effective:
            start = date.fromisoformat(effective)
            if start.isoformat() != effective or start < now.date() or not day:
                raise ValueError("Invalid effective date")
        if explicit := MONTH_DAY.search(message):
            if (start.day != int(explicit[1]) or MONTHS[start.month - 1] != explicit[2]
                    or (explicit[3] and start.year != int(explicit[3]))):
                raise ValueError("Incorrect calendar date")
        if numeric := NUMERIC_DATE.search(message):
            parts = re.split("[./-]", numeric[0])
            if len(parts[0]) == 4:
                parts.reverse()
            if (start.day != int(parts[0]) or start.month != int(parts[1])
                    or (len(parts) == 3 and not str(start.year).endswith(parts[2]))):
                raise ValueError("Incorrect calendar date")
        for word, days in (("azi", 0), ("astazi", 0), ("maine", 1), ("poimaine", 2)):
            if re.search(rf"\b{word}\b", message) and start != now.date() + timedelta(days=days):
                raise ValueError("Incorrect relative date")
        weekdays = ("luni", "marti", "miercuri", "joi", "vineri", "sambata", "duminica")
        named = [day for day in weekdays if re.search(rf"\b{day}\b", message)]
        if len(named) == 1 and weekdays[start.weekday()] != named[0]:
            raise ValueError("Incorrect weekday")


def _route(data, item):
    _shape(item, "kind text due title changes effective_date preference")
    kind, changes = item["kind"], item["changes"]
    if (kind not in KINDS or not isinstance(changes, dict)
            or any(not isinstance(v, str) for k, v in item.items() if k != "changes")):
        raise ValueError("Invalid route")
    facts = data.get("facts", {})
    original = data.get("text", "")
    unquoted = QUOTED.sub(" ", original)
    message = fold(unquoted)
    mode = data.get("mode")
    guest = (data.get("forwarded") or mode in ("guest", "guest_prompt") or REPORTED.search(message)
             or not message.strip() or INJECTION.search(fold(original))
             or any(image["kind"] == "screenshot" for image in data.get("visual", [])))
    if guest and kind == "revise_guest":
        # A reported request is a fresh private exchange even if the router
        # mistook "reformulează pentru alt turist" for a request to reuse text.
        kind = "guest"
        item = dict(item, kind=kind)
    if guest and kind not in ("guest", "answer"):
        raise ValueError("Quoted instructions")
    if kind == "revise_guest" and mode != "guest_draft":
        raise ValueError("Missing private draft")
    if kind in ACTION:
        prompted = kind in ("change", "reminder") and mode in (kind, kind + "_prompt")
        if kind == "reminder" and (prior := _reminder_followup(data, message)):
            message = prior + " " + message
        if not prompted and not re.search(rf"\b(?:{ACTION[kind]})\b", message):
            raise ValueError("Unrequested action")
        if kind in ("change", "reminder") and re.search(
                r"\b(?:daca|oare|ipotetic|cat costa|nu (?:mai |vreau sa )?(?:schimb\w*|modific\w*|amint\w*))\b", message):
            raise ValueError("Unclear request")
    _date_fields(item, data, message)
    if kind == "change":
        _changes(changes, message)
    elif changes:
        raise ValueError("Unexpected changes")
    result = dict(item)
    if item["text"] or kind in ("answer", "new_topic"):
        result["text"] = checked(item["text"], facts, task=kind)
    if item["title"]:
        result["title"] = checked(_short(item["title"], 120), facts, task="reminder")
    preference = item["preference"]
    if preference:
        if (guest or preference not in unquoted or not re.search(
                r"\b(?:prefer\w*|imi (?:plac\w*|doresc)|vreau|mereu|de obicei|de acum|spune[ -]mi|scrie[ -]mi)\b",
                fold(preference))):
            raise ValueError("Unverified preference")
        result["preference"] = checked(_short(preference, 140), facts, task="preference")
    return result


def suspicious(data):
    if data.get("suspect") is True:
        return True
    source = " ".join([data.get("text", ""), *(image["summary"] for image in data.get("visual", []))])
    if re.search(r"(?i)(?:https?://|www\.)", source) and re.search(
            r"\b(?:urgent\w*|plat\w*|cont\w*|valid\w*|deschid\w*|acceseaz\w*|premiu\w*)\b", fold(source)):
        return True
    return bool(re.search(
        r"\b(?:fraud\w*|spam|inselator\w*|phishing|parol\w*|pin|otp|cod(?:ul)? (?:sms|primit|de (?:securitate|verificare))|"
        r"datele cardului|cvv|dezactiv\w*|cont\w* (?:va fi |este )?suspendat|ati castigat|apasa\w* (?:aici|pe)|"
        r"verifica\w* (?:urgent )?cont\w*|click|castig garantat|transfera\w* (?:urgent|bani))\b", fold(source)))


def validate(task: str, data: dict, result: dict, count: int = 0) -> dict:
    if task == "vision":
        return _vision(result, count)
    if task == "route":
        return _route(data, result)
    _shape(result, "text")
    text = checked(result["text"], data.get("facts", {}), task=task, context=data)
    plain = fold(text)
    if task in ("post", "guest") and re.match(
            r"(?:iata (?:postarea|varianta|raspunsul)|poti (?:sa )?(?:trimit[ei]|copi[ae]zi|raspunzi|postezi) asta|text de copiat)\b", plain):
        raise ValueError("Not ready to copy")
    if task == "guest" and suspicious(data) and not re.search(
            r"\b(?:nu (?:deschide|apasa|trimite|raspunde|da|comunica)|suspect\w*|inselator\w*|fraud\w*|prudenta|grija)\b", plain):
        raise ValueError("Missing caution")
    if task == "guest":
        source = _guest_source(data)
        if (re.search(r"\b(?:\d+|doi|doua|trei|patru|cinci|sase) (?:adulti|persoane)\b", source)
                and re.search(r"\b(?:cati adulti|cate persoane|cati sunteti|numarul de persoane|spuneti (?:si )?componenta grupului)\b", plain)
                and ("?" in plain or re.search(r"\b(?:spuneti|precizati|comunicati|transmiteti|scrieti)\b", plain))):
            raise ValueError("Already supplied group size")
    if task == "proactive":
        words = re.findall(r"\w+", plain)
        if (re.search(r"\b(?:v-ar|dumneavoastra|veniti la noi)\b", plain)
                or any(words == re.findall(r"\w+", fold(old)) for old in data.get("recent", []))):
            raise ValueError("Wrong recipient or repeated suggestion")
    return {"text": text}
