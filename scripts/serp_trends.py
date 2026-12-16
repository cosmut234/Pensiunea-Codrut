"""Optional, free-plan-only Google Trends access through SerpApi."""
from datetime import datetime, timedelta, timezone


def get_json(session, key, path, **params):
    # Never follow a redirect with credentials or persist metadata, which can include URLs.
    response = session.get("https://serpapi.com/" + path, params={**params, "api_key": key},
                           allow_redirects=False, timeout=(5, 50))
    response.raise_for_status()
    data = response.json()
    if (params.get("data_type") == "RELATED_QUERIES"
            and data.get("error") == "Google Trends hasn't returned any results for this query."):
        return {"related_queries": {}, "no_data": True}
    if "error" in data:
        raise ValueError("Provider returned no data")
    return data


def available(session, key):
    account = get_json(session, key, "account.json")
    if (account.get("plan_monthly_price") != 0
            or "free" not in str(account.get("plan_name", "")).lower()
            or account.get("account_status", "").lower() != "active"):
        raise PermissionError("Requires an active Free plan")
    return max(0, int(account.get("plan_searches_left", 0)))


def timeline(payload, terms, start, end, weekly):
    result = {term: {} for term in terms}
    for row in payload["interest_over_time"]["timeline_data"]:
        day = datetime.fromtimestamp(int(row["timestamp"]), timezone.utc).date()
        if row.get("isPartial") or row.get("is_partial") or not start <= day <= end:
            continue
        if weekly and day + timedelta(days=6) > end:
            continue
        for value in row["values"]:
            term = value["query"]
            score = value.get("extracted_value", 0 if value.get("value") == "<1" else None)
            if type(score) is not int or not 0 <= score <= 100 or day in result[term]:
                raise ValueError("Invalid index")
            result[term][day] = None if value.get("value") == "<1" else score
    for points in result.values():
        days = sorted(points)
        if len(days) < 2 or any((b - a).days != (7 if weekly else 1) for a, b in zip(days, days[1:])):
            raise ValueError("Unexpected time resolution")
    return result


def related(payload):
    result = {"rising": [], "breakout": []}
    for item in payload["related_queries"].get("rising", []):
        if item.get("value") == "Breakout" or item.get("extracted_value", 0) >= 5000:
            result["breakout"].append(item["query"])
        else:
            result["rising"].append({"query": item["query"], "growth_pct": item["extracted_value"]})
    return result


def fetch(session, key, group, grain, start, end):
    queries = grain == "related_90d"
    payload = get_json(session, key, "search.json", engine="google_trends", geo="RO", hl="en",
                       q=",".join(group), tz=0, date=f"{start} {end}",
                       data_type="RELATED_QUERIES" if queries else "TIMESERIES")
    if queries:
        return {group[0]: dict(related(payload), start=str(start), end=str(end), source="serpapi",
                               no_data=payload.get("no_data", False))}
    return timeline(payload, group, start, end, grain == "weekly")
