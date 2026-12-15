"""Discover only the site's own properties when IDs haven't been configured."""
import json
import os
import re
from urllib.parse import urlsplit

from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials

from collect_data import Session, reason


def find_gsc(session, domain):
    result = session.get("https://www.googleapis.com/webmasters/v3/sites")
    result.raise_for_status()
    sites = {x["siteUrl"] for x in result.json().get("siteEntry", [])
             if x.get("permissionLevel") != "siteUnverifiedUser"}
    return next((url for url in (f"sc-domain:{domain}", f"https://{domain}/") if url in sites), None)


def find_ga4(session, measurement):
    admin = "https://analyticsadmin.googleapis.com/v1beta/"
    response = session.get(admin + "accountSummaries", params={"pageSize": 200})
    response.raise_for_status()
    for account in response.json().get("accountSummaries", []):
        for info in account.get("propertySummaries", []):
            prop = info["property"]
            if not re.fullmatch(r"properties/\d+", prop):
                continue
            streams = session.get(admin + prop + "/dataStreams")
            streams.raise_for_status()
            if any(s.get("webStreamData", {}).get("measurementId") == measurement
                   for s in streams.json().get("dataStreams", [])):
                return prop.split("/")[1]


def configure(facts):
    for env, scope, lookup, key in [
        ("GSC_SITE_URL", "webmasters", find_gsc, urlsplit(facts["url"]).hostname),
        ("GA4_PROPERTY_ID", "analytics", find_ga4, facts["direct_booking"]["measurement_id"]),
    ]:
        raw = os.getenv(env.split("_")[0] + "_SERVICE_ACCOUNT_JSON") or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
        if not raw or os.getenv(env):
            continue
        try:
            with Session() as session:
                creds = Credentials.from_service_account_info(
                    json.loads(raw), scopes=[f"https://www.googleapis.com/auth/{scope}.readonly"])
                creds.refresh(Request(session=session))
                session.headers["Authorization"] = "Bearer " + creds.token
                value = lookup(session, key)
                if value:
                    os.environ[env] = value
                    print(env, "matched")
                else:
                    print(env, "awaiting access")
        except Exception as error:
            print(env, reason(error))
