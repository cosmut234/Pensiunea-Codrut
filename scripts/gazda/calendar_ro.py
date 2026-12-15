"""Wall time for the owner, UTC seconds for persistence and retries."""
import secrets
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

RO = ZoneInfo("Europe/Bucharest")
START, END = time(10), time(18, 30)
DAY = 86400
DAYS = ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică")
MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie",
          "august", "septembrie", "octombrie", "noiembrie", "decembrie")


def local(stamp):
    return datetime.fromtimestamp(stamp, RO)


def describe(stamp):
    d = local(stamp)
    return f"{DAYS[d.weekday()]}, {d.day} {MONTHS[d.month-1]} {d.year}, la {d:%H:%M}"


def parse_due(value, now):
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=RO)
    if (parsed.timestamp() <= now or parsed.utcoffset() != parsed.replace(fold=1).utcoffset()
            or parsed.strftime("%Y-%m-%dT%H:%M") != value):
        raise ValueError("Past, ambiguous or nonexistent time")
    return int(parsed.timestamp())


def daytime(stamp):
    return START <= local(stamp).time() < END


def next_daytime(stamp):
    here = local(stamp)
    if daytime(stamp):
        return stamp
    day = here.date() + timedelta(days=int(here.time() >= END))
    return datetime.combine(day, START, RO).timestamp() + secrets.randbelow(45 * 60)


def next_ping(now):
    # Intersect local daytime windows with the absolute 48–72 hour interval,
    # including the shortened and lengthened days at daylight saving changes.
    low, high = int(now) + 2 * DAY + 1, int(now) + 3 * DAY
    start = local(low).date()
    ranges = []
    for i in range(3):
        day = start + timedelta(days=i)
        lo = max(low, int(datetime.combine(day, START, RO).timestamp()))
        hi = min(high, int(datetime.combine(day, END, RO).timestamp()) - 1)
        if lo <= hi:
            ranges.append((lo, hi - lo + 1))
    pick = secrets.randbelow(sum(count for _, count in ranges))
    for base, count in ranges:
        if pick < count:
            return base + pick
        pick -= count
    raise AssertionError("Missing daytime window")


def season(now):
    return ("iarna", "primavara", "vara", "toamna")[(local(now).month % 12) // 3]
