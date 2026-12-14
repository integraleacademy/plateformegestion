"""Access, data minimisation and live updates for personal jury schedules."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import re
from unittest.mock import Mock

import pytest

import app
from services import jury_schedules, jury_workflow


JANE = dict(id=42, prenom="Jeanne", nom="EXEMPLE", email="jeanne@example.test", telephone="0600000000")
JO = dict(id="other", prenom="Joseph", nom="EXEMPLE", email="jo@example.test")
MEMBER = dict(JANE, id="42", status="present", token="invitation-only")
INDEX = "/sessions/jurys"
PUBLIC = "/planning-jury"


def exam(sid, when, member=MEMBER, **extra):
    return dict(id=sid, formation="APS", date_debut="2027-01-01", date_fin="2027-02-08",
                date_exam=when, steps=[], jurys=[dict(member)], **extra)


def route(person, action="lien"):
    return f"{INDEX}/{jury_schedules.person_key(person)}/{action}"


def login():
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION)
    page = client.get(INDEX)
    assert page.status_code == 200 and "no-store" in page.cache_control
    csrf = re.search(r'data-csrf="([^"]+)"', page.get_data(as_text=True))[1]
    return client, csrf


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(app, "DATA_DIR", str(tmp_path))
    # It is already February 9 in France. Training ended yesterday.
    monkeypatch.setattr(jury_workflow, "utcnow", lambda: datetime(2027, 2, 8, 23, 10, tzinfo=timezone.utc))
    monkeypatch.setattr(app, "send_email", Mock(side_effect=AssertionError))
    monkeypatch.setattr(app, "deliver_jury_sms", Mock(side_effect=AssertionError))
    rows = [
        exam("later", "2027-03-15", dict(MEMBER, status="pending", notified_at="sent")),
        exam("today", "09/02/2027", salle="Salle bleue", notes="private-notes", apsAttendanceStudents=[dict(nom="PrivateStudent")]),
        exam("other", "2027-03-11", JO, salle="OtherRoom"),
        exam("past", "2027-02-08"), exam("refused", "2027-03-12", dict(MEMBER, status="absent")),
        exam("cancel", "2027-03-13", cancelled=True), exam("archive", "2027-03-14", archived=True),
        exam("plan", "2027-04-04", dict(MEMBER, status="pending")),
    ]
    app.save_sessions({"sessions": rows, "jurys": [dict(JANE), dict(JO)]})
    yield login()
    app.send_email.assert_not_called()
    app.deliver_jury_sms.assert_not_called()


def copy_link(case, person=JANE):
    client, csrf = case
    response = client.post(route(person), data=dict(csrf=csrf, action="copy"))
    assert response.status_code == 200 and "no-store" in response.cache_control
    path = response.json["path"]
    assert re.fullmatch(PUBLIC + r"#[\w-]{43}", path)
    return path.split("#")[1], response.json["version"]


def read(token):
    return app.app.test_client().post(PUBLIC, headers={"X-Jury-Planning": token})


def test_admin_only_management_and_preview(case):
    client, csrf = case
    stranger = app.app.test_client()
    assert stranger.get(INDEX).status_code == stranger.get(route(JANE, "apercu")).status_code == 302
    assert stranger.post(route(JANE), data=dict(csrf=csrf, action="copy")).status_code == 302
    assert client.post(route(JANE), data=dict(csrf="wrong", action="copy")).status_code == 403
    assert client.post(route(dict(id="missing")), data=dict(csrf=csrf, action="copy")).status_code == 404
    assert INDEX in client.get("/sessions").get_data(as_text=True)
    assert "Jeanne" in client.get(route(JANE, "apercu")).get_data(as_text=True)
    assert "Jeanne" not in stranger.get(PUBLIC).get_data(as_text=True)
    for invalid in ("", "invitation-only", "x" * 43, jury_schedules.person_key(JANE)):
        assert read(invalid).status_code == 404


def test_separate_read_only_schedules_and_order(case):
    original = Path(app.SESSIONS_FILE).read_bytes()
    token, version = copy_link(case)
    assert copy_link(login()) == (token, version)
    other, _ = copy_link(case, JO)
    assert other != token
    response = read(token)
    assert "no-store" in response.cache_control and "noindex" in response.headers["X-Robots-Tag"]
    assert response.headers["Referrer-Policy"] == "no-referrer"
    html = response.get_data(as_text=True)
    assert "Jeanne" in html and "Salle bleue" in html and "Aujourd’hui" in html
    assert re.findall('datetime="([^"]+)"', html) == ["2027-02-09", "2027-03-15", "2027-04-04"]
    assert all(s in html for s in ("Présence confirmée", "Réponse attendue", "Prévisionnel"))
    for secret in ("OtherRoom", "Joseph", "example.test", "0600000000", "PrivateStudent", "private-notes",
                   "invitation-only", "jury-response", "/sessions/", token, other):
        assert secret not in html
    assert "OtherRoom" in read(other).get_data(as_text=True)
    assert Path(app.SESSIONS_FILE).read_bytes() == original


def test_reschedule_replies_and_removed_assignments_need_no_new_link(case):
    token, _ = copy_link(case)
    data = app.load_sessions()
    data["sessions"][0].update(date_exam="2027-05-12", exam_date="2027-03-15",
                               exam_start_time="10:30", exam_end_time="15:20")
    data["sessions"][1]["jurys"].clear()
    data["sessions"][-1]["jurys"][0]["status"] = "absent"
    data["jurys"][0]["prenom"] = "Jeannette"
    app.save_sessions(data)
    html = read(token).get_data(as_text=True)
    assert re.findall('datetime="([^"]+)"', html) == ["2027-05-12"]
    assert "10:30" not in html and "Jeannette" in html
    data["sessions"][0]["jurys"].clear()
    app.save_sessions(data)
    assert "Aucun examen" in read(token).get_data(as_text=True)
    assert token == copy_link(case)[0]


def test_afc_uses_only_assigned_exam_and_its_hours(case):
    token, _ = copy_link(case)
    data = app.load_sessions()
    aps = dict(afcCategory="EXAM_APS", start="09:00", end="12:30", room="Salle APS")
    data["sessions"] = [dict(id="afc", formation="AFC_APS_SSIAP", date_exam="2027-10-12", jurys=[],
        afc_exam_jurys=dict(aps=[dict(MEMBER, id="old", email=" JEANNE@EXAMPLE.TEST ")],
                            ssiap1=[JO], unassigned=[MEMBER]),
        apsPlanningData=[
            dict(date="2027-04-01", slots=[aps, dict(aps, start="13:30", end="17:00")]),
            dict(date="2027-05-18", slots=[dict(aps, afcCategory="EXAM_SSIAP1", room="Salle SSIAP")])])]
    app.save_sessions(data)
    html = read(token).get_data(as_text=True)
    assert "09:00 – 12:30 · 13:30 – 17:00" in html and "Salle APS" in html
    assert "SSIAP" not in html and "2027-10-12" not in html
    data["sessions"][0]["afc_exam_jurys"]["ssiap1"].append(MEMBER)
    app.save_sessions(data)
    html = read(token).get_data(as_text=True)
    assert re.findall('datetime="([^"]+)"', html) == ["2027-04-01", "2027-05-18"]
    assert "SSIAP 1 · AFC France Travail" in html and "Salle SSIAP" in html


def test_revoke_reissue_and_stale_dialog(case):
    client, csrf = case
    token, version = copy_link(case)
    other, _ = copy_link(case, JO)
    payload = dict(csrf=csrf, action="revoke", version=version)
    assert client.post(route(JANE), data=payload).status_code == 200
    assert read(token).status_code == 404
    replacement, _ = copy_link(case)
    assert replacement != token
    assert client.post(route(JANE), data=payload).status_code == 409
    assert read(token).status_code == 404
    assert read(replacement).status_code == read(other).status_code == 200


def test_simultaneous_copy_is_stable_across_admin_sessions(case):
    with ThreadPoolExecutor(max_workers=4) as pool:
        copies = list(pool.map(lambda _: copy_link(login()), range(8)))
    assert len(set(copies)) == 1


def test_no_name_only_or_ambiguous_email_matching(case):
    token, _ = copy_link(case)
    data = app.load_sessions()
    data["jurys"].append(dict(JANE, id="different"))
    data["sessions"] = [exam("legacy", "2027-05-20", dict(JANE, id="unknown")),
                        exam("namesake", "2027-05-21", dict(JANE, id="stranger", email="")),
                        exam("mismatch", "2027-05-22", dict(MEMBER, email="wrong@example.test"))]
    app.save_sessions(data)
    assert "Aucun examen" in read(token).get_data(as_text=True)
    data["jurys"][0]["email"] = "changed@example.test"
    app.save_sessions(data)
    assert read(token).status_code == 404


def test_legacy_assignment_missing_date_and_directory(case):
    data = app.load_sessions()
    data["jurys"] = []
    data["sessions"] = [dict(exam("legacy", ""), formation="DIRIGEANT",
                             dirigeant_location="PARIS", date_fin="2027-04-30")]
    snapshot = deepcopy(data)
    person, = jury_schedules.schedules(app, data, "2027-02-09").values()
    event, = person["events"]
    assert event["day"] == "" and event["venue"] == "Paris" and event["label"] == "DESP initial"
    assert data == snapshot
