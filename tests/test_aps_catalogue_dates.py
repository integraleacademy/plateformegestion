from datetime import date

import pytest

import app as application


@pytest.mark.parametrize("start,remote,onsite,end,exam,remote_count", [
    ("04-05", "04-15", "04-16", "05-11", "05-12", 9),
    ("06-07", "06-16", "06-17", "07-09", "07-12", 8),
    ("07-05", "07-16", "07-19", "08-10", "08-11", 9),
    ("09-20", "09-30", "10-01", "10-25", "10-26", 9),
])
def test_mixed_aps_uses_catalogue_dates(start, remote, onsite, end, exam, remote_count, tmp_path):
    start, remote, onsite, end, exam = ["2027-" + value for value in (start, remote, onsite, end, exam)]
    session = {
        "formation": "APS", "date_debut": start, "date_fin": end, "date_exam": exam,
        "remote_start": start, "remote_end": remote, "onsite_start": onsite, "onsite_end": end,
    }
    trainer = "Formateur Test"
    mode = "elearning_presentiel"
    planning = application.build_aps_session_planning(session, {"trainer": trainer, "planningMode": mode})
    pdf = application.generate_aps_planning_pdf(session, trainer, str(tmp_path / "aps.pdf"), planning_mode=mode)
    assert pdf["planning_data"] == planning
    saved = dict(session, apsPlanningData=planning, apsPlanningMode=mode, planning_pdf="aps.pdf")
    assert application.aps_planning_compliance_report(saved)["ok"]
    assert application.build_aps_session_planning(saved, {"trainer": trainer}) == planning
    assert pdf["summary"]["modality_totals"] == {"elearning": 51, "presentiel": 124}
    assert pdf["summary"]["practice_hours"] == 63.5
    assert [day["date"] for day in planning] == [
        d.isoformat() for d in application.aps_working_days_between(date.fromisoformat(start), date.fromisoformat(end), exam)
    ]
    assert len(planning) == remote_count + 17
    assert planning[remote_count - 1]["date"] == remote
    assert planning[remote_count]["date"] == onsite
    for day in planning:
        in_person = day["date"] >= onsite
        assert {slot["trainer"] for slot in day["slots"]} == ({trainer} if in_person else {""})
        assert sum(slot["durationMinutes"] for slot in day["slots"]) <= (480 if in_person else 420)


@pytest.mark.parametrize("remote,onsite", [("04-13", "04-14"), ("04-15", "04-15"), ("04-15", "04-19")])
def test_impossible_mixed_boundaries_are_rejected(remote, onsite):
    with pytest.raises(ValueError):
        application.build_aps_session_planning({
            "date_debut": "2027-04-05", "date_fin": "2027-05-11",
            "remote_end": "2027-" + remote, "onsite_start": "2027-" + onsite,
        }, {"trainer": "Test", "planningMode": "elearning_presentiel"})
