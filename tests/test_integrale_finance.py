"""Integration with Plateforme Gestion's existing administrator login."""
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest

import app as platform
from services.integrale_finance import ASSETS


@pytest.fixture
def portal(monkeypatch):
    user = "finance-demo@example.invalid"
    password = secrets.token_urlsafe(24)
    monkeypatch.setattr(platform, "ADMIN_USER", user)
    monkeypatch.setattr(platform, "ADMIN_PASSWORD", password)
    monkeypatch.setitem(platform.app.config, "SECRET_KEY", secrets.token_hex(32))
    return platform.app.test_client(), {"email": user, "password": password}


@pytest.mark.parametrize("path", ["/finance/", "/finance/lecture/crm", "/finance/lecture/billing", "/finance/live.js",
                                  "/finance/live.css", "/finance/demo", *("/finance/" + f for f in sorted(ASSETS))])
def test_private_finance_paths(portal, path):
    client, _ = portal
    response = client.get(path)
    assert response.status_code == 302
    login = urlsplit(response.location)
    assert login.path == "/login"
    assert parse_qs(login.query)["next"] == [path]
    assert response.cache_control.no_store


def test_admin_opens_finance_from_home_then_signs_out(portal):
    client, credentials = portal
    response = client.post("/login", data=credentials, follow_redirects=True)
    assert response.status_code == 200 and b'href="/finance/"' in response.data
    page = client.get("/finance/")
    assert page.status_code == 200 and b'content="academy-readonly"' in page.data
    assert b'live.js' in page.data and b'fixture.js' not in page.data
    assert "connect-src 'self'" in page.headers["Content-Security-Policy"]
    page = client.get("/finance/demo")
    assert page.status_code == 200 and b'content="private-demo"' in page.data
    assert "connect-src 'none'" in page.headers["Content-Security-Policy"]
    for filename in ASSETS:
        asset = client.get("/finance/" + filename)
        assert asset.status_code == 200 and asset.cache_control.no_store
        assert asset.data
    assert client.get("/finance/app.js").mimetype in {"text/javascript", "application/javascript"}
    assert client.get("/finance/unknown-file").status_code == 404
    client.get("/logout")
    assert client.get("/finance/").status_code == 302


def test_finance_requires_the_platform_administrator(portal):
    client, credentials = portal
    client.post("/login", data=credentials)
    with client.session_transaction() as session:
        session["admin_email"] = "module-only@example.invalid"
    assert b'href="/finance/"' not in client.get("/").data
    assert client.get("/finance/").status_code == 403
    assert client.get("/finance/fixture.js").status_code == 403
    assert client.get("/finance/lecture/crm").status_code == 403
    assert client.get("/finance/lecture/billing").status_code == 403


def test_expired_session_goes_back_to_finance_after_login(portal):
    client, credentials = portal
    client.post("/login", data=credentials)
    with client.session_transaction() as session:
        session["admin_session_version"] = "expired-test-version"
    login = client.get("/finance/").location
    response = client.post(login, data=credentials, follow_redirects=True)
    assert response.status_code == 200 and response.request.path == "/finance/"


@pytest.fixture
def feeds(monkeypatch):
    from services import finance_sources as sources
    monkeypatch.setattr(sources, "_cache", {})
    return sources


def test_catalogue_skips_shared_ssiap_rosters_and_deleted_entries(monkeypatch, feeds):
    row = {"id": "platform-1", "slug": "ssiap-1", "centre": "paris", "sold": 9,
           "start": "2099-01-03", "end": "2099-01-20", "capacity": 12}
    catalogue = [row, dict(row, slug="recyclage-ssiap-1"), dict(row, deleted=True),
                 dict(row, visibility="closed"), dict(row, slug="remise-a-niveau-ssiap-1")]
    monkeypatch.delenv("FINANCE_BILLING_READ_KEY", raising=False)
    monkeypatch.setattr(feeds, "_fetch", lambda *_: {"sessions": catalogue, "version": 1})
    data = feeds.read("billing")
    assert data["kind"] == "catalogue" and "invoices" not in data
    assert len(data["sessions"]) == 1 and data["sessions"][0]["count"] == 9


def test_limited_forms_never_become_sales(monkeypatch, feeds):
    monkeypatch.delenv("FINANCE_CRM_READ_KEY", raising=False)
    monkeypatch.setenv("VTC_FUNNEL_KEY", secrets.token_hex(32))
    monkeypatch.setattr(feeds, "_fetch", lambda *_: {"hours": [["2026-10-28T17", 6, 3]],
                                                    "since": "2026-10-27T09:00:00+01:00"})
    data = feeds.read("crm")
    assert data["kind"] == "forms" and data["forms"] == {"2026-10-28": 3}
    assert "sales" not in data


def test_projection_and_scoped_access(monkeypatch, feeds, portal):
    common = {"version": 1, "as_of": "2026-12-01T10:00:00+01:00", "since": "2026-06-01", "excluded": 0}
    invoice = {"ref": "INV-1", "date": "2026-12-01", "amount": 1100, "status": "Émise", "channel": "CPF"}
    sale = {"ref": "CRM-1", "date": "2026-11-30", "course": "APS", "amount": 1100}
    private = "private@example.invalid"
    replies = {
        feeds.CRM: dict(common, source="crm", sales=[dict(sale, email=private)]),
        feeds.BILLING: dict(common, source="billing", sessions=[], invoices=[dict(invoice, email=private)])
    }
    monkeypatch.setattr(feeds, "_fetch", lambda url, token: replies[url])
    for key in ("FINANCE_CRM_READ_KEY", "FINANCE_BILLING_READ_KEY"):
        monkeypatch.setenv(key, secrets.token_hex(32))
    client, credentials = portal
    client.post("/login", data=credentials)
    for name in ("crm", "billing"):
        response = client.get("/finance/lecture/" + name)
        assert response.status_code == 200 and response.cache_control.no_store
        assert private.encode() not in response.data
        assert client.post("/finance/lecture/" + name).status_code == 405
    assert feeds.read("crm")["sales"] == [sale]
    assert feeds.read("billing")["invoices"][0]["amount"] == 1100
    assert client.get("/finance/lecture/other").status_code == 404


def test_missing_provider_cannot_be_read_as_zero(monkeypatch, feeds, portal):
    client, credentials = portal
    client.post("/login", data=credentials)
    monkeypatch.setattr(feeds, "_fetch", lambda *_: {})
    response = client.get("/finance/lecture/billing")
    assert response.status_code == 503
    assert response.get_json() == {"kind": "unavailable"}
