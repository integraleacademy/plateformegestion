from datetime import datetime

from services.sync_timing import cnaps_window, edof_window


def test_cnaps_next_slot_is_independent_of_manual_runs():
    now = datetime.fromisoformat("2026-12-16T15:00:00+00:00")
    run = dict(today="2026-12-16", job={"slot": "manual:x"}, auto_done=False)
    window = cnaps_window(now, run)
    assert window["day"] == run["today"] and not window["waiting"]
    assert cnaps_window(now.replace(hour=16), run)["waiting"]
    late = cnaps_window(now.replace(hour=17), run)
    assert late["missing"] and late["day"] == "2026-12-17"
    run["job"]["slot"] = run["today"]
    assert cnaps_window(now.replace(hour=16), run)["day"] == "2026-12-17"
    run.update(job={}, auto_done=True)
    assert not cnaps_window(now.replace(hour=17), run)["missing"]


def test_edof_clock_uses_paris_day_and_does_not_invent_a_run():
    now = datetime.fromisoformat("2027-03-28T05:30:00+00:00")
    previous = {"at": datetime.fromisoformat("2027-03-27T18:00+01:00").timestamp()}
    assert edof_window(now, previous)["waiting"]
    assert edof_window(now, {"at": now.timestamp()})["day"] == "2027-03-29"
    assert edof_window(now.replace(hour=17), None)["missing"]
    midnight = edof_window(now.replace(hour=22), None)
    assert midnight["day"] == "2027-03-29" and midnight["relative"] == "Aujourd’hui"
    assert not midnight["waiting"] and not midnight["missing"]
