"""The calendar comparison uses no CNAPS credentials or network calls."""
import json
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from flask import Flask

from services import cnaps_tracking as tracking
from services import cnaps_runs


class TrackingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.training = dict(id="demo", formation="APS", date_debut="2031-02-01",
                             date_fin="2031-02-20", date_exam="2031-02-21")
        self.items = [self.training, dict(self.training, id="other", formation="AFC_APS_SSIAP")]
        self.services = SimpleNamespace(
            send_email=Mock(return_value=(True, None)),
            DATA_DIR=folder.name, ADMIN_USER="admin", is_admin_session_valid=lambda: True,
            session_input_date=lambda day: day or "",
            session_modality_date_range=lambda row, name: row.get(name),
            training_location=lambda row: row.get("room", "Puget"),
            load_sessions=lambda: {"sessions": self.items})
        self.app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
        self.app.secret_key = "testing-only"
        self.app.testing = True
        self.app.add_url_rule("/sessions", "sessions_home", lambda: "ok")
        self.app.jinja_env.globals["session_location_csrf"] = lambda: "token"
        self.app.jinja_env.filters["datefr"] = lambda x: x
        tracking.register(self.app, self.services)
        self.client = self.app.test_client()
        self.route = "/sessions/cnaps/releve"
        self.now = datetime(2031, 1, 1, 17, tzinfo=tracking.PARIS)
        self.source = lambda: tracking._source(self.services, self.items)
        self.initial = [["demo", "F", "envoye", "101", "2031-02-01"],
                        ["demo", "E", "lu", "102", "2031-02-21"]]
        with self.client.session_transaction() as session:
            session.update(admin_email="admin", session_location_csrf="token")

    def read(self):
        return tracking._load(self.services)

    def summary(self):
        return tracking._summary(self.source(), self.read()[1], self.now.date().isoformat())

    def run_action(self, action, day=2, ref="", csrf="token", key="a"*32):
        self.now = self.now.replace(day=day)
        with patch.object(tracking, "_now", return_value=self.now):
            return self.client.post("/sessions/cnaps/passage", data=dict(
                action=action, ref=ref, csrf=csrf, request_key=key, day=self.now.date().isoformat()))

    def job(self):
        return cnaps_runs.status(tracking._path(self.services), self.read()[1], self.now, True)

    def token(self, response):
        self.assertEqual(response.status_code, 200)
        return re.search('name="claim" value="([^"]+)"', response.get_data(as_text=True))[1]

    def send(self, result="initial", day=1, revision=None, csrf="token", claim=None, **kwargs):
        self.now = self.now.replace(day=day)
        payload = dict(jour=self.now.date().isoformat(), bilan=result, **kwargs)
        if result == "initial":
            payload.setdefault("fiches", self.initial)
        version = revision or tracking._revision(self.read()[0], self.source())
        if result != "initial" and claim is None:
            response = self.run_action("claim", day)
            if response.status_code != 200:
                return response.status_code
            claim = self.token(response)
        with patch.object(tracking, "_now", return_value=self.now):
            return self.client.post(self.route, data=dict(csrf=csrf, revision=version, claim=claim or "",
                                                          report=json.dumps(payload))).status_code

    def test_scoped_ledger_and_pending_row(self):
        self.assertEqual(self.summary()["todo"], 1)
        self.assertFalse(tracking._path(self.services).exists())
        self.assertEqual(self.send(isoles=[["A3P", "301", "2031-02-12"]]), 303)
        self.items.append(dict(self.training, id="new", formation="A3P"))
        data = self.summary()
        self.assertEqual((data["ok"], data["todo"], len(data["isolated"])), (1, 1, 1))
        self.assertEqual(data["cards"]["new"]["F"]["tone"], "new")
        self.assertEqual(data["log"][0]["checked"], 3)
        self.assertIsNone(data["last"])

    def test_exam_discrepancy_and_corrected_source(self):
        self.initial[1][-1] = "2031-02-24"
        self.assertEqual(self.send(), 303)
        data = self.summary()["cards"]["demo"]
        self.assertEqual((data["F"]["tone"], data["E"]["tone"]), ("ok", "warn"))
        self.training["date_exam"] = "2031-02-24"
        self.assertEqual(self.summary()["ok"], 1)
        self.training["elearning"] = {"start": "2031-02-01", "end": "2031-02-02"}
        data = self.summary()["cards"]["demo"]
        self.assertEqual((data["F"]["tone"], data["E"]["tone"]), ("warn", "ok"))

    def test_first_aps_timetable_preserves_confirmed_periods_and_history(self):
        self.training.update(elearning={"start": "2031-02-01", "end": "2031-02-07"},
                             presentiel={"start": "2031-02-10", "end": "2031-02-20"})
        self.assertEqual(self.send(), 303)
        before = self.read()
        self.training["apsPlanningMode"] = "elearning_presentiel"
        self.items.append(dict(id="new", formation="A3P", date_debut="2031-09-01",
                               date_fin="2032-06-29", date_exam="2032-06-30"))
        data = self.summary()
        self.assertEqual((data["ok"], data["todo"]), (1, 1))
        self.assertEqual(data["cards"]["demo"]["F"]["ref"], "101")
        for key in ("F", "E"):
            self.assertEqual(data["cards"]["new"][key]["tone"], "new")
        self.assertEqual(self.read(), before)
        for change in (dict(apsPlanningMode="full_presentiel"), dict(apsPlanningMode="unknown"),
                       dict(elearning={"start": "2031-02-01", "end": "2031-02-08"}),
                       dict(presentiel=None), dict(room="Paris"), dict(date_fin="2031-02-22"),
                       dict(date_exam="2031-02-25")):
            with self.subTest(change=change), patch.dict(self.training, change):
                self.assertEqual(self.summary()["todo"], 2)

    def test_onsite_aps_mode_requires_the_full_confirmed_period(self):
        self.training["presentiel"] = {"start": "2031-02-01", "end": "2031-02-20"}
        self.assertEqual(self.send(), 303)
        self.training["apsPlanningMode"] = "full_presentiel"
        self.assertEqual(self.summary()["ok"], 1)
        self.training["apsPlanningMode"] = "elearning_presentiel"
        self.assertEqual(self.summary()["todo"], 1)

    def test_insufficient_or_conflicting_evidence_keeps_mode_alert(self):
        for code, old_mode, distance, centre, new_mode in (
                ("APS", "", None, None, "elearning_presentiel"),
                ("APS", "", None, "2031-02-02", "full_presentiel"),
                ("APS", "", "2031-02-11", "2031-02-10", "elearning_presentiel"),
                ("APS", "full_presentiel", "2031-02-07", "2031-02-10", "elearning_presentiel"),
                ("APS", "elearning_presentiel", "2031-02-07", "2031-02-10", ""),
                ("A3P", "", "2031-02-07", "2031-02-10", "elearning_presentiel")):
            with self.subTest(code=code, old=old_mode, new=new_mode, centre=centre):
                row = dict(code=code, mode=old_mode, date="2031-02-01", fin="2031-02-20",
                           distance=distance and {"start": "2031-02-01", "end": distance},
                           centre=centre and {"start": centre, "end": "2031-02-20"})
                rec = dict(ref="101", date=row["date"], source=row)
                result = tracking._part(dict(row, mode=new_mode), rec, "F", False)
                self.assertEqual(result["tone"], "warn")

    def test_daily_run_does_not_update_last_confirmed_write(self):
        self.assertEqual(self.send(), 303)
        self.assertEqual(self.send("stable", 2), 303)
        self.assertEqual(self.send("stable", 2), 409)
        data = self.summary()
        self.assertEqual(data["sent"], data["checked"])
        self.assertTrue(data["last"].startswith("2031-01-02T17:00"))
        self.assertEqual(self.send("suivi", 3, fiches=[self.initial[1]]), 303)
        data = self.summary()
        self.assertTrue(data["checked"].startswith("2031-01-03"))
        self.assertEqual(data["sent"], "2031-01-01")
        self.now = self.now.replace(day=5)
        self.assertTrue(self.summary()["stale"])

    def test_partial_run_error_and_recovery(self):
        self.send()
        self.training["date_exam"] = "2031-02-25"
        self.assertEqual(self.send("partiel", 2, motif="incertain",
                                   fiches=[["demo", "E", "erreur", "incertain"]]), 303)
        state = self.summary()["cards"]["demo"]["E"]
        self.assertEqual((state["tone"], state["ref"], state["remote"]), ("bad", "102", "2031-02-21"))
        self.assertEqual(self.send("suivi", 3, fiches=[["demo", "E", "envoye", "102", "2031-02-25"]]), 303)
        self.assertEqual(self.summary()["ok"], 1)
        self.assertEqual(self.send("erreur", 4, motif="acces"), 303)
        self.assertTrue(self.summary()["sent"].startswith("2031-01-03"))
        self.assertEqual(self.summary()["log"][0]["result"], "erreur")

    def test_retirement_keeps_references(self):
        self.send()
        self.training["archived"] = True
        self.assertTrue(self.summary()["cards"]["demo"]["withdrawn"])
        self.items.pop(0)
        data = self.summary()["cards"]["demo"]
        self.assertEqual((data["withdrawn"], data["exists"], data["F"]["ref"]), (True, False, "101"))

    def test_end_of_training_controls_display_even_with_later_exam_and_remote_dates(self):
        self.assertEqual(self.send(), 303)
        self.training["date_debut"] = "2030-12-30"
        self.training["date_fin"] = "2031-01-01"
        self.assertEqual(self.summary()["todo"], 1)
        self.now = self.now.replace(day=2)
        data = self.summary()
        self.assertEqual((data["rows"], data["todo"], data["ok"]), ([], 0, 0))
        self.assertEqual(data["cards"]["demo"]["E"]["ref"], "102")
        self.training.update(archived=True, date_fin="2031-02-20")
        with self.app.test_request_context(), patch.object(tracking, "_now", return_value=self.now):
            overview = tracking.overview(self.services, self.items)
        self.assertEqual(overview["rows"], [])
        self.assertEqual(overview["cards"]["demo"]["F"]["ref"], "101")

    def test_access_csrf_and_stale_calendar(self):
        self.assertEqual(self.client.get(self.route).status_code, 200)
        self.assertEqual(self.send(csrf="wrong"), 403)
        revision = tracking._revision(0, self.source())
        self.training["date_fin"] = "2031-02-19"
        self.assertEqual(self.send(revision=revision), 409)
        self.assertEqual(self.app.test_client().get(self.route).status_code, 403)
        self.assertEqual(self.read()[0], 0)

    def test_reject_duplicate_invalid_or_changed_reference_atomically(self):
        for ref in ("101", "12a", "123/45"):
            self.assertEqual(self.send(fiches=[self.initial[0], ["demo", "E", "lu", ref, "2031-02-21"]]), 400)
            self.assertEqual(self.read()[0], 0)
        self.send()
        self.assertEqual(self.send("suivi", 2, fiches=[["demo", "F", "lu", "999", "2031-02-01"]]), 400)
        self.assertEqual(self.read()[0], 1)

    def test_manual_single_signal_per_click_and_exclusive_claim(self):
        self.send()
        self.assertEqual(self.run_action("manual", csrf="incorrect").status_code, 403)
        for _ in range(2):
            self.assertEqual(self.run_action("manual").status_code, 303)
        ref = self.job()["job"]["ref"]
        self.services.send_email.assert_called_once()
        args = self.services.send_email.call_args.args
        self.assertEqual(args[1], "IA CNAPS MANUEL 2031-01-02 " + ref)
        self.assertNotIn("demo", str(args))
        self.assertEqual(self.run_action("claim", ref="wrong").status_code, 409)
        claim = self.token(self.run_action("claim", ref=ref))
        self.assertEqual(self.run_action("claim", ref=ref).status_code, 409)
        self.assertEqual(self.send("stable", 2, claim="wrong"), 409)
        self.assertEqual(self.send("stable", 2, claim=claim), 303)
        self.assertFalse(self.job()["auto_done"])
        self.assertFalse(self.job()["job"])
        self.assertEqual(self.summary()["log"][0]["mode"], "manual")
        self.assertIsNone(self.summary()["last"])
        self.assertEqual(self.run_action("claim", ref=ref).status_code, 409)
        self.run_action("manual")
        self.services.send_email.assert_called_once()
        self.assertEqual(self.send("stable", 2), 303)
        self.assertTrue(self.job()["auto_done"])
        self.assertEqual(self.send("stable", 2), 409)

    def test_immediate_manual_after_initial_auto_and_manual(self):
        self.send()
        old_ref = ""
        for i in range(3):
            if i == 1:
                self.assertEqual(self.send("stable", 1), 303)
            self.assertEqual(self.run_action("manual", 1, key=str(i)*32).status_code, 303)
            ref = self.job()["job"]["ref"]
            self.assertNotEqual(ref, old_ref)
            self.assertEqual(self.run_action("claim", 1, ref=old_ref).status_code, 409)
            with patch.object(tracking, "_now", return_value=self.now):
                form = self.client.get(self.route).get_data(as_text=True)
                self.assertIn("Prendre en charge la demande manuelle", form)
                self.assertIn(ref, form)
                self.assertEqual(self.client.get("/sessions/cnaps/progression").json["phase"], "queued")
            claim = self.token(self.run_action("claim", 1, ref=ref))
            self.run_action("manual", 1, key="f"*32)
            self.assertEqual(self.services.send_email.call_count, i+1)
            self.assertEqual(self.send("stable", 1, claim=claim), 303)
            old_ref = ref
        self.assertEqual(self.read()[0], 5)
        self.assertTrue(self.job()["auto_done"])
        self.assertEqual([item["mode"] for item in self.summary()["log"]],
                         ["manual", "manual", "auto", "manual", "initial"])
        self.assertFalse(self.job()["job"])

    def test_scheduled_run_prevents_concurrent_click_only(self):
        self.send()
        claim = self.token(self.run_action("claim"))
        self.run_action("manual")
        self.services.send_email.assert_not_called()
        self.assertEqual(self.send("stable", 2, claim=claim), 303)
        self.run_action("manual")
        self.services.send_email.assert_called_once()
        self.assertTrue(self.job()["job"]["ref"])

    def test_replacement_invalidates_old_signal(self):
        self.send()
        self.run_action("manual")
        old_ref = self.job()["job"]["ref"]
        self.run_action("manual", key="b"*32)
        self.services.send_email.assert_called_once()
        self.now = self.now.replace(minute=20)
        self.assertTrue(self.job()["retryable"])
        self.run_action("manual", key="c"*32)
        self.assertEqual(self.services.send_email.call_count, 2)
        self.assertNotEqual(old_ref, self.job()["job"]["ref"])
        self.assertEqual(self.run_action("claim", ref=old_ref).status_code, 409)
        self.assertEqual(self.client.get("/sessions/cnaps/progression").status_code, 200)
        self.assertEqual(self.app.test_client().get("/sessions/cnaps/progression").status_code, 403)
        self.assertEqual(self.run_action("manual", key="").status_code, 400)

    def test_smoke_test_is_once_and_never_reserves_a_run(self):
        self.send()
        for _ in range(2):
            self.run_action("test", 1)
        ref = self.job()["test"]["ref"]
        self.assertEqual(self.run_action("ack", 1, ref="wrong").status_code, 409)
        self.assertEqual(self.run_action("ack", 1, ref=ref).status_code, 303)
        self.assertEqual(self.job()["test"]["status"], "received")
        self.assertFalse(self.job()["job"])
        self.services.send_email.assert_called_once()
        self.assertEqual(self.read()[0], 1)

    def test_signal_error_remains_available_to_daily_worker(self):
        self.send()
        self.services.send_email.return_value = (False, "timeout")
        self.run_action("manual")
        job = self.job()["job"]
        self.assertEqual(job["status"], "send_failed")
        self.run_action("manual")
        self.services.send_email.assert_called_once()
        self.assertEqual(self.run_action("claim", ref=job["ref"]).status_code, 200)
