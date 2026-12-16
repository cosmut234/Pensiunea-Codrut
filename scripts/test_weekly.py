"""Offline contract checks. Run with python -m unittest discover -s scripts -p 'test_weekly*.py'."""
import json
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import collect_data as collector
import serp_trends
from vps import telegram_reports as bot
from check_weekly import HEADINGS, check_claims, validate_report, validate_site

TODAY = date(2026, 12, 15)
ROOT = collector.DATA.parent
FACTS = json.loads((collector.DATA / "pensiune_facts.json").read_text(encoding="utf-8"))


def response(payload):
    result = Mock()
    result.json.return_value = payload
    return result


@patch.dict(os.environ, {"SERPAPI_KEY": ""})
class CollectionTests(unittest.TestCase):
    @patch.dict(os.environ, {"SERPAPI_KEY": "test"})
    @patch.object(collector, "Trends")
    @patch.object(serp_trends, "available")
    def test_analysis_reads_local_trends_during_cooldown(self, available, trends):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector, "news", return_value={"status": "ok"}), \
                patch.object(collector, "google_report", return_value={"status": "ok"}), \
                patch.object(collector, "trending_now") as feed, patch("builtins.print"):
            path = Path(tmp) / "trends_cache.json"
            state = {"geo": "RO", "terms": {}, "resume_utc": "2099-01-01"}
            collector.save_cache(path, state)
            collector.save_cache(Path(tmp) / "trending_now_ro.json", {"status": "ok", "items": []})
            for kwargs in ({}, {"trends_limit": 0}, {"trends_limit": 1}):
                result = collector.collect(TODAY, **kwargs)
                self.assertEqual(list(result["trends"]["terms"]), collector.TERMS)
                self.assertEqual(result["trends"]["errors"][0]["reason"], "cooldown")
                self.assertEqual(result["trending_now_ro"]["status"], "ok")
                self.assertTrue(result["seasonal_prompts"])
            self.assertEqual(collector.load_cache(path), state)
            feed.assert_not_called()
        trends.assert_not_called()
        available.assert_not_called()

    def test_four_slots_rotate_even_when_daily_keeps_failing(self):
        def fetch(today, grain, group):
            if grain == "daily":
                raise ValueError("Missing daily series")
            return {term: {"end": str(today - collector.DAY)} for term in group}

        anchors = ["cazare bran", "cazare moieciu"]
        terms = [*anchors, "paște la munte"]
        monday = date(2026, 12, 14)
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector, "fetch_google", side_effect=fetch) as live:
            collector.trends(monday, terms)
            live.assert_not_called()
            for i, day in enumerate((0, 3, 7, 10, 14, 17, 21, 24), 1):
                today = monday + day * collector.DAY
                collector.trends(today, terms, limit=20)
                collector.trends(today, terms, limit=1)
                self.assertEqual(live.call_count, i)
            expected = [("daily", anchors), ("weekly", anchors),
                        ("related_90d", anchors[:1]), ("related_90d", anchors[1:])]
            self.assertEqual([call.args[1:] for call in live.call_args_list], expected * 2)

    def test_calendar_crosses_year(self):
        dates = collector.seasonal(TODAY)
        jan = next(item for item in dates if item["anchor"] == "2027-01-24")
        self.assertEqual(jan["days_ahead"], 40)
        self.assertTrue(jan["priority_30_60"])

    def test_same_scale_and_missing_values(self):
        points = {TODAY - collector.DAY * i: 20 if i < 90 else 10 for i in range(180)}
        self.assertEqual(collector.changes(points)["90d"]["change_pct"], 100)
        self.assertEqual(collector.changes(points)["30d"]["change_pct"], 0)
        points.pop(TODAY - collector.DAY)
        self.assertFalse(collector.changes(points))
        zeros = {TODAY - collector.DAY * i: 0 for i in range(60)}
        self.assertIsNone(collector.changes(zeros)["30d"]["change_pct"])

    def test_trends_raw_contract(self):
        client = Mock()
        client.interest_over_time.return_value = ({}, {"default": {"timelineData": [
            {"time": "1767225600", "value": [21, 32]},
            {"time": "1767312000", "value": [41, 52], "isPartial": True}]}})
        result = collector.timeline(client, ["a", "b"], date(2026, 1, 1), TODAY)
        self.assertEqual(result["b"], {date(2026, 1, 1): 32})
        client.related_queries.return_value = ({}, {"default": {"rankedList": [{}, {"rankedKeyword": [
            {"query": "first", "value": 5000}, {"query": "second", "value": 40}]}]}})
        related = collector.related(client, "a", TODAY)
        self.assertEqual(related["breakout"], ["first"])
        self.assertEqual(related["rising"][0]["growth_pct"], 40)

    @patch.dict(os.environ, {"SERPAPI_KEY": "test"})
    def test_rate_limit_uses_retry_after_and_stops_before_backup(self):
        reply = requests.Response()
        reply.status_code = 429
        reply.headers["Retry-After"] = str(9 * 86400)
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector.TrendsSession, "get", return_value=reply) as live, \
                patch("trendspy.client.sleep"), patch("builtins.print"), \
                patch.object(serp_trends, "available") as available:
            (Path(tmp) / "trends_manual.csv").write_text(
                "\ufeffCategorie: toate\n\nSăptămână;cazare bran: (România)\n2026-12-06;23\n", encoding="utf-8")
            result = collector.trends(TODAY, collector.TERMS, limit=1)
            live.assert_called_once()
            self.assertGreater(datetime.fromisoformat(result["resume_utc"]),
                               datetime.now(timezone.utc) + timedelta(days=8))
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["terms"]["cazare bran"]["weekly"]["points"], {"2026-12-06": 23})
            retry = collector.trends(TODAY, collector.TERMS, limit=1)
            self.assertEqual(retry["errors"][0]["reason"], "cooldown")
            self.assertEqual(retry["resume_utc"], result["resume_utc"])
            live.assert_called_once()
            available.assert_not_called()

    def test_backoff_progresses_and_respects_http_date(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        reply = Mock(status_code=429, headers={})
        limited = requests.HTTPError(response=reply)
        with patch.object(collector, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            for failures, days in ((1, 4), (2, 8), (3, 16), (4, 16)):
                self.assertEqual(collector.pause_until(limited, failures),
                                 (now + timedelta(days=days)).isoformat())
            reply.headers["Retry-After"] = "Sat, 26 Dec 2026 12:00:00 GMT"
            self.assertEqual(collector.pause_until(limited, 2), "2026-12-26T12:00:00+00:00")

    def test_cache_survives_rotation_and_csv_keeps_its_own_scale(self):
        term = "cazare bran"
        points = {TODAY - 16 * collector.DAY: 7}
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)):
            part = collector.series(points, "trendspy", "daily")
            path = Path(tmp) / "trends_cache.json"
            collector.save_cache(path, {"geo": "RO", "terms": {term: {
                "daily": dict(part, collected=str(TODAY - 15 * collector.DAY))}}})
            (Path(tmp) / "trends_manual.csv").write_text(f"Day,{term}\n2026-11-28,23\n")
            result = collector.trends(TODAY, [term])
            daily = result["terms"][term]["daily"]
            self.assertEqual(daily["points"], {"2026-11-29": 7})
            self.assertEqual(daily["origin"], "cache")
            self.assertFalse(daily["stale"])

    def test_stale_data_is_marked_and_newest_csv_wins(self):
        term = "cazare bran"
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)):
            (Path(tmp) / "trends_manual_z.csv").write_text(f"Day,{term}\n2025-01-02,30\n")
            (Path(tmp) / "trends_manual_a.csv").write_text(f"Day,{term}\n2026-11-03,10\n")
            result = collector.trends(TODAY, [term], limit=0)
            daily = result["terms"][term]["daily"]
            self.assertTrue(daily["stale"])
            self.assertNotIn("changes", daily)
            self.assertIn("daily", result["missing_or_stale"][term])
            self.assertEqual(daily["points"], {"2026-11-03": 10})

    def test_ro_feed_keeps_only_recent_local_topics_across_outages(self):
        feeds = [Mock(content=b"""<rss><channel>
            <item><title>Castelul Bran</title><pubDate>Mon, 14 Dec 2026 23:00:00 GMT</pubDate></item>
            <item><title>football</title><pubDate>Mon, 14 Dec 2026 22:00:00 GMT</pubDate></item>
            </channel></rss>"""), requests.Timeout(), requests.Timeout()]
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector.Session, "get", side_effect=feeds):
            feed = collector.trending_now(TODAY)
            self.assertEqual(feed["scanned_now"], 2)
            self.assertEqual(feed["items"], [{"title": "Castelul Bran", "day_ro": str(TODAY)}])
            outage = collector.trending_now(TODAY)
            self.assertEqual(outage["status"], "unavailable")
            self.assertEqual(outage["items"], feed["items"])
            self.assertFalse(collector.trending_now(TODAY + 7 * collector.DAY)["items"])

    def test_sources_fail_independently_without_secrets_in_output(self):
        env = {"GOOGLE_SERVICE_ACCOUNT_JSON": "PRIVATE_VALUE", "GA4_PROPERTY_ID": "123"}
        with patch.dict(os.environ, env, clear=True), patch.object(collector, "news", return_value={"status": "ok"}), \
                patch.object(collector, "trending_now", return_value={"status": "ok"}), \
                patch.object(collector, "trends", side_effect=ValueError("PRIVATE_VALUE")):
            with patch("builtins.print"):
                snapshot = collector.collect(TODAY)
            self.assertEqual(snapshot["news"]["status"], "ok")
            self.assertEqual(snapshot["gsc"]["status"], "not_configured")
            self.assertEqual(snapshot["ga4"]["status"], "unavailable")
            self.assertNotIn("PRIVATE_VALUE", json.dumps(snapshot))

    def test_search_analytics_opportunities(self):
        session = Mock()
        session.post.return_value = response({"rows": [
            {"keys": ["a"], "position": 5, "impressions": 70, "ctr": .1, "clicks": 7},
            {"keys": ["b"], "position": 30, "impressions": 200, "ctr": .01, "clicks": 2}]})
        result = collector.gsc(session, "sc-domain:example.org", {})
        self.assertEqual(result["query"]["opportunities"][0]["signals"], ["high_impressions_low_ctr"])
        self.assertEqual(result["page"]["opportunities"][1]["signals"], ["position_5_20"])

    def test_explicit_google_identity_overrides_shared_only_for_its_source(self):
        env = {"GOOGLE_SERVICE_ACCOUNT_JSON": '{"name":"shared"}',
               "GA4_SERVICE_ACCOUNT_JSON": '{"name":"separate"}',
               "GSC_SITE_URL": "sc-domain:example.org", "GA4_PROPERTY_ID": "123"}
        with patch.dict(os.environ, env, clear=True), patch.object(
                collector.Credentials, "from_service_account_info") as credentials:
            collector.google_report(Mock(), "GA4_PROPERTY_ID", "analytics", TODAY)
            collector.google_report(Mock(), "GSC_SITE_URL", "webmasters", TODAY)
            self.assertEqual([x.args[0]["name"] for x in credentials.call_args_list], ["separate", "shared"])

    def test_discovery_matches_only_pensiunea(self):
        from vps.properties import find_ga4, find_gsc
        session = Mock()
        session.get.side_effect = [
            response({"siteEntry": [{"siteUrl": "sc-domain:other.invalid"},
                                    {"siteUrl": "https://example.org/"}]}),
            response({"accountSummaries": [{"propertySummaries": [
                {"property": "properties/123"}, {"property": "properties/456"}]}]}),
            response({"dataStreams": [{"webStreamData": {"measurementId": "G-OTHER"}}]}),
            response({"dataStreams": [{"webStreamData": {"measurementId": "G-THIS"}}]})]
        self.assertEqual(find_gsc(session, "example.org"), "https://example.org/")
        self.assertEqual(find_ga4(session, "G-THIS"), "456")

    def test_organic_analytics(self):
        session = Mock()
        session.post.return_value = response({"rows": [
            {"dimensionValues": [{"value": "click_phone"}], "metricValues": [{"value": "8"}]}]})
        result = collector.ga4(session, "123", {})
        self.assertEqual(result["eventName"], [{"eventName": "click_phone", "eventCount": 8}])
        for call in session.post.call_args_list:
            self.assertIn("Organic Search", str(call.kwargs["json"]["dimensionFilter"]))
        self.assertIn("availability_form_complete", str(session.post.call_args_list[-1]))


class AlternativeTests(unittest.TestCase):
    def test_partial_utc_day_is_excluded(self):
        with patch.object(collector, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 14, 23, 1, tzinfo=timezone.utc)
            start, end = collector.trends_window(TODAY, "daily")
            self.assertEqual(end, date(2026, 12, 13))
            self.assertEqual((end - start).days, 186)

    def test_no_related_data_cached_without_claiming_coverage(self):
        session = Mock()
        session.get.return_value = response({"error": "Google Trends hasn't returned any results for this query."})
        result = serp_trends.fetch(session, "key", ["bran"], "related_90d", date(2026, 9, 16), TODAY)
        self.assertTrue(result["bran"]["no_data"])
        self.assertEqual(result["bran"]["rising"], [])
        self.assertEqual(result["bran"]["breakout"], [])
        self.assertEqual(session.get.call_args.kwargs["params"]["geo"], "RO")

    def test_paid_or_unknown_plan_refused(self):
        account = {"account_status": "Active", "plan_name": "Free Plan",
                   "plan_monthly_price": 0.0, "plan_searches_left": 200}
        session = Mock()
        session.get.return_value = response(account)
        self.assertEqual(serp_trends.available(session, "private"), 200)
        for price in [1, None]:
            account["plan_monthly_price"] = price
            with self.assertRaises(PermissionError):
                serp_trends.available(session, "private")

    def test_serp_contract_and_no_metadata(self):
        payload = {"interest_over_time": {"timeline_data": [
            {"timestamp": str(1767225600 + i * 86400), "is_partial": i == 2,
             "values": [{"query": "bran", "extracted_value": i + 10}]} for i in range(3)]}}
        data = serp_trends.timeline(payload, ["bran"], date(2026, 1, 1), TODAY, False)
        self.assertEqual(list(data["bran"].values()), [10, 11])
        with self.assertRaises(ValueError):
            serp_trends.timeline(payload, ["bran"], date(2026, 1, 1), TODAY, True)
        rising = [{"query": "a", "value": "Breakout", "extracted_value": 7500},
                  {"query": "b", "value": "+20%", "extracted_value": 20}]
        got = serp_trends.related({"related_queries": {"rising": rising}})
        self.assertEqual(got, {"breakout": ["a"], "rising": [{"query": "b", "growth_pct": 20}]})

    def test_google_cooldown_does_not_block_free_alternative(self):
        term = "cazare bran"
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.dict(os.environ, {"SERPAPI_KEY": "PRIVATE_VALUE"}), \
                patch.object(serp_trends, "available", return_value=200), \
                patch.object(serp_trends, "fetch", return_value={term: {TODAY - collector.DAY: 23}}) as get, \
                patch.object(collector, "fetch_google") as google:
            path = Path(tmp) / "trends_cache.json"
            collector.save_cache(path, {"geo": "RO", "terms": {}, "resume_utc": "2099-01-01",
                                        "backup_calls": [str(TODAY)] * 148})
            result = collector.trends(TODAY, [term, "vacanță"], limit=10)
            self.assertEqual(result["terms"][term]["daily"]["source"], "serpapi")
            self.assertEqual(get.call_args.args[2], [term])
            self.assertNotIn("PRIVATE_VALUE", json.dumps(result) + path.read_text())
            collector.trends(TODAY, [term], limit=1)
            get.assert_called_once()
            collector.trends(TODAY + 3 * collector.DAY, [term], limit=1)
            collector.trends(TODAY + 7 * collector.DAY, [term], limit=1)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(len(collector.load_cache(path)["backup_calls"]), 150)
            google.assert_not_called()

    def test_serp_rate_limit_counts_failed_search_and_pauses(self):
        limited = requests.HTTPError(response=Mock(status_code=429, headers={"Retry-After": "864000"}))
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.dict(os.environ, {"SERPAPI_KEY": "test"}), \
                patch.object(serp_trends, "available", return_value=200), \
                patch.object(serp_trends, "fetch", side_effect=limited) as get:
            path = Path(tmp) / "trends_cache.json"
            collector.save_cache(path, {"geo": "RO", "terms": {}, "resume_utc": "2099-01-01"})
            collector.trends(TODAY, collector.TERMS, limit=1)
            result = collector.trends(TODAY + 3 * collector.DAY, collector.TERMS, limit=1)
            get.assert_called_once()
            state = collector.load_cache(path)
            self.assertEqual(state["backup_calls"], [str(TODAY)])
            self.assertGreater(datetime.fromisoformat(state["serpapi_cooldown"]["resume_utc"]),
                               datetime.now(timezone.utc) + timedelta(days=9))
            self.assertIn({"source": "serpapi", "reason": "cooldown", "previous": "http_429"},
                          result["errors"])


class TelegramTests(unittest.TestCase):
    def test_chunks(self):
        self.assertEqual(list(map(len, bot.chunks("a" * 8000))), [3500, 3500, 1000])

    def test_require_configured_roles(self):
        for env in ({}, {"ADMIN_CHAT_ID":"1", "OWNER_CHAT_ID":"1"}, {"ADMIN_CHAT_ID":"abc"}):
            with patch.dict(os.environ, env, clear=True), self.assertRaises(ValueError):
                bot.Bot(Mock())

    def test_optional_owner_role(self):
        with patch.dict(os.environ, {"ADMIN_CHAT_ID":"1"}, clear=True):
            self.assertEqual(bot.chat.identity("demo"), "1")
            with self.assertRaises(PermissionError):
                bot.chat.identity("owner")


class EditorialTests(unittest.TestCase):
    def test_numeric_claims(self):
        for page in ROOT.glob("*.html"):
            check_claims(page.read_text(encoding="utf-8"), FACTS)
        for text in ("9999 lei", "99,5 km", '{"minPrice": 12345}'):
            with self.assertRaises(ValueError):
                check_claims(text, FACTS)

    def test_site_matches_facts(self):
        home = (ROOT / "index.html").read_text(encoding="utf-8")
        graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S)[1])["@graph"]
        lodging = next(x for x in graph if x["@type"] == "LodgingBusiness")
        self.assertEqual(lodging["numberOfRooms"], FACTS["rooms"]["total"])
        self.assertEqual(lodging["telephone"], FACTS["direct_booking"]["phone"])
        self.assertEqual(lodging["address"]["streetAddress"], FACTS["location"]["address"])
        for offer in lodging["makesOffer"]:
            room = offer["itemOffered"]["@id"].split("#")[-1]
            self.assertEqual(offer["priceSpecification"]["minPrice"], FACTS["rooms"][room]["from_ron_per_room_night"])
        js = (ROOT / "site.js").read_text(encoding="utf-8")
        self.assertIn(FACTS["direct_booking"]["measurement_id"], (ROOT / "analytics.js").read_text(encoding="utf-8"))
        for event in FACTS["direct_booking"]["analytics_events"]:
            self.assertIn('trackContact("' + event + '"', js)
        for group in FACTS["photos"].values():
            for photo in group:
                self.assertTrue((ROOT / photo).is_file())

    def test_report_length_is_advisory_but_delivery_and_content_are_checked(self):
        text = f"## {HEADINGS[0]}\n" + "O observație relevantă. " * 120
        text += f"\n## {HEADINGS[1]}\nFără schimbări.\n## {HEADINGS[2]}\nimg/buc.webp\n"
        text += f"## {HEADINGS[3]}\n1. A\n2. B\n3. C\n"
        self.assertGreater(len(text.split()), 350)
        validate_report(text, FACTS)
        for invalid in (text.replace("img/buc.webp", "imagine.jpg"), text.replace("3. C", "4. D"),
                        text.replace("2. B", "2. B la 9999 lei"), text + "PRIVATE KEY", text + "ă"*32_000):
            with self.assertRaises(ValueError):
                validate_report(invalid, FACTS)

    def test_reject_extra_sections_and_pages(self):
        text = "".join(f"## {title}\nbody\n" for title in HEADINGS[:2])
        text += f"## {HEADINGS[2]}\nimg/buc.webp\n## {HEADINGS[3]}\n1. A\n2. B\n3. C\n"
        validate_report(text, FACTS)
        with self.assertRaises(ValueError):
            validate_report(text + "## Extra\n", FACTS)
        with self.assertRaises(ValueError):
            validate_site(set(), ["a.html", "b.html"], FACTS)


if __name__ == "__main__":
    unittest.main()
