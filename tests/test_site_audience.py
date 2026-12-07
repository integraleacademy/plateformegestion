from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import Flask

from services import site_audience as audience


class SiteAudienceTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = Flask(__name__)
        audience.install_site_audience(self.app, directory.name)
        self.at = datetime(2026, 12, 7, 11, 30, tzinfo=audience.PARIS)
        self.base = dict(page="/bts/mos", label="BTS MOS")

    def record(self, **args):
        with self.app.app_context():
            audience.increment(audience.fields({**self.base, **args}), self.at)

    def test_metrics_keep_views_clicks_entries_and_leads_distinct(self):
        self.record(kind="view", source="google", device="mobile")
        self.record(kind="view", source="internal", device="mobile")
        self.record(kind="click", action="phone", zone="footer")
        self.record(kind="lead", action="bts_brochure")
        self.record(kind="view", page="/", label="Accueil", source="direct", device="desktop")
        with self.app.app_context(), closing(audience.connect()) as db:
            report = audience.read_report(db, self.at.date()-timedelta(days=6), self.at.date(), "/bts/mos", self.at)
        self.assertEqual(report["totals"], dict(views=2, entries=1, clicks=1, leads=1))
        self.assertEqual(report["channels"][0]["name"], "Google")
        self.assertEqual(report["pages"][0]["rate"], 50.0)
        self.assertEqual(report["clicks"][0]["zone"], "Pied de page")
        self.assertFalse(report["series"][0]["covered"])
        self.assertFalse(report["baseline"])

    def test_concurrent_increments_and_paris_midnight(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda _: self.record(kind="view", source="direct", device="mobile"), range(12)))
        self.at += timedelta(hours=13)
        self.record(kind="view", source="direct", device="desktop")
        with self.app.app_context(), closing(audience.connect()) as db:
            report = audience.read_report(db, self.at.date(), self.at.date(), "", self.at)
        self.assertEqual(report["previous"]["views"], 12)
        self.assertEqual(report["series"][0]["views"], 1)
        self.assertFalse(report["series"][1]["covered"])

    def test_receiver_authentication_and_validation(self):
        client = self.app.test_client()
        path = "/api/integrations/audience-site"
        event = dict(**self.base, kind="view", source="direct", device="mobile")
        with patch.dict("os.environ", SITE_AUDIENCE_INGEST_KEY="local-test-key"):
            self.assertEqual(client.post(path, json=event).status_code, 403)
            headers = {"Authorization": "Bearer local-test-key"}
            self.assertEqual(client.post(path, json={**event, "page": "/bts?email=test"}, headers=headers).status_code, 400)
            self.assertEqual(client.post(path, json=event, headers=headers).status_code, 204)

    def test_visitors_across_days_tabs_pages_and_legacy_events(self):
        alice, bob = "a" * 32, "b" * 32
        self.record(kind="view", source="direct", device="mobile")
        today = self.at.date()
        yesterday = today - timedelta(days=1)
        with self.app.app_context(), closing(audience.connect()) as db:
            def counts(start, end, page="", at=self.at):
                result = audience.visitor_counts(db, start, end, page, at)
                return result["active"], result["unique"]

            self.assertEqual(counts(today, today), (None, None))
            audience.record_presence("/", alice, self.at - timedelta(days=1))
            audience.record_presence("/", alice, self.at - timedelta(minutes=3))
            audience.record_presence("/bts/mos", alice, self.at)
            audience.record_presence("/bts/mos", alice, self.at)
            audience.record_presence("/", bob, self.at)
            self.assertEqual(counts(yesterday, today), (2, 2))
            self.assertEqual(counts(today, today), (2, 2))
            self.assertEqual(counts(yesterday, yesterday), (2, 1))
            self.assertEqual(counts(today, today, "/"), (1, 2))
            self.assertEqual(counts(today, today, "/bts/mos"), (1, 1))
            self.assertEqual(counts(today, today, "/aps"), (0, 0))
            self.assertEqual(counts(yesterday-timedelta(days=1), yesterday-timedelta(days=1)), (2, None))
            self.assertEqual(counts(today, today, at=self.at+timedelta(seconds=audience.LIVE_SECONDS)), (0, 2))
            self.assertEqual(db.execute("SELECT SUM(n) FROM audience").fetchone()[0], 1)

    def test_simultaneous_first_presence_is_counted_once(self):
        def ping(_):
            with self.app.app_context():
                audience.record_presence("/", "c" * 32, self.at)
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(ping, range(12)))
        with self.app.app_context(), closing(audience.connect()) as db:
            self.assertEqual(audience.visitor_counts(db, self.at.date(), self.at.date(), "", self.at)["unique"], 1)

    def test_presence_receiver_and_refresh(self):
        client = self.app.test_client()
        path = "/api/integrations/audience-site"
        event = {"page": "/", "kind": "presence", "visitor": "a" * 32}
        with patch.dict("os.environ", SITE_AUDIENCE_INGEST_KEY="local-test-key"):
            headers = {"Authorization": "Bearer local-test-key"}
            self.assertEqual(client.post(path, json=event).status_code, 403)
            self.assertEqual(client.post(path, json={**event, "visitor": "invalid"}, headers=headers).status_code, 400)
            self.assertEqual(client.post(path, json=event, headers=headers).status_code, 204)
        response = client.get("/statistiques-site?actualiser=visiteurs&periode=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json["active"], response.json["unique"]), (1, 1))
        self.assertIn("no-store", response.headers["Cache-Control"])
