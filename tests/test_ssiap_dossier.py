"""Tests réalisés avec des identités et des repères graphiques fictifs."""
from copy import deepcopy
from datetime import date
from io import BytesIO

import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

import app
from services import prefecture_exams as tracking, ssiap_dossier as dossier

URL = "/sessions/test/dossier-prefecture"


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = dict(id="test", formation="SSIAP", display_name="SSIAP 1", date_debut="2027-02-11",
             date_fin="2027-02-26", date_exam="2027-03-01", steps=[], jurys=[], ssiapTrainer="A. Test",
             exam_start_time="09:00", exam_end_time="17:00", exam_room="Salle A & B")
    s["apsPlanningData"] = app.build_ssiap1_planning_data(
        date(2027, 2, 11), s["ssiapTrainer"], app.training_location(s),
        end_date=date(2027, 2, 26), exam_iso=s["date_exam"], exam_payload=app.ssiap1_exam_payload(s))[0]
    monkeypatch.setattr(app, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(app, "PLANNING_DIR", str(tmp_path))
    monkeypatch.setattr(app, "load_sessions", lambda: dict(sessions=[s], jurys=[]))
    monkeypatch.setattr(app, "save_sessions", lambda data: None)
    monkeypatch.setattr(tracking, "today", lambda: date(2026, 12, 16))
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged=True, admin_session_version=app.ADMIN_SESSION_VERSION, session_location_csrf="token")
    return client, s


def marker():
    stream = BytesIO()
    img = Image.new("RGB", (44, 44), "white")
    img.paste("black", (10, 10, 34, 34))
    img.save(stream, format="PNG")
    stream.seek(0)
    return stream, "test.png"


def install(client):
    data = dict(csrf="token", part="model", trainer="A. Test", juror="B. Exemple", position="Direction",
                authorized="yes", trainer_mark=marker(), juror_mark=marker(), version=dossier.digest({}))
    assert client.post(URL, data=data).status_code == 303
    assert dossier.model(app)["trainer"] == "A. Test"


def params(s, part="dossier"):
    info = dossier.session_info(app, tracking, s, dossier.model(app))
    return dict(csrf="token", part=part, revision=info["revision"], role="member",
                position="Direction", juror="B. Exemple", count="9", recipient=dossier.DESTINATION, sign="yes")


def test_complete_print_no_declaration_or_original_change(env):
    client, s = env
    install(client)
    html = client.get("/sessions/test").get_data(as_text=True)
    assert 'data-sheet-link="dossier-prefecture"' in html
    assert 'Signatures incluses' in html
    assert dossier.model(app)["juror_mark"] not in html
    original = deepcopy(s)
    response = client.post(URL, data=params(s))
    assert response.mimetype == "application/pdf"
    assert "private, no-store" in response.headers["Cache-Control"]
    assert s == original and tracking.HISTORY not in s
    doc = PdfReader(BytesIO(response.data))
    assert len(doc.outline) == 3 and len(doc.pages) > 5
    assert all(abs(float(p.mediabox.width)-595.28) < .1 for p in doc.pages)
    first, last = doc.pages[0].extract_text(), doc.pages[-1].extract_text()
    assert "SDIS DU VAR" in first and "9 candidats" in first
    for page in [first, last]:
        assert "B. Exemple" in page and "1er mars 2027" in page and "09 h 00" in page
        assert "Salle A & B" in page and "16 décembre 2026" in page
    assert "membre du jury" in last and "président du jury" not in last
    for page in list(doc.pages)[1:-1]:
        assert "du formateur" in page.extract_text()
        assert len(page["/Resources"]["/XObject"]) >= 2
    assert len(doc.pages[-1]["/Resources"]["/XObject"]) == 1


def test_access_and_isolation(env):
    client, s = env
    assert app.app.test_client().post(URL).status_code == 302
    assert client.post(URL).status_code == 403
    assert client.post(URL+"?key=x", data={"csrf":"token"}).status_code == 403
    assert client.post(URL, data={"csrf":"token", "part":"model"}).status_code == 303
    assert not dossier.model_path(app).exists()
    for kind in ("APS", "A3P", "AFC_APS_SSIAP", "GENERAL"):
        s["formation"] = kind
        assert client.post(URL, data={"csrf":"token"}).status_code == 404


def test_changes_prevent_old_or_wrong_signatures(env):
    client, s = env
    install(client)
    p = params(s)
    for updates in (dict(count="0"), dict(count="13"), dict(role="president"), dict(position="Autre"),
                    dict(juror="Autre"), dict(revision="stale")):
        assert client.post(URL, data={**p, **updates}).status_code == 303
    s["jurys"] = [dict(prenom="B.", nom="Exemple", status="absent")]
    assert client.post(URL, data=p).status_code == 303
    assert client.post(URL, data=params(s)).status_code == 303
    s["jurys"] = []
    s["apsPlanningData"][2]["slots"][0]["trainer"] = "Autre"
    assert client.post(URL, data=params(s)).status_code == 303
    p = params(s, "engagement")
    p.pop("sign")
    doc = PdfReader(BytesIO(client.post(URL, data={**p, "role":"president"}).data))
    assert "président du jury" in doc.pages[0].extract_text()
    assert not doc.pages[0]["/Resources"].get("/XObject")
    s["date_exam"] = "2027-03-02"
    assert client.post(URL, data=params(s, "courrier")).status_code == 303


def test_planning_calculated_without_persistence_and_manual_other_level(env, tmp_path):
    client, s = env
    install(client)
    del s["apsPlanningData"]
    r = client.post(URL, data=params(s, "download"))
    assert "attachment" in r.headers["Content-Disposition"]
    assert "apsPlanningData" not in s
    s.update(ssiap_level="3", planning_pdf="import.pdf")
    path = tmp_path / s["planning_pdf"]
    c = Canvas(str(path))
    c.drawString(40, 100, "Planning SSIAP 3")
    c.save()
    assert client.post(URL, data=params(s)).status_code == 303
    p = params(s)
    r = client.post(URL, data={**p, "checked_plan":"yes"})
    doc = PdfReader(BytesIO(r.data))
    assert len(doc.pages) == 3
    assert all("SSIAP 3" in p.extract_text() for p in doc.pages)
    path.write_bytes(b"not a PDF")
    assert client.post(URL, data={**p, "checked_plan":"yes"}).status_code == 303
