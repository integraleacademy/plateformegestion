from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from html import unescape
import re
import time

import pytest
from itsdangerous import TimestampSigner

import app as host
from services import edof_sessions as edof


def local(sid="demo", **kwargs):
    return {**dict(id=sid,formation="SSIAP",ssiap_level="1",date_debut="2099-01-03",date_fin="2099-01-15",
                   date_exam="2099-01-16",catalogue_standard_start="2099-01-05",steps=[],jurys=[]), **kwargs}


def remote(key="a", **kwargs):
    return {**dict(key=key*32,offer="SSIAP1",action="PUGET",ref="S27"+key.upper(),course="SSIAP 1",city="puget",
                   start="2099-01-05",end="2099-01-15",state="active",registration="open"),**kwargs}


def snapshot(*rows):
    return dict(checked=time.time(),version="v1",rows=list(rows),online=True,complete=True,
                history=[dict(operation="check",code="catalogue_ready",message="Catalogue EDOF vérifié.",at=time.time())])


def result(data, planning=None, links=None):
    return edof.compare(edof.slots(host,planning or [local()]),data,links or {},time.time())["items_by_slot"]


def test_separate_pathways_and_exam_end():
    items = result(snapshot(remote(),remote("b",course="SSIAP 1 + SST",start="2099-01-03",end="2099-01-16")))
    assert items["demo.base"]["remote"]["ref"] == "S27A"
    assert items["demo.sst"]["remote"]["ref"] == "S27B"
    assert {item["tone"] for item in items.values()} == {"ok"}
    assert "delete" in items["demo.sst"]["operations"]


@pytest.mark.parametrize("value", ["unknown", "", None, "active", "false", False])
def test_missing_registration_is_never_an_open_session(site, value):
    client, data, _, issued = site
    data["rows"][0]["registration"] = value
    if value is None:
        del data["rows"][0]["registration"]
    row = result(data)["demo.base"]
    assert row["remote"] and row["dates_confirmed"] and row["tone"] == "warn"
    assert row["registration"] == "unknown" and "ouverture à confirmer" in row["status"]
    html = client.get("/sessions/edof").json["html"]
    head = html.split("</template>",1)[0]
    assert "<strong>2</strong> présentes sur EDOF" in head
    assert "<strong>1</strong> avec ouverture à confirmer" in head
    assert "<strong>1</strong> avec inscriptions fermées" in head
    assert "conforme" not in head and "EDOF OK" not in html and not issued


@pytest.mark.parametrize("state", ["validee", "brouillon", "archivee"])
def test_open_flag_cannot_override_an_incompatible_state(state):
    row = result(snapshot(remote(state=state)))["demo.base"]
    assert row["tone"] != "ok" and row["registration"] != "open"


def test_confirmation_of_dates_does_not_depend_on_registration(site):
    client, data, _, issued = site
    data["rows"][0]["registration"] = "closed"
    event = dict(operation="create", code="catalogue_uncertain", automatic=True, at=data["checked"]-60,
                 ref="S27A", sid="demo", start="2099-01-05", end="2099-01-15")
    data["history"].append(event)
    _, view, _ = edof.current_view(host)
    assert edof.dates_seen(view, event) and view["auto_dates_seen"]
    row = view["items_by_slot"]["demo.base"]
    assert row["tone"] == "warn" and not row["automatic"] and not row["models"]
    assert "open" in row["operations"] and not issued


@pytest.mark.parametrize("changes", [dict(city="paris"),dict(course="SSIAP 2"),dict(course="SSIAP 3"),
                                   dict(course="Recyclage SSIAP 1"),dict(course="Remise à niveau SSIAP 1")])
def test_no_cross_assignment(changes):
    row = result(snapshot(remote(**changes)))["demo.base"]
    assert row["tone"]=="bad" and not row["options"] and not row["operations"]


def test_paris_puget_ambiguity_and_aliases():
    planning=[local(formation="DIRIGEANT",dirigeant_location="PARIS",catalogue_aliases=[
        dict(slug="desp-dssp",centre="paris",start="2099-01-05",end="2099-01-15")])]
    paris=remote(course="DIRIGEANT initial",city="paris")
    puget=remote("b",course="DIRIGEANT initial",city="puget")
    rows=result(snapshot(puget,paris),planning)
    assert rows["demo.base"]["status"]=="Écart de dates"
    assert rows["demo.base"]["remote"]==paris
    unknown = {**paris,"city":""}
    assert not result(snapshot(unknown),planning)["demo.base"]["operations"]
    assert result(snapshot(unknown),planning,{"demo.base":unknown["key"]})["demo.base"]["remote"]==unknown


def test_partial_or_stale_cannot_imply_absence_or_approve_writes():
    partial = snapshot(remote())
    partial.update(complete=False)
    assert result(partial)["demo.sst"]["status"]=="À vérifier"
    partial["checked"] -= 3600
    assert not result(partial)["demo.base"]["operations"]
    partial["history"][0]["code"]="catalogue_uncertain"
    assert result(partial)["demo.base"]["status"]=="À revérifier"
    assert not result(partial)["demo.base"]["operations"]


def test_no_automatic_resolution_of_duplicate_or_hidden_target():
    data = snapshot(remote(),remote("b"))
    assert not result(data)["demo.base"]["operations"]
    assert not result(snapshot(remote()),[local(),local("other")])["demo.base"]["operations"]
    assert not result(snapshot(remote()),links={"other.base":"a"*32})["demo.base"]["operations"]
    assert not result(data,planning=[local(archived=True),local("afc",formation="AFC_APS_SSIAP"),local("g",formation="GENERAL")])


@pytest.fixture
def site(monkeypatch,tmp_path):
    # Keep the Flask client's signature clock separate from the simulated planning
    # clock. Moving a test to 10:00 after noon otherwise invalidates its login.
    clock = time.time
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: int(clock()))
    records=[local()]
    data=snapshot(remote(),remote("b",course="SSIAP 1 + SST",start="2099-01-03",registration="closed"))
    issued = []
    monkeypatch.setattr(host,"DATA_DIR",str(tmp_path))
    monkeypatch.setattr(host,"load_sessions",lambda:{"sessions":deepcopy(records)})
    monkeypatch.setattr(edof.session_catalogue, "registered_counts", lambda *args: {})
    monkeypatch.setattr(host,"ADMIN_USER","owner")
    monkeypatch.setenv("SESSION_CATALOG_TOKEN","test-bridge")
    monkeypatch.setitem(host.app.config,"SECRET_KEY","offline-fixture")
    client=host.app.test_client()
    def exchange(ticket=None):
        if not ticket:
            value = deepcopy(data)
            # Existing EDOF-only scenarios assume all their public dates match.
            # An explicit cpf payload, including an empty one, overrides this.
            value.setdefault("cpf", dict(version=data["version"], checked=data["checked"],
                actions=[dict(offer=o, action=a, result="complete", dates=[
                    [r["start"], r["end"]] for r in data["rows"]
                    if (r["offer"], r["action"]) == (o, a)])
                    for o,a in {(r["offer"],r["action"]) for r in data["rows"]}]))
            return value
        issued.append(ticket)
        return {"message":"En attente"}
    monkeypatch.setattr(edof,"exchange",exchange)
    with client.session_transaction() as auth:
        auth.update(admin_logged=True,admin_email="owner",admin_session_version=host.ADMIN_SESSION_VERSION,session_location_csrf="valid")
    return client,data,records,issued


def payload(data,operation,**fields):
    item=result(data)["demo.base"]
    return dict(csrf="valid",operation=operation,slot=item["slot"],revision=item["revision"],key="a"*32,**fields)


def test_render_and_isolation(site):
    client,data,_,_=site
    page=client.get("/sessions?formation=SSIAP&statut=a-venir").get_data(as_text=True)
    assert "Intégrale EDOF" in page and "Synchronisation CNAPS" in page
    assert 'data-ed-card="demo"' in page
    data["rows"][0]["ref"] = '<b onclick="event()">texte</b>'
    resp=client.get("/sessions/edof?formation=SSIAP&statut=a-venir")
    assert resp.status_code==200 and "no-store" in resp.headers["Cache-Control"]
    assert "SSIAP 1 + SST" in resp.json["html"] and "Supprimer sur EDOF" in resp.json["html"]
    assert '<b onclick="event()">' not in resp.json["html"] and "test-bridge" not in resp.json["html"]
    assert 'data-ed-source="demo"' in client.get("/sessions/edof?formation=APS&statut=a-venir").json["html"]
    with client.session_transaction() as auth:
        auth["admin_email"]="other"
    assert client.get("/sessions/edof").status_code == 403
    assert client.post("/sessions/edof",data={"csrf":"valid","operation":"check"}).status_code==403


def test_edof_filters_live_courses_independently_of_planning(site):
    client, data, records, issued = site
    records.extend([local("aps", formation="APS"), local("apr", formation="A3P"),
                    local("desp", formation="DIRIGEANT"),
                    local("now", formation="APS", date_debut="2020-01-01", date_fin="2098-12-01"),
                    local("past", formation="APS", date_debut="2020-01-01", date_fin="2020-01-04")])
    page = client.get("/sessions?formation=SSIAP&statut=a-venir").get_data(as_text=True)
    assert re.findall('data-session-id="([^"]+)"', page) == ["demo"]
    panel = unescape(re.search(r'id="edof"[^>]+data-url="([^"]+)"', page)[1])
    assert panel == "/sessions/edof"
    html = client.get(panel).json["html"]
    assert re.findall('data-ed-course="([^"]*)"', html) == ["", "APS", "A3P", "DESP", "SSIAP 1"]
    assert 'data-ed-sort' in html and html.count('data-ed-family="SSIAP 1"') == 2
    assert 'data-ed-family="DESP"' in html
    assert 'data-ed-toggle' in html and 'cn-stat cn-ok' in html
    assert 'À venir · 5 parcours' in html and 'En cours · 1 parcours' in html
    assert 'Terminées' not in html and 'past.base' not in html and 'data-ed-source="past"' not in html
    # One mapped SSIAP variant has closed registrations. Only one of the five is OK.
    assert '<strong>5</strong> à venir' in html and '<strong>4</strong> à vérifier' in html
    assert html.count('data-ed-tone=') == 6
    for sid in ("aps","apr","desp","demo","now"):
        assert f'data-ed-source="{sid}"' in html
    for query in ("?formation=APS&statut=en-cours","?statut=terminees","?formation=SSIAP&statut=a-venir"):
        legacy = client.get(panel + query).json["html"]
        assert legacy.count('data-ed-tone=') == 6 and 'À venir · 5 parcours' in legacy
    data.update(checked=None, history=[], rows=[])
    cached = client.get(panel).json["html"]
    assert 'Dernier état connu au' in cached and 'En attente du premier contrôle' not in cached
    assert '<strong>1</strong> avec inscriptions fermées' in cached and not issued


def test_no_snapshot_does_not_invent_a_previous_result(site):
    client, data, _, issued = site
    data.update(checked=None, history=[], rows=[], online=False)
    initial = client.get("/sessions/edof").json["html"]
    assert 'Dernier état connu au' not in initial
    header = initial.split("</template>",1)[0]
    assert 'cn-stat cn-ok' not in header and 'à vérifier' not in header and 'En attente du premier contrôle' in header
    assert not issued


def test_finished_courses_do_not_produce_controls_even_if_exam_is_later(site):
    client, data, records, issued = site
    today = edof.datetime.now(edof.PARIS).date()
    records[:] = [local("ended", formation="APS", date_debut="2020-01-01",
                        date_fin=(today - timedelta(days=1)).strftime("%d/%m/%Y")),
                  local("archived", formation="A3P", archived=True)]
    html = client.get("/sessions/edof").json["html"]
    assert "Aucun parcours EDOF à afficher" in html and 'data-ed-course' not in html
    assert 'data-ed-source' not in html and 'data-ed-manage="policy"' in html
    assert 'Prochaine synchronisation' in html and 'Dernière synchronisation' in html
    records[0]["date_fin"] = today.isoformat()
    records.append(local("incomplete", formation="A3P", date_debut="", date_fin=""))
    html = client.get("/sessions/edof").json["html"]
    assert 'En cours · 1 parcours' in html and 'id="edof-ended.base"' in html
    assert 'Planning incomplet · 1 parcours' in html and 'id="edof-incomplete.base"' in html
    assert 'archived.base' not in html and 'data-ed-course="SSIAP 1"' not in html
    assert not issued


def test_catalogue_failure_is_one_incident_not_an_alert_for_every_session(site):
    client, data, _, issued = site
    data["history"][:0] = [
        dict(code="catalogue_unavailable", operation="check", at=time.time(), message="Catalogue indisponible"),
        dict(code="catalogue_uncertain", operation="update", at=time.time(), message="Résultat non confirmé"),
    ]
    html = client.get("/sessions/edof").json["html"]
    head = html.split("</template>",1)[0]
    assert 'Catalogue à relire' not in head and "Une opération reste à confirmer" in html
    assert "<strong>1</strong> avec inscriptions fermées" in head
    assert "EDOF OK" not in html and "Dernier état connu au" in html
    assert 'en attente d’une nouvelle lecture' in html and 'data-ed-confirm="update"' not in html
    assert not issued


@pytest.mark.parametrize("op", ["delete","close","update"])
def test_one_confirmed_intent_only_no_planning_change(site,op):
    client,data,records,issued=site
    original=deepcopy(records)
    form=payload(data,op,reference="S27A",start="2099-03-01",end="2099-03-12")
    assert client.post("/sessions/edof", data={**form,"csrf":""}).status_code==403
    assert client.post("/sessions/edof", data=form).status_code==409
    form["confirmed"]="yes"
    assert client.post("/sessions/edof", data={**form,"key":"b"*32}).status_code==409
    if op=="delete":
        assert client.post("/sessions/edof",data={**form,"reference":"wrong"}).status_code==409
    if op=="update":
        assert client.post("/sessions/edof",data={**form,"end":"2099-02-28"}).status_code==409
    assert issued==[]
    assert client.post("/sessions/edof",data=form).status_code==200
    assert len(issued)==1
    api=host.app.test_client()
    body={"ticket":issued[0]}
    assert api.post(edof.CLAIM,json=body).status_code==401
    headers={"Authorization":"Bearer test-bridge"}
    accepted=api.post(edof.CLAIM,json=body,headers=headers)
    assert accepted.status_code==200
    assert accepted.json["operation"]==op and accepted.json["sid"]=="demo" and "csrf" not in accepted.json
    assert api.post(edof.CLAIM,json=body,headers=headers).status_code==403
    assert records==original


def test_freshness_and_manual_link(site):
    client,data,records,issued=site
    form=payload(data,"close",confirmed="yes")
    records[0]["date_fin"]="2099-01-14"
    assert client.post("/sessions/edof",data=form).status_code==409
    records[0]["date_fin"]="2099-01-15"
    data["rows"][0]["start"]="2099-01-06"
    assert client.post("/sessions/edof",data=payload(data,"link")).status_code==200
    page=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "Écart de dates" in page and "Retirer le lien" in page
    assert client.post("/sessions/edof",data=payload(data,"unlink")).status_code==200
    assert issued==[]


def test_partial_summary_excludes_undated_references_from_actions(site):
    client, data, _, issued = site
    data["complete"] = False
    data["history"][0]["code"] = "catalogue_partial"
    data["rows"].append(remote("d", ref="COURSE<2099>", start="", end=""))
    html = client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "2 fiches datées et 1 référence sans dates exploitables" in html
    assert "La session peut néanmoins figurer sur EDOF" in html
    assert html.count("COURSE&lt;2099&gt;")==1 and "COURSE<2099>" not in html
    assert not any(row["key"]=="d"*32 for item in result(data).values() for row in item["options"])
    data["history"][0]["code"] = "catalogue_unavailable"
    html = client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "sans dates exploitables" not in html and "COURSE" not in html and not issued


def test_catalogue_refresh_keeps_last_results_but_no_write_access(site):
    client, data, _, _ = site
    for code in ("queued","running","catalogue_unavailable"):
        data["history"].insert(0,dict(code=code,operation="check",at=time.time(),message="Lecture en cours"))
        card = result(data)["demo.base"]
        assert card["tone"]=="ok" and not card["operations"]
        html = client.get("/sessions/edof?statut=a-venir").json["html"]
        assert 'cn-stat cn-ok' in html and "Contrôle en cours</span>" not in html
        assert 'Résultats du dernier contrôle affichés' in html
        assert re.search(r'data-ed-direct="delete"\s+disabled',html)
        assert 'data-ed-confirm="delete"' not in html
    data["history"].insert(0,dict(code="catalogue_uncertain",operation="delete"))
    assert result(data)["demo.base"]["tone"]!="ok"
    data["history"].pop(0)
    data["checked"]-=86401
    assert result(data)["demo.base"]["tone"]!="ok"


def test_direct_controls_only_in_table_and_one_link_per_session(site):
    client,data,_,issued=site
    data["rows"][0].update(state="",registration="")
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "Statut non précisé" not in html
    card = html.split('<template data-ed-source="demo">')[1].split('</template>')[0]
    assert card.count('<a ') == 1 and '<button' not in card and '<section' not in card
    assert 'href="#edof-demo.sst"' in card and '>EDOF À VÉRIFIER</a>' in card
    for slot in ("demo.base","demo.sst"):
        assert html.count(f'data-ed-check data-ed-slot="{slot}"') == 1
        for op in ("update","delete"):
            assert html.count(f'data-ed-manage="{slot}" data-ed-direct="{op}"') == 1
    data["rows"][0]["start"]="2099-01-08"
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert 'data-ed-manage="demo.base" data-ed-direct="delete"' not in html
    assert 'data-ed-manage="demo.base" data-ed-direct="link"' in html
    assert not issued


def test_closed_registration_visible_on_session_card_only_when_all_followed_paths_closed(site, monkeypatch):
    client, data, records, issued = site
    def card():
        html = client.get("/sessions/edof").json["html"]
        return html.split('<template data-ed-source="demo">')[1].split('</template>')[0]

    assert '>EDOF À VÉRIFIER</a>' in card()
    data["rows"][0].update(state="validee",registration="closed")
    data.update(checked=time.time(), version="v2")
    assert '>EDOF · INSCRIPTIONS FERMÉES</a>' in card()
    records[0].update(catalogue_standard_start="",date_debut="2099-01-05")
    badge = card()
    assert 'href="#edof-demo.base"' in badge and 'cn-badge cn-bad' in badge
    html = client.get("/sessions/edof").json["html"]
    assert 'cn-badge cn-bad">Présente · inscriptions fermées' in html
    assert 'EDOF · INSCRIPTIONS FERMÉES' in html and 'INTROUVABLE' not in html
    monkeypatch.setattr(time, "time", lambda: data["checked"] + 86401)
    assert '>EDOF · INSCRIPTIONS FERMÉES · ' in card() and not issued


def test_edof_badge_requires_all_pathways_to_be_confirmed(site):
    client, data, _, issued = site

    def card():
        html = client.get("/sessions/edof").json["html"]
        return html.split('<template data-ed-source="demo">')[1].split('</template>')[0]

    data["rows"][1]["registration"] = "open"
    confirmed = card()
    assert 'cn-badge cn-ok' in confirmed and confirmed.count('>EDOF OK</a>') == 1
    data["history"].insert(0, dict(operation="check", code="running", at=time.time()))
    assert '>EDOF EN COURS</a>' in card()
    data["history"].pop(0)
    data["checked"] -= 86401
    stale = card()
    assert '>EDOF · CONFORME · ' in stale and 'cn-warn' in stale and 'EDOF OK' not in stale
    data["checked"] = time.time()
    data["rows"].pop(0)
    missing = card()
    assert 'href="#edof-demo.base"' in missing and 'cn-badge cn-bad' in missing
    assert 'EDOF OK' not in missing and not issued


@pytest.mark.parametrize("excluded,kept", [("sst", "base"), ("base", "sst")])
def test_edof_badge_and_totals_only_use_checked_pathways(site, excluded, kept):
    client, data, _, issued = site
    data["rows"][1]["registration"] = "open"
    row = edof.current_view(host)[1]["items_by_slot"]["demo." + excluded]
    fields = dict(slot=row["slot"], revision=row["revision"], csrf="valid", confirmed="yes")
    assert client.post("/sessions/edof", data=dict(fields, operation="exclude")).status_code == 200
    html = client.get("/sessions/edof").json["html"]
    assert f'href="#edof-demo.{kept}" data-ed-show' in html and '>EDOF OK</a>' in html
    assert 'EDOF PARTIEL' not in html and 'À venir · 1 parcours' in html
    assert html.count('<strong>1</strong> à venir') == 2  # Overall and SSIAP 1
    assert html.count('<strong>1</strong> conforme') == 2
    assert 'cn-stat cn-excluded' not in html and 'Parcours hors contrôle ·' not in html
    upcoming, outside = html.split('<tbody data-ed-period="Parcours hors contrôle" data-ed-excluded>')
    assert f'id="edof-demo.{kept}"' in upcoming and f'id="edof-demo.{excluded}"' in outside
    assert 'Réintégrer au contrôle' in outside
    assert client.post("/sessions/edof", data=dict(fields, operation="include")).status_code == 200
    restored = client.get("/sessions/edof").json["html"]
    assert restored.count('<strong>2</strong> à venir') == 2 and 'À venir · 2 parcours' in restored
    assert 'data-ed-excluded' not in restored and not issued


def test_exclusions_leave_only_checked_periods_and_families(site):
    client, _, records, issued = site
    records.extend([local("aps", formation="APS"),
                    local("current", formation="APS", date_debut="2020-01-01"),
                    local("missing", formation="APS", date_debut="")])
    with closing(edof.connect(host)) as db, db:
        for slot in ("demo.sst", "demo.base", "current.base", "missing.base"):
            edof.edof_daily.set_excluded(db, slot, True)
    html = client.get("/sessions/edof").json["html"]
    main = html.split('</template>', 1)[0]
    assert '<strong>1</strong> à venir' in main and '<strong>1</strong> à vérifier' in main
    family = html.split('<template data-ed-head="SSIAP 1">')[1].split('</template>', 1)[0]
    assert '<strong>0</strong> à venir' in family and 'à vérifier' not in family
    assert 'data-ed-period="En cours"' not in html and 'data-ed-period="Planning incomplet"' not in html
    assert html.count('data-ed-tone="excluded"') == 4 and '>EDOF EXCLU</a>' in html
    assert 'Tous les parcours contrôlés sont conformes.' not in html and not issued

    with closing(edof.connect(host)) as db, db:
        edof.edof_daily.set_excluded(db, "aps.base", True)
    html = client.get("/sessions/edof").json["html"]
    assert '<strong>0</strong> à venir' in html.split('</template>', 1)[0]
    assert 'data-ed-period="À venir"' not in html and 'data-ed-excluded' in html
    assert 'Tous les parcours contrôlés sont conformes.' not in html and not issued


def test_family_summary_keeps_local_distribution_separate_from_edof(site):
    client,data,records,issued=site
    records[0]["catalogue_gestion_only"]=True
    data.update(complete=False)
    data["history"][0]["code"]="catalogue_partial"
    data["rows"].pop()
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert 'href="#edof-demo.sst" data-ed-show' in html and 'id="edof-demo.sst"' in html
    assert '<strong>1</strong> non confirmé' in html and '<strong>1</strong> conforme' in html
    assert "Gestion Stagiaires uniquement" in html and "Présente sur EDOF" in html
    assert "Présence non confirmée sur ce relevé" in html and "Non trouvée" not in html
    data["checked"]-=1805
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "pour actualiser les résultats" in html and 'data-ed-confirm="delete"' not in html
    assert not issued


def _run_daily(site):
    client,data,records,issued=site
    now=edof.datetime.now(edof.PARIS).replace(hour=10)
    edof.edof_daily.scan(host,edof,now)


def _paris(site):
    client,data,records,issued=site
    common=dict(formation="DIRIGEANT",dirigeant_location="PARIS",catalogue_standard_start="")
    records[:]=[local("desp1",**common),local("desp2",**common,date_debut="2099-09-06",
                                           date_fin="2099-10-21",date_exam="2099-10-22")]
    data["rows"]=[remote(course="DIRIGEANT initial",offer="DESP",action="PARIS",
                         city="paris",start="2099-01-03")]
    data.update(create_supported=True,daily_check=deepcopy(data["history"][0]))
    return dict(csrf="valid",operation="policy",previous="check",policy="sync",confirmed="yes")


def _claim(ticket):
    return host.app.test_client().post(edof.CLAIM,json={"ticket":ticket},headers={"Authorization":"Bearer test-bridge"})


def _march_retry(site, monkeypatch, *, both=False, legacy=False):
    client, data, records, issued = site
    records.append(local("march",date_debut="2099-03-16",catalogue_standard_start="2099-03-18",
                         date_fin="2099-04-01",date_exam="2099-04-02"))
    if not both:
        data["rows"].append(remote("m",start="2099-03-18",end="2099-04-01",ref="MARCH"))
    now = edof.datetime.now(edof.PARIS).replace(hour=10,minute=0,second=0,microsecond=0)
    stamp = now.timestamp()
    monkeypatch.setattr(time,"time",lambda:stamp)
    data.update(checked=stamp,create_supported=True,daily_check=dict(operation="check",at=stamp))
    data["history"][0]["at"] = stamp
    with edof.connect(host) as db:
        edof.edof_daily.set_mode(db,"sync","check")

    def scan(seconds, *, result=None):
        nonlocal stamp
        stamp = now.timestamp()+seconds
        if result:
            data.update(checked=stamp,complete=result!="catalogue_partial",version=str(seconds))
            data["history"].insert(0,dict(operation="check",code=result,at=stamp,message="Contrôle"))
        edof.edof_daily.scan(host,edof,now+timedelta(seconds=seconds))
        assert len(issued) <= 1
        if issued:
            return _claim(issued.pop()).json

    def failure(intent, seconds, **fields):
        event = dict(operation="create",code="catalogue_blocked",at=now.timestamp()+seconds,requested=stamp,
                     automatic=True,sid=intent["sid"],model_key=intent["key"],ref=intent["reference"],
                     start=intent["start"], end=intent["end"],message="Formulaire de duplication indisponible.")
        event.update(fields)
        data["history"].insert(0,event)

    first = scan(0)
    assert first["reference"]=="SSIAP1SSTPUGET20990316"
    failure(first,20)
    if legacy:
        # A previous release marked the receipt unsent and released its hold before deployment.
        with edof.connect(host) as db:
            db.execute("UPDATE edof_auto_requests SET fingerprint='unsent:'||day||':'||fingerprint")
            db.execute("DELETE FROM edof_create_holds")
    return scan, failure, first


@pytest.mark.parametrize("legacy",[True,False])
def test_ssiap_continues_other_variant_then_reclaims_only_unsent_slot(site,monkeypatch,legacy):
    client, data, records, issued = site
    scan, fail, first = _march_retry(site,monkeypatch,both=True,legacy=legacy)
    assert scan(40) is None
    assert scan(60)=={"operation":"check"}
    assert scan(62) is None
    base = scan(95,result="catalogue_ready")
    assert base["reference"]=="SSIAP1PUGET20990318" and base["key"]=="a"*32
    assert base["sid"]==first["sid"] and base["end"]==first["end"]
    data["rows"].append(remote("m",ref=base["reference"],start=base["start"],end=base["end"]))
    data["history"].insert(0,dict(operation="create",sid=base["sid"],ref=base["reference"],
        at=time.time(),code="catalogue_confirmed",automatic=True,start=base["start"],end=base["end"]))
    assert scan(319) is None
    html = client.get("/sessions/edof").json["html"]
    assert "Nouvelle tentative 1/3" in html and "Formulaire de duplication indisponible" in html
    retry = scan(320)
    assert retry == dict(first,version="95")
    assert scan(322) is None
    # A missing receipt is not a preflight failure, even if a later read does not find it.
    assert scan(950,result="catalogue_ready") is None
    with edof.connect(host) as db:
        assert db.execute("SELECT slot FROM edof_create_holds").fetchall()==[("march.sst",)]


@pytest.mark.parametrize("found", [False, True])
def test_confirmed_creation_with_partial_catalogue_rechecks_before_other_variant(site,monkeypatch,found):
    client, data, _, _ = site
    scan, fail, first = _march_retry(site,monkeypatch,legacy=True,both=True)
    assert scan(6600)=={"operation":"check"}
    base = scan(6700,result="catalogue_ready")
    assert base["reference"]=="SSIAP1PUGET20990318"
    sst = data["rows"].pop(1)
    data["rows"].append(remote("m",ref=base["reference"],start=base["start"],end=base["end"]))
    data.update(complete=False,checked=time.time()+99)
    data["history"].insert(0,dict(operation="create",code="catalogue_confirmed",automatic=True,
        sid=base["sid"],ref=base["reference"],start=base["start"],end=base["end"],at=time.time()+100))
    assert scan(6820) is None
    html = client.get("/sessions/edof").json["html"]
    assert "Création confirmée sur EDOF" in html and "avant de poursuivre les autres sessions" in html
    assert scan(6840)=={"operation":"check"}
    assert scan(6940,result="catalogue_partial") is None
    assert scan(7000) is None
    assert scan(7141)=={"operation":"check"}
    data["rows"].append(sst)
    if found:
        data["rows"].append(dict(sst,key="z"*32,ref="MARS-SST",start=first["start"],end=first["end"]))
    assert scan(7240,result="catalogue_ready")== (None if found else dict(first,version="7240"))
    assert scan(7300) is None


def test_three_bounded_delays_and_no_counter_reset_after_restart(site,monkeypatch):
    client, data, records, issued = site
    scan, fail, first = _march_retry(site,monkeypatch)
    failed = 20
    for delay in (300,900,1800):
        assert scan(failed+33)=={"operation":"check"}
        assert scan(failed+90,result="catalogue_ready") is None
        assert scan(failed+delay-1) is None
        intent = scan(failed+delay)
        assert intent["reference"]==first["reference"]
        failed += delay+45
        fail(intent,failed)
    assert scan(failed+35)=={"operation":"check"}
    assert scan(failed+80,result="catalogue_ready") is None
    assert scan(failed+4000,result="catalogue_ready") is None
    assert "Trois nouvelles tentatives sans envoi" in client.get("/sessions/edof").json["html"]
    with edof.connect(host) as db:
        assert db.execute("SELECT failures FROM edof_create_retries").fetchall()==[(4,)]
        assert db.execute("SELECT COUNT(*) FROM edof_auto_requests").fetchone()[0]==1


@pytest.mark.parametrize("reason",["manual","uncertain","found","changed","excluded","offline",
                                   "partial","other_model","duplicate_ref","mode","new_day","stale_receipt"])
def test_no_retry_without_same_approval_complete_read_and_safe_receipt(site,monkeypatch,reason):
    client, data, records, issued = site
    scan, fail, first = _march_retry(site,monkeypatch)
    if reason=="manual":
        data["history"][0]["automatic"]=False
    if reason=="uncertain":
        data["history"][0]["code"]="catalogue_uncertain"
    if reason=="stale_receipt":
        data["history"][0]["requested"]-=180
    assert scan(25) is None
    if reason=="found":
        data["rows"].append(dict(data["rows"][1],key="w"*32,ref="MANUAL",
                                 start=first["start"],end=first["end"]))
    if reason=="duplicate_ref":
        data["rows"].append(remote("q",course="APS",ref=first["reference"].lower()))
    if reason=="other_model":
        data["rows"][1].update(key="t"*32,ref="OTHER")
    if reason=="changed":
        records[1]["date_fin"]="2099-03-31"
    if reason=="offline":
        data["online"]=False
    if reason in ("excluded","mode"):
        with edof.connect(host) as db:
            if reason=="excluded":
                edof.edof_daily.set_excluded(db,"march.sst",True)
            else:
                edof.edof_daily.set_mode(db,"dates","sync")
    result = scan(86400 if reason=="new_day" else 400,
                  result="catalogue_partial" if reason=="partial" else "catalogue_ready")
    assert result in (None,{"operation":"check"})
    assert not issued


def test_uncertain_retry_never_reuses_previous_preflight_receipt(site,monkeypatch):
    client, data, records, issued = site
    scan, fail, first = _march_retry(site,monkeypatch)
    assert scan(60)=={"operation":"check"}
    attempt = scan(400,result="catalogue_ready")
    fail(attempt,420,code="catalogue_uncertain")
    assert scan(462)=={"operation":"check"}
    assert scan(1600,result="catalogue_ready") is None
    assert scan(2800,result="catalogue_ready") is None
    with edof.connect(host) as db:
        assert db.execute("SELECT COUNT(*) FROM edof_create_holds").fetchone()[0]==1


def test_legacy_unsent_after_a_completed_unrelated_catchup(site,monkeypatch):
    client, data, records, issued = site
    scan, fail, first = _march_retry(site,monkeypatch,legacy=True,both=True)
    with edof.connect(host) as db:
        day = edof.datetime.fromtimestamp(time.time(),edof.PARIS).date().isoformat()
        db.execute("""INSERT INTO edof_recovery(day,requested,plan,completed)
            VALUES(?,?,'{"prior.base":{}}','{"prior.base":"reserved"}')""",(day,time.time()-7200))
    assert scan(6600)=={"operation":"check"}
    # A partial read must not permit either creation.
    assert scan(6680,result="catalogue_partial") is None
    assert scan(6901)=={"operation":"check"}
    base = scan(7000,result="catalogue_ready")
    assert base["reference"]=="SSIAP1PUGET20990318"
    data["rows"].append(remote("m",ref=base["reference"],start=base["start"],end=base["end"]))
    data["history"].insert(0,dict(operation="create",code="catalogue_confirmed",automatic=True,
        sid=base["sid"],ref=base["reference"],start=base["start"],end=base["end"],at=time.time()))
    assert scan(7150)==dict(first,version="7000")


@pytest.mark.parametrize("reason",["closed","priority","stale","refused","absent_receipt"])
def test_retry_windows_and_proof_before_releasing_hold(site,monkeypatch,reason):
    client,data,records,issued=site
    scan,fail,first=_march_retry(site,monkeypatch)
    if reason in ("refused","absent_receipt"):
        data["history"][0].update(code="catalogue_unavailable",unsent=reason=="refused")
        assert scan(60)==({"operation":"check"} if reason=="refused" else None)
        result=scan(400,result="catalogue_ready")
        assert result==(dict(first,version="400") if reason=="refused" else None)
        return
    assert scan(60)=={"operation":"check"}
    assert scan(90,result="catalogue_ready") is None
    if reason=="stale":
        assert scan(2000)=={"operation":"check"}
        assert scan(2090,result="catalogue_ready")==dict(first,version="2090")
    elif reason=="closed":
        assert scan(9*3600,result="catalogue_ready") is None
    else:
        assert scan(7*3600+45*60,result="catalogue_ready") is None
        assert scan(8*3600+6*60,result="catalogue_ready")==dict(first,version=str(8*3600+6*60))


def _aps_with_history(site):
    _, data, records, _ = site
    records[:] = [local("april", formation="APS", date_debut="2099-04-05", date_fin="2099-05-11",
                        date_exam="2099-05-12"),
                  local("june", formation="APS", date_debut="2099-06-07", date_fin="2099-07-09",
                        date_exam="2099-07-12", catalogue_gestion_only=True),
                  local("july", formation="APS", date_debut="2099-07-05", date_fin="2099-08-10",
                        date_exam="2099-08-11")]
    data.update(create_supported=True, daily_check=deepcopy(data["history"][0]), rows=[
        remote("h", course="APS", offer="OLD", action="OLD", ref="NOV2022",
               start="2022-11-14", end="2022-12-19"),
        remote("a", course="APS", offer="CURRENT", action="PUGET", ref="APRIL",
               start="2099-04-05", end="2099-05-11"),
        remote("j", course="APS", offer="CURRENT", action="PUGET", ref="JULY",
               start="2099-07-05", end="2099-08-10")])
    with edof.connect(host) as db:
        edof.edof_daily.set_excluded(db,"june.base",True)
        edof.edof_daily.set_excluded(db,"june.base",False)
        edof.edof_daily.set_mode(db,"sync","check","local_included","local_read")


@pytest.mark.parametrize("reverse", [True,False])
def test_aps_uses_unique_upcoming_action_in_daily_and_recovery(site, reverse):
    client, data, _, issued = site
    _aps_with_history(site)
    if reverse:
        data["rows"].reverse()
    _, view, _ = edof.current_view(host)
    row = view["items_by_slot"]["june.base"]
    today = edof.datetime.now(edof.PARIS).date().isoformat()
    proposal = edof.edof_recovery.candidate(row, data["rows"], today, "sync")
    assert proposal and (proposal["offer"], proposal["action"]) == ("CURRENT", "PUGET")
    html = client.get("/sessions/edof").json["html"]
    assert "Modèle APRIL" in html and re.search(r'<option value="a{32}" selected>APRIL', html)
    assert re.search(r'<option value="h{32}">NOV2022', html)
    _run_daily(site)
    _run_daily(site)
    assert len(issued) == 1
    assert _claim(issued[0]).json == dict(operation="create", sid="june", key="a"*32, automatic=True,
        reference="APSPUGET20990607", start="2099-06-07", end="2099-07-09", version="v1")


@pytest.mark.parametrize("problem", ["upcoming", "ongoing", "missing_end", "unknown_city",
                                     "reference", "expired_only", "unmatched", "partial"])
def test_old_offer_does_not_hide_risks(site, problem):
    client, data, records, issued = site
    _aps_with_history(site)
    old, _, july = data["rows"]
    if problem == "upcoming":
        july.update(action="OTHER")
    if problem == "ongoing":
        old.update(end="2098-12-19")
    if problem == "missing_end":
        old.update(end="")
    if problem == "unknown_city":
        old.update(city="")
    if problem == "reference":
        old.update(ref="apspuget20990607")
    if problem == "expired_only":
        data["rows"] = [old]
    if problem == "unmatched":
        records.pop()
    if problem == "partial":
        data["complete"] = False
    _run_daily(site)
    assert not issued
    if problem in ("upcoming", "ongoing"):
        html = client.get("/sessions/edof").json["html"]
        assert "Création automatique suspendue. Plusieurs offres ou actions EDOF" in html
        assert "Modèle APRIL" not in html
        row = edof.current_view(host)[1]["items_by_slot"]["june.base"]
        today = edof.datetime.now(edof.PARIS).date().isoformat()
        assert edof.edof_recovery.candidate(row, data["rows"], today, "sync") is None


@pytest.mark.parametrize("outcome,expected", [("catalogue_stale", 1), ("catalogue_uncertain", 0)])
def test_aps_after_manual_preflight_requires_check_and_proof_of_no_send(site, outcome, expected):
    client, data, _, issued = site
    _aps_with_history(site)
    row = edof.current_view(host)[1]["items_by_slot"]["june.base"]
    response = client.post("/sessions/edof", data=dict(
        operation="create", csrf="valid", confirmed="yes", slot=row["slot"],
        revision=row["revision"], key="a"*32, reference=row["proposed"]))
    assert response.status_code == 200 and len(issued) == 1
    intent = _claim(issued.pop()).json
    data["history"].insert(0, dict(operation="create", automatic=False, code=outcome, at=time.time(),
        sid=intent["sid"], ref=intent["reference"], start=intent["start"], end=intent["end"]))
    _run_daily(site)
    assert not issued
    data.update(checked=time.time(), version="v2")
    data["history"].insert(0, dict(operation="check", code="catalogue_ready", at=data["checked"]))
    _run_daily(site)
    _run_daily(site)
    assert len(issued) == expected
    if expected:
        assert _claim(issued[0]).json == dict(intent, version="v2", automatic=True)


def test_confirmed_policy_and_single_daily_creation(site):
    client,data,records,issued=site
    form=_paris(site)
    _run_daily(site)
    assert not issued
    assert client.post("/sessions/edof",data={**form,"confirmed":""}).status_code==409
    assert client.post("/sessions/edof",data=form).status_code==200
    assert client.post("/sessions/edof",data=form).status_code==409
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert 'data-ed-manage="desp2.base" data-ed-direct="create"' in html
    assert "DESPINITIALPARIS20990906" in html
    _run_daily(site)
    _run_daily(site)
    assert len(issued)==1
    assert _claim(issued[0]).json==dict(operation="create",key="a"*32,sid="desp2",version="v1",
         reference="DESPINITIALPARIS20990906",start="2099-09-06",end="2099-10-21",automatic=True)
    assert _claim(issued[0]).status_code==403


@pytest.mark.parametrize("reason",["internal","manual","ambiguous","partial","other","old","unmatched","unknown","pending"])
def test_daily_does_not_create_if_not_certain(site,reason):
    client,data,records,issued=site
    form=_paris(site)
    if reason=="internal": records[1]["catalogue_gestion_only"]=True
    if reason=="manual": form["policy"]="dates"
    if reason=="ambiguous": data["rows"].append({**data["rows"][0],"key":"b"*32,"action":"OTHER"})
    if reason=="partial": data["complete"]=False
    if reason=="other": data["rows"][0]["city"]="puget"
    if reason=="old": data["checked"]-=1805
    if reason=="unmatched": records.pop(0)
    if reason=="unknown": data["rows"][0]["city"]=""
    if reason=="pending": data["history"][0]["code"]="catalogue_uncertain"
    assert client.post("/sessions/edof",data=form).status_code==200
    _run_daily(site)
    assert not issued


def test_exclude_reinstate_and_manual_create(site):
    client,data,records,issued=site
    form=_paris(site)
    row=edof.current_view(host)[1]["items_by_slot"]["desp2.base"]
    common=dict(slot=row["slot"],revision=row["revision"],csrf="valid",confirmed="yes")
    create=dict(**common,operation="create",key="a"*32,reference="DESPSEPT")
    assert client.post("/sessions/edof",data=dict(**common,operation="exclude")).status_code==200
    assert client.post("/sessions/edof",data=form).status_code==200
    assert client.post("/sessions/edof",data=create).status_code==409
    html = client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "hors contrôle" in html and ">EDOF EXCLU</a>" in html
    _run_daily(site)
    assert not issued
    assert client.post("/sessions/edof",data=dict(**common,operation="include")).status_code==200
    assert client.post("/sessions/edof",data={**create,"reference":"S27A"}).status_code==409
    assert client.post("/sessions/edof",data=create).status_code==200
    assert len(issued)==1 and _claim(issued[0]).json["reference"]=="DESPSEPT"


def test_planning_revision_and_schedule_alias_only(site):
    client,data,records,issued=site
    form=_paris(site)
    records[:]=[local("apr",formation="A3P",date_debut="2099-06-07",date_fin="2099-08-10",
                      date_exam="2099-08-11",catalogue_standard_start="")]
    data["rows"]=[remote(course="A3P",city="puget",start="2099-06-08",end="2099-08-04")]
    assert client.post("/sessions/edof",data=form).status_code==200
    _run_daily(site)
    assert not issued
    records[0]["catalogue_aliases"]=[dict(slug="a3p-apr",centre="puget",start="2099-06-08",end="2099-08-04")]
    _run_daily(site)
    assert len(issued)==1
    intent=_claim(issued[0]).json
    assert intent["operation"]=="update" and intent["automatic"]
    assert (intent["start"],intent["end"])==("2099-06-07","2099-08-10")
    _run_daily(site)
    assert len(issued)==1


def test_admin_revocation_prevents_planned_creation(site):
    client,data,records,issued=site
    form=_paris(site)
    assert client.post("/sessions/edof",data=form).status_code==200
    _run_daily(site)
    assert len(issued)==1
    assert client.post("/sessions/edof",data={**form,"previous":"sync","policy":"check"}).status_code==200
    assert _claim(issued[0]).status_code==409


def test_gunicorn_workers_coordinate_using_real_file(site,monkeypatch):
    visits=[]
    def record(*args):
        visits.append(args)
    monkeypatch.setattr(edof.edof_daily,"scan",record)
    for i in range(2):
        edof.edof_daily.tick(host.app,host,edof)
    assert len(visits)==1 and visits[0][0] is host and visits[0][1] is edof


@pytest.mark.parametrize("automatic", [False, True])
def test_last_change_is_a_write_not_a_later_automatic_check(site, automatic):
    client, data, _, issued = site
    data["history"][0]["automatic"] = True
    def tile():
        html = client.get("/sessions/edof").json["html"]
        assert "Dernier passage automatique" not in html and "Dernier contrôle automatique" not in html
        return html.split("Dernière modification", 1)[1].split("</div>", 1)[0]
    assert "Non renseignée" in tile()
    at = data["checked"] - 7200
    data["history"].extend([
        dict(operation="create", code="catalogue_rejected", at=at+300, ref="FAILED"),
        dict(operation="update", code="catalogue_confirmed", at=at, automatic=automatic, ref="S27A"),
    ])
    label = tile()
    assert edof.datetime.fromtimestamp(at, edof.PARIS).strftime("%d/%m/%Y à %H h %M") in label
    assert "Dates modifiées" in label and "S27A" in label and "FAILED" not in label
    assert not issued


def test_auto_job_presents_last_verified_results_until_readback(site):
    client,data,records,issued=site
    data["daily_check"]=dict(code="catalogue_expired",at=time.time()-3600,message="Ancien relevé")
    data["history"].insert(0,dict(code="running",operation="update",sid="demo",ref="S27A",
                                 automatic=True,at=time.time(),message="Lecture du catalogue"))
    html=client.get("/sessions/edof?statut=a-venir").json["html"]
    assert "Ancien relevé" not in html and "S27A en cours" in html
    assert "Résultats du dernier contrôle affichés" in html
    assert result(data)["demo.base"]["tone"]=="ok"
    data["history"][0]["code"]="catalogue_stale"
    assert result(data)["demo.base"]["tone"]=="ok"
    assert not result(data)["demo.base"]["operations"]
    data["history"][0]["code"]="catalogue_uncertain"
    assert result(data)["demo.base"]["tone"]!="ok"


def test_whole_batch_sequential_creations_with_fresh_model_each_time(site):
    client,data,records,issued=site
    form=_paris(site)
    records.extend([dict(records[1],id="desp3",date_debut="2099-10-04",date_fin="2099-12-02",date_exam="2099-12-03"),
                    dict(records[1],id="desp4",date_debut="2099-10-25",date_fin="2099-12-16",date_exam="2099-12-17"),
                    dict(records[1],id="internal",date_debut="2099-06-07",date_fin="2099-07-09",
                         date_exam="2099-07-12",catalogue_gestion_only=True)])
    assert client.post("/sessions/edof",data=form).status_code==200
    for i in range(3):
        _run_daily(site)
        assert len(issued)==i+1
        intent=_claim(issued[-1]).json
        assert intent["sid"]=="desp"+str(i+2)
        assert intent["key"]==data["rows"][-1]["key"]
        data["history"].insert(0,dict(code="running",operation="create",at=time.time(),automatic=True))
        _run_daily(site)
        assert len(issued)==i+1
        data["rows"].append(dict(data["rows"][0],key=chr(98+i)*32,ref=intent["reference"],
                                 start=intent["start"],end=intent["end"]))
        data["version"]="next"+str(i)
        data["history"][0].update(code="catalogue_confirmed")
    _run_daily(site)
    assert len(issued)==3
    assert len([r for r in result(data,records).values() if r["tone"]=="ok"])==4


@pytest.mark.parametrize("outcome,released",[("catalogue_blocked",True),("catalogue_stale",True),
    ("catalogue_uncertain",False),("catalogue_confirmed",False),("running",False)])
def test_reservations_release_only_proven_unsent_on_a_later_day(site,outcome,released):
    client,data,records,issued=site
    form=_paris(site)
    assert client.post("/sessions/edof",data=form).status_code==200
    _run_daily(site)
    assert len(issued)==1
    intent=_claim(issued[0]).json
    assert intent["operation"]=="create"
    data["history"].insert(0,dict(code=outcome,operation="create",automatic=True,
          at=time.time(),sid=intent["sid"],ref=intent["reference"],start=intent["start"],end=intent["end"]))
    _run_daily(site)
    with edof.connect(host) as db:
        recorded=db.execute("SELECT fingerprint FROM edof_auto_requests").fetchone()[0]
        assert recorded.startswith("unsent:")==released
    data["history"].insert(0,dict(code="catalogue_ready",operation="check",automatic=True,at=time.time()))
    _run_daily(site)
    assert len(issued)==1
    tomorrow=edof.datetime.now(edof.PARIS).replace(hour=10)+timedelta(days=1)
    data["daily_check"]["at"]=data["checked"]=tomorrow.timestamp()
    data["rows"][0]["key"]="b"*32
    edof.edof_daily.scan(host,edof,tomorrow)
    assert len(issued)==1+released

def test_later_complete_read_supersedes_outdated_daily_check_instruction(site):
    client,data,records,issued=site
    data["daily_check"]=dict(operation="check",code="catalogue_expired",at=data["checked"]-3600,
                             message="Demande expirée avant envoi. Relancez le contrôle.")
    def markup():
        return client.get("/sessions/edof?statut=a-venir").json["html"]
    checked=markup()
    assert "catalogue vérifié depuis" in checked and "Relancez le contrôle" not in checked
    data["complete"]=False
    assert "Relancez le contrôle" in markup()
    data["complete"]=True
    data["daily_check"]["at"]=data["checked"]+10
    assert "Relancez le contrôle" in markup()
    data["daily_check"].update(code="queued",at=data["checked"]-300)
    assert "catalogue vérifié depuis" not in markup()


def _offline_recovery(site,monkeypatch):
    client,data,records,issued=site
    policy=_paris(site)
    assert client.post("/sessions/edof",data=policy).status_code==200
    data.update(online=False,complete=False,checked=time.time()-600)
    data["history"][0].update(code="catalogue_partial",at=data["checked"])
    now=edof.datetime.now(edof.PARIS).replace(hour=10)
    class Clock(edof.datetime):
        @classmethod
        def fromtimestamp(cls,ts,tz=None):
            return super().fromtimestamp(ts,tz).replace(hour=10)
    monkeypatch.setattr(edof.edof_recovery,"datetime",Clock)
    def form():
        html=client.get("/sessions/edof?statut=a-venir").json["html"]
        key=re.search('name="batch_key" value="([a-f0-9]+)"',html)
        assert key and "Créer si absente" in html and "DESPINITIALPARIS20990906" in html
        return dict(operation="catchup",csrf="valid",batch_key=key[1],confirmed="yes")
    return form,now


def test_recovery_requires_new_read_and_never_opens_or_duplicates(site,monkeypatch):
    client,data,records,issued=site
    form,now=_offline_recovery(site,monkeypatch)
    records.extend([dict(records[1],id="desp3",date_debut="2099-10-04",date_fin="2099-12-02",date_exam="2099-12-03"),
                    dict(records[1],id="desp4",date_debut="2099-10-25",date_fin="2099-12-16",date_exam="2099-12-17"),
                    dict(records[1],id="internal",date_debut="2099-06-07",date_fin="2099-07-09",
                         date_exam="2099-07-12",catalogue_gestion_only=True)])
    form=form()
    assert client.post("/sessions/edof",data={**form,"confirmed":""}).status_code==409
    assert client.post("/sessions/edof",data={**form,"batch_key":"bad"}).status_code==409
    assert client.post("/sessions/edof",data=form).status_code==200
    assert client.post("/sessions/edof",data=form).status_code==409
    assert "3 sur 3 à traiter" in client.get("/sessions/edof?statut=a-venir").json["html"]
    _run_daily(site)
    data["online"]=True
    edof.edof_daily.scan(host,edof,now.replace(hour=17,minute=48))
    edof.edof_daily.scan(host,edof,now.replace(hour=18,minute=3))
    assert not issued
    _run_daily(site)
    _run_daily(site)
    assert len(issued)==1 and _claim(issued[-1]).json=={"operation":"check"}
    data.update(complete=True,checked=time.time())
    data["history"][0].update(code="catalogue_ready",at=time.time())
    for i in range(3):
        data["version"]="fresh"+str(i)
        _run_daily(site)
        intent=_claim(issued[-1]).json
        assert intent["sid"]=="desp"+str(i+2)
        assert intent["operation"]=="create" and intent["automatic"]
        data["history"].insert(0,dict(code="running",operation="create",at=time.time(),automatic=True))
        _run_daily(site)
        assert len(issued)==i+2
        data["rows"].append(dict(data["rows"][0],key=chr(98+i)*32,ref=intent["reference"],
                                 start=intent["start"],end=intent["end"]))
        data["history"][0].update(code="catalogue_confirmed")
    _run_daily(site)
    assert len(issued)==4


@pytest.mark.parametrize("reason",["cancel","changed","mode","excluded","found","uncertain","read_error"])
def test_catchup_protections(site,monkeypatch,reason):
    client,data,records,issued=site
    form,_=_offline_recovery(site,monkeypatch)
    assert client.post("/sessions/edof",data=form()).status_code==200
    if reason=="cancel":
        html=client.get("/sessions/edof?statut=a-venir").json["html"]
        ts=re.search('name="requested" value="([0-9.]+)"',html)[1]
        assert client.post("/sessions/edof",data=dict(operation="cancel_catchup",csrf="valid",
                            requested=ts,confirmed="yes")).status_code==200
    elif reason=="mode":
        assert client.post("/sessions/edof",data=dict(operation="policy",csrf="valid",previous="sync",
                                                       policy="check",confirmed="yes")).status_code==200
    elif reason=="changed":
        records[1]["date_debut"]="2099-09-07"
    elif reason=="excluded":
        with edof.connect(host) as db:
            edof.edof_daily.set_excluded(db,"desp2.base",True)
    elif reason=="found":
        data["rows"].append(dict(data["rows"][0],key="w"*32,ref="FOUND",
                  start=records[1]["date_debut"],end=records[1]["date_fin"]))
    data.update(online=True,complete=reason!="read_error",checked=time.time())
    data["history"][0].update(code="catalogue_uncertain" if reason=="uncertain" else "catalogue_ready",at=time.time())
    _run_daily(site)
    assert not issued
    _run_daily(site)
    assert not issued


def test_catchup_admin_approved_unsent_update_bound_to_old_dates(site,monkeypatch):
    client,data,records,issued=site
    form,_=_offline_recovery(site,monkeypatch)
    records[0]["catalogue_aliases"]=[dict(slug="desp-dssp",centre="paris",start="2099-01-03",
                                         end="2099-01-15",exam="2099-01-16")]
    records[0].update(date_debut="2099-01-04",date_fin="2099-01-16",date_exam="2099-01-17")
    with edof.connect(host) as db:
        db.execute("INSERT INTO edof_auto_requests VALUES(?,?,?,?,?)",(
            "unsent:sample","desp1.base",edof.datetime.now(edof.PARIS).date().isoformat(),"update",time.time()-800))
    assert client.post("/sessions/edof",data=form()).status_code==200
    data.update(online=True,complete=True,checked=time.time())
    data["history"][0].update(code="catalogue_ready",at=time.time())
    _run_daily(site)
    intent=_claim(issued[-1]).json
    assert intent["operation"]=="update" and intent["sid"]=="desp1"
    assert (intent["start"],intent["end"])==("2099-01-04","2099-01-16")
    data["history"][0].update(code="catalogue_uncertain",at=time.time())
    _run_daily(site)
    assert len(issued)==1


def test_uncertain_last_write_retries_only_the_read_and_stops_at_three(site, monkeypatch):
    client, data, _, issued = site
    assert client.post("/sessions/edof", data=_paris(site)).status_code == 200
    _run_daily(site)
    intent = _claim(issued.pop()).json
    assert intent["operation"] == "create"
    clock = edof.datetime.now(edof.PARIS).replace(hour=10, minute=0)
    stamp = clock.timestamp()
    data["history"].insert(0, dict(operation="create", code="catalogue_uncertain", automatic=True,
        at=stamp, ref=intent["reference"], sid=intent["sid"], start=intent["start"], end=intent["end"]))
    for delay, expected in [(10,0),(35,1),(60,1),(340,2),(650,3),(1000,3)]:
        monkeypatch.setattr(time, "time", lambda: stamp+delay)
        edof.edof_daily.scan(host,edof,clock+timedelta(seconds=delay))
        if len(issued)>0 and data["history"][0]["operation"]=="create":
            data["history"].insert(0, dict(operation="check",code="catalogue_unavailable",at=stamp+40))
        assert len(issued)==expected
    with edof.connect(host) as db:
        assert db.execute("SELECT COUNT(*) FROM edof_auto_requests").fetchone()[0]==1
        assert db.execute("SELECT attempts FROM edof_readback").fetchone()[0]==3
    # The latest, non-expired ticket can only request a read.
    monkeypatch.setattr(time, "time", lambda: stamp+651)
    assert _claim(issued[-1]).json == {"operation":"check"}


@pytest.mark.parametrize("reason",["offline","busy","success","declared_window","rejected","cancelled","other_day"])
def test_uncertain_write_readback_respects_other_work_and_rejections(site,monkeypatch,reason):
    client, data, _, issued = site
    assert client.post("/sessions/edof", data=_paris(site)).status_code == 200
    now = edof.datetime.now(edof.PARIS).replace(hour=12)
    if reason=="declared_window":
        now=now.replace(hour=17,minute=48)
    monkeypatch.setattr(time,"time",lambda:now.timestamp())
    data["history"].insert(0,dict(operation="update",code="catalogue_uncertain",
        automatic=True,at=now.timestamp()-(86400 if reason=="other_day" else 600)))
    data.update(online=reason!="offline",complete=False)
    if reason in ("busy","success","rejected"):
        code={"busy":"running","success":"catalogue_ready","rejected":"catalogue_rejected"}[reason]
        data["history"].insert(0,dict(operation="check",code=code,at=now.timestamp()-120))
    _,view,_=edof.current_view(host)
    if reason=="cancelled":
        view["catchup"]={"cancelled":True}
    with edof.connect(host) as db:
        assert not edof.edof_daily.reserve_readback(db,view,now)
    assert not issued


@pytest.mark.parametrize("policy", ["check", "dates", "sync"])
@pytest.mark.parametrize("operation", ["create", "update"])
def test_manual_change_rechecks_without_replaying_or_marking_other_rows_as_errors(site, monkeypatch, policy, operation):
    client, data, records, issued = site
    form = _paris(site)
    if policy != "check":
        assert client.post("/sessions/edof", data={**form, "policy":policy}).status_code == 200
    clock = edof.datetime.now(edof.PARIS).replace(hour=10, minute=0)
    stamp = clock.timestamp()
    monkeypatch.setattr(time, "time", lambda: stamp)
    data.update(checked=stamp-100)
    data["daily_check"]["at"] = stamp-100
    data["history"][0]["at"] = stamp-100
    target = "desp2" if operation == "create" else "desp1"
    row = edof.current_view(host)[1]["items_by_slot"][target + ".base"]
    ref = "CUSTOM123" if operation == "create" else row["remote"]["ref"]
    request = dict(csrf="valid", operation=operation, slot=row["slot"], revision=row["revision"],
                   key="a"*32, confirmed="yes", reference=ref, start="2099-01-04", end="2099-01-14")
    assert client.post("/sessions/edof", data=request).status_code == 200
    intent = _claim(issued.pop()).json
    assert intent["operation"] == operation and "automatic" not in intent
    data["history"].insert(0, dict(operation=operation, code="catalogue_uncertain", automatic=False,
                        ref=ref, sid=target, at=stamp, start=intent["start"], end=intent["end"]))
    html = client.get("/sessions/edof").json["html"]
    assert "vérifiera automatiquement" in html and "En attente du relevé" not in html
    assert 'data-ed-confirm="create"' not in html and 'data-ed-confirm="update"' not in html
    if operation == "create":
        assert "Présente au dernier contrôle" in html and "Création à confirmer" in html
    for delay, count in [(15,0), (40,1), (80,1), (341,2), (650,3), (1100,3)]:
        monkeypatch.setattr(time, "time", lambda: stamp+delay)
        edof.edof_daily.scan(host,edof,clock+timedelta(seconds=delay))
        if delay == 40:
            data["history"].insert(0, dict(operation="check", code="catalogue_partial", at=stamp+60))
            data.update(complete=False, checked=stamp+60)
        assert len(issued) == count
        if delay in (40,341,650):
            assert _claim(issued[-1]).json == {"operation":"check"}
    assert "vérifiera automatiquement" not in client.get("/sessions/edof").json["html"]
    if operation == "create":
        # A complete read that has not caught up yet must not trigger an automatic
        # creation under a different, generated reference.
        data["history"].insert(0, dict(operation="check", code="catalogue_ready", at=stamp+1099))
        data.update(complete=True, checked=stamp+1099)
        edof.edof_daily.scan(host,edof,clock+timedelta(seconds=1100))
        assert len(issued) == 3
        assert client.post("/sessions/edof",data=request).status_code == 409
        data["rows"].append(dict(data["rows"][0],key="w"*32,ref=ref,start=row["start"],end=row["end"]))
        edof.edof_daily.scan(host,edof,clock+timedelta(seconds=1110))
        assert len(issued)==3
        with edof.connect(host) as db:
            assert db.execute("SELECT COUNT(*) FROM edof_create_holds").fetchone()[0] == 0
        assert "Dates confirmées depuis la relecture" in client.get("/sessions/edof").json["html"]


def test_partial_read_can_identify_a_write_without_claiming_full_coverage(site):
    client, data, _, issued = site
    data["history"][0].update(code="catalogue_partial")
    data.update(complete=False)
    data["history"].append(dict(operation="update",code="catalogue_uncertain",automatic=True,
        ref="S27A",sid="demo",start="2099-01-05",end="2099-01-15",at=time.time()-100))
    html=client.get("/sessions/edof").json["html"]
    assert "Dates retrouvées sur le relevé partiel" in html and "Dates confirmées depuis" not in html
    assert "La fiche est présente sur EDOF aux dates prévues" in html
    assert "Modification en attente" not in html
    assert "Non renseignée" in html.split("Dernière modification", 1)[1].split("</div>", 1)[0]
    data["history"][0].update(code="catalogue_ready")
    data.update(complete=True)
    assert "Dates confirmées depuis" in client.get("/sessions/edof").json["html"]
    data["history"][-1]["ref"] = "OTHER"
    html = client.get("/sessions/edof").json["html"]
    assert "Non renseignée" in html.split("Dernière modification", 1)[1].split("</div>", 1)[0]


@pytest.mark.parametrize("reason", ["omitted", "changed", "excluded", "old", "new_link", "same_course", "sent"])
def test_missing_course_shows_only_recent_previous_evidence_without_actions(site, reason, monkeypatch):
    client, data, records, issued = site
    prior = time.time() - (86430 if reason == "old" else 600)
    data.update(checked=prior)
    data["history"][0].update(at=prior)
    with monkeypatch.context() as earlier:
        earlier.setattr(time, "time", lambda: prior+1)
        edof.current_view(host)  # Background scan, even without an open user tab.
    with edof.connect(host) as db:
        assert db.execute("SELECT checked FROM edof_display_check").fetchone()[0] == prior
    data.update(complete=False, checked=time.time(), rows=[data["rows"][1]])
    data["history"].insert(0,dict(operation="check", code="catalogue_partial", at=time.time()))
    if reason == "changed":
        records[0]["date_fin"]="2099-01-17"
    if reason == "same_course":
        data["rows"].append(remote("z",start="2099-10-10",end="2099-10-23"))
    if reason == "sent":
        data["history"].insert(1,dict(operation="update", sid="demo", code="catalogue_uncertain", at=prior+1))
    with edof.connect(host) as db:
        if reason == "excluded":
            edof.edof_daily.set_excluded(db,"demo.base",True)
        if reason == "new_link":
            db.execute("INSERT INTO edof_links VALUES(?,?,?)",("demo.base","j"*32,time.time()))
    row=edof.current_view(host)[1]["items_by_slot"]["demo.base"]
    assert not row["remote"] and not row["operations"] and not row["automatic"] and row["tone"] != "ok"
    html=client.get("/sessions/edof").json["html"]
    assert not issued and "S27A" not in html
    if reason=="omitted":
        assert row["previously_seen"] == prior
        assert "Présente au dernier contrôle complet" in html
        assert "<strong>1</strong> présent au dernier contrôle complet" in html
        assert "Dernière présence vérifiée le" in html
        data.update(complete=True,checked=time.time())
        data["history"][0]["code"]="catalogue_ready"
        assert "Présente au dernier contrôle complet" not in client.get("/sessions/edof").json["html"]
    else:
        assert "Présente au dernier contrôle complet" not in html
    assert not issued


def _internal_ssiap(site, rule="local_included", reinstate=True, policy="sync"):
    client, data, records, issued = site
    records[:] = [local("dec", date_debut="2098-12-01", date_fin="2098-12-14",
                        date_exam="2098-12-15", catalogue_standard_start="", catalogue_gestion_only=True),
                  local("apr", date_debut="2099-04-14", date_fin="2099-04-27",
                        date_exam="2099-04-28", catalogue_standard_start="", catalogue_gestion_only=True)]
    data.update(rows=[remote(start="2098-12-01", end="2098-12-14", ref="SSIAP1PUGET20981201")],
                create_supported=True, daily_check=deepcopy(data["history"][0]))
    if reinstate:
        with edof.connect(host) as db:
            for slot in ("dec.base", "apr.base"):
                edof.edof_daily.set_excluded(db, slot, True)
                edof.edof_daily.set_excluded(db, slot, False)
            for n in range(12):
                edof.edof_daily.set_excluded(db, "other" + str(n), True)
    form = dict(operation="policy", policy=policy, previous="check", confirmed="yes", csrf="valid",
                internal=rule, prior_internal="local_read")
    assert client.post("/sessions/edof", data=form).status_code==200
    return form


@pytest.mark.parametrize("rule,restored,expected", [
    ("local_read", True, False), ("local_included", False, False),
    ("local_included", True, True), ("local_read", False, False)])
def test_internal_edof_scope_independent_of_site_visibility(site, rule, restored, expected):
    client, data, records, issued = site
    _internal_ssiap(site, rule, restored)
    original = deepcopy(records)
    _run_daily(site)
    _run_daily(site)
    assert len(issued) == int(expected)
    html = client.get("/sessions/edof").json["html"]
    assert ('Synchronisation EDOF active' in html) == expected
    if expected:
        intent = _claim(issued.pop()).json
        assert intent == dict(operation="create", sid="apr", key="a"*32, version="v1", automatic=True,
                              reference="SSIAP1PUGET20990414", start="2099-04-14", end="2099-04-27")
        _run_daily(site)
        assert not issued
    assert records == original


@pytest.mark.parametrize("reason", ["excluded", "revoked", "ambiguous", "undated", "partial",
                                     "different_centre", "dates", "check", "exists", "unknown", "variant"])
def test_internal_permission_cannot_bypass_other_checks(site, reason):
    client, data, records, issued = site
    form = _internal_ssiap(site, policy=reason if reason in ("dates","check") else "sync")
    if reason in ("excluded","revoked"):
        _run_daily(site)
        assert len(issued) == 1
        if reason == "excluded":
            with edof.connect(host) as db:
                edof.edof_daily.set_excluded(db,"apr.base",True)
        else:
            changed = dict(form, previous="sync", internal="local_read", prior_internal="local_included")
            assert client.post("/sessions/edof", data=changed).status_code == 200
        assert _claim(issued.pop()).status_code == 409
    if reason == "ambiguous":
        data["rows"].append(remote("b", action="OTHER", start="2095-04-12", end="2095-04-20"))
    if reason == "undated":
        data["rows"].append(remote("c", start="",end=""))
    if reason == "partial":
        data["complete"] = False
    if reason == "different_centre":
        data["rows"][0]["city"]="paris"
    if reason == "exists":
        data["rows"].append(remote("b", start="2099-04-14",end="2099-04-27"))
    if reason == "unknown":
        data["rows"].append(remote("d",city=""))
    if reason == "variant":
        data["rows"][0]["course"]="SSIAP 1 + SST"
    _run_daily(site)
    assert not issued


def test_scope_change_needs_confirmation_and_a_current_policy(site):
    client,data,records,issued=site
    _internal_ssiap(site, "local_read")
    base = dict(csrf="valid", operation="policy", previous="sync", policy="sync",
                prior_internal="local_read", internal="local_included", confirmed="yes")
    for override in (dict(confirmed="no"),dict(internal="local_all"),dict(prior_internal="local_included")):
        assert client.post("/sessions/edof", data={**base,**override}).status_code==409
    _run_daily(site)
    assert not issued
    assert client.post("/sessions/edof",data=base).status_code == 200
    assert client.post("/sessions/edof",data=base).status_code == 409
    _run_daily(site)
    assert len(issued) == 1


def test_reinstated_after_morning_read_rechecks_first_then_creates_once(site,monkeypatch):
    client, data, records, issued = site
    _internal_ssiap(site)
    now = edof.datetime.now(edof.PARIS).replace(hour=11)
    stamp=now.timestamp()
    monkeypatch.setattr(time,"time",lambda:stamp)
    data["daily_check"]["at"]=data["history"][0]["at"]=data["checked"]=stamp-3600
    for _ in range(3):
        edof.edof_daily.scan(host,edof,now)
    assert len(issued) == 1 and _claim(issued.pop()).json == {"operation":"check"}
    data["history"].insert(0,dict(operation="check", code="catalogue_ready", at=stamp))
    data.update(checked=stamp,version="new")
    edof.edof_daily.scan(host,edof,now)
    assert len(issued)==1
    intent=_claim(issued.pop()).json
    assert intent["operation"]=="create" and intent["version"]=="new"
    data["history"].insert(0,dict(operation="create",code="catalogue_uncertain",automatic=True,
                                   sid="apr",ref=intent["reference"],at=stamp,
                                   start=intent["start"],end=intent["end"]))
    monkeypatch.setattr(time,"time",lambda:stamp+60)
    edof.edof_daily.scan(host,edof,now+timedelta(seconds=60))
    assert len(issued)==1 and _claim(issued.pop()).json == {"operation":"check"}
    data["history"].insert(0,dict(operation="check", code="catalogue_ready", at=stamp+60))
    data.update(checked=stamp+60)
    data["rows"].append(remote("b",ref=intent["reference"],start=intent["start"],end=intent["end"]))
    edof.edof_daily.scan(host,edof,now+timedelta(seconds=60))
    assert not issued
    html=client.get("/sessions/edof").json["html"]
    assert '<strong>2</strong> conformes' in html and "Dates confirmées depuis la relecture" in html


def _public(data, *actions):
    data["cpf"] = dict(checked=data["checked"], version=data["version"], actions=list(actions))


@pytest.mark.parametrize("reply,flag,caption", [
    ({"result":"unknown"}, "unknown", "Visibilité CPF à vérifier"),
    ({"result":"unavailable"}, "absent", "Fiche CPF indisponible"),
    ({"result":"empty"}, "absent", "Aucune date sur le CPF"),
    ({"result":"complete","dates":[["2099-01-05","2099-01-14"]]}, "absent", "Date absente de la fiche CPF"),
    ({"result":"partial","dates":[]}, "unknown", "Visibilité CPF à vérifier"),
    ({"result":"complete","dates":[], "disabled":[["2099-01-05","2099-01-15"]]}, "absent", "Date désactivée sur le CPF"),
])
def test_an_open_record_does_not_prove_public_visibility(site,reply,flag,caption):
    client,data,records,issued=site
    records[0]["catalogue_standard_start"]=""
    records[0]["date_debut"]="2099-01-05"
    _public(data, dict(reply,offer="SSIAP1",action="PUGET"))
    html=client.get("/sessions/edof").json["html"]
    assert 'data-ed-flags="cpf-'+flag+'"' in html and caption in html
    assert "EDOF OK" not in html and "Présente sur EDOF · inscriptions ouvertes" in html
    assert "Créer sur EDOF" not in html and not issued


def test_old_offer_only_never_marks_new_action_ready(site):
    client,data,records,issued=site
    records[0].update(date_debut="2099-03-18",date_fin="2099-04-01",date_exam="2099-04-02",catalogue_standard_start="")
    datepair=["2099-03-18","2099-04-01"]
    data["rows"]=[remote(offer="SSIAP1_NEXT",action="A",start=datepair[0],end=datepair[1]),
                  remote("b",offer="SSIAP12022",action="B",start=datepair[0],end=datepair[1])]
    with closing(edof.connect(host)) as db,db:
        db.execute("INSERT INTO edof_links VALUES(?,?,?)",("demo.base","a"*32,time.time()))
    _public(data,dict(offer="SSIAP1_NEXT",action="A",result="unavailable"),
            dict(offer="SSIAP12022",action="B",result="complete",dates=[datepair]))
    html=client.get("/sessions/edof").json["html"]
    assert 'data-ed-flags="cpf-other cpf-visible"' in html and "ANCIENNE FICHE CPF" in html
    assert "84089988400026_SSIAP12022/84089988400026_B?" in html
    assert "84089988400026_SSIAP1_NEXT/84089988400026_A?" in html
    assert "EDOF OK" not in html and not issued
    data["rows"][1]["city"]="paris"
    assert 'cpf-other cpf-visible' not in client.get("/sessions/edof").json["html"]


def test_public_date_price_and_capacity_are_independent(site,monkeypatch):
    client,data,records,issued=site
    records[0].update(date_debut="2099-01-05",catalogue_standard_start="")
    _public(data,dict(offer="SSIAP1",action="PUGET",result="complete",
                      dates=[["2099-01-05","2099-01-15"]],price_cents=98000))
    monkeypatch.setattr(edof.session_catalogue,"registered_counts",lambda:{"platform-demo":13})
    html=client.get("/sessions/edof").json["html"]
    assert 'data-ed-flags="cpf-visible full price"' in html and "13 / 12 inscrits · capacité par défaut" in html
    assert "980 €" in html and "1 230 € attendus" in html and "EDOF OK" not in html
    data["cpf"]["actions"][0]["price_cents"]=123000
    monkeypatch.setattr(edof.session_catalogue,"registered_counts",lambda:{"platform-demo":0})
    html=client.get("/sessions/edof").json["html"]
    assert "EDOF OK" in html and "1 230 €" in html and not issued


@pytest.mark.parametrize("change",[{"version":"older"},{"checked":1},{"busy":True},{}])
def test_public_read_is_tied_to_snapshot_and_expires(site,change):
    client,data,records,issued=site
    records[0].update(date_debut="2099-01-05",catalogue_standard_start="")
    _public(data,dict(offer="SSIAP1",action="PUGET",result="complete",
                      dates=[["2099-01-05","2099-01-15"]]))
    if change:
        data["cpf"].update(change)
    else:
        data["cpf"]={}
    reply=client.get("/sessions/edof").json
    assert reply["busy"]==bool(change.get("busy"))
    assert "EDOF OK" not in reply["html"] and 'data-ed-flags="cpf-unknown"' in reply["html"] and not issued


def test_wrong_ssiap_certification_blocks_automatic_copy_but_never_creates_a_duplicate(site):
    cp=edof.cpf_visibility
    assert cp.period_issue("SSIAP12022","2027-02-15") and cp.period_issue("SSIAP1RS7845","2028-04-14")
    assert not cp.period_issue("SSIAP1RS7845","2027-02-15")
    assert not cp.link(("SSIAP12022","A?next=evil"))
    client,data,records,issued=site
    records[0].update(date_debut="2099-01-05",catalogue_standard_start="")
    data["rows"][0]["offer"]="SSIAP12022"
    model,why=edof.edof_daily.creation_model({"start":"2099-02-15"},data["rows"],"2098-01-01",[data["rows"][0]])
    assert not model and "RS5641" in why
    html=client.get("/sessions/edof").json["html"]
    assert "RS5641 ne couvre pas" in html and "CERTIFICATION À VÉRIFIER" in html and not issued


def _last_banner(html):
    return re.search(r'<div class="cn-note ed-last"[^>]+>', html)


@pytest.mark.parametrize("online,age", [(False, 50), (False, 2 * 86400), (True, 2 * 86400)])
def test_last_known_bootstraps_from_catalogue_without_enabling_actions(site, online, age):
    client, data, _, issued = site
    data.update(checked=time.time()-age, online=online, cpf={})
    data["history"][0]["at"] = data["checked"]
    date = edof.datetime.fromtimestamp(data["checked"], edof.PARIS).strftime("%d/%m/%Y à %H h %M")
    html = client.get("/sessions/edof").json["html"]
    assert "hidden" not in _last_banner(html)[0] and f"Dernier état connu au {date}" in re.sub("<[^>]+>", "", html)
    assert ("Connexion EDOF temporairement indisponible" in html) == (not online)
    head = html.split("</template>", 1)[0]
    assert "<strong>1</strong> ouverte sur EDOF" in head and "<strong>1</strong> avec inscriptions fermées" in head
    assert "<strong>2</strong> à confirmer sur le CPF" in head and "conforme" not in head
    assert "à vérifier" not in head
    assert 'data-ed-registration="open"' in html and 'data-ed-registration="closed"' in html
    assert 'data-ed-confirm=' not in html and "Catalogue à relire" not in html
    for op in ("close", "delete", "update", "open", "create"):
        assert client.post("/sessions/edof", data=payload(data, op, confirmed="yes", reference="S27A")).status_code == 409
    _, operational, _ = edof.current_view(host)
    if age > 86400:
        assert not operational["current"] and not operational["fresh"]
        assert not any(r["dates_confirmed"] or r["registration"] or r["automatic"]
                       for r in operational["items_by_slot"].values())
    assert not issued


def test_long_outage_and_bridge_failure_only_restore_for_authorized_reads(site, monkeypatch):
    client, data, _, issued = site
    data.update(checked=time.time()-9*86400, online=False, cpf={})
    edof.current_view(host)  # No admin page open during the last scan.
    _public(data, dict(offer="SSIAP1", action="PUGET", result="complete",
                       dates=[["2099-01-05","2099-01-15"]], price_cents=123000))
    data["cpf"]["checked"] += 600
    edof.current_view(host)
    with closing(edof.connect(host)) as db:
        cache = db.execute("SELECT matches,cpf FROM edof_last_display").fetchone()
        assert "test-bridge" not in str(cache) and "a"*32 not in str(cache)
    data.update(rows=[], checked=None, version="", history=[], cpf={})
    def unavailable(*args):
        raise edof.Unavailable("bridge offline")
    for disconnected in (False, True):
        if disconnected:
            monkeypatch.setattr(edof, "exchange", unavailable)
        response = client.get("/sessions/edof")
        assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
        html = response.json["html"]
        assert "hidden" not in _last_banner(html)[0] and 'data-ed-confirm=' not in html
        assert 'data-ed-registration="closed"' in html and 'data-ed-flags="cpf-visible' in html
        assert "Lecture CPF du" in html and "1 230 €" in html and "EDOF OK" not in html
    with pytest.raises(edof.Unavailable):
        edof.current_view(host)
    assert client.post("/sessions/edof", data=dict(operation="delete", csrf="valid")).status_code == 503
    with client.session_transaction() as auth:
        auth["admin_email"] = "other"
    assert client.get("/sessions/edof").status_code == 403 and not issued


@pytest.mark.parametrize("change", ["planning", "link", "exclusion"])
def test_historical_display_follows_local_changes(site, change):
    client, data, records, issued = site
    data["checked"] -= 2*86400
    edof.current_view(host)
    if change == "planning":
        records[0]["catalogue_standard_start"] = "2099-01-06"
    else:
        with closing(edof.connect(host)) as db, db:
            if change == "link":
                db.execute("INSERT INTO edof_links VALUES(?,?,?)", ("demo.base", "j"*32, time.time()))
            else:
                edof.edof_daily.set_excluded(db,"demo.base",True)
    data.update(checked=None, history=[], rows=[], online=False)
    html = client.get("/sessions/edof").json["html"]
    assert 'data-ed-registration="open"' not in html and "S27A" not in html
    assert 'data-ed-registration="closed"' in html and "S27B" in html and not issued
    if change == "exclusion":
        assert "Exclue du contrôle" in html and "<strong>1</strong> à venir" in html
    else:
        assert "Parcours nouveau ou modifié" in html


def test_reconnection_replaces_snapshot_and_never_blends_cpf_versions(site):
    client, data, _, issued = site
    data.update(online=False, checked=time.time()-200000)
    first = client.get("/sessions/edof").json["html"]
    assert 'data-ed-flags="cpf-visible' in first and 'data-ed-registration="closed"' in first
    data.update(online=True, checked=time.time(), version="new", cpf={})
    data["rows"][1]["registration"] = "open"
    fresh = client.get("/sessions/edof").json["html"]
    assert "hidden" in _last_banner(fresh)[0] and 'data-ed-confirm="close"' in fresh
    assert 'data-ed-registration="closed"' not in fresh
    data.update(online=False, checked=None, rows=[], version="", history=[])
    cached = client.get("/sessions/edof").json["html"]
    assert "hidden" not in _last_banner(cached)[0] and "<strong>2</strong> ouvertes sur EDOF" in cached
    assert 'data-ed-flags="cpf-visible' not in cached and "Visibilité CPF à vérifier" in cached
    assert not issued
