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
    def test_cached_report_during_cooldown(self, available, trends):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)):
            collector.save_cache(Path(tmp) / "trends_cache.json",
                                 {"geo": "RO", "terms": {}, "resume_utc": "2099-01-01"})
            collector.trends(TODAY, ["bran"], limit=0)
        trends.assert_not_called()
        available.assert_not_called()

    def test_daily_budget_rotates(self):
        cache = {"terms": {}}
        grains = {next(collector.pending_batches(TODAY + timedelta(days=i), ["bran"], cache, True))[0]
                  for i in range(7)}
        self.assertEqual(grains, {"daily", "weekly", "related_90d"})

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

    def test_rate_limit_stops_and_reads_manual(self):
        error = requests.HTTPError(response=Mock(status_code=429))
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector, "timeline", side_effect=error) as live:
            (Path(tmp) / "trends_manual.csv").write_text(
                "\ufeffCategorie: toate\n\nSăptămână;cazare bran: (România)\n2026-12-06;23\n", encoding="utf-8")
            result = collector.trends(TODAY, collector.TERMS)
            live.assert_called_once()
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["terms"]["cazare bran"]["weekly"]["points"], {"2026-12-06": 23})
            retry = collector.trends(TODAY, collector.TERMS)
            self.assertEqual(retry["errors"][0]["reason"], "cooldown")
            self.assertEqual(retry["resume_utc"], result["resume_utc"])
            live.assert_called_once()

    def test_partial_run_resumes_without_redownloading_or_mixing_scales(self):
        limited = requests.HTTPError(response=Mock(status_code=429, headers={"Retry-After": "86400"}))
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector, "timeline", side_effect=[
                    {"a": {TODAY - collector.DAY: 7}}, limited,
                    {"a": {TODAY - 8 * collector.DAY: 14}}]) as timeline, \
                patch.object(collector, "related", return_value={"rising": [], "breakout": []}) as related:
            path = Path(tmp) / "trends_cache.json"
            first = collector.trends(TODAY, ["a"])
            self.assertGreater(datetime.fromisoformat(first["resume_utc"]),
                               datetime.now(timezone.utc) + timedelta(hours=23))
            self.assertEqual(first["live_parts"], 1)
            (Path(tmp) / "trends_manual.csv").write_text("Day,a\n2026-12-10,23\n")
            cached = collector.trends(TODAY, ["a"])
            self.assertEqual(cached["terms"]["a"]["daily"]["points"], {"2026-12-14": 7})
            state = collector.load_cache(path)
            state["resume_utc"] = "2020-12-01T10:00:00+00:00"
            collector.save_cache(path, state)
            result = collector.trends(TODAY, ["a"], limit=1)
            self.assertEqual(result["parts"], {"live": 1, "cache": 1, "csv": 0})
            self.assertEqual(result["missing_or_stale"], {"a": ["related_90d"]})
            self.assertEqual(collector.trends(TODAY, ["a"])["status"], "ok")
            self.assertEqual(collector.trends(TODAY, ["a"])["parts"]["cache"], 3)
            related.assert_called_once()
            self.assertEqual(timeline.call_count, 3)

    def test_failed_batches_do_not_starve_other_terms(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.object(collector, "timeline", side_effect=ValueError) as timeline:
            collector.trends(TODAY, collector.TERMS, limit=1)
            collector.trends(TODAY, collector.TERMS, limit=1)
            self.assertEqual(timeline.call_args.args[1], collector.TERMS[5:])

    def test_stale_data_is_marked_and_newest_csv_wins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)):
            (Path(tmp) / "trends_manual_z.csv").write_text("Day,a\n2025-01-02,30\n")
            (Path(tmp) / "trends_manual_a.csv").write_text("Day,a\n2026-11-03,10\n")
            result = collector.trends(TODAY, ["a"], limit=0)
            daily = result["terms"]["a"]["daily"]
            self.assertTrue(daily["stale"])
            self.assertNotIn("changes", daily)
            self.assertIn("daily", result["missing_or_stale"]["a"])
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
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "DATA", Path(tmp)), \
                patch.dict(os.environ, {"SERPAPI_KEY": "PRIVATE_VALUE"}), \
                patch.object(serp_trends, "available", return_value=200), \
                patch.object(serp_trends, "fetch", return_value={"bran": {TODAY - collector.DAY: 23}}) as get:
            path = Path(tmp) / "trends_cache.json"
            collector.save_cache(path, {"geo": "RO", "terms": {}, "resume_utc": "2099-01-01",
                                        "backup_calls": [str(TODAY)] * 149})
            result = collector.trends(TODAY, ["bran"])
            self.assertEqual(result["terms"]["bran"]["daily"]["source"], "serpapi")
            self.assertNotIn("PRIVATE_VALUE", json.dumps(result) + path.read_text())
            collector.trends(TODAY, ["bran"])
            get.assert_called_once()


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
