"""Integration checks with synthetic data, only in a temporary directory."""

import json
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

import app as host
from services import site_audience
from services.cockpit import sources


@pytest.fixture
def portal(tmp_path, monkeypatch):
    user, password = "direction@example.invalid", secrets.token_hex()
    monkeypatch.setattr(host, "ADMIN_USER", user)
    monkeypatch.setattr(host, "ADMIN_PASSWORD", password)
    monkeypatch.setattr(host, "FORMATEURS_FILE", str(tmp_path / "staff.json"))
    monkeypatch.setattr(host, "DOTATIONS_FILE", str(tmp_path / "equipment.json"))
    monkeypatch.setattr(host, "get_formateurs_global_non_conformites", lambda: 0)
    monkeypatch.setattr(host, "load_shortcuts", list)
    monkeypatch.setattr(host, "load_sessions", lambda: {"sessions": []})
    monkeypatch.setattr(sources, "_cache", {})
    monkeypatch.setitem(host.app.config, "SECRET_KEY", secrets.token_hex(32))
    monkeypatch.setitem(host.app.config, "COCKPIT_STORE", str(tmp_path / "cockpit.sqlite"))
    monkeypatch.setitem(host.app.config, "SITE_AUDIENCE_DB", str(tmp_path / "site.sqlite"))
    return host.app.test_client(), {"email": user, "password": password}


@pytest.fixture
def logged(portal):
    c, login = portal
    assert c.post("/login", data=login).status_code == 302
    with c.session_transaction() as s:
        token = s["cockpit_csrf"]
    return c, {"X-Cockpit-Token": token}


@pytest.mark.parametrize(
    "path",
    [
        "/cockpit",
        "/cockpit/",
        "/cockpit/api/view",
        "/cockpit/api/feeds",
        "/cockpit/api/journal",
        "/cockpit/assets/cockpit.js",
    ],
)
def test_private(portal, path):
    c, _ = portal
    r = c.get(path)
    assert r.status_code == 302 and urlsplit(r.location).path == "/login"
    assert parse_qs(urlsplit(r.location).query)["next"] == [path]
    assert r.cache_control.no_store


def test_native_home_and_reauthentication(logged):
    c, _ = logged
    home = c.get("/")
    assert home.status_code == 200 and b'href="/cockpit/"' in home.data
    assert b"chatgpt.site" not in home.data and b'href="/finance/"' not in home.data
    assert home.data.index(b"cockpit-entry") < home.data.index(b'<div class="grid">')
    for path in ("/cockpit/", "/cockpit"):
        r = c.get(path)
        assert r.status_code == 200 and r.cache_control.no_store and b"cockpit.js" in r.data
        assert b"demo" not in r.data and b"global-default-zoom" not in r.data
    with c.session_transaction() as s:
        s.pop("cockpit_access")
    assert "/login?next=/cockpit/" in c.get("/cockpit/").location
    assert c.get("/cockpit/api/view").status_code == 401


def test_retired_finance_module(logged):
    client, _ = logged
    script = client.get("/cockpit/assets/cockpit.js")
    assert script.status_code == 200
    assert b"/finance/" not in script.data and "Intégrale Finance" not in script.text
    for path in ("/finance", "/finance/", "/finance/demo", "/finance/lecture/crm",
                 "/finance/lecture/billing", "/finance/fixture.js"):
        assert client.get(path).status_code == 410


def test_role_and_revocation(logged):
    c, _ = logged
    with c.session_transaction() as s:
        account = s["admin_email"]
        s["admin_email"] = "other@example.invalid"
    assert c.get("/cockpit/api/view").status_code == 403
    with c.session_transaction() as s:
        s["admin_email"] = account
        before = dict(s)
    c.get("/logout")
    assert c.get("/cockpit/").status_code == 302
    with c.session_transaction() as s:
        s.update(before)
    assert c.get("/cockpit/api/view").status_code == 401


def test_empty_sources_are_not_zero(logged):
    c, _ = logged
    data = c.get("/cockpit/api/view").json
    assert data["site"] is None and data["items"] == []
    assert data["local"]["formateurs"] is None
    assert c.get("/cockpit/api/view?period=bogus").status_code == 400


def test_saved_action_csrf_and_conflicts(logged):
    c, headers = logged
    p = {
        "kind": "Tâche",
        "title": "Vérifier",
        "entity": "Intégrale Group",
        "centre": "Paris",
        "owner": "Direction",
        "due": "2027-01-02",
        "origin": "warning-1",
    }
    assert c.post("/cockpit/api/items", json=p).status_code == 403
    assert (
        c.post("/cockpit/api/items", json=p, headers={**headers, "Sec-Fetch-Site": "cross-site"}).status_code
        == 403
    )
    created = c.post("/cockpit/api/items", json=p, headers=headers)
    assert created.status_code == 200
    assert c.post("/cockpit/api/items", json=p, headers=headers).status_code == 409
    updated = {**p, **created.json, "done": True}
    assert c.post("/cockpit/api/items", json=updated, headers=headers).status_code == 200
    assert c.post("/cockpit/api/items", json=updated, headers=headers).status_code == 409
    saved = c.get("/cockpit/api/view").json["items"]
    assert len(saved) == 1 and saved[0]["version"] == 2 and saved[0]["done"]
    assert [r["event"] for r in c.get("/cockpit/api/journal").json["events"]] == ["Clôture", "Création"]


def test_objectives_and_milestones(logged):
    c, headers = logged
    p = {
        "kind": "Objectif",
        "title": "Promotion",
        "centre": "Var",
        "entity": "Intégrale Academy",
        "target": 10,
        "actual": 9,
    }
    for bad in (
        {"target": 0},
        {"actual": -1},
        {"actual": True},
        {"entity": "outside"},
        {"due": "?"},
        {"title": " "},
    ):
        assert c.post("/cockpit/api/items", json={**p, **bad}, headers=headers).status_code == 400
    assert c.post("/cockpit/api/items", json={**p, "actual": 10}, headers=headers).status_code == 200
    project = {**p, "kind": "Projet", "milestones": [{"name": "Stage", "done": False}], "done": True}
    assert c.post("/cockpit/api/items", json=project, headers=headers).status_code == 200
    items = c.get("/cockpit/api/view").json["items"]
    assert {i["kind"]: i["done"] for i in items} == {"Objectif": True, "Projet": False}


def test_planning_site_and_coverage(logged, monkeypatch):
    c, _ = logged
    now = datetime.now(sources.PARIS)
    with host.app.app_context():
        site_audience.increment(("view", "/test", "Page", "", "", "", "", "desktop", "direct"), now)
        site_audience.increment(("lead", "/test", "Page", "planning", "", "", "", "desktop", ""), now)
        site_audience.record_presence("/test", "a" * 32, now)
        site_audience.record_presence("/test", "a" * 32, now)
    start = (now + timedelta(days=1)).date().isoformat()
    end = (now + timedelta(days=8)).date().isoformat()
    row = {"id": "a", "formation": "APS", "date_debut": start, "date_fin": end, "catalogue_venue": "Paris"}
    monkeypatch.setattr(
        host, "load_sessions", lambda: {"sessions": [row, row, {**row, "archived": True, "id": "b"}]}
    )
    view = c.get("/cockpit/api/view?period=jour").json
    assert view["site"]["unique"] == 1 and view["site"]["totals"]["leads"] == 1
    assert view["site"]["pages"][0]["rate"] == 100
    assert len(view["planning"]["rows"]) == 1 and "steps" not in row
    assert view["planning"]["rows"][0]["centre"] == "Paris"
    assert view["planning"]["steps"]


def test_only_counters_leave_server(logged, monkeypatch):
    c, _ = logged

    class Reply:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, chunk_size):
            yield json.dumps(
                {"summary": {"a_traiter": 4, "signature_en_cours": 0}, "contracts": ["never-forward"]}
            ).encode()

    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: Reply())
    monkeypatch.setattr(sources.session_catalogue, "registered_counts", lambda: {"platform-a": 0, "other": 3})
    r = c.get("/cockpit/api/feeds")
    assert b"never-forward" not in r.data
    feeds = r.json["feeds"]
    assert feeds["contrats"]["values"] == {"a_traiter": 4, "signature_en_cours": 0}
    assert feeds["effectifs"]["values"] == {"a": 0}
    assert feeds["devis"]["values"] is None
    assert "ventes" not in feeds and "facturation" not in feeds


def test_failed_sources_expire(portal, monkeypatch):
    monkeypatch.setattr(sources.time, "monotonic", lambda: 1000)
    sources.cached("k", lambda: {"a": 4})
    monkeypatch.setattr(sources.time, "monotonic", lambda: 1100)
    old = sources.cached("k", lambda: None)
    assert old["stale"] and old["values"] == {"a": 4}
    monkeypatch.setattr(sources.time, "monotonic", lambda: 2000)
    assert sources.cached("k", lambda: None)["values"] is None


def test_course_journeys_use_full_period_and_only_course_pages(logged):
    client, _ = logged
    now = datetime.now(sources.PARIS)
    yesterday = now - timedelta(days=1)
    aps = "/formations-securite/aps"
    mos = "/bts/mos"
    with host.app.app_context():
        for path in (aps, mos, "/bts", "/formations-securite/ssiap", "/bts/brochure/merci", "/contact", "/bts/nouveau"):
            site_audience.increment(("view", path, "Fiche", "", "", "", "", "mobile", "google"), now)
        for day in (yesterday, now):
            site_audience.record_presence(aps, "a" * 32, day)
            site_audience.record_presence(mos, "a" * 32, day)
        for i in range(32):
            site_audience.increment(("click", "/contact", "Contact", "navigation", f"/p-{i}", str(i), "menu", "", ""), now)
        for path, action, when in [
            (aps, "information", yesterday), (aps, "information", now), (aps, "phone", now),
            (aps, "navigation", now), (mos, "appointment", now), (mos, "application", now),
            (mos, "brochure", now), ("/bts", "application", now),
        ]:
            site_audience.increment(("click", path, "Fiche", action, "", "", "content", "", ""), when)
        site_audience.increment(("lead", mos, "Fiche", "bts_brochure", "", "", "", "", ""), now)
        site_audience.increment(("lead", "/contact", "Contact", "chat", "", "", "", "", ""), now)

    def report(period):
        site = client.get("/cockpit/api/view?period=" + period).json["site"]
        return site, {c["path"]: c for c in site["courses"]}

    site, courses = report("7")
    assert len(courses) == 29 and len(site["clicks"]) == 30
    assert {"/bts/nouveau", "/dirigeant", "/vaedirigeant", "/bachelors/dms", "/parcoursalternance"} <= courses.keys()
    assert {"/contact", "/formations-securite/ssiap", "/bts", "/bts/brochure/merci"}.isdisjoint(courses)
    assert site["unique"] == courses[aps]["unique"] == courses[mos]["unique"] == 1
    assert courses[aps]["information"] == 2 and courses[aps]["calls"] == 1
    assert courses[aps]["leads"] == 0 and courses[mos]["leads"] == 1
    assert site["totals"]["leads"] == 2
    assert courses[mos]["applications"] == courses[mos]["appointments"] == courses[mos]["brochures"] == 1
    assert courses["/dirigeant"]["views"] == courses["/dirigeant"]["unique"] == 0
    assert courses["/vtc"]["forms"]["received"] is None
    _, today = report("jour")
    assert today[aps]["information"] == 1


def test_course_journeys_keep_crm_receipts_separate_and_count_once(logged):
    client, _ = logged
    now = datetime.now(sources.PARIS)
    with host.app.app_context():
        site_audience.increment(("click", "/vtc", "VTC", "vtc_form", "", "", "content", "", ""), now)
        site_audience.increment(("lead", "/vtc", "VTC", "chat", "", "", "", "", ""), now)
        db = site_audience.connect()
        with db:
            db.execute("INSERT INTO vtc_form_hours VALUES(?,?,?,?)", (now.date().isoformat(), now.hour, 3, 2))
            db.execute("UPDATE vtc_form_sync SET since=?,attempted=1,synced=1", (now.isoformat(),))
        db.close()
    site = client.get("/cockpit/api/view?period=jour").json["site"]
    courses = {c["path"]: c for c in site["courses"]}
    assert len(courses) == 28 and all(c["unique"] is None for c in courses.values())
    vtc = courses["/vtc"]
    assert vtc["information"] == vtc["forms"]["clicks"] == 1
    assert (vtc["forms"]["started"], vtc["forms"]["received"]) == (3, 2)
    assert site["totals"]["leads"] == vtc["leads"] == 3
    assert courses["/formations-securite/aps"]["leads"] == 0


def test_site_statistics_share_cockpit_catalogue_and_filter(logged):
    client, _ = logged
    now = datetime.now(sources.PARIS)
    with host.app.app_context():
        site_audience.increment(("click", "/bts/mos", "BTS MOS", "application", "", "", "content", "", ""), now)
    summary = client.get("/statistiques-site?periode=7")
    assert summary.status_code == 200 and "Parcours par formation" in summary.text
    assert "Voir les 28 formations" in summary.text
    assert "Parcours du formulaire Chauffeur VTC" not in summary.text
    assert "BTS MOS" in summary.text and "DESP · VAE" in summary.text
    for path in ("/bts/mos", "/vaedirigeant"):
        details = client.get("/statistiques-site", query_string={"page": path, "du": now.date(), "au": now.date()})
        assert details.status_code == 200 and 'id="parcours-formations"' in details.text
        assert 'id="parcours-vtc"' not in details.text and "Formulaires commencés" not in details.text
        assert 'id="course-table"' not in details.text
    assert 'id="parcours-formations"' not in client.get("/statistiques-site?page=/contact").text
    script = client.get("/cockpit/assets/cockpit.js")
    assert "Parcours par formation" in script.text and "Parcours VTC" not in script.text


def test_course_forms_share_one_snapshot_and_never_add_starts_to_leads(logged, monkeypatch):
    client, _ = logged
    now = datetime.now(sources.PARIS)
    stamp = now.strftime("%Y-%m-%dT%H")
    aps, bts = "/formations-securite/aps", "/bts/mos"
    snapshot = {
        "since": (now - timedelta(days=14)).isoformat(), "hours": [[stamp, 5, 2]],
        "courses": {"since": now.isoformat(), "hours": [[aps, stamp, 9, 4], ["/dirigeant", stamp, 2, 1]]},
    }
    class Reply:
        status_code = 200

        def json(self):
            return snapshot

    monkeypatch.setenv("VTC_FUNNEL_KEY", "fixture")
    monkeypatch.setattr(sources.requests, "get", lambda *args, **kwargs: Reply())
    with host.app.app_context():
        def count(kind, page, action, target=""):
            event = dict(kind=kind, page=page, action=action, label="Fiche", zone="content", target=target)
            site_audience.increment(site_audience.fields(event), now)

        count("click", aps, "course_form")
        count("start", "/bts", "bts_brochure", bts)
        count("lead", "/bts", "bts_brochure", bts)
        count("start", bts, "bts_brochure", bts)
        count("start", "/planning", "planning", aps)
        count("lead", "/planning", "planning", aps)
        for action in ("crm_course", "crm_vtc"):
            assert site_audience.fields(dict(kind="lead", page=aps, action=action, label="APS")) is None
        db = site_audience.connect()
        for _ in range(2):
            with db:
                db.execute("UPDATE vtc_form_sync SET attempted=0")
            site_audience.vtc_funnel.refresh(db)
        yesterday = now.date() - timedelta(days=1)
        old = site_audience.read_report(db, yesterday, yesterday, "", now)
        forms = site_audience.vtc_funnel.reports(db, yesterday, yesterday, {}, sources.PARIS, old)
        assert forms[aps]["started"] is None and forms[aps]["received"] is None
        assert forms["/vtc"]["received"] == 0
        db.close()

    site = client.get("/cockpit/api/view?period=jour").json["site"]
    courses = {c["path"]: c for c in site["courses"]}
    assert len(courses) == 28 and all(c["forms"] for c in courses.values())
    assert courses[aps]["information"] == courses[aps]["forms"]["clicks"] == 1
    assert (courses[aps]["forms"]["started"], courses[aps]["forms"]["received"]) == (9, 4)
    assert (courses[aps]["started"], courses[aps]["leads"]) == (10, 5)
    assert (courses[bts]["started"], courses[bts]["leads"], courses[bts]["shared"]) == (2, 1, 1)
    assert courses[bts]["native"][0]["received"] == 1
    assert courses["/vtc"]["forms"]["received"] == 2 and courses["/vaedirigeant"]["forms"]["received"] == 0
    assert sum(c["leads"] for c in courses.values()) == site["totals"]["leads"] == 9
    assert site["totals"]["clicks"] == 1
    page = client.get("/statistiques-site", query_string={"page": aps, "periode": 1})
    assert "Demandes reçues dans le CRM" in page.text and "Demande pour une session" in page.text
    assert "Formulaire VTC reçu par le CRM" not in page.text
    assert "Brochure BTS" in client.get("/statistiques-site?page=/bts/mos").text


def test_bad_course_snapshot_preserves_prior_counts(logged, monkeypatch):
    client, _ = logged
    now = datetime.now(sources.PARIS)
    stamp = now.strftime("%Y-%m-%dT%H")
    row = ["/dirigeant", stamp, 2, 1]
    payload = {"since": now.isoformat(), "hours": [], "courses": {"since": now.isoformat(), "hours": [row]}}
    class Reply:
        status_code = 200

        def json(self):
            return payload

    monkeypatch.setenv("VTC_FUNNEL_KEY", "fixture")
    monkeypatch.setattr(sources.requests, "get", lambda *args, **kwargs: Reply())
    with host.app.app_context():
        site_audience.increment(("view", "/dirigeant", "DESP", "", "", "", "", "mobile", "google"), now)
        db = site_audience.connect()
        site_audience.vtc_funnel.refresh(db)
        for rows in [[row, row], [["/vtc", stamp, 1, 1]], [["/dirigeant", stamp, -1, 0]],
                     [["/bts", stamp, 2, 1]], [["/dirigeant", stamp, True, 0]], "bad"]:
            with db:
                db.execute("UPDATE vtc_form_sync SET attempted=0")
            payload["courses"]["hours"] = rows
            site_audience.vtc_funnel.refresh(db)
            assert db.execute("SELECT SUM(received) FROM course_form_hours").fetchone()[0] == 1
        db.close()
    assert client.get("/cockpit/api/view?period=jour").json["site"]["totals"]["leads"] == 1
