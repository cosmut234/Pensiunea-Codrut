"""Weekly RO demand signals. No generated claims, credentials or raw error bodies."""
import csv
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from statistics import mean
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests
from dateutil.easter import EASTER_ORTHODOX, easter
from dateutil.relativedelta import relativedelta
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials
from requests.adapters import HTTPAdapter
from trendspy import Trends
from trendspy.client import TrendsQuotaExceededError
from urllib3.util.retry import Retry

import serp_trends

DATA = Path(__file__).resolve().parents[1] / "data"
DAY = timedelta(days=1)
TERMS = ["cazare bran", "cazare moieciu", "cazare la munte", "pensiune cu ciubar",
         "weekend la munte", "inchiriere integrala pensiune", "cazare la munte cu copii"]


class Session(requests.Session):
    """Bound even library-internal requests. POSTs here are read-only reports or auth."""
    def __init__(self):
        super().__init__()
        retries = Retry(total=2, backoff_factor=2, allowed_methods={"GET", "POST"},
                        status_forcelist=(429, 500, 502, 503, 504), raise_on_status=False,
                        retry_after_max=60)
        self.mount("https://", HTTPAdapter(max_retries=retries))
        self.headers["User-Agent"] = "CodrutWeeklySEO/1.0 (+https://pensiuneacodrut.com/)"

    def request(self, method, url, **kwargs):
        kwargs["timeout"] = (5, 20)
        return super().request(method, url, **kwargs)


class TrendsSession(Session):
    """Space both the widget and the data request. Retry quota failures in a later run."""
    def __init__(self):
        super().__init__()
        self.mount("https://", HTTPAdapter(max_retries=0))
        self.next_request = 0

    def request(self, method, url, **kwargs):
        wait = self.next_request - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.next_request = time.monotonic() + 12
        return super().request(method, url, **kwargs)


def reason(error):
    # Avoid logging URLs (tokens), response bodies, Google queries and private keys.
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"http_{error.response.status_code}"
    if isinstance(error, TrendsQuotaExceededError):
        return "quota"
    return type(error).__name__


def seasonal(today):
    """Search prompts only. Vacation anchors are planning hints, never school dates."""
    anchors = []
    for year in (today.year, today.year + 1):
        pascha = easter(year, EASTER_ORTHODOX)
        anchors.extend([
            (date(year, 1, 24), "cazare 24 ianuarie", "holiday"),
            (date(year, 2, 15), "vacanta de schi la munte", "season"),
            (date(year, 2, 24), "dragobete la munte", "season"),
            (pascha, "cazare paste bran", "holiday"),
            (date(year, 5, 1), "1 mai la munte", "holiday"),
            (pascha + 49 * DAY, "cazare rusalii la munte", "holiday"),
            (date(year, 6, 1), "1 iunie la munte", "holiday"),
            (date(year, 6, 20), "vacanta de vara la munte", "season"),
            (date(year, 8, 15), "cazare sfanta maria la munte", "holiday"),
            (date(year, 10, 25), "vacanta de toamna la munte", "season"),
            (date(year, 10, 31), "halloween bran", "season"),
            (date(year, 12, 1), "1 decembrie la munte", "holiday"),
            (date(year, 12, 20), "vacanta de iarna la munte", "season"),
            (date(year, 12, 25), "cazare craciun bran", "holiday"),
            (date(year, 12, 31), "revelion bran", "holiday"),
        ])
    return [{"term": term, "anchor": str(day), "kind": kind, "days_ahead": delta,
             "priority_30_60": 30 <= delta <= 60}
            for day, term, kind in sorted(anchors) if 0 <= (delta := (day - today).days) <= 90]


def changes(points):
    """Compare two complete equal-length periods on one daily normalization scale."""
    result = {}
    if not points:
        return result
    end = max(points)
    for n in (30, 90):
        series = [points.get(end - DAY * i) for i in range(2 * n)]
        if None in series:
            continue
        current, previous = mean(series[:n]), mean(series[n:])
        nonzero = [sum(x > 0 for x in part) for part in (series[:n], series[n:])]
        result[f"{n}d"] = {"start": str(end - (n - 1) * DAY), "end": str(end),
                           "mean": round(current, 2), "previous_mean": round(previous, 2),
                           "nonzero_days_current_previous": nonzero,
                           "change_pct": round(100 * (current / previous - 1), 1)
                           if min(nonzero) >= n / 2 else None}
    return result


def series(points, source, grain):
    result = {"source": source, "start": str(min(points)), "end": str(max(points)),
              "points": {str(k): v for k, v in sorted(points.items())}}
    if grain == "daily":
        result["changes"] = changes(points)
    return result


def manual_csv(path, today):
    """Read Google Trends multiTimeline exports, including RO headers and BOM."""
    text = path.read_text(encoding="utf-8-sig")
    header = re.search(r"(?im)^(?:day|week|date|zi|săptămână|saptamana|data|dată)\s*[,;\t]", text)
    if not header:
        raise ValueError("CSV header")
    rows = csv.reader(text[header.start():].splitlines(), delimiter=header[0][-1])
    columns = [re.sub(r":\s*\([^)]*\)\s*$", "", name.strip()).casefold() for name in next(rows)]
    values = {term: {} for term in columns[1:] if term}
    for row in rows:
        if not row or not row[0].strip():
            continue
        day = date.fromisoformat(row[0].strip()[:10])
        for term, value in zip(columns[1:], row[1:]):
            if term and value.strip() and day < today:
                score = value.strip()
                if score != "<1" and (not score.isdigit() or int(score) > 100):
                    raise ValueError("CSV index")
                values[term][day] = None if score == "<1" else int(score)
    grain = "weekly" if columns[0] in ("week", "săptămână", "saptamana") else "daily"
    return grain, {k: v for k, v in values.items() if v}


def timeline(client, terms, start, end):
    _, raw = client.interest_over_time(terms, geo="RO", timeframe=f"{start} {end}", return_raw=True)
    data = {term: {} for term in terms}
    for row in raw["default"]["timelineData"]:
        day = datetime.fromtimestamp(int(row["time"]), timezone.utc).date()
        if row.get("isPartial") or not start <= day <= end:
            continue
        for term, score in zip(terms, row["value"], strict=True):
            data[term][day] = score
    return data


def related(client, term, end):
    _, raw = client.related_queries(term, geo="RO", timeframe=f"{end - 89 * DAY} {end}", return_raw=True)
    lists = raw["default"]["rankedList"]
    result = {"rising": [], "breakout": []}
    for item in lists[1]["rankedKeyword"] if len(lists) > 1 else []:
        label = item.get("formattedValue", "")
        if "breakout" in label.lower() or item["value"] >= 5000:
            result["breakout"].append(item["query"])
        else:
            result["rising"].append({"query": item["query"], "growth_pct": item["value"]})
    return result


REFRESH_DAYS = {"daily": 3, "weekly": 7, "related_90d": 7}
MAX_AGE = {"daily": 7, "weekly": 16, "related_90d": 8}


def load_cache(path):
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if cache.get("geo") == "RO" and isinstance(cache.get("terms"), dict):
            return cache
    except (OSError, ValueError, AttributeError):
        pass
    return {"geo": "RO", "terms": {}}


def save_cache(path, cache):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def pending_batches(today, terms, cache, single=False):
    # With one batch a day, strict daily-first ordering would starve the other series.
    jobs = list(due_batches(today, terms, cache))
    if single:
        preferred = ("daily", "weekly", "daily", "related_90d", "daily", "weekly", "daily")[today.weekday()]
        def priority(job):
            grain, group = job
            oldest = min(cache["terms"].get(t, {}).get(grain, {}).get("collected", "") for t in group)
            return grain != preferred, oldest
        jobs.sort(key=priority)
    yield from jobs


def due_batches(today, terms, cache):
    # Keep whole series on their original scale. Never splice points from separate requests.
    for grain, interval in REFRESH_DAYS.items():
        size = 1 if grain == "related_90d" else 5
        for i in range(0, len(terms), size):
            group = terms[i:i + size]
            if [grain, group] in cache.get("failed_batches", []):
                continue
            parts = [cache["terms"].get(t, {}).get(grain, {}) for t in group]
            if any(not (str(today - interval * DAY) < p.get("collected", "") <= str(today))
                   for p in parts):
                yield grain, group


def pause_until(error, failures):
    now = datetime.now(timezone.utc)
    resume = now + timedelta(hours=6 * 2 ** min(failures - 1, 2))
    if isinstance(error, requests.HTTPError) and error.response is not None:
        value = error.response.headers.get("Retry-After")
        if isinstance(value, str) and value:
            try:
                hint = now + timedelta(seconds=int(value)) if value.isdigit() else parsedate_to_datetime(value)
                resume = max(resume, hint)
            except (TypeError, ValueError, OverflowError):
                pass
    return resume.isoformat()


def trends_window(today, grain):
    # Trends requests use tz=0. After midnight in Romania, yesterday may still be open in UTC.
    stop = min(today, datetime.now(timezone.utc).date())
    span = {"daily": 187 * DAY, "weekly": relativedelta(years=3), "related_90d": 90 * DAY}
    return stop - span[grain], stop - DAY


def fetch_batch(client, today, grain, group):
    start, end = trends_window(today, grain)
    if grain == "related_90d":
        return {group[0]: dict(related(client, group[0], end), source="trendspy",
                               start=str(end - 89 * DAY), end=str(end))}
    data = timeline(client, group, start, end)
    if not all(data.values()):
        raise ValueError("Empty timeline")
    return {term: series(points, "trendspy", grain) for term, points in data.items()}


def backup_batches(today, terms, cache, path, live, errors, remaining):
    key = os.getenv("SERPAPI_KEY", "").strip()
    if not key or remaining <= 0:
        return
    # A rolling local cap counts failed attempts too. Only public queries go to SerpApi.
    calls = [day for day in cache.get("backup_calls", []) if day > str(today - 31 * DAY)]
    jobs = list(pending_batches(today, terms, cache, remaining == 1))
    if not jobs or len(calls) >= 150:
        return
    with requests.Session() as session:
        try:
            budget = min(remaining, 150 - len(calls), serp_trends.available(session, key))
        except Exception as error:
            errors.append({"source": "serpapi", "reason": reason(error)})
            return
        if not budget:
            errors.append({"source": "serpapi", "reason": "no_free_credits"})
            return
        for i, (grain, group) in enumerate(jobs[:budget]):
            if i:
                time.sleep(2)
            calls.append(str(today))
            cache["backup_calls"] = calls
            save_cache(path, cache)
            start, end = trends_window(today, grain)
            try:
                batch = serp_trends.fetch(session, key, group, grain, start, end)
                if grain != "related_90d":
                    batch = {t: series(points, "serpapi", grain) for t, points in batch.items()}
            except Exception as error:
                code = reason(error)
                errors.append({"source": "serpapi", "part": grain, "reason": code})
                if code in ("http_429", "http_401", "http_403"):
                    break
                cache["failed_batches"].append([grain, group])
            else:
                for term, part in batch.items():
                    cache["terms"].setdefault(term, {})[grain] = dict(part, collected=str(today))
                    live.add((term, grain))
            save_cache(path, cache)


def trends(today, terms, limit=None):
    path = DATA / "trends_cache.json"
    cache = load_cache(path)
    if cache.get("attempt_date") != str(today):
        cache.update(attempt_date=str(today), failed_batches=[])
    cache["terms"] = {t: cache["terms"][t] for t in terms if t in cache["terms"]}
    errors, live = [], set()
    completed = 0
    blocked = cache.get("resume_utc", "") > datetime.now(timezone.utc).isoformat()
    if blocked:
        errors.append({"reason": "cooldown", "previous": cache.get("reason")})
    elif limit != 0:
        client = Trends(language="en", tzs=0, request_delay=12, max_retries=1)
        client.session.close()
        with TrendsSession() as session:
            client.session = session
            for index, (grain, group) in enumerate(pending_batches(today, terms, cache, limit == 1)):
                if limit is not None and index >= limit:
                    break
                try:
                    batch = fetch_batch(client, today, grain, group)
                except Exception as error:
                    code = reason(error)
                    errors.append({"part": grain, "terms": group, "reason": code})
                    if code in ("http_429", "http_403", "quota") or len(errors) >= 3:
                        failures = cache.get("failures", 0) + 1
                        cache.update(failures=failures, reason=code, resume_utc=pause_until(error, failures))
                        save_cache(path, cache)
                        blocked = True
                        break
                    # Let other batches go first if this one has no data or a malformed response.
                    cache["failed_batches"].append([grain, group])
                    save_cache(path, cache)
                    continue
                for term, part in batch.items():
                    cache["terms"].setdefault(term, {})[grain] = dict(part, collected=str(today))
                    live.add((term, grain))
                completed += 1
                for key in ("failures", "reason", "resume_utc"):
                    cache.pop(key, None)
                save_cache(path, cache)

    if blocked:
        backup_batches(today, terms, cache, path, live, errors, (limit if limit is not None else 24) - completed)

    results = {t: {} for t in terms}
    for term, parts in cache["terms"].items():
        for grain, part in parts.items():
            if grain in MAX_AGE and str(today - 30 * DAY) <= part["collected"] <= str(today):
                origin = "live" if (term, grain) in live else "cache"
                results[term][grain] = dict(part, origin=origin)
    # Manually exported variants supplement missing charts only during an outage.
    incomplete = {g for g in ("daily", "weekly") if any(
        results[t].get(g, {}).get("end", "") < str(today - MAX_AGE[g] * DAY) for t in terms)}
    for path in sorted(DATA.glob("trends_manual*.csv")):
        try:
            grain, values = manual_csv(path, today)
            for term, points in values.items():
                if grain not in incomplete and term not in results:
                    continue
                target = results.setdefault(term, {})
                if str(max(points)) > target.get(grain, {}).get("end", ""):
                    target[grain] = dict(series(points, path.name, grain), origin="csv")
        except (ValueError, OSError, csv.Error, IndexError) as error:
            errors.append({"file": path.name, "reason": reason(error)})
    counts = {"live": 0, "cache": 0, "csv": 0}
    for parts in results.values():
        for grain, part in parts.items():
            part["stale"] = part["end"] < str(today - MAX_AGE[grain] * DAY)
            if part["stale"]:
                part.pop("changes", None)
            counts[part["origin"]] += 1
    missing = {t: [g for g in MAX_AGE if results[t].get(g, {}).get("stale", True)
                   or results[t][g].get("no_data")] for t in terms}
    missing = {t: keys for t, keys in missing.items() if keys}
    status = "ok" if not missing else "partial" if any(results.values()) else "unavailable"
    return {"status": status, "geo": "RO", "live_parts": counts["live"], "parts": counts,
            "timeline_terms": {g: sum(g in results[t] and not results[t][g]["stale"] for t in terms)
                               for g in ("daily", "weekly")},
            "stopped_early": blocked, "resume_utc": cache.get("resume_utc") if blocked else None,
            "missing_or_stale": missing, "errors": errors, "terms": results}


def trending_now(today):
    """Public RO feed. A matching headline is context, never a keyword interest score."""
    path = DATA / "trending_now_ro.json"
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    cutoff = str(today - 6 * DAY)
    items = {x["title"]: x for x in previous.get("items", []) if x["day_ro"] >= cutoff}
    result = {"geo": "RO", "source": "Google Trends RSS", "last_success_utc": previous.get("last_success_utc")}
    try:
        with Session() as session:
            session.mount("https://", HTTPAdapter(max_retries=0))
            response = session.get("https://trends.google.com/trending/rss", params={"geo": "RO"})
            response.raise_for_status()
            channel = ElementTree.fromstring(response.content).find("channel")
            if channel is None:
                raise ValueError("Invalid Trends RSS")
            entries = channel.findall("item")
            for entry in entries:
                title = entry.findtext("title", "").strip()
                if not re.search(r"\b(bran|moi?eciu\w*|fundata|cheile gr[ăa]di[șşs]tei|"
                                 r"r[âa][șşs]nov|z[ăa]rne[șşs]ti|cazare la munte|weekend la munte)\b", title, re.I):
                    continue
                stamp = parsedate_to_datetime(entry.findtext("pubDate"))
                day = str(stamp.astimezone(ZoneInfo("Europe/Bucharest")).date())
                if cutoff <= day <= str(today):
                    items[title] = {"title": title, "day_ro": day}
            result.update(status="ok", last_success_utc=datetime.now(timezone.utc).isoformat(),
                          scanned_now=len(entries))
    except Exception as error:
        result.update(status="unavailable", reason=reason(error))
    result["items"] = sorted(items.values(), key=lambda x: x["day_ro"], reverse=True)[:30]
    if result["status"] == "ok":
        save_cache(path, result)
    return result


def news(session):
    response = session.get("https://news.google.com/rss/search", params={
        "q": '("Castelul Bran" OR "Moieciu" OR "Bran Brașov" OR "Cheile Grădiștei" OR "Fundata") '
             '(festival OR eveniment OR turism OR târg OR vacanță OR schi) when:30d',
        "hl": "ro", "gl": "RO", "ceid": "RO:ro"})
    response.raise_for_status()
    root = ElementTree.fromstring(response.content)
    if root.find("channel") is None:
        raise ValueError("RSS")
    items = {}
    for entry in root.findall("./channel/item"):
        title = entry.findtext("title", "").strip()
        if not re.search(r"\b(bran|moi?eciu\w*|fundata|gr[ăa]di[șşs]tei)\b", title, re.I):
            continue
        if not re.search(r"festival|eveniment|t[âa]rg|schi\b|p[âa]rti|patinoar|vacan[țţt]|"
                         r"revelion|turis|castel|muzeu|concert|colind|cazare|traseu|drume[țţt]", title, re.I):
            continue
        published = parsedate_to_datetime(entry.findtext("pubDate")).isoformat()
        items[title] = {"title": title, "published": published, "publisher": entry.findtext("source"),
                        "url": entry.findtext("link")}
    return {"status": "ok", "items": sorted(items.values(), key=lambda x: x["published"], reverse=True)[:12]}


def gsc(session, site, dates):
    url = f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}/searchAnalytics/query"
    result = {"status": "ok", "dates": dates}
    for dim in ("page", "query"):
        response = session.post(url, json={**dates, "dimensions": [dim], "rowLimit": 25000, "dataState": "all"})
        response.raise_for_status()
        top, opportunities = [], []
        for row in response.json().get("rows", []):
            value = row["keys"][0]
            if dim == "page":
                value = urlsplit(value).path
            record = {dim: value, **{k: row[k] for k in ("clicks", "impressions", "position", "ctr")}}
            if len(top) < 25:
                top.append(record)
            flags = []
            if 5 <= row["position"] <= 20:
                flags.append("position_5_20")
            if row["impressions"] >= 100 and row["ctr"] < 0.02:
                flags.append("high_impressions_low_ctr")
            if flags:
                opportunities.append({**record, "signals": flags})
        result[dim] = {"top": top, "opportunities": sorted(
            opportunities, key=lambda x: -x["impressions"])[:40]}
    return result


def ga4(session, property_id, dates):
    if not property_id.isdigit():
        raise ValueError("GA4 property")
    url = f"https://analyticsdata.googleapis.com/v1beta/properties/{property_id}:runReport"
    events = json.loads((DATA / "pensiune_facts.json").read_text(encoding="utf-8"))["direct_booking"]["analytics_events"]
    organic = {"filter": {"fieldName": "sessionDefaultChannelGroup",
                          "stringFilter": {"matchType": "EXACT", "value": "Organic Search"}}}
    result = {"status": "ok", "dates": dates, "channel": "Organic Search"}
    for dimension, metric in [("landingPage", "sessions"), ("eventName", "eventCount")]:
        filters = [organic]
        if dimension == "eventName":
            filters.append({"filter": {"fieldName": dimension, "inListFilter": {"values": events}}})
        response = session.post(url, json={
            "dateRanges": [dates], "dimensions": [{"name": dimension}], "metrics": [{"name": metric}],
            "dimensionFilter": {"andGroup": {"expressions": filters}} if len(filters) > 1 else organic,
            "orderBys": [{"metric": {"metricName": metric}, "desc": True}], "limit": "100"})
        response.raise_for_status()
        result[dimension] = [{dimension: row["dimensionValues"][0]["value"].split("?")[0],
                              metric: int(row["metricValues"][0]["value"])}
                             for row in response.json().get("rows", [])]
    return result


def google_report(fetch, variable, scope, today):
    prefix = variable.split("_", 1)[0]
    raw = os.getenv(f"{prefix}_SERVICE_ACCOUNT_JSON") or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    target = os.getenv(variable)
    if not raw or not target:
        return {"status": "not_configured"}
    credentials = Credentials.from_service_account_info(json.loads(raw), scopes=[
        f"https://www.googleapis.com/auth/{scope}.readonly"])
    with Session() as session:
        credentials.refresh(Request(session=session))
        session.headers["Authorization"] = f"Bearer {credentials.token}"
        return fetch(session, target, {"startDate": str(today - 28 * DAY), "endDate": str(today - DAY)})


def saved_feed():
    try:
        return json.loads((DATA / "trending_now_ro.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "unavailable", "items": []}


def collect(today, *, trends_limit=None):
    calendar = seasonal(today)
    terms = TERMS + [item["term"] for item in calendar]
    snapshot = {"date": str(today), "seasonal_prompts": calendar}
    with Session() as session:
        for name, fetch in {
            "trends": lambda: trends(today, terms, limit=trends_limit),
            "trending_now_ro": lambda: saved_feed() if trends_limit == 0 else trending_now(today),
            "news": lambda: news(session),
            "gsc": lambda: google_report(gsc, "GSC_SITE_URL", "webmasters", today),
            "ga4": lambda: google_report(ga4, "GA4_PROPERTY_ID", "analytics", today),
        }.items():
            try:
                snapshot[name] = fetch()
            except Exception as error:
                snapshot[name] = {"status": "unavailable", "reason": reason(error)}
            print(name, snapshot[name]["status"], flush=True)
    return snapshot


if __name__ == "__main__":
    data = collect(datetime.now(ZoneInfo("Europe/Bucharest")).date())
    temporary = DATA / "weekly_snapshot.json.tmp"
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(DATA / "weekly_snapshot.json")
