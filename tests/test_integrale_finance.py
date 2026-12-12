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


@pytest.mark.parametrize("path", ["/finance/", *("/finance/" + f for f in sorted(ASSETS))])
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


def test_expired_session_goes_back_to_finance_after_login(portal):
    client, credentials = portal
    client.post("/login", data=credentials)
    with client.session_transaction() as session:
        session["admin_session_version"] = "expired-test-version"
    login = client.get("/finance/").location
    response = client.post(login, data=credentials, follow_redirects=True)
    assert response.status_code == 200 and response.request.path == "/finance/"
