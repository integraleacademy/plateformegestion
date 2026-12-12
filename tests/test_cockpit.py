"""Integration checks with synthetic data, only in a temporary directory."""

import json
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

import app as host
from services import finance_sources, site_audience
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
    assert b"chatgpt.site" not in home.data and b'href="/finance/"' in home.data
    assert home.data.index(b"cockpit-entry") < home.data.index(b'<div class="grid">')
    for path in ("/cockpit/", "/cockpit"):
        r = c.get(path)
        assert r.status_code == 200 and r.cache_control.no_store and b"cockpit.js" in r.data
        assert b"demo" not in r.data and b"global-default-zoom" not in r.data
    with c.session_transaction() as s:
        s.pop("cockpit_access")
    assert "/login?next=/cockpit/" in c.get("/cockpit/").location
    assert c.get("/cockpit/api/view").status_code == 401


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
    monkeypatch.setattr(sources, "finance_read", lambda name: {"available": False})
    r = c.get("/cockpit/api/feeds")
    assert b"never-forward" not in r.data
    feeds = r.json["feeds"]
    assert feeds["contrats"]["values"] == {"a_traiter": 4, "signature_en_cours": 0}
    assert feeds["effectifs"]["values"] == {"a": 0}
    assert feeds["devis"]["values"] is None


def test_finance_only_uses_authorised_types(portal, monkeypatch):
    monkeypatch.delenv("FINANCE_CRM_READ_KEY", raising=False)
    assert sources.finance_read("ventes") == {"available": False}
    monkeypatch.setenv("FINANCE_CRM_READ_KEY", "test")
    monkeypatch.setattr(finance_sources, "read", lambda key: {"kind": "forms"})
    with pytest.raises(ValueError):
        sources.finance_read("ventes")
    monkeypatch.setattr(
        finance_sources,
        "read",
        lambda key: {
            "kind": "sales",
            "sales": [
                {"date": "2026-01-02", "amount": 5900, "ref": "private"},
                {"date": "2026-01-02", "amount": 4100, "ref": "private2"},
            ],
            "as_of": "2026-01-05T00:00:00+01:00",
            "since": "2026-01-01",
            "excluded": 0,
        },
    )
    totals = sources.finance_read("ventes")
    assert totals["days"]["2026-01-02"] == {"count": 2, "amount": 10000}
    assert "private" not in json.dumps(totals)


def test_failed_sources_expire(portal, monkeypatch):
    monkeypatch.setattr(sources.time, "monotonic", lambda: 1000)
    sources.cached("k", lambda: {"a": 4})
    monkeypatch.setattr(sources.time, "monotonic", lambda: 1100)
    old = sources.cached("k", lambda: None)
    assert old["stale"] and old["values"] == {"a": 4}
    monkeypatch.setattr(sources.time, "monotonic", lambda: 2000)
    assert sources.cached("k", lambda: None)["values"] is None
