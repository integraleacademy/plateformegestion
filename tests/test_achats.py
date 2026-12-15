"""Private cockpit integration tests with isolated storage and synthetic mail and bank."""
import base64
import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from flask import Flask, session

from services import cockpit
from services.cockpit import achats as a

ROOT = "/cockpit/achats"
API = ROOT + "/api"


@pytest.fixture
def client(tmp_path, monkeypatch):
    flask = Flask("achats", template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
    flask.config.update(TESTING=True, SECRET_KEY=secrets.token_urlsafe())
    admin = "test@example.invalid"
    host = SimpleNamespace(ADMIN_USER=admin, DATA_DIR=tmp_path, is_admin_session_valid=lambda: session.get("admin"))
    cockpit.install(flask, host)
    monkeypatch.setenv("ACHATS_BRIDGE_KEY", secrets.token_hex(32))
    monkeypatch.setenv("ACHATS_STORAGE_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("FROM_EMAIL", raising=False)
    monkeypatch.setattr(a.requests, "post", Mock(side_effect=AssertionError("network")))
    with flask.app_context():
        c = flask.test_client()
        assert c.get(API).status_code == 403
        with c.session_transaction() as s:
            s.update(admin=True, admin_email=admin)
        with flask.test_request_context("/"):
            cockpit.start_access()
            creds = dict(session)
        with c.session_transaction() as s:
            s.update(creds)
        c.environ_base["HTTP_X_COCKPIT_TOKEN"] = creds["cockpit_csrf"]
        yield c


def debit(**kw):
    return dict(dict(id="example", cents=1200, currency="EUR", label="CB BRUNEAU", attached=False,
                     excluded=False, day=a.now().date().isoformat()), **kw)


def response(*rows, **kw):
    return dict(dict(registration="840899884", organization=a.NAMES["ISF"],
                     transactions=list(rows), more=False), **kw), 200


def invoice(**kw):
    return dict(dict(supplier="BRUNEAU", company="ISF", number="B1234", day=debit()["day"], cents=1200,
                     currency="EUR", kind="invoice", vat=200, reason=""), **kw)


PDF = b"%PDF-1.6\n" + b"0" * 38000 + b"%%EOF"


def sample(client, monkeypatch, rows=None, doc=None):
    rows = rows or [debit()]
    monkeypatch.setattr(a, "bank", lambda *args: response(*rows))
    monkeypatch.setattr(a.achats_pdf, "parse_pdf", lambda *args: doc or invoice())
    a.import_bank("ISF")
    payload = dict(action="upload", pdf=base64.b64encode(PDF).decode(), filename="facture.pdf")
    assert client.post(API, json=payload).status_code == 200
    assert "doublon" in client.post(API, json=payload).json["message"]
    view = client.get(API).json
    assert len(view["docs"]) == 1
    return view["transactions"][0], view["docs"][0]


def test_gate_and_headers(client):
    assert client.get(ROOT).status_code == 200
    assert client.get(ROOT).cache_control.no_store
    assert client.post(API, json={"action": "sync"}, headers={"X-Cockpit-Token": "invalid"}).status_code == 403
    assert client.post(API, json={"action": "sync"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(API, json={"action": "auto", "enabled": True}).status_code == 400
    assert client.post(API, json={"action": "sync", "a": "x"*35000}).status_code == 400
    assert client.post(API, json={"action": "qonto", "company": "ISF"}).status_code == 400
    assert client.get(API).json["transactions"] == []
    with client.session_transaction() as s:
        s.pop("cockpit_access")
    assert client.get(API).status_code == 401


def test_bridge_signature(client, monkeypatch):
    def post(url, data, headers, **options):
        assert url == a.BRIDGE and not options["allow_redirects"]
        signed = headers["X-Achats-Time"].encode() + b"." + data
        assert hmac.compare_digest(headers["X-Achats-Signature"], hmac.new(
            a.os.environ["ACHATS_BRIDGE_KEY"].encode(), signed, hashlib.sha256).hexdigest())
        assert json.loads(data)["action"] == "list"
        return SimpleNamespace(status_code=200, json=lambda: response(debit())[0])
    monkeypatch.setattr(a.requests, "post", post)
    a.sync()
    assert client.get(API).json["transactions"][0]["status"] == "missing"


def test_submit_once_then_confirm(client, monkeypatch):
    tx, doc = sample(client, monkeypatch)
    assert tx["score"] >= 90 and tx["match"] == doc["id"]
    assert client.get(ROOT + "/pdf/" + doc["id"]).data == PDF
    assert PDF not in (a.directory() / "achats.sqlite3").read_bytes()
    post = Mock(return_value=({"ok": True}, 200))
    monkeypatch.setattr(a, "bank", post)
    payload = {"action": "attach", "doc": doc["id"], "tx": tx["id"]}
    assert client.post(API, json=payload).status_code == 200
    assert client.post(API, json=payload).status_code == 400
    assert post.call_count == 1
    assert client.get(API).json["transactions"][0]["status"] == "pending"
    monkeypatch.setattr(a, "bank", lambda *args: response(debit(attached=True)))
    a.import_bank("ISF")
    assert client.get(API).json["docs"][0]["status"] == "attached"


def test_lock_ambiguous_and_unknown_delivery(client, monkeypatch):
    tx, doc = sample(client, monkeypatch, rows=[debit(), debit(id="also")])
    assert tx["score"] < 90
    payload = dict(action="attach", tx=tx["id"], doc=doc["id"])
    post = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(a, "bank", post)
    with a.lock():
        assert client.get(API).json["running"]
        assert client.post(API, json=payload).status_code == 400
        assert not post.called
    for _ in range(2):
        assert client.post(API, json=payload).status_code == 400
    assert post.call_count == 1 and client.get(API).json["docs"][0]["status"] == "uncertain"


@pytest.mark.parametrize("changes", [dict(company="ISP"), dict(cents=1201), dict(currency="USD")])
def test_reject_incompatible(client, monkeypatch, changes):
    tx, doc = sample(client, monkeypatch, doc=invoice(**changes))
    assert tx["status"] == "missing"
    assert client.post(API, json=dict(action="attach", tx=tx["id"], doc=doc["id"])).status_code == 400


def test_partial_fetch_not_committed(client, monkeypatch):
    sample(client, monkeypatch)
    monkeypatch.setattr(a, "bank", Mock(side_effect=[response(debit(id="first"), more=True),
                                                    ({"error": "qonto_access"}, 403)]))
    a.sync()
    assert client.get(API).json["transactions"][0]["id"] == "ISF-example"
    assert "Échec" in client.get(API).json["companies"][0]["status"]


def test_mail_and_secrets(client, monkeypatch):
    address = a.ADDRESSES[0]
    password = secrets.token_hex(8)
    monkeypatch.setattr(a.achats_mail, "verify", lambda *args, **kw: None)
    monkeypatch.setattr(a.achats_pdf, "parse_pdf", lambda *args: invoice())
    def fake_mail(addr, pwd, since, cursor, receive):
        assert addr == address and pwd == password
        assert since >= a.now().date() - timedelta(days=89)
        receive("m1:ok", "sender@bruneau.fr", "Facture", debit()["day"], "", "a.pdf", PDF)
        receive("m2", "sender@test.invalid", "Avis", debit()["day"], "", "", None)
        return ""
    monkeypatch.setattr(a.achats_mail, "collect", fake_mail)
    sent = []
    def remote(code, payload, config):
        if payload["action"] == "list":
            return response(debit())
        sent.append(payload)
        return {"ok": True}, 200
    monkeypatch.setattr(a, "bank", remote)
    assert client.post(API, json=dict(action="gmail", address=address, password=password)).status_code == 200
    a.sync()
    a.sync()
    view = client.get(API).json
    assert view["auto"] and not sent
    assert len(view["docs"]) == len(view["notices"]) == 1
    assert password not in json.dumps(view) and password.encode() not in (a.directory() / "achats.sqlite3").read_bytes()
    assert client.post(API, json=dict(action="auto", enabled=True)).status_code == 200
    a.sync()
    assert not sent
    with a.database() as db:
        a.put(db, "auto_since", "1")
    a.sync()
    assert len(sent) == 1 and sent[0]["action"] == "attach"
    assert client.post(API, json=dict(action="disconnect", key=address)).status_code == 200
    assert not client.get(API).json["mailboxes"][0]["connected"]


def test_sender_and_domain():
    verify = a.achats_mail.verified_domain
    valid = {"Authentication-Results": "mx.google.com; dkim=pass; dmarc=pass (p=REJECT) header.from=bruneau.fr"}
    assert verify(valid, "facturation@bruneau.fr")
    assert not verify(valid, "sender@unknown.fr")
    assert not verify({}, "sender@bruneau.fr")
    assert not verify({"Authentication-Results": "mx.test; dmarc=pass header.from=bruneau.fr"}, "billing@bruneau.fr")
    assert a.trusted_invoice("info@services.boulanger.com", "Boulanger SA")
    assert not a.trusted_invoice("info@notboulanger.com", "Boulanger SA")
    assert not a.trusted_invoice("info@bruneau.fr", "Boulanger SA")


def test_untrusted_or_review_stays_manual(client, monkeypatch):
    address = a.ADDRESSES[0]
    with a.database() as db:
        a.save_access(db, address, {"password": secrets.token_hex(8)})
        a.put(db, "auto", "1")
    post = Mock(side_effect=lambda *args: response(debit()))
    monkeypatch.setattr(a, "bank", post)
    monkeypatch.setattr(a.achats_pdf, "parse_pdf", lambda *args: invoice())
    def fake_mail(addr, pwd, since, cursor, receive):
        receive("m1", "sender@bruneau.fr", "Facture", debit()["day"], "", "a.pdf", PDF)
        return ""
    monkeypatch.setattr(a.achats_mail, "collect", fake_mail)
    a.sync()
    assert client.get(API).json["transactions"][0]["status"] == "review"
    assert post.call_count == 1
    assert post.call_args.args[1]["action"] == "list"


def test_rejected_google_access_is_not_retried(client, monkeypatch):
    address = a.ADDRESSES[0]
    monkeypatch.setenv("FROM_EMAIL", address)
    monkeypatch.setenv("EMAIL_PASSWORD", secrets.token_hex(8))
    monkeypatch.setenv("SMTP_SERVER", "smtp.gmail.com")
    rejected = Mock(side_effect=a.achats_mail.MailError("Connexion Gmail refusée."))
    monkeypatch.setattr(a.achats_mail, "collect", rejected)
    monkeypatch.setattr(a, "bank", lambda *args: response(debit()))
    a.sync()
    a.sync()
    assert rejected.call_count == 1
    assert not client.get(API).json["mailboxes"][0]["connected"]
    assert client.get(API).json["mailboxes"][0]["status"].startswith("Échec")
