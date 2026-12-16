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
                authorized="yes", trainer_full=marker(), juror_mark=marker(), version=dossier.digest({}))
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
    assert len(doc.outline) == 4 and len(doc.pages) > 5
    assert all(abs(float(p.mediabox.width)-595.28) < .1 for p in doc.pages)
    cover = doc.pages[0].extract_text()
    assert "Pièces du dossier" in cover and f"p. 3 à {len(doc.pages)-1}" in cover
    assert "Lundi 1er mars 2027 à 09h00" in cover and "9 candidats" in cover
    assert [doc.get_destination_page_number(item) for item in doc.outline] == [0, 1, 2, len(doc.pages)-1]
    first, last = doc.pages[1].extract_text(), doc.pages[-1].extract_text()
    assert "SDIS DU VAR" in first and "9 candidats" in first
    for page in [first, last]:
        assert "B. Exemple" in page and "1er mars 2027" in page
        assert "Salle A & B" in page and "16 décembre 2026" in page
    assert "09h00" in first and "09 h 00" in last
    assert "membre du jury" in last and "président du jury" not in last
    for page in list(doc.pages)[2:-2]:
        assert "Paraphe du formateur" in page.extract_text() and "AT" in page.extract_text().split()
        assert any("IAParaphe" in font.get_object()["/BaseFont"]
                   for font in page["/Resources"]["/Font"].values())
    end = doc.pages[-2]
    assert "Signature du formateur" in end.extract_text() and "AT" not in end.extract_text().split()
    assert "Paraphe du formateur" not in end.extract_text()
    assert len(end["/Resources"]["/XObject"]) >= 4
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
    assert len(doc.pages) == 4
    assert all("SSIAP 3" in p.extract_text() for p in doc.pages)
    path.write_bytes(b"not a PDF")
    assert client.post(URL, data={**p, "checked_plan":"yes"}).status_code == 303


def test_original_letter_and_standalone_preview(env):
    from services.session_location import DEFAULT_TRAINING_LOCATION
    client, s = env
    s.update(date_debut="2026-10-12", date_fin="2026-10-27", date_exam="2026-10-28",
             exam_room=DEFAULT_TRAINING_LOCATION, exam_start_time="08:30")
    del s["apsPlanningData"]
    s["planning_pdf"] = "unused.pdf"
    data = params(s, "courrier")
    data.pop("sign")
    data.update(count="12", juror="Camille d’EXEMPLE", position="Manager Sécurité SSIAP 3 à Carrefour Puget-sur-Argens")
    doc = PdfReader(BytesIO(client.post(URL, data=data).data))
    assert len(doc.pages) == 1
    text = " ".join(doc.pages[0].extract_text().split())
    expected = """Puget sur Argens, le mercredi 16 décembre 2026,
Objet : Demande de présidence de jury SSIAP 1 28 octobre 2026
Madame, Monsieur,
Dans le cadre de l’organisation d’une session de formation au diplôme de Service de sécurité incendie et d’assistance à personnes de niveau 1 – SSIAP 1 organisée du 12 au 27 octobre 2026, nous sollicitons la désignation d’un représentant du Service départemental d’incendie et de secours afin d’assurer la présidence du jury d’examen.
L’examen est programmé selon les modalités suivantes :
Date : Mercredi 28 octobre 2026 à 08h30
Lieu : Intégrale Sécurité Formations, 54 chemin du Carreou, 83480 Puget-sur-Argens
Nombre prévisionnel de candidats : 12 candidats
Monsieur Camille d’Exemple, titulaire de la qualification SSIAP 3 et exerçant au sein de Carrefour Puget-sur-Argens, participera au jury d’examen en qualité de membre SSIAP 3.
Notre établissement mettra à la disposition du jury l’ensemble des locaux, équipements, installations techniques et documents nécessaires au bon déroulement des épreuves théoriques et pratiques, conformément à la réglementation applicable aux formations SSIAP.
Nous vous remercions de bien vouloir nous confirmer la disponibilité et la désignation du représentant du SDIS qui assurera la présidence de ce jury.
Nous vous prions de bien vouloir trouver en pièces-jointes : l’attestation d’engagement du membre de jury, le planning de formation détaillé paraphé par le formateur et signé et tamponné par le centre de formation ainsi que les documents du formateur figurant sur l’arrêté préfectoral.
Dans l’attente de votre retour, nous vous prions d’agréer, Monsieur le Directeur départemental, l’expression de notre considération distinguée.
Monsieur Clément VAILLANT
Directeur général CFA Intégrale Academy – Intégrale Sécurité Formations
04 22 47 07 68 - ecole@integraleacademy.com"""
    assert " ".join(expected.split()) in text


def test_no_fallback_to_old_scanned_initials(env):
    import json
    client, s = env
    install(client)
    profile = dossier.model(app)
    profile["trainer_mark"] = profile.pop("trainer_full")
    dossier.model_path(app).write_text(json.dumps(profile), encoding="utf-8")
    assert not dossier.session_info(app, tracking, s, profile)["trainer_ok"]
    args = params(s, "planning")
    assert client.post(URL, data=args).status_code == 303
    args.pop("sign")
    doc = PdfReader(BytesIO(client.post(URL, data=args).data))
    assert all("AT" not in page.extract_text().split() for page in doc.pages)
    assert "Signature du formateur" in doc.pages[-1].extract_text()
    assert len(doc.pages[-1]["/Resources"]["/XObject"]) == 3


def test_period_across_months():
    from services.ssiap_stationery import period
    assert period("2027-05-24", "2027-06-04") == "du 24 mai au 4 juin 2027"
    assert period("2026-12-21", "2027-01-05") == "du 21 décembre 2026 au 5 janvier 2027"
