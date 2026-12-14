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


def reply(token, ref, answer, **overrides):
    payload = dict(exam=ref, answer=answer, confirmed=True)
    payload.update(overrides)
    return app.app.test_client().post(PUBLIC + "/reponse", json=payload, headers={"X-Jury-Planning": token})


def choices(response):
    return re.findall(r'data-exam="([a-f0-9]{64})"', response.get_data(as_text=True))


@pytest.fixture
def sync(monkeypatch):
    monkeypatch.setenv("JURY_SYNC_TOKEN", "test-only")
    api = Mock(return_value=Mock(status_code=200, json=lambda: dict(ok=True, session_id="target")))
    monkeypatch.setattr(jury_workflow.requests, "post", api)
    return api


def test_response_controls_only_for_personal_link(case):
    admin, _ = case
    preview = admin.get(route(JANE, "apercu"))
    assert not choices(preview)
    assert 'data-answer="present" disabled' in preview.get_data(as_text=True)
    assert 'data-answer="absent" disabled' in preview.get_data(as_text=True)
    token, _ = copy_link(case)
    page = read(token)
    assert len(choices(page)) == 2  # a sent invitation and a planned assignment
    assert "utilisez le lien reçu" not in page.get_data(as_text=True)
    assert 'data-answer="present" disabled' not in page.get_data(as_text=True)
    assert "invitation-only" not in page.get_data(as_text=True)


@pytest.mark.parametrize("answer", ["present", "absent"])
def test_schedule_replies_reach_existing_roster_and_stop_reminders(case, sync, answer):
    token, _ = copy_link(case)
    invited, planned = choices(read(token))
    response = reply(token, invited, answer)
    assert response.status_code == 200 and choices(response) == [planned]
    html = response.get_data(as_text=True)
    rows = app.load_sessions()["sessions"]
    member, = rows[0]["jurys"]
    assert member["status"] == answer and member["responded_at"] == jury_workflow.utcnow().isoformat()
    assert member["token"] == "invitation-only" and rows[-1]["jurys"][0]["status"] == "pending"
    assert not jury_workflow.due_reminders(app, rows[0], member, jury_workflow.utcnow())
    if answer == "present":
        assert member["jury_sync"]["status"] == "synced"
        assert html.count("Présence confirmée") == 2
        assert sync.call_args.kwargs["json"]["session"]["exam_date"] == "2027-03-15"
        assert sync.call_args.kwargs["json"]["member"]["id"] == "42"
    else:
        assert 'datetime="2027-03-15"' not in html and "15/03/2027 · APS" in html
        assert "Absence signalée" in html and "jury_sync" not in member
    opposite = "absent" if answer == "present" else "present"
    assert reply(token, invited, opposite).status_code == 409
    assert app.app.test_client().post(f"/jury-response/later/42/{opposite}?token=invitation-only").status_code == 200
    assert app.load_sessions()["sessions"][0]["jurys"][0]["status"] == answer
    assert sync.call_count == int(answer == "present")


def test_no_side_effects_for_invalid_wrong_person_or_revoked_links(case, sync):
    admin, csrf = case
    token, version = copy_link(case)
    other, _ = copy_link(case, JO)
    ref = choices(read(token))[0]
    before = Path(app.SESSIONS_FILE).read_bytes()
    for bad in ["", "invitation-only", "t" * 43]:
        assert reply(bad, ref, "present").status_code == 404
    assert reply(other, ref, "present").status_code == 409
    assert reply(token, ref, "maybe").status_code == 400
    assert reply(token, ref, "present", confirmed=False).status_code == 400
    assert reply(token, ref, "absent", confirmed="true").status_code == 400
    assert reply(token, "later", "present").status_code == 400
    assert reply(token, "1" * 64, "present").status_code == 409
    assert admin.post(route(JANE), data=dict(csrf=csrf, action="revoke", version=version)).status_code == 200
    assert reply(token, ref, "present").status_code == 404
    assert before == Path(app.SESSIONS_FILE).read_bytes()
    sync.assert_not_called()


@pytest.mark.parametrize("change", ["moved", "room", "hours", "removed", "archived", "cancelled",
                                    "undated", "replaced", "answered", "past", "duplicate", "duplicate_session"])
def test_stale_choices_are_rejected(case, sync, change):
    token, _ = copy_link(case)
    ref = choices(read(token))[0]
    data = app.load_sessions()
    row = data["sessions"][0]
    if change == "moved":
        row["date_exam"] = "2027-03-21"
    elif change == "room":
        row["exam_room"] = "Salle verte"
    elif change == "hours":
        row.update(exam_start_time="10:00", exam_end_time="15:00")
    elif change == "removed":
        row["jurys"].clear()
    elif change == "undated":
        row.update(date_exam="", date_fin="2027-03-12")
    elif change == "replaced":
        row["jurys"][0]["token"] = "new-invitation"
    elif change == "answered":
        row["jurys"][0]["status"] = "absent"
    elif change == "past":
        row["date_exam"] = "2027-02-08"
    elif change == "duplicate":
        row["jurys"].append(deepcopy(row["jurys"][0]))
    elif change == "duplicate_session":
        data["sessions"].insert(0, exam(row["id"], "2027-04-15", dict(JO, id="42", status="pending")))
    else:
        row[change] = True
    app.save_sessions(data)
    before = Path(app.SESSIONS_FILE).read_bytes()
    assert reply(token, ref, "present").status_code == 409
    assert before == Path(app.SESSIONS_FILE).read_bytes()
    sync.assert_not_called()


def test_afc_legacy_juror_can_reply_separately_for_each_exam(case, sync):
    token, _ = copy_link(case)
    data = app.load_sessions()
    member = dict(JANE, id="historical", status="pending", notified_at="sent", token="legacy-secret")
    data["sessions"] = [dict(id="afc", formation="AFC_APS_SSIAP", date_exam="2027-05-01", jurys=[],
        afc_exam_jurys=dict(aps=[member], ssiap1=[dict(member, token="second")], unassigned=[member]),
        apsPlanningData=[
            dict(date="2027-04-04", slots=[dict(afcCategory="EXAM_APS")]),
            dict(date="2027-05-01", slots=[dict(afcCategory="EXAM_SSIAP1")])])]
    app.save_sessions(data)
    aps, ssiap = choices(read(token))
    assert aps != ssiap
    assert choices(reply(token, aps, "present")) == [ssiap]
    assert not choices(reply(token, ssiap, "absent"))
    groups = app.load_sessions()["sessions"][0]["afc_exam_jurys"]
    assert [groups[k][0]["status"] for k in ("aps", "ssiap1", "unassigned")] == ["present", "absent", "pending"]
    sync.assert_called_once()
    request = sync.call_args.kwargs["json"]
    assert request["member"]["id"] == "historical"
    assert request["session"]["level"] == "APS" and request["session"]["exam_date"] == "2027-04-04"


def test_single_response_under_double_click_and_downstream_outage(case, sync):
    token, _ = copy_link(case)
    planned = choices(read(token))[1]
    sync.side_effect = jury_workflow.requests.Timeout()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: reply(token, planned, "present").status_code, range(2)))
    assert sorted(results) == [200, 409]
    sync.assert_called_once()
    member = app.load_sessions()["sessions"][-1]["jurys"][0]
    assert member["status"] == "present" and member["jury_sync"]["status"] == "pending"
    assert member["jury_sync"]["retry_minutes"] == 1
