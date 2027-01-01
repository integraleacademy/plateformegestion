"""A nomination does not imply a timetable, SST hours or an exam role."""
from copy import deepcopy
import re

import pytest

import app
from services.shared_rooms import display_trainers


@pytest.fixture
def screen(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(app, "PLANNING_DIR", str(tmp_path))
    monkeypatch.setattr(app, "load_formateurs", lambda: [
        {"id": "p1", "prenom": "Ada", "nom": "TEST"},
        {"id": "p2", "prenom": "Jean", "nom": "EXEMPLE"},
    ])
    monkeypatch.setitem(app.app.config, "TESTING", True)
    monkeypatch.setitem(app.app.config, "SECRET_KEY", "assignment-test")
    row = {"id": "alt", "display_name": "SSIAP 1 (Parcours alternance)", "formation": "SSIAP",
           "date_debut": "2027-12-01", "date_fin": "2027-12-14", "date_exam": "2027-12-15",
           "steps": [], "ssiap_level": "1"}
    app.save_sessions({"sessions": [row], "jurys": []})
    client = app.app.test_client()
    with client.session_transaction() as session:
        session["admin_logged"] = True
        session["admin_session_version"] = app.ADMIN_SESSION_VERSION
    return client


def open_form(client):
    response = client.get("/sessions/alt")
    assert response.status_code == 200
    html = response.get_data(as_text=True).split('action="/sessions/alt/ssiap-trainer"')[1].split('</form>')[0]
    hidden = dict(re.findall(r'name="(csrf_token|revision)" value="([^"]+)"', html))
    return dict(hidden, trainer_id="p1")


@pytest.mark.parametrize("start,end,exam", [("2027-12-01", "2027-12-14", "2027-12-15"),
                                            ("2028-04-14", "2028-04-27", "2028-04-28")])
def test_short_session_assignment_preserves_dates_and_hours(screen, start, end, exam):
    store = app.load_sessions()
    store["sessions"][0].update(date_debut=start, date_fin=end, date_exam=exam)
    app.save_sessions(store)
    form = open_form(screen)
    before = app.load_sessions()["sessions"][0]
    response = screen.post("/sessions/alt/ssiap-trainer", data=form)
    assert response.status_code == 302 and response.location.endswith("#planning-section")
    saved = app.load_sessions()["sessions"][0]
    assert saved["ssiapTrainer"] == "Ada TEST"
    assert display_trainers(saved, {}) == {"default": ["Ada TEST"]}
    assert [s["name"] for s in saved["steps"] if s["done"]] == [app.SSIAP_TRAINER_STEP]
    for key in ("apsPlanningData", "planning_pdf", "apsTrainerContracts", "ssiapExamTrainer", "ssiapSstTrainer"):
        assert not saved.get(key)
    for key in set(saved) | set(before):
        if key not in ("steps", "ssiapTrainer", "planning_history"):
            assert saved.get(key) == before.get(key)
    assert 'Formateur SSIAP 1 · <strong>Ada TEST</strong>' in screen.get("/sessions/alt").get_data(as_text=True)
    assert screen.post("/sessions/alt/ssiap-trainer", data=dict(form, trainer_id="p2")).status_code == 409
    assert app.load_sessions()["sessions"][0]["ssiapTrainer"] == "Ada TEST"


@pytest.mark.parametrize("change", [{"ssiap_level": "3"}, {"formation": "APS"},
                                   {"date_fin": "2027-12-17"}, {"planning_pdf": "planning.pdf"},
                                   {"apsPlanningData": [{"date": "2027-12-01"}]},
                                   {"apsTrainerContracts": [{"status": "signed"}]}])
def test_stale_or_protected_session(screen, change):
    form = open_form(screen)
    store = app.load_sessions()
    store["sessions"][0].update(change)
    app.save_sessions(store)
    before = deepcopy(app.load_sessions())
    assert screen.post("/sessions/alt/ssiap-trainer", data=form).status_code == 409
    assert app.load_sessions() == before


def test_reject_forged_or_unlisted_name(screen):
    form = open_form(screen)
    assert screen.post("/sessions/alt/ssiap-trainer", data=dict(form, csrf_token="invalid")).status_code == 403
    assert screen.post("/sessions/alt/ssiap-trainer", data=dict(form, trainer_id="free text")).status_code == 302
    assert not app.load_sessions()["sessions"][0].get("ssiapTrainer")


def prepare_lead(screen, formation):
    data = app.load_sessions()
    row = data["sessions"][0]
    row.pop("ssiap_level")
    row.update(formation=formation, display_name=formation + " décembre", dirigeant_location="PARIS")
    if formation == "DESP":  # Legacy rows keep their own checklist.
        row["steps"] = [{"name": "Planning", "done": False, "done_at": None}]
    if formation == "A3P":
        row["a3pPlanningBuilder"] = {"scheduleConfig": {"lockedModules": {"UV1": ["2027-12-01"]}},
                                    "days": [{"date": row["date_debut"]}]}
    app.save_sessions(data)
    html = screen.get("/sessions/alt").get_data(as_text=True)
    form = html.split('action="/sessions/alt/trainer"')[1].split('</form>')[0]
    return dict(re.findall(r'name="(csrf_token|revision)" value="([^"]+)"', form), trainer_id="p1")


@pytest.mark.parametrize("formation,field", [("A3P", "a3pTrainerName"), ("DIRIGEANT", "formateur"),
                                             ("DESP", "formateur")])
def test_preplanning_assignment(screen, formation, field):
    form = prepare_lead(screen, formation)
    before = app.load_sessions()["sessions"][0]
    assert screen.post("/sessions/alt/ssiap-trainer", data=form).status_code == 409
    assert screen.post("/sessions/alt/trainer", data=form).status_code == 302
    saved = app.load_sessions()["sessions"][0]
    assert saved[field] == "Ada TEST"
    assert display_trainers(saved, {}) == {"default": ["Ada TEST"]}
    summary = app.session_trainer_contract_summary(saved)
    assert summary["details"] == "Ada TEST : Contrat à générer"
    assert summary["signed"] == 0
    if formation == "A3P":
        trainer = {"trainerFirstName": "Ada", "trainerLastName": "TEST"}
        assert saved["a3pPlanningDraftJson"] == trainer
        expected_builder = deepcopy(before["a3pPlanningBuilder"])
        expected_builder["scheduleConfig"].update(trainer)
        assert saved["a3pPlanningBuilder"] == expected_builder
    for key in set(saved) | set(before):
        if key not in (field, "planning_history", "a3pPlanningBuilder", "a3pPlanningDraftJson"):
            assert saved.get(key) == before.get(key)
    assert "· <strong>Ada TEST</strong>" in screen.get("/sessions/alt").get_data(as_text=True)
    assert screen.post("/sessions/alt/trainer", data=dict(form, trainer_id="p2")).status_code == 409
    assert app.load_sessions()["sessions"][0][field] == "Ada TEST"


@pytest.mark.parametrize("formation,change", [
    ("A3P", {"a3pTrainerPublicToken": "sent"}), ("A3P", {"a3pTrainerEmail": "other@example.org"}),
    ("A3P", {"a3pTrainerContract": {"status": "signed"}}), ("A3P", {"a3pPlanningData": [{"day": 1}]}),
    ("A3P", {"a3pTrainerContracts": [{"id": "signed"}]}), ("DIRIGEANT", {"dirigeant_location": "PUGET"}),
    ("DIRIGEANT", {"apsTrainerContracts": [{"id": "signed"}]}), ("DIRIGEANT", {"archived": True}),
])
def test_protected_lead(screen, formation, change):
    form = prepare_lead(screen, formation)
    data = app.load_sessions()
    data["sessions"][0].update(change)
    app.save_sessions(data)
    before = deepcopy(app.load_sessions())
    assert screen.post("/sessions/alt/trainer", data=form).status_code == 409
    assert app.load_sessions() == before
