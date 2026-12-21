from datetime import timedelta
from io import BytesIO
import json

import pytest
from PIL import Image
from pypdf import PdfReader

import app
from services import a3p_fees as fees

BASE = fees.BASE


def photo():
    buf = BytesIO()
    Image.new("RGB", (36, 36), "green").save(buf, "PNG")
    buf.seek(0)
    return buf, "compteur.png"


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
    assert admin.post(BASE+"/creer",data=dict(sid="sid",rate="0,30",csrf=token(admin))).status_code == 303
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
        data[f"start_{i}"] = photo()
        data[f"end_{i}"] = photo()
        if t["toll"]!="0" or t["parking"]!="0":
            data[f"receipt_{i}"] = photo()
    data.update(extra)
    return data


def send(client,link,data=None):
    return client.post(link,data=data or form(),headers={"X-Fees-CSRF":token(client)})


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
    assert not sent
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


def test_link_access_and_rate_changes(env):
    admin,public,space,link,sent = env
    base = BASE+"/"+space["id"]
    assert admin.post(base+"/inviter",data=dict(email="bad")).status_code==403
    assert admin.post(base+"/inviter",data=dict(email="x@example.test",csrf=token(admin),revision=1)).status_code==303
    assert len(sent)==1 and link in sent[0][2]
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
    assert change("approved","paid")==303
    assert change("paid","pending")==409
    assert not sent
    pdf = admin.get(BASE+"/fiche/"+ref+"/pdf")
    assert "Remboursée" in PdfReader(BytesIO(pdf.data)).pages[0].extract_text()


def test_invalid_inputs_do_not_create_partial_files(env):
    _,public,_,link,_ = env
    for row in [trip(returning="99"),trip(day=str(fees.today()+timedelta(days=1))),
                trip(day=str(fees.today()-timedelta(days=100))),trip(toll="-3"),
                trip(parking="nan"),trip(returning="102.11"), trip(origin="")]:
        assert send(public,link,form([row])).status_code==422
    for key in ("certify","rib_on_file","start_1","end_1","receipt_1","email","plate"):
        data=form()
        data.pop(key)
        assert send(public,link,data).status_code==422
    assert send(public,link,form(start_1=(BytesIO(b"fake"),"not.jpg"))).status_code==422
    assert send(public,link,form([trip(),trip()])).status_code==422
    with app.app.app_context(), fees.database() as db:
        for table in ("claims","trips","files"):
            assert db.execute("SELECT * FROM "+table).fetchone() is None


def test_multiple_trips_rounding_and_multipage(env):
    _,public,_,link,_ = env
    rows=[trip(departing=str(i*100),returning=str(i*100+10.5),toll="0",parking="2.15") for i in range(7)]
    receipt = send(public,link,form(rows))
    assert receipt.headers["X-Amount"]=="37,10"
    assert len(PdfReader(BytesIO(receipt.data)).pages)==2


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
    assert "Créer l’espace" in admin.get(BASE+"?sid=missing").text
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
    assert admin.get(path + "/justificatif/4").data == sample
    assert public.get(path + "/justificatif/4").status_code == 302


def test_receipt_limits_and_validation(env):
    _, public, _, link, _ = env
    invalid = form([trip(toll="0")], receipt_1=(BytesIO(b"invalid"), "faux.pdf"))
    assert send(public, link, invalid).status_code == 422
    assert send(public, link, form(receipt_1=[photo() for _ in range(11)])).status_code == 422
    assert send(public, link, form(receipt_1=[photo() for _ in range(10)])).status_code == 200
