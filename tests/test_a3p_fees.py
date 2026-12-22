from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
import json
import re
import threading

import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

import app
from services import a3p_fees as fees

BASE = fees.BASE


def photo():
    buf = BytesIO()
    Image.new("RGB", (36, 36), "green").save(buf, "PNG")
    buf.seek(0)
    return buf, "ticket.png"


def token(client):
    with client.session_transaction() as state:
        return state.get("fees_csrf", "")


@pytest.fixture
def env(tmp_path, monkeypatch):
    flask = app.app
    for name,value in dict(TESTING=True, SECRET_KEY="local fees test", A3P_FEES_DB=str(tmp_path/"fees.db")).items():
        monkeypatch.setitem(flask.config, name, value)
    sent = []
    end = fees.today()
    start = end-timedelta(days=14)
    def roster():
        return {"sessions":[dict(id="sid", formation="A3P", date_debut=str(start), date_fin=str(end),
            a3pAttendanceStudents=[dict(firstName="Secret",lastName="Name",email="roster@example.test")]),
            dict(id="other",formation="APS",date_debut=str(start),date_fin=str(end))]}
    monkeypatch.setitem(flask.extensions, "fees_services", (roster,lambda *args: (sent.append(args) is None,None)))
    admin = flask.test_client()
    with admin.session_transaction() as state:
        state.update(admin_logged=True,admin_session_version=app.ADMIN_SESSION_VERSION,admin_email="admin@example.test")
    assert admin.get(BASE).status_code == 200
    # Simulate a v1 link already in circulation with a per-session deadline.
    assert admin.post(BASE+"/creer",data=dict(sid="sid",rate="0,30",deadline=str(end+timedelta(days=30)),
                                             csrf=token(admin))).status_code == 303
    with flask.app_context(), fees.database() as db:
        space = db.execute("SELECT * FROM spaces").fetchone()
    public = flask.test_client()
    link = "/public/frais-a3p/"+space["token"]
    assert public.get(link).status_code == 200
    return admin, public, space, link, sent


def trip(**extra):
    return dict(dict(day=str(fees.today()),origin="Puget-sur-Argens",destination="Antibes",
                     departing="100",returning="202",toll="15,60",parking="0"), **extra)


def form(rows=None, **extra):
    rows = rows or [trip()]
    data = dict(firstname="Camille",lastname="Durand",email="private@example.test",plate="AB-123-CD",
                rib_on_file="yes",certify="yes",revision="1",trips=json.dumps(rows))
    for i, t in enumerate(rows,1):
        if t["toll"]!="0" or t["parking"]!="0":
            data[f"receipt_{i}"] = photo()
    data.update(extra)
    return data


def send(client,link,data=None):
    return client.post(link,data=data or form(),headers={"X-Fees-CSRF":token(client)})


def portal(admin):
    return re.search(r'href="http://localhost(/public/frais-a3p/[^"]+)"', admin.get(BASE).text)[1]


def choices(public, link):
    page = public.get(link)
    assert page.status_code == 200 and 'name="period"' in page.text
    return re.findall(r'<option value="([^"]+)" data-start=', page.text)


def test_anonymous_deposit_is_write_only(env):
    admin, public, space, link, sent = env
    assert public.get(BASE).status_code == 302
    assert public.get("/public/frais-a3p/unknown").status_code == 410
    assert public.get(link).status_code == 200
    assert public.post(link,data=form()).status_code == 403
    result = send(public,link,form(rate="0",total="1",status="paid",rib_on_file="",rib=photo()))
    assert result.status_code==200 and result.headers["X-Amount"]=="46,20"
    assert result.mimetype=="application/pdf" and "no-store" in result.headers["Cache-Control"]
    assert "46,20" in PdfReader(BytesIO(result.data)).pages[0].extract_text()
    ref = result.headers["X-Reference"]
    root = BASE+"/fiche/"+ref
    page = public.get(link).text
    for text in (ref,"private@example.test","roster@example.test","Durand","AB123CD","46,20"):
        assert text not in page
    assert len(sent) == 1
    recipient, subject, html = sent[0]
    assert recipient == "aurelie@integraleacademy.com" and "A3P" in subject and ref in subject
    assert "Camille Durand" in html and "46,20" in html and "102&nbsp;km" in html
    assert f'href="https://plateformegestion.onrender.com{root}"' in html
    assert all(value not in html for value in (link, "private@example.test", "AB123CD", "RIB", "/justificatif/"))
    assert "Alerte envoyée à Aurélie" in admin.get(root).text
    for path in [root, root+"/pdf", root+"/justificatif/1", BASE+"/"+space["id"]+"/vierge.pdf"]:
        assert public.get(path).status_code==302
        assert admin.get(path).status_code==200
    assert admin.get(root+"/justificatif/1").mimetype=="image/jpeg"
    assert admin.get(root+"/justificatif/99").status_code==404
    assert "Camille Durand" in admin.get(root).text
    assert "46,20" in admin.get(BASE).text
    # Visiting an admin-only page clears anonymous sessions. Open the public form again.
    assert public.get(link).status_code==200
    assert send(public,link).status_code==409
    assert send(public,link,form([trip(departing="146",returning="222")], plate="ab123cd")).status_code==409
    assert len(sent) == 1


def test_link_access_and_rate_changes(env):
    admin,public,space,link,sent = env
    base = BASE+"/"+space["id"]
    assert admin.post(base+"/inviter",data=dict(email="bad")).status_code==403
    assert admin.post(base+"/inviter",data=dict(email="x@example.test",csrf=token(admin),revision=1)).status_code==303
    assert len(sent)==1 and portal(admin) in sent[0][2] and link not in sent[0][2]
    assert "photos du compteur" not in sent[0][2] and "fermeture" not in sent[0][2]
    first = send(public,link)
    path = BASE+"/fiche/"+first.headers["X-Reference"]
    def configure(action,revision):
        return admin.post(base+"/regler",data=dict(action=action,csrf=token(admin),revision=revision,rate="0.35"))
    assert configure("save",1).status_code==303
    assert "46,20" in admin.get(path).text
    assert send(public,link).status_code==409
    assert send(public,link,form(revision="2",plate="EF-345-GH")).headers["X-Amount"]=="51,30"
    assert configure("close",1).status_code==409
    assert configure("close",2).status_code==303
    assert public.get(link).status_code==410
    assert configure("open",3).status_code==303
    assert public.get(link).status_code==200
    assert configure("rotate",4).status_code==303
    assert public.get(link).status_code==410
    assert admin.get(path).status_code==200


def test_status_sequence_rejection_and_resubmission(env):
    admin,public,_,link,sent = env
    ref = send(public,link).headers["X-Reference"]
    def change(previous,status,**kw):
        return admin.post(BASE+"/fiche/"+ref+"/statut",
                          data=dict(previous=previous,status=status,csrf=token(admin),**kw)).status_code
    assert change("pending","paid")==409
    assert change("pending","rejected")==422
    assert change("pending","rejected",reason="Ticket illisible")==303
    ref = send(public,link).headers["X-Reference"]
    assert change("pending","approved")==422
    assert change("pending","approved",reviewer="Formateur")==303
    assert change("pending","rejected",reason="Concurrent")==409
    assert change("approved","paid")==422
    assert change("approved","paid",paid_on=str(fees.today()))==303
    assert change("paid","pending")==409
    assert len(sent) == 2  # Each accepted deposit, never a status change.
    pdf = admin.get(BASE+"/fiche/"+ref+"/pdf")
    assert "Remboursée" in PdfReader(BytesIO(pdf.data)).pages[0].extract_text()


def test_invalid_inputs_do_not_create_partial_files(env):
    _,public,_,link,sent = env
    for row in [trip(returning="99"),trip(day=str(fees.today()+timedelta(days=1))),
                trip(day=str(fees.today()-timedelta(days=100))),trip(toll="-3"),
                trip(parking="nan"),trip(returning="102.11"), trip(origin="")]:
        assert send(public,link,form([row])).status_code==422
    for key in ("certify","rib_on_file","receipt_1","email","plate"):
        data=form()
        data.pop(key)
        assert send(public,link,data).status_code==422
    assert send(public,link,form(receipt_1=(BytesIO(b"fake"),"not.jpg"))).status_code==422
    assert send(public,link,form(receipt_1=(BytesIO(b"%PDF-1.6 fake %%EOF"),"bad.pdf"))).status_code==422
    assert send(public,link,form([trip(),trip()])).status_code==422
    assert not sent
    with app.app.app_context(), fees.database() as db:
        for table in ("claims","trips","files","claim_alerts"):
            assert db.execute("SELECT * FROM "+table).fetchone() is None


def test_multiple_trips_rounding_and_multipage(env):
    _,public,_,link,_ = env
    rows=[trip(departing=str(i*100),returning=str(i*100+10.5),toll="0",parking="2.15") for i in range(7)]
    receipt = send(public,link,form(rows))
    assert receipt.headers["X-Amount"]=="37,10"
    pages = PdfReader(BytesIO(receipt.data)).pages
    assert len(pages)==2+len(rows)
    assert "Trajet 7" in pages[-1].extract_text()


def test_manual_dates_and_duplicate_session(env):
    admin,_,space,_,_=env
    for data in [dict(sid="other"),dict(start="bad",end="bad"),dict(sid="sid",rate="-2")]:
        assert admin.post(BASE+"/creer",data={"csrf":token(admin),"rate":"0,30",**data}).status_code==422
    assert admin.post(BASE+"/creer",data=dict(sid="sid",rate="0.4",csrf=token(admin))).location.endswith(space["id"])
    assert admin.post(BASE+"/creer",data=dict(start=space["start"],end=space["start"],rate="0.3",csrf=token(admin))).status_code==303
    with app.app.app_context(),fees.database() as db:
        assert len(db.execute("SELECT * FROM spaces").fetchall())==2


def test_link_expiry_and_stale_admin(env, monkeypatch):
    admin, public, space, link, _ = env
    assert "Enregistrer la session" in admin.get(BASE+"?sid=missing").text
    with admin.session_transaction() as state:
        state["admin_session_version"] = "expired"
    assert admin.get(BASE).status_code == 302
    after = fees.date.fromisoformat(space["deadline"]) + timedelta(days=1)
    monkeypatch.setattr(fees, "today", lambda: after)
    assert public.get(link).status_code == 410
    assert send(public,link).status_code == 410


def test_manual_form_and_home_card(env):
    admin, public, space, _, _ = env
    assert BASE in admin.get("/").text
    assert "roster@example.test" in admin.get(BASE+"?sid=sid").text
    assert "roster@example.test" not in public.get("/public/frais-a3p/"+space["token"]).text
    blank = admin.get(BASE+"/"+space["id"]+"/vierge.pdf")
    page = PdfReader(BytesIO(blank.data)).pages[0].extract_text()
    assert "Fiche vierge" in page and "0,30" in page and "roster@example.test" not in page


def test_several_receipts_even_without_toll_or_parking(env):
    admin, public, space, link, _ = env
    # A real generated blank sheet acts as the PDF sample.
    sample = admin.get(BASE + "/" + space["id"] + "/vierge.pdf").data
    data = form([trip(toll="0"), trip(departing="202", returning="304")])
    data["receipt_1"] = [photo(), (BytesIO(sample), "ticket.pdf")]
    data["receipt_2"] = [photo(), photo(), photo()]
    result = send(public, link, data)
    assert result.status_code == 200 and result.headers["X-Amount"] == "76,80"
    path = BASE + "/fiche/" + result.headers["X-Reference"]
    page = admin.get(path).text
    assert "Tickets et justificatifs (2)" in page and "Tickets et justificatifs (3)" in page
    assert "Justificatif 2 · PDF" in page and "Justificatif 3 · JPG" in page
    assert admin.get(path + "/justificatif/2").data == sample
    assert public.get(path + "/justificatif/2").status_code == 302
    pages = PdfReader(BytesIO(admin.get(path+"/pdf").data)).pages
    assert len(pages) == 6 and "Trajet 2" in pages[3].extract_text()
    assert "Justificatif 3" in pages[5].extract_text()


def test_receipt_limits_and_validation(env):
    _, public, _, link, _ = env
    invalid = form([trip(toll="0")], receipt_1=(BytesIO(b"invalid"), "faux.pdf"))
    assert send(public, link, invalid).status_code == 422
    assert send(public, link, form(receipt_1=[photo() for _ in range(11)])).status_code == 422
    assert send(public, link, form(receipt_1=[photo() for _ in range(10)])).status_code == 200


def test_permanent_link_old_link_expiry_manual_closure_and_privacy(env, monkeypatch):
    admin, public, space, legacy, sent = env
    link = portal(admin)
    assert link != legacy and link in admin.get(BASE + "?space=" + space["id"]).text
    page = public.get(link).text
    for private in (space["token"], space["id"], "Secret", "roster@example.test", 'data-file="start"', "Photo du compteur"):
        assert private not in page
    assert "Photo du compteur" not in public.get(legacy).text
    assert admin.post(BASE + "/inviter", data=dict(email="demo@example.test", csrf=token(admin))).status_code == 303
    assert len(sent) == 1 and link in sent[0][2]
    selected, = choices(public, link)
    assert send(public, link, form()).status_code == 409
    assert send(public, link, form(period="invented")).status_code == 409
    future = fees.date.fromisoformat(space["deadline"]) + timedelta(days=365)
    monkeypatch.setattr(fees, "today", lambda: future)
    assert public.get(legacy).status_code == 410
    assert portal(admin) == link and choices(public, link) == [selected]
    data = form([trip(day=space["end"], toll="0")], period=selected, rate="4.99")
    result = send(public, link, data)
    assert result.headers["X-Amount"] == "30,60"
    assert len(PdfReader(BytesIO(result.data)).pages) == 1
    assert result.headers["X-Reference"] not in public.get(link).text
    configure = BASE + "/" + space["id"] + "/regler"
    assert admin.post(configure, data=dict(action="close", revision=1, csrf=token(admin))).status_code == 303
    assert choices(public, link) == []
    assert send(public, link, form(period=selected)).status_code == 409
    assert admin.post(configure, data=dict(action="open", revision=2, csrf=token(admin))).status_code == 303
    assert len(choices(public, link)) == 1 and portal(admin) == link


def test_catalogue_auto_creation_manual_sessions_and_updated_rate(env, monkeypatch):
    admin, public, space, _, _ = env
    old_start = fees.today() - timedelta(days=60)
    old_end = old_start + timedelta(days=15)
    sessions, sender = app.app.extensions["fees_services"]
    roster = sessions()
    for name in ("other-A3P", "archived-A3P", "cancelled-A3P"):
        roster["sessions"].append(dict(id=name, formation="A3P", date_debut=str(old_start),
            date_fin=str(old_end), archived=name.startswith("archived"), cancelled=name.startswith("cancelled")))
    monkeypatch.setitem(app.app.extensions, "fees_services", (lambda: roster, sender))
    link = portal(admin)
    recent, older = choices(public, link)
    assert send(public, link, form(period=older)).status_code == 422
    with app.app.app_context(), fees.database() as db:
        assert db.execute("SELECT COUNT(*) AS n FROM spaces").fetchone()["n"] == 1
    for plate in ("ABCDE", "FGHIJ"):
        res = send(public, link, form([trip(day=str(old_end))], period=older, plate=plate))
        assert res.status_code == 200 and res.headers["X-Amount"] == "46,20"
    with app.app.app_context(), fees.database() as db:
        assert db.execute("SELECT COUNT(*) AS n FROM spaces WHERE sid='other-A3P'").fetchone()["n"] == 1
        assert db.execute("SELECT COUNT(*) AS n FROM claims c JOIN spaces s ON s.id=c.space WHERE s.sid='other-A3P'").fetchone()["n"] == 2
    assert admin.post(BASE + "/" + space["id"] + "/regler", data=dict(
        action="save", rate="0,40", revision=1, csrf=token(admin))).status_code == 303
    assert send(public, link, form(period=recent)).status_code == 409
    updated, same = choices(public, link)
    assert same == older and updated != recent
    assert send(public, link, form(period=updated, rate="6")).headers["X-Amount"] == "56,40"
    assert admin.post(BASE + "/creer", data=dict(start=space["start"], end=space["start"],
                     rate="0,25", csrf=token(admin))).status_code == 303
    manual, = set(choices(public, link)) - {updated, older}
    assert send(public, link, form([trip(day=space["start"])], period=manual)).headers["X-Amount"] == "41,10"


def test_v1_migration_existing_photos_and_multi_page_receipts(env):
    admin, public, space, old, _ = env
    buf = BytesIO()
    c = Canvas(buf)
    for n in (1, 2):
        c.drawString(50, 500, "Ticket " + str(n))
        c.showPage()
    c.save()
    sample = buf.getvalue()
    data = form(receipt_1=[photo(), (BytesIO(sample), "peages.pdf")], rib_on_file="", rib=photo())
    result = send(public, old, data)
    ref = result.headers["X-Reference"]
    root = BASE + "/fiche/" + ref
    with app.app.app_context(), fees.database(True) as db:
        for kind in ("start", "end"):
            db.execute("INSERT INTO files(claim,position,kind,mime,payload) VALUES(?,1,?,'image/jpeg',?)",
                       (ref, kind, b"legacy"))
        db.execute("DROP TABLE portal")
        db.execute("PRAGMA user_version=1")
    assert portal(admin) == portal(admin)
    detail = admin.get(root).text
    assert 'target="_blank" rel="noopener noreferrer"' in detail
    assert "justificatif/4" not in detail
    for number, mime in enumerate(("image/jpeg", "image/jpeg", "application/pdf"), 1):
        path = root + "/justificatif/" + str(number)
        inline = admin.get(path)
        assert inline.mimetype == mime and inline.headers["Content-Disposition"].startswith("inline")
        assert "no-store" in inline.headers["Cache-Control"]
        assert admin.get(path + "?download=1").headers["Content-Disposition"].startswith("attachment")
        assert public.get(path).status_code == 302
    assert admin.get(root + "/justificatif/4").status_code == 404
    assert admin.get(root + "/pdf?preview=1").headers["Content-Disposition"].startswith("inline")
    for pdf in (result, admin.get(root + "/pdf")):
        pages = PdfReader(BytesIO(pdf.data)).pages
        assert len(pages) == 4  # summary + JPEG + both pages of the PDF, no RIB or odometer
        assert "dans le cadre des missions A3P" in pages[0].extract_text()
        assert "Justificatif 2" in pages[-1].extract_text() and "Page 2 / 2" in pages[-1].extract_text()
        assert all(len(p.images) == 1 for p in pages[1:])
    blank = admin.get(BASE + "/" + space["id"] + "/vierge.pdf")
    text = PdfReader(BytesIO(blank.data)).pages[0].extract_text()
    assert "dans le cadre des missions A3P" in text and "photos des compteurs" not in text


def test_payment_effective_date_correction_and_history(env):
    admin, public, _, link, sent = env
    today = fees.today()
    original = str(today - timedelta(days=2))
    result = send(public, link, form([trip(day=original)]))
    ref = result.headers["X-Reference"]
    root = BASE + "/fiche/" + ref
    def mark(date, **options):
        data = dict(previous="pending", status="approve_paid", reviewer="A. Test", csrf=token(admin),
                    paid_on=date, payment_ref="VIR-001")
        return admin.post(root + "/statut", data={**data, **options}).status_code
    assert "Déjà remboursée" in admin.get(root).text
    assert mark(str(today + timedelta(days=1))) == 422
    assert mark(str(today - timedelta(days=3))) == 422
    assert mark(original, reviewer="") == 422
    assert mark(original, csrf="") == 403
    assert mark(original) == 303 and mark(original) == 409
    page = admin.get(root).text
    assert "VIR-001" in page and "A. Test" in page and "Remboursée le " + fees.frday(original) in page
    pdf = PdfReader(BytesIO(admin.get(root + "/pdf").data)).pages[0].extract_text()
    assert "Remboursée le " + fees.frday(original) in pdf and "VIR-001" not in pdf
    assert "le " + fees.frday(original) in admin.get(BASE).text
    event_id = re.search('name="event_id" value="([0-9]+)"', page)[1]
    correction = dict(previous="paid", status="correct_paid", event_id=event_id, payment_ref="VIR-002")
    assert mark(str(today), **correction) == 303 and mark(str(today), **correction) == 409
    page = admin.get(root).text
    assert "VIR-001" in page and "VIR-002" in page and "Remboursée le " + fees.frday(str(today)) in page
    assert len(sent) == 1


def test_portal_alert_per_claim_across_workers(env, monkeypatch):
    admin, public, _, _, sent = env
    link = portal(admin)
    selected, = choices(public, link)
    wake = threading.Event()
    monkeypatch.setitem(app.app.extensions, "fees_alert_wake", wake)
    result = send(public, link, form([trip(), trip(departing="202", returning="250")],
                  period=selected, lastname="<b>Exemple</b>", recipient="other@example.test"))
    assert result.status_code == 200 and wake.is_set() and not sent
    ref = result.headers["X-Reference"]
    def drain():
        with app.app.app_context():
            return fees.deliver_alert()
    with ThreadPoolExecutor(2) as workers:
        jobs = [workers.submit(drain) for _ in range(2)]
        assert sorted(job.result() for job in jobs) == [False, True]
    assert len(sent) == 1 and not drain()
    recipient, subject, html = sent[0]
    assert recipient == "aurelie@integraleacademy.com" and ref in subject and ref in html
    assert "150&nbsp;km" in html and "76,20" in html and "&lt;b&gt;Exemple&lt;/b&gt;" in html
    assert "other@example.test" not in html and "Exemple" not in subject
    assert "Alerte envoyée à Aurélie" in admin.get(BASE + "/fiche/" + ref).text


@pytest.mark.parametrize("raised", [False, True])
def test_failed_mail_preserves_receipt_and_retries_only_once_ready(env, monkeypatch, raised):
    admin, public, _, link, sent = env
    roster, success = app.app.extensions["fees_services"]
    def outage(*args):
        # A separate connection must already see the committed trip and its files.
        with fees.database() as db:
            assert db.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"] == 1
        sent.append(args)
        if raised:
            raise TimeoutError()
        return False, "offline"
    monkeypatch.setitem(app.app.extensions, "fees_services", (roster, outage))
    result = send(public, link)
    assert result.status_code == 200 and result.mimetype == "application/pdf" and len(sent) == 1
    ref = result.headers["X-Reference"]
    path = BASE + "/fiche/" + ref
    assert "Nouvelle tentative automatique" in admin.get(path).text
    assert send(public, link).status_code == 409 and len(sent) == 1
    monkeypatch.setitem(app.app.extensions, "fees_services", (roster, success))
    with app.app.app_context():
        assert not fees.deliver_alert()
        with fees.database(True) as db:
            db.execute("UPDATE claim_alerts SET due=0 WHERE claim=?", (ref,))
        assert fees.deliver_alert() and not fees.deliver_alert()
    assert len(sent) == 2 and sent[0] == sent[1]
    assert "Alerte envoyée à Aurélie" in admin.get(path).text


def test_alert_migration_does_not_notify_for_existing_claims(env):
    admin, public, _, link, sent = env
    old_portal = portal(admin)
    ref = send(public, link).headers["X-Reference"]
    with app.app.app_context(), fees.database(True) as db:
        db.execute("DROP TABLE claim_alerts")
        db.execute("PRAGMA user_version=2")
    sent.clear()
    with app.app.app_context():
        assert not fees.deliver_alert()
    assert portal(admin) == old_portal
    detail = admin.get(BASE + "/fiche/" + ref)
    assert detail.status_code == 200 and "Alerte envoyée" not in detail.text and not sent
