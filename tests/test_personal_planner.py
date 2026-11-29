"""Calendar coverage, linked bookings, recurrence, persistence and edit safety."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import sqlite3

import pytest
from flask import Flask, session, redirect
from pypdf import PdfReader

from services.personal_planner import register, training_events, reservations
from services.personal_planner_pdf import event_color, SSIAP_RED

ROOT = "/gestion-clement-elsa"
TOKEN = "test-only-csrf"
HEADERS = {"X-Planner-CSRF": TOKEN}


@pytest.fixture
def planner(tmp_path):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.update(TESTING=True, SECRET_KEY="test-only", PERSONAL_PLANNER_DB=str(tmp_path / "planner.sqlite3"))
    sessions = {"sessions": []}

    @app.before_request
    def auth():
        if not session.get("admin_logged"):
            return redirect("/login")

    register(app, str(tmp_path), lambda: sessions, lambda s, m: s.get("onsite"))
    client = app.test_client()
    with client.session_transaction() as sess:
        sess.update(admin_logged=True, planner_csrf=TOKEN)
    return app, client, sessions


def save(client, **record):
    response = client.post(ROOT + "/records", json=record, headers=HEADERS)
    assert response.status_code == 201, response.json
    return response.json["ids"]


def data(client, year=2027):
    response = client.get(ROOT + f"/data?year={year}")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    return response.json


def location(**overrides):
    return dict(kind="location", start="2027-01-01", end="2027-01-10", place="cantal", owner="both", **overrides)


def test_auth_csrf_and_private_page(planner):
    app, client, _ = planner
    for url in (ROOT, ROOT + "/data"):
        assert app.test_client().get(url).status_code == 302
    assert client.get(ROOT).status_code == 200
    assert client.post(ROOT + "/records", json={"kind": "note", "title": "Private"}).status_code == 403
    assert client.post(ROOT + "/records", data="invalid", headers=HEADERS).status_code == 400


def test_empty_year_leap_year_and_individual_coverage(planner):
    _, client, _ = planner
    assert data(client)["coverage"]["missing_days"] == 365
    assert data(client, 2028)["coverage"]["missing_days"] == 366
    save(client, kind="location", start="2028-02-29", end="2028-02-29", place="paris", owner="clement")
    cov = data(client, 2028)["coverage"]
    assert cov["missing_days"] == 366
    assert {"owner": "elsa", "start": "2028-02-29", "end": "2028-02-29", "count": 1} in cov["missing"]
    save(client, kind="location", start="2028-02-29", end="2028-02-29", place="cantal", owner="elsa")
    assert data(client, 2028)["coverage"]["covered_days"] == 1


def test_fill_year_preserves_stays_and_distinct_locations(planner):
    _, client, _ = planner
    first, = save(client, kind="location", start="2027-06-01", end="2027-06-10", place="paris", owner="both")
    save(client, kind="location", start="2027-07-01", end="2027-07-04", place="puget", owner="clement")
    ids = save(client, kind="location", start="2027-01-01", end="2027-12-31", place="cantal", owner="both", fill_gaps=True)
    result = data(client)
    assert result["coverage"]["missing_days"] == 0
    days = {d["date"]: d for d in result["coverage"]["days"]}
    assert days["2027-06-02"]["clement"]["id"] == first
    assert days["2027-07-02"]["clement"]["place"] == "puget"
    assert days["2027-07-02"]["elsa"]["place"] == "cantal"
    assert ids
    assert save(client, kind="location", start="2027-01-01", end="2027-12-31", place="cantal", fill_gaps=True) == []


def test_overlapping_places_rejected_without_partial_write(planner):
    _, client, _ = planner
    save(client, **location())
    conflicting = dict(location(), start="2027-01-10", end="2027-01-15", place="puget")
    r = client.post(ROOT + "/records", json=conflicting, headers=HEADERS)
    assert r.status_code == 409
    assert "10/01/2027" in r.json["error"]
    assert len(data(client)["records"]) == 1


def test_louise_fortnightly_across_year_and_series_delete(planner):
    _, client, _ = planner
    ids = save(client, kind="louise", start="2026-12-25", end="2026-12-27", repeat="fortnightly", repeat_until="2027-01-24")
    assert len(ids) == 3
    records = sorted(data(client)["records"], key=lambda r: r["start"])
    assert [(r["start"], r["end"]) for r in records] == [("2026-12-25", "2026-12-27"), ("2027-01-08", "2027-01-10"), ("2027-01-22", "2027-01-24")]
    assert len({r["series_id"] for r in records}) == 1
    first = records[0]
    r = client.put(ROOT + "/records/" + first["id"], json=dict(first, notes="Vacances"), headers=HEADERS)
    assert r.status_code == 200
    assert sum(r["notes"] == "Vacances" for r in data(client)["records"]) == 1
    r = client.delete(ROOT + "/records/" + first["id"], json={"revision": 2, "delete_series": True}, headers=HEADERS)
    assert r.json["count"] == 3
    assert data(client)["records"] == []


def test_booked_boarding_real_dates_and_flights(planner):
    _, client, _ = planner
    save(client, kind="location", place="paris", start="2027-02-08", end="2027-02-18",
         boarding_status="booked", boarding_start="2027-02-07", boarding_end="2027-02-19", boarding_notes="Pension confirmée",
         transport_status="booked", transport_start="2027-02-08", transport_end="2027-02-18", transport_origin="Nice", transport_mode="Avion")
    result = data(client)
    assert result["alerts"] == []
    bookings = sorted(result["reservations"], key=lambda r: r["start"])
    assert len(bookings) == 3
    assert bookings[0]["kind"] == "boarding"
    assert (bookings[0]["start"], bookings[0]["end"]) == ("2027-02-07", "2027-02-19")
    assert bookings[2]["destination"] == "Nice"
    assert bookings[2]["start"] == bookings[2]["end"] == "2027-02-18"
    save(client, kind="transport", start="2027-03-01", end="2027-03-01", title="Retour Puget", origin="Paris Orly", destination="Nice", status="booked")
    assert len(data(client)["reservations"]) == 4


def test_pending_bookings_and_insufficient_boarding_coverage(planner):
    _, client, _ = planner
    rid, = save(client, kind="location", place="away", destination="Londres", start="2027-01-01", end="2027-01-10")
    assert len(data(client)["alerts"]) == 2
    record = data(client)["records"][0]
    payload = dict(record, boarding_status="booked", boarding_start="2027-01-02", boarding_end="2027-01-09", transport_status="not_needed")
    assert client.put(ROOT + "/records/" + rid, json=payload, headers=HEADERS).status_code == 200
    assert len(data(client)["alerts"]) == 1
    assert "dates à vérifier" in data(client)["alerts"][0]["title"]


@pytest.mark.parametrize("record", [
    {"kind": "location", "place": "away", "start": "2027-01-01", "end": "2027-01-02"},
    {"kind": "louise", "start": "2027-02-29", "end": "2027-03-01"},
    {"kind": "louise", "start": "2027-01-08", "end": "2027-01-01"},
    {"kind": "louise", "start": "2027-01-01", "end": "2027-01-09", "repeat": "weekly", "repeat_until": "2027-02-01"},
    {"kind": "location", "place": "paris", "start": "2027-01-01", "end": "2027-01-05", "boarding_status": "booked"},
    {"kind": "transport", "start": "2027-01-01", "end": "2027-01-01", "origin": "Paris"},
    {"kind": "note", "title": ""},
    {"kind": "note", "title": "Note", "owner": ["clement"]},
])
def test_invalid_input_is_actionable_and_atomic(planner, record):
    _, client, _ = planner
    response = client.post(ROOT + "/records", json=record, headers=HEADERS)
    assert response.status_code == 400
    assert response.json["error"]
    assert data(client)["records"] == []


def test_revisions_prevent_lost_update_and_stale_delete(planner):
    _, client, _ = planner
    rid, = save(client, kind="shopping", title="Café", quantity="2 paquets")
    original = data(client)["records"][0]
    assert client.put(ROOT + "/records/" + rid, json=dict(original, done=True), headers=HEADERS).status_code == 200
    assert client.put(ROOT + "/records/" + rid, json=dict(original, title="Thé"), headers=HEADERS).status_code == 409
    assert client.delete(ROOT + "/records/" + rid, json={"revision": 1}, headers=HEADERS).status_code == 409
    actual = data(client)["records"][0]
    assert actual["done"] is True and actual["title"] == "Café"


def test_persisted_data_visible_across_clients_and_concurrent_writes(planner):
    app, client, _ = planner
    def create_item(index):
        other = app.test_client()
        with other.session_transaction() as sess:
            sess.update(admin_logged=True, planner_csrf=TOKEN)
        return save(other, kind="note", title=f"Note {index}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(create_item, range(12)))
    assert len(data(client)["records"]) == 12
    with sqlite3.connect(app.config["PERSONAL_PLANNER_DB"]) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_training_is_live_read_only_projection_and_formats(planner):
    _, client, sessions = planner
    sessions["sessions"] = [{"id": "desp", "formation": "DESP", "date_debut": "04/01/2027", "date_fin": "2027-02-18", "date_exam": "19/02/2027", "onsite": {"start": "2027-02-08"}}]
    before = json.dumps(sessions, sort_keys=True)
    result = data(client)
    assert len(result["training"]) == 3
    assert {(r["kind"], r["start"]) for r in result["training"]} == {
        ("training_onsite", "2027-02-08"), ("training_end", "2027-02-18"), ("training_exam", "2027-02-19")
    }
    assert all(r["readonly"] and r["url"] == "/sessions/desp" for r in result["training"])
    assert json.dumps(sessions, sort_keys=True) == before
    sessions["sessions"][0]["date_exam"] = "2027-02-20"
    assert next(r for r in data(client)["training"] if r["kind"] == "training_exam")["start"] == "2027-02-20"
    assert data(client)["records"] == []


def test_cannot_invent_onsite_date_for_remote_course():
    records = training_events([{"id": "1", "formation": "APS", "date_debut": "2027-01-01", "apsPlanningMode": "elearning_presentiel"}], lambda s, m: None)
    assert records == []
    records = training_events([{"id": "2", "formation": "DESP", "date_debut": "2027-01-01", "despPresentielStart": "2027-02-01"}], lambda s, m: None)
    assert [(r["kind"], r["start"]) for r in records] == [("training_onsite", "2027-02-01")]


@pytest.mark.parametrize("formation,extra", [
    ("A3P", {}), ("SSIAP", {}), ("SSIAP1", {}), ("SSIAP2", {}), ("SSIAP3", {}),
    ("SSIAP 2", {}), ("Recyclage SSIAP3", {}), ("Remise à niveau SSIAP 1", {}),
    ("AFC_APS_SSIAP", {}), ("SST", {}), ("APS", {"apsPlanningMode": "full_presentiel"}),
])
def test_known_onsite_courses_keep_their_start(formation, extra):
    session = {"id": "s", "formation": formation, "date_debut": "04/01/2027", **extra}
    events = training_events([session], lambda s, m: None)
    assert [(r["kind"], r["start"]) for r in events] == [("training_onsite", "2027-01-04")]


def test_onsite_start_not_inferred_for_remote_or_cleared_period():
    sessions = [
        {"id": "remote", "formation": "A3P", "date_debut": "2027-01-04", "remote_start": "2027-01-04"},
        {"id": "cleared", "formation": "DESP", "date_debut": "2027-01-04",
         "despPresentielStart": "2027-02-08", "catalogue_cleared_periods": ["onsite_start"]},
        {"id": "unknown", "formation": "VTC", "date_debut": "2027-01-04"},
    ]
    assert training_events(sessions, lambda s, m: None) == []


def test_session_failure_does_not_hide_personal_data(tmp_path):
    app = Flask(__name__)
    app.secret_key = "test"
    def unavailable():
        raise OSError("unavailable")
    register(app, str(tmp_path), unavailable, lambda s, m: None)
    response = app.test_client().get(ROOT + "/data?year=2027")
    assert response.status_code == 200
    assert response.json["training_error"]
    assert response.json["coverage"]["missing_days"] == 365


def test_new_trip_splits_a_completed_year_without_losing_other_days(planner):
    _, client, _ = planner
    save(client, kind="location", place="cantal", start="2027-01-01", end="2027-12-31", notes="Lieu habituel")
    save(client, kind="location", place="paris", start="2027-06-10", end="2027-06-15", owner="clement", replace_conflicts=True)
    result = data(client)
    assert result["coverage"]["missing_days"] == 0
    days = {r["date"]: r for r in result["coverage"]["days"]}
    assert days["2027-06-12"]["clement"]["place"] == "paris"
    assert days["2027-06-12"]["elsa"]["place"] == "cantal"
    assert days["2027-06-09"]["clement"]["place"] == "cantal"
    assert days["2027-06-16"]["clement"]["place"] == "cantal"
    assert sum(r.get("notes") == "Lieu habituel" for r in result["records"]) == 3


def test_replacement_cannot_silently_remove_bookings(planner):
    _, client, _ = planner
    save(client, kind="location", place="paris", start="2027-06-10", end="2027-06-15")
    save(client, kind="location", place="cantal", start="2027-01-01", end="2027-12-31", fill_gaps=True)
    original = data(client)["records"]
    response = client.post(ROOT + "/records", json=dict(kind="location", place="puget", start="2027-06-08", end="2027-06-18", replace_conflicts=True), headers=HEADERS)
    assert response.status_code == 409
    assert data(client)["records"] == original


def test_full_app_card_guard_zoom_and_session_import(tmp_path, monkeypatch):
    import app as application
    sessions_file = tmp_path / "sessions.json"
    sessions_file.write_text(json.dumps({"sessions": [{"id": "test", "formation": "APS", "date_debut": "2027-01-01", "date_fin": "2027-02-01", "date_exam": "2027-02-02", "apsPlanningData": [{"date": "2027-01-10", "slots": [{"modality": "presentiel"}]}]}], "jurys": []}))
    monkeypatch.setattr(application, "SESSIONS_FILE", str(sessions_file))
    monkeypatch.setitem(application.app.config, "PERSONAL_PLANNER_DB", str(tmp_path / "personal.sqlite3"))
    client = application.app.test_client()
    assert client.get(ROOT + "/data").status_code == 302
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=application.ADMIN_SESSION_VERSION)
    assert "Gestion Clément &amp; Elsa" in client.get("/").get_data(as_text=True)
    page = client.get(ROOT).get_data(as_text=True)
    assert "global-default-zoom" not in page
    result = client.get(ROOT + "/data?year=2027").json
    assert len(result["training"]) == 3
    assert next(r for r in result["training"] if r["kind"] == "training_onsite")["start"] == "2027-01-10"


def test_corrupt_personal_store_is_not_replaced_with_empty_data(planner):
    app, client, _ = planner
    with open(app.config["PERSONAL_PLANNER_DB"], "wb") as handle:
        handle.write(b"broken-database")
    response = client.get(ROOT + "/data?year=2027")
    assert response.status_code == 503
    with open(app.config["PERSONAL_PLANNER_DB"], "rb") as handle:
        assert handle.read() == b"broken-database"


def test_legacy_unbooked_paris_stay_has_visible_return_on_last_day():
    stay = {"id": "paris", "kind": "location", "owner": "both", "place": "paris", "title": "Paris", "start": "2026-12-11", "end": "2026-12-14", "boarding_status": "pending", "transport_status": "pending"}
    bookings, alerts = reservations([stay])
    assert len(bookings) == 3
    outward = next(r for r in bookings if r.get("direction") == "outbound")
    returning = next(r for r in bookings if r.get("direction") == "return")
    assert outward["start"] == outward["end"] == "2026-12-11"
    assert returning["start"] == returning["end"] == "2026-12-14"
    assert returning["status"] == "pending"
    assert returning["estimated_date"] is True
    assert "Retour" in returning["title"]
    assert len(alerts) == 2


def test_unknown_return_is_never_presented_as_a_booked_ticket():
    stay = {"id": "paris", "kind": "location", "owner": "both", "place": "paris", "title": "Paris", "start": "2026-12-11", "end": "2026-12-14", "boarding_status": "not_needed", "transport_status": "booked", "transport_start": "2026-12-11", "transport_end": ""}
    bookings, alerts = reservations([stay])
    assert next(r for r in bookings if r.get("direction") == "outbound")["status"] == "booked"
    assert next(r for r in bookings if r.get("direction") == "return")["status"] == "pending"
    assert "à confirmer" in alerts[0]["title"]
    stay["transport_round_trip"] = False
    bookings, alerts = reservations([stay])
    assert len(bookings) == 1
    assert alerts == []


def test_change_status_keeps_real_dates_and_notes(planner):
    _, client, _ = planner
    rid, = save(client, kind="location", place="paris", start="2027-01-11", end="2027-01-14", boarding_status="booked", boarding_start="2027-01-10", boarding_end="2027-01-15", boarding_notes="Appeler la pension", transport_status="booked", transport_start="2027-01-11", transport_end="2027-01-16", transport_notes="Référence ABC123")
    original = data(client)["records"][0]
    response = client.put(ROOT + "/records/" + rid, json=dict(original, boarding_status="needs_change", transport_status="needs_change"), headers=HEADERS)
    assert response.status_code == 200
    result = data(client)
    assert len(result["alerts"]) == 2
    assert all("à modifier" in r["title"] for r in result["alerts"])
    pension = next(r for r in result["reservations"] if r["kind"] == "boarding")
    assert (pension["start"], pension["end"], pension["notes"], pension["status"]) == ("2027-01-10", "2027-01-15", "Appeler la pension", "needs_change")
    returning = next(r for r in result["reservations"] if r.get("direction") == "return")
    assert (returning["start"], returning["status"], returning["notes"]) == ("2027-01-16", "needs_change", "Référence ABC123")


@pytest.mark.parametrize("kind", ["boarding", "transport"])
def test_independent_booking_supports_change_and_not_needed(planner, kind):
    _, client, _ = planner
    rid, = save(client, kind=kind, title="À ajuster", start="2027-03-01", end="2027-03-01", origin="Paris", destination="Nice", status="needs_change")
    assert "à modifier" in data(client)["alerts"][0]["title"]
    record = data(client)["records"][0]
    assert client.put(ROOT + "/records/" + rid, json=dict(record, status="not_needed"), headers=HEADERS).status_code == 200
    assert not data(client)["alerts"]


@pytest.mark.parametrize("formation", ["SSIAP1", "SSIAP 2", "RECYCLAGE SSIAP3", "Remise à niveau SSIAP 1"])
def test_all_ssiap_milestones_are_red(formation):
    events = training_events([{"id": "s", "formation": formation, "date_debut": "2027-01-01", "date_fin": "2027-01-10", "date_exam": "2027-01-11"}], lambda s, m: {"start": "2027-01-02"})
    assert len(events) == 3
    assert all(r["ssiap"] and event_color(r) == SSIAP_RED for r in events)
    assert event_color({"kind": "professional", "title": "Réunion SSIAP"}) == SSIAP_RED
    assert event_color({"kind": "training_exam", "title": "Examen APS"}) != SSIAP_RED


def test_print_pdf_is_private_complete_and_honors_filters(planner):
    app, client, sessions = planner
    sessions["sessions"] = [{"id": "ssiap", "formation": "SSIAP1", "date_debut": "2026-12-11", "date_fin": "2026-12-14", "date_exam": "2026-12-15"}]
    save(client, kind="location", place="paris", start="2026-12-11", end="2026-12-14", boarding_status="needs_change", transport_status="pending", transport_origin="Nice")
    save(client, kind="personal", title="Rendez-vous Elsa uniquement", owner="elsa", start="2026-12-12", end="2026-12-12")
    save(client, kind="personal", title="Rendez-vous hors mois", start="2027-01-01", end="2027-01-01")
    assert app.test_client().get(ROOT + "/month.pdf?year=2026&month=12").status_code == 302
    response = client.get(ROOT + "/month.pdf?year=2026&month=12")
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert "private, no-store" == response.headers["Cache-Control"]
    assert "planning-clement-elsa-2026-12.pdf" in response.headers["Content-Disposition"]
    pdf = PdfReader(BytesIO(response.data))
    assert len(pdf.pages) >= 2
    assert pdf.pages[0].mediabox.width > pdf.pages[0].mediabox.height
    text = "\n".join(p.extract_text() for p in pdf.pages)
    for value in ("Décembre 2026", "À MODIFIER", "À RÉSERVER", "SSIAP1", "Retour", "Aller · Nice vers Paris", "11/12/2026", "14/12/2026", "Rendez-vous Elsa uniquement"):
        assert value in text
    assert "Rendez-vous hors mois" not in text
    filtered = client.get(ROOT + "/month.pdf?year=2026&month=12&owner=clement&hidden=ssiap,boarding")
    text = "\n".join(p.extract_text() for p in PdfReader(BytesIO(filtered.data)).pages)
    assert "Rendez-vous Elsa uniquement" not in text
    assert "SSIAP1" not in text
    assert "Pension chien" not in text
    assert "Retour" in text


@pytest.mark.parametrize("query", ["month=13", "month=0", "year=abc", "year=1999", "owner=invalid"])
def test_pdf_rejects_invalid_parameters(planner, query):
    _, client, _ = planner
    assert client.get(ROOT + "/month.pdf?" + query).status_code == 400


def test_pdf_never_silently_omits_unavailable_training(tmp_path):
    app = Flask(__name__)
    def unavailable():
        raise OSError("source unavailable")
    register(app, str(tmp_path), unavailable, lambda s, m: None)
    response = app.test_client().get(ROOT + "/month.pdf?year=2026&month=12")
    assert response.status_code == 503
    assert "planning complet" in response.json["error"]


def test_gap_filling_accepts_reservations_without_duplicating_or_losing_them(planner):
    _, client, _ = planner
    existing, = save(client, kind="location", place="puget", start="2027-01-03", end="2027-01-04", owner="clement")
    original = data(client)["records"][0]
    ids = save(client, kind="location", place="paris", start="2027-01-01", end="2027-01-05", fill_gaps=True,
               boarding_status="booked", boarding_start="2026-12-31", boarding_end="2027-01-06", boarding_location="itana",
               transport_status="needs_change", transport_start="2027-01-01", transport_end="2027-01-05", transport_origin="Nice")
    assert len(ids) == 3
    result = data(client)
    assert next(r for r in result["records"] if r["id"] == existing) == original
    assert len(result["reservations"]) == 3
    assert all(r["owner"] == "both" for r in result["reservations"])
    pension = next(r for r in result["reservations"] if r["kind"] == "boarding")
    assert pension["boarding_location"] == "itana" and "Itana" in pension["title"]
    assert (pension["start"], pension["end"]) == ("2026-12-31", "2027-01-06")
    parent = next(r for r in result["records"] if r["id"] == pension["record_id"])
    assert client.put(ROOT + "/records/" + parent["id"], json=dict(parent, notes="Conserver la pension"), headers=HEADERS).status_code == 200
    assert all(r["owner"] == "both" for r in data(client)["reservations"])
    assert save(client, kind="location", place="paris", start="2027-01-01", end="2027-01-05", fill_gaps=True) == []
    assert len(data(client)["reservations"]) == 3


def test_simple_gap_fill_with_pending_reservations_no_longer_blocks(planner):
    _, client, _ = planner
    save(client, kind="location", place="paris", start="2027-01-01", end="2027-01-05", fill_gaps=True)
    assert len(data(client)["reservations"]) == 3


def test_restaurant_booking_and_important_appointment_survive_edits(planner):
    _, client, _ = planner
    rid, = save(client, kind="restaurant", title="La Table", start="2027-01-12", end="2027-01-12", start_time="20:30", meal="dinner", guests="2", address="Paris", status="booked", reference="Clément", notes="Table au calme", important=True)
    saved = data(client)["records"][0]
    assert (saved["meal"], saved["start_time"], saved["guests"], saved["important"]) == ("dinner", "20:30", 2, True)
    assert client.put(ROOT + "/records/" + rid, json=dict(saved, meal="lunch", start_time="12:30"), headers=HEADERS).status_code == 200
    assert data(client)["records"][0]["address"] == "Paris"
    save(client, kind="personal", title="Rendez-vous important", start="2027-01-13", important=True)
    assert all(r["important"] for r in data(client)["records"])


@pytest.mark.parametrize("changes", [{"meal":"invalid"},{"start_time":""},{"start_time":"25:00"},{"guests":0},{"guests":101},{"end":"2027-01-13"}])
def test_invalid_restaurant_does_not_save(planner, changes):
    _, client, _ = planner
    payload = dict(kind="restaurant", title="Restaurant", start="2027-01-12", end="2027-01-12", start_time="12:00", meal="lunch", **{})
    payload.update(changes)
    assert client.post(ROOT + "/records", json=payload, headers=HEADERS).status_code == 400
    assert not data(client)["records"]


def test_shopping_lists_persist_rename_and_move_items_without_cross_list_changes(planner):
    app, client, _ = planner
    initial = data(client)["shopping_lists"]
    assert [r["name"] for r in initial] == ["Puget", "Cantal", "Paris", "Autre"]
    legacy, = save(client, kind="shopping", title="Café")
    puget, = save(client, kind="shopping", title="Lait", list_id="puget")
    response = client.post(ROOT + "/shopping-lists", json={"name":"Travaux"}, headers=HEADERS)
    assert response.status_code == 201
    custom_id = response.json["id"]
    assert any(r["id"] == custom_id for r in data(client)["shopping_lists"])
    assert client.put(ROOT + "/shopping-lists/autre", json={"name":"Week-end", "revision":1}, headers=HEADERS).status_code == 200
    assert client.put(ROOT + "/shopping-lists/autre", json={"name":"Stale", "revision":1}, headers=HEADERS).status_code == 409
    assert client.post(ROOT + "/shopping-lists", json={"name":"paris"}, headers=HEADERS).status_code == 409
    assert app.test_client().post(ROOT + "/shopping-lists", json={"name":"Private"}, headers=HEADERS).status_code == 302
    assert client.post(ROOT + "/shopping-lists", json={"name":"No token"}).status_code == 403
    before = data(client)["records"]
    item = next(r for r in before if r["id"] == legacy)
    assert item["list_id"] == "autre"
    assert client.put(ROOT + "/records/" + legacy, json=dict(item, list_id=custom_id), headers=HEADERS).status_code == 200
    assert next(r for r in data(client)["records"] if r["id"] == puget) == next(r for r in before if r["id"] == puget)
    assert client.post(ROOT + "/records", json={"kind":"shopping","title":"No list","list_id":"missing"}, headers=HEADERS).status_code == 409


@pytest.mark.parametrize("venue", ["PARIS", "PUGET"])
def test_director_has_site_in_every_calendar_milestone(venue):
    events = training_events([{"id":"director", "formation":"DIRIGEANT", "dirigeant_location":venue, "date_debut":"2027-01-01", "date_fin":"2027-02-10", "date_exam":"2027-02-11", "despPresentielStart":"2027-02-01"}], lambda s,m: None)
    assert len(events) == 3
    assert all("Dirigeant · " + venue.title() in r["title"] for r in events)


def test_coincident_training_start_and_onsite_are_one_event_per_session():
    sessions = [{"id":key,"formation":"A3P", "date_debut":"2027-01-01", "date_fin":"2027-02-01", "date_exam":"2027-02-02"} for key in ("a","b")]
    events = training_events(sessions, lambda s,m: {"start":"2027-01-01"})
    starts = [r for r in events if r["start"] == "2027-01-01"]
    assert len(starts) == 2
    assert all(r["milestones"] == ["training_onsite"] for r in starts)
    assert all("Début formation en présentiel" in r["title"] for r in starts)
    assert len({r["id"] for r in starts}) == 2


def test_period_pdf_annual_louise_is_private_filters_and_keeps_cross_year_periods(planner):
    app, client, sessions = planner
    save(client, kind="louise", start="2026-12-28", end="2027-01-03")
    save(client, kind="louise", start="2027-12-24", end="2028-01-02")
    save(client, kind="personal", title="Ne doit pas sortir", start="2027-06-01")
    sessions["sessions"] = [{"id":"s", "formation":"SSIAP1", "date_debut":"2027-06-01"}]
    url = ROOT + "/export.pdf?scope=louise&start=2027-01-01&end=2027-12-31&layout=calendar"
    assert app.test_client().get(url).status_code == 302
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    pdf = PdfReader(BytesIO(response.data))
    assert len(pdf.pages) == 13
    text = "\n".join(p.extract_text() for p in pdf.pages)
    assert "Janvier 2027" in text and "Décembre 2027" in text
    assert "28/12/2026 au 03/01/2027" in text
    assert "24/12/2027 au 02/01/2028" in text
    assert "Ne doit pas sortir" not in text and "SSIAP1" not in text
    compact = client.get(url.replace("layout=calendar", "layout=list"))
    assert len(PdfReader(BytesIO(compact.data)).pages) == 1


def test_export_boarding_venue_and_grouped_transport(planner):
    _, client, _ = planner
    save(client, kind="location", place="paris", start="2027-01-11", end="2027-01-14", boarding_location="lafeuillade", transport_origin="Nice")
    pension = client.get(ROOT + "/export.pdf?scope=boarding&start=2027-01-01&end=2027-12-31&layout=list")
    text = PdfReader(BytesIO(pension.data)).pages[0].extract_text()
    assert "Lafeuillade" in text and "À RÉSERVER" in text
    assert "Aller" not in text
    flights = client.get(ROOT + "/export.pdf?scope=transport&start=2027-01-01&end=2027-12-31&layout=list")
    text = PdfReader(BytesIO(flights.data)).pages[0].extract_text()
    assert text.count("Voyage · Paris") == 1
    assert "Aller · Nice vers Paris" in text and "Retour · Paris vers Nice" in text


@pytest.mark.parametrize("query", ["start=2027-01-01&end=2026-01-01", "start=2027-01-01&end=2032-01-01", "start=bad&end=2027-01-01", "start=2027-01-01&end=2027-12-31&scope=invalid", "start=2027-01-01&end=2027-12-31&layout=invalid"])
def test_period_export_rejects_invalid_ranges_and_options(planner, query):
    _, client, _ = planner
    assert client.get(ROOT + "/export.pdf?" + query).status_code == 400
