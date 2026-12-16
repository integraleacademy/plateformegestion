import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from werkzeug.exceptions import BadRequest, Conflict

from services import prefecture_exams as pf


class ExamTrackingTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2030, 12, 14, 14, tzinfo=pf.PARIS)
        freeze = patch.object(pf, "_now", return_value=self.now)
        freeze.start()
        self.addCleanup(freeze.stop)
        self.s = SimpleNamespace(session_input_date=lambda value: value or "",
                                 session_catalogue=SimpleNamespace(level=lambda row: row.get("ssiap_level", "1")))
        self.s.sync_steps = lambda row: pf.apply_to_step(self.s, row, row["steps"][0])
        self.item = dict(id="sample", formation="SSIAP", date_exam="2031-03-01",
                         steps=[dict(name=pf.LABEL, done=False)])

    def describe(self):
        return pf.describe(self.s, self.item, self.now.date())

    def test_calendar_months_across_year_and_leap_day(self):
        for exam, expected in (("2031-02-15","2030-12-15"), ("2031-03-01","2031-01-01"),
                               ("2031-04-30","2031-02-28"), ("2032-04-30","2032-02-29")):
            self.assertEqual(pf.deadline(exam).date().isoformat(), expected)

    def test_mixed_session_uses_ssiap_only_and_does_not_guess(self):
        self.item.update(formation="AFC_APS_SSIAP", date_exam="2031-01-07", apsPlanningData=[
            dict(date="2031-01-07", slots=[dict(category="EXAM_APS")]),
            dict(date="2031-02-15", slots=[dict(category="EXAM_SSIAP1")])])
        self.assertEqual(self.describe()["due"], "2030-12-15")
        self.item["apsPlanningData"].pop()
        self.assertEqual(self.describe()["exam"], "")
        self.assertFalse(self.describe()["declared"])

    def test_unknown_submission_day_and_reschedule(self):
        revision = self.describe()["revision"]
        pf.record(self.s, self.item, "declare", revision)
        self.assertTrue(self.item["steps"][0]["done"])
        self.assertEqual(self.describe()["sent_on"], "")
        self.item["date_exam"] = "2031-03-08"
        self.s.sync_steps(self.item)
        self.assertFalse(self.item["steps"][0]["done"])
        self.assertEqual(self.describe()["label"], "À reconfirmer")
        with self.assertRaises(Conflict):
            pf.record(self.s, self.item, "declare", revision)
        with self.assertRaises(BadRequest):
            pf.record(self.s, self.item, "declare", self.describe()["revision"], "2030-12-15")

    def test_existing_step_and_reopening(self):
        self.item["steps"] = [dict(name=pf.OLD_LABEL, done=True, done_at="2030-12-12 12:00:00")]
        self.assertTrue(self.describe()["declared"])
        pf.record(self.s, self.item, "reopen", self.describe()["revision"])
        self.assertFalse(self.describe()["declared"])
        self.assertEqual(len(self.item[pf.HISTORY]), 2)

    def test_overdue_and_out_of_scope(self):
        self.item["date_exam"] = "2031-02-01"
        self.assertEqual(self.describe()["tone"], "bad")
        rows = [self.item,dict(self.item,id="archived",archived=True), dict(self.item,id="other",formation="APS"),
                dict(self.item,id="past",date_exam="2029-03-01")]
        self.assertEqual(pf.overview(self.s, rows)["overdue"], 1)

    def test_past_end_excluded_from_deadlines_totals_and_last_sent(self):
        past = dict(self.item, id="ended", date_fin="2030-12-13", date_exam="2031-01-01")
        current = dict(self.item, date_fin="2030-12-14")
        result = pf.overview(self.s, [past, current])
        self.assertEqual((result["pending"], result["overdue"], result["nearest"]["sid"]), (1, 0, "sample"))
        for item, sent in ((past, "2030-12-13"), (current, "2030-12-08")):
            pf.record(self.s, item, "declare", pf.describe(self.s, item, self.now.date())["revision"], sent)
        result = pf.overview(self.s, [past, current])
        self.assertEqual((result["declared"], result["last_sent"]), (1, "2030-12-08"))
        self.assertIsNone(result["nearest"])
