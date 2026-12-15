"""Intégrale Achats. The only write to a bank is a receipt on an existing debit."""
import base64
import binascii
import fcntl
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import requests
from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, render_template, request, send_file, session

from . import achats_mail, achats_pdf, achats_qonto
from .register import PARIS

LOG = logging.getLogger("gunicorn.error")
BRIDGE = "https://gestionstagiaires-r5no.onrender.com/api/internal/achats"
NAMES = {"ISF": "Intégrale Sécurité Formations", "ISP": "Intégrale Sécurité Privée",
         "AGENCE": "Agence Intégrale", "GROUP": "Intégrale Group", "SCI": "Intégrale Développement"}
ADDRESSES = ("ecole@integraleacademy.com", "clement@integraleacademy.com")
ERRORS = {
    "organization_mismatch": "Le SIREN ne correspond pas à cette société.",
    "qonto_access": "Accès Qonto refusé. Vérifie les droits et la clé API.",
    "qonto_rate_limit": "Limite temporaire Qonto atteinte. Réessaie plus tard.",
    "already_attached": "Un justificatif est déjà présent sur cette dépense.",
    "transaction_changed": "La dépense a changé ou ne nécessite pas de justificatif.",
    "invalid_pdf": "PDF refusé ou protégé. Utilise un autre exemplaire.",
    "upload_rejected": "Qonto a refusé le justificatif. Vérifie le PDF.",
    "qonto_config": "Identifiants Qonto à vérifier.",
    "no_active_account": "Aucun compte bancaire actif.",
    "qonto_invalid_response": "Les données reçues de Qonto sont incomplètes.",
    "forbidden": "La connexion sécurisée à Gestion Stagiaires est à vérifier.",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vault(k TEXT PRIMARY KEY, value BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS debits(id TEXT PRIMARY KEY, company TEXT, day TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, fingerprint TEXT, day TEXT, payload TEXT,
    status TEXT NOT NULL, data BLOB, created INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS by_invoice ON docs(fingerprint) WHERE fingerprint!='';
CREATE TABLE IF NOT EXISTS seen(k TEXT PRIMARY KEY, day TEXT);
CREATE TABLE IF NOT EXISTS notices(k TEXT PRIMARY KEY, day TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS sends(tx TEXT PRIMARY KEY, doc TEXT NOT NULL UNIQUE,
    created INTEGER, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, at TEXT, label TEXT);
"""


class Problem(Exception):
    """Only operator-friendly, non-sensitive messages may cross this boundary."""


def now():
    return datetime.now(PARIS)


def stamp():
    return now().strftime("%d/%m/%Y à %H h %M")


def directory():
    root = Path(current_app.config["COCKPIT_STORE"]).parent / "achats"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@contextmanager
def database():
    with closing(sqlite3.connect(directory() / "achats.sqlite3", timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        with db:
            yield db


def get(db, key, default=""):
    row = db.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return row[0] if row else default


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))


def log(db, label):
    db.execute("INSERT INTO history(at,label) VALUES(?,?)", (stamp(), label))
    db.execute("DELETE FROM history WHERE id <= (SELECT max(id) FROM history)-500")


def box():
    try:
        return Fernet(os.environ["ACHATS_STORAGE_KEY"].encode())
    except (ValueError, KeyError, binascii.Error):
        raise Problem("Le chiffrement des documents doit être configuré.") from None


def save_access(db, key, values):
    record = box().encrypt(json.dumps(dict(values, key=key)).encode())
    db.execute("INSERT OR REPLACE INTO vault VALUES(?,?)", (key, record))
    put(db, "disabled:" + key, "0")
    put(db, "state:" + key, "Connexion vérifiée, analyse en attente")
    put(db, "cursor:" + key, "")
    put(db, "since:" + key, "")
    put(db, "due", "1")
    log(db, "Connexion vérifiée · " + key)


def builtin(key):
    if key == "ISF":
        return len(os.getenv("ACHATS_BRIDGE_KEY", "")) >= 32
    # Only an exact match to one of the two approved Workspace mailboxes.
    return (key in ADDRESSES and os.getenv("FROM_EMAIL", "").strip().lower() == key
            and os.getenv("SMTP_SERVER", "smtp.gmail.com") == "smtp.gmail.com"
            and bool(re.fullmatch(r"[a-zA-Z0-9]{16}", os.getenv("EMAIL_PASSWORD", "").replace(" ", ""))))


def enabled(db, key):
    # A rejected existing app password needs operator action. Do not retry at every cycle.
    if key in ADDRESSES and get(db, "state:" + key).startswith("Échec · Connexion Gmail refusée"):
        return False
    return bool(get(db, "disabled:" + key) not in ("1", "denied") and
                (builtin(key) or db.execute("SELECT 1 FROM vault WHERE k=?", (key,)).fetchone()))


def access(db, key):
    if not enabled(db, key):
        raise Problem("Connexion à configurer.")
    row = db.execute("SELECT value FROM vault WHERE k=?", (key,)).fetchone()
    if row:
        try:
            values = json.loads(box().decrypt(row[0]))
            if values.pop("key") != key:
                raise InvalidToken
            return values
        except InvalidToken:
            raise Problem("Connexion à renouveler.") from None
    if key in ADDRESSES:
        return {"password": os.environ["EMAIL_PASSWORD"]}
    return {}


def lock():
    handle = (directory() / ".sync.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def bank(code, payload, config):
    if code != "ISF":
        return achats_qonto.perform(payload, config["login"], config["secret"], config["siren"], directory())
    raw = json.dumps(payload, separators=(",", ":")).encode()
    ts = str(int(time.time()))
    key = os.environ.get("ACHATS_BRIDGE_KEY", "")
    if len(key) < 32:
        return {"error": "qonto_config"}, 503
    signature = hmac.new(key.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    try:
        response = requests.post(BRIDGE, data=raw, headers={"Content-Type": "application/json",
            "X-Achats-Time": ts, "X-Achats-Signature": signature}, timeout=(5, 65), allow_redirects=False)
        result = response.json()
        if isinstance(result, dict):
            return result, response.status_code
    except (requests.RequestException, ValueError):
        pass
    return {"error": "upload_uncertain" if payload["action"] == "attach" else "qonto_unavailable"}, 502


def normalized(value):
    return re.sub("[^A-Z0-9]", "", unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper())


def page_of_debits(code, config, page):
    result, status = bank(code, {"action": "list", "page": page}, config)
    if status != 200 or not isinstance(result.get("transactions"), list):
        raise Problem(ERRORS.get(result.get("error"), "Lecture Qonto indisponible. Réessaie plus tard."))
    expected = "840899884" if code == "ISF" else config["siren"]
    if result.get("registration") != expected:
        raise Problem(ERRORS["organization_mismatch"])
    if code != "ISF" and normalized(NAMES[code]) not in normalized(result.get("organization", "")):
        raise Problem("La raison sociale Qonto ne correspond pas à la société choisie.")
    return result


def import_bank(code):
    with database() as db:
        config = access(db, code)
    rows = {}
    for page in range(1, 101):
        batch = page_of_debits(code, config, page)
        for tx in batch["transactions"]:
            tx["company"] = code
            tx["id"] = code + "-" + tx["id"]
            rows[tx["id"]] = tx
        if batch.get("more") is False:
            break
    else:
        raise Problem("Trop d’opérations. Les données précédentes ont été conservées.")
    with database() as db:
        # Replace a snapshot only once every page has been verified.
        db.execute("DELETE FROM debits WHERE company=?", (code,))
        db.executemany("INSERT INTO debits VALUES(?,?,?,?)", [
            (tx["id"], code, tx["day"], json.dumps(tx)) for tx in rows.values()])
        for tx in rows.values():
            if tx["attached"]:
                db.execute("UPDATE docs SET status='attached' WHERE id=(SELECT doc FROM sends WHERE tx=?)", (tx["id"],))
                db.execute("UPDATE sends SET state='attached' WHERE tx=?", (tx["id"],))
        required = sum(not t["excluded"] or t["attached"] for t in rows.values())
        missing = sum(not t["excluded"] and not t["attached"] for t in rows.values())
        put(db, "state:" + code, f"Vérifié le {stamp()} · {len(rows)} débits")
        log(db, f"{code} · {len(rows)} débits, {missing} justificatifs manquants")
    LOG.info("Achats audit %s debits=%d tracked=%d missing=%d", code, len(rows), required, missing)


TRUSTED_SUPPLIERS = {
    "bruneau.fr": "BRUNEAU", "electrodepot.eu": "ELECTRODEPOT", "boulanger.com": "BOULANGER",
    "leroymerlin.fr": "LEROYMERLIN", "123elec.com": "123ELEC", "ionos.fr": "IONOS",
    "free-mobile.fr": "FREEMOBILE", "nespresso.com": "NESPRESSO", "canva.com": "CANVA",
    "vinci-autoroutes.com": "ULYS", "optilib.fr": "OPTILIB", "filiz.fr": "FILIZ",
}


def trusted_invoice(sender, supplier):
    domain = sender.rsplit("@", 1)[-1]
    name = re.sub(r"\b(SASU?|SARL|SA|GMBH|FRANCE)\b", " ", supplier.upper())
    return any((domain == site or domain.endswith("." + site)) and normalized(name) == label
               for site, label in TRUSTED_SUPPLIERS.items())


def ingest(filename, data, source, link="", key="", day="", sender=""):
    digest = hashlib.sha256(data).hexdigest()
    with database() as db:
        if db.execute("SELECT 1 FROM docs WHERE id=?", (digest,)).fetchone():
            return "duplicate"
    doc = achats_pdf.parse_pdf(data, filename)
    if doc["kind"] == "ignore":
        return "ignore"
    fingerprint = ""
    if doc["company"] and doc["supplier"] and doc["number"]:
        fingerprint = "|".join(normalized(doc[k]) for k in ("company", "supplier", "number"))
    doc.update(id=digest, filename=filename[:180], source=source, link=link)
    doc["verified"] = key.endswith(":ok") and trusted_invoice(sender, doc["supplier"])
    encrypted = box().encrypt(data)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM docs WHERE id=? OR (fingerprint!='' AND fingerprint=?)",
                      (digest, fingerprint)).fetchone():
            return "duplicate"
        # Stop collecting before consuming space needed by the rest of the platform.
        space = os.statvfs(directory())
        if space.f_bavail * space.f_frsize < 100 * 1024 * 1024:
            raise Problem("Espace disque insuffisant pour les justificatifs.")
        db.execute("INSERT INTO docs VALUES(?,?,?,?,'ready',?,?)", (digest, fingerprint, day or now().date().isoformat(),
                   json.dumps(doc), encrypted, int(time.time())))
    return "added"


def import_mail(address):
    today = now().date()
    with database() as db:
        password = access(db, address)["password"]
        cursor = get(db, "cursor:" + address)
        start = get(db, "since:" + address)
        since = max(today - timedelta(days=89), datetime.fromisoformat(start).date()) if start else today - timedelta(days=89)
    counts = Counter()

    def receive(key, sender, subject, day, link, filename, data):
        ident = hashlib.sha256((address + ":" + key).encode()).hexdigest()
        with database() as db:
            if db.execute("SELECT 1 FROM seen WHERE k=?", (ident,)).fetchone():
                return
        if data is not None:
            counts[ingest(filename, data, address, link, key, day, sender)] += 1
        with database() as db:
            if data is None:
                db.execute("INSERT OR IGNORE INTO notices VALUES(?,?,?)", (ident, day, json.dumps(
                    dict(day=day, sender=sender, subject=subject, link=link, source=address))))
                counts["notices"] += 1
            db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)", (ident, day))

    for _ in range(12):
        cursor = achats_mail.collect(address, password, since, cursor, receive)
        with database() as db:
            put(db, "cursor:" + address, cursor)
            put(db, "since:" + address, since.isoformat() if cursor else (today - timedelta(days=3)).isoformat())
            if not cursor:
                break
    with database() as db:
        summary = f"{counts['added']} PDF ajoutés, {counts['notices']} avis, {counts['duplicate']} doublons écartés"
        put(db, "state:" + address, ("Suite en attente · " if cursor else "Vérifié le " + stamp() + " · ") + summary)
        log(db, f"{address} · {summary}")
    LOG.info("Achats mail %d added=%d notices=%d duplicates=%d", ADDRESSES.index(address),
             counts["added"], counts["notices"], counts["duplicate"])
    return not cursor


def dashboard_rows(db):
    sent = {r["tx"]: dict(r) for r in db.execute("SELECT * FROM sends")}
    docs = [dict(json.loads(r["payload"]), status=r["status"]) for r in
            db.execute("SELECT payload,status FROM docs ORDER BY day DESC,created DESC")]
    by_amount = defaultdict(list)
    for doc in docs:
        if doc["status"] == "ready" and doc["cents"]:
            by_amount[doc["cents"]].append(doc)
    rows, contenders = [], Counter()
    for r in db.execute("SELECT payload FROM debits ORDER BY day DESC,id"):
        tx = json.loads(r[0])
        entry = sent.get(tx["id"])
        status = "attached" if tx["attached"] else "excluded" if tx["excluded"] else "missing"
        if entry and status == "missing":
            status = "pending" if entry["state"] == "pending" and time.time() - entry["created"] < 3600 else "uncertain"
        tx.update(match=entry["doc"] if entry else "", score=0, status=status)
        # Even debits with existing receipts count when checking for ambiguous same-value purchases.
        check = dict(tx, attached=False, excluded=False)
        matches = [(achats_pdf.match_score(d, check), d["id"]) for d in by_amount.get(tx["cents"], ())]
        matches = [(score, docid) for score, docid in matches if score]
        contenders.update(docid for _, docid in matches)
        if matches and status == "missing":
            score, match = max(matches)
            tx.update(status="review", score=score if len(matches) == 1 else min(score, 85), match=match)
        rows.append(tx)
    for tx in rows:
        if tx["score"] >= 90 and contenders[tx["match"]] != 1:
            tx["score"] = 85
    return rows, docs


def pdf_data(db, docid):
    row = db.execute("SELECT data FROM docs WHERE id=?", (docid,)).fetchone()
    if not row:
        abort(404)
    try:
        data = box().decrypt(row["data"])
    except InvalidToken:
        raise Problem("Impossible de déchiffrer ce justificatif.") from None
    if hashlib.sha256(data).hexdigest() != docid:
        raise Problem("Empreinte du PDF non conforme.")
    return data


def submit(txid, docid, automatic=False):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM debits WHERE id=?", (txid,)).fetchone()
        doc = db.execute("SELECT payload FROM docs WHERE id=? AND status='ready'", (docid,)).fetchone()
        if not row or not doc:
            raise Problem("Justificatif ou transaction déjà traité ou indisponible.")
        tx, doc = json.loads(row[0]), json.loads(doc[0])
        code = tx["company"]
        if (tx["attached"] or tx["excluded"] or tx["currency"] != "EUR"
                or doc["company"] not in ("", code) or doc["currency"] not in ("", tx["currency"])
                or doc["cents"] not in (0, tx["cents"])):
            raise Problem("Vérifie la société, le montant, la devise et le statut du débit.")
        if automatic and (get(db, "auto") != "1" or not doc.get("verified") or achats_pdf.match_score(doc, tx) < 90):
            raise Problem("Le rattachement requiert une validation.")
        config = access(db, code)
        pdf = pdf_data(db, docid)
        try:
            db.execute("INSERT INTO sends VALUES(?,?,?,'uncertain')", (txid, docid, int(time.time())))
        except sqlite3.IntegrityError:
            raise Problem("Une transmission a déjà été lancée pour cette opération.") from None
        db.execute("UPDATE docs SET status='uncertain' WHERE id=?", (docid,))
    # A worker restart after this point must never replay an upload automatically.
    payload = {"action": "attach", "id": txid.split("-", 1)[1], "cents": tx["cents"],
               "day": tx["day"], "pdf": base64.b64encode(pdf).decode()}
    try:
        result, status = bank(code, payload, config)
    except Exception:
        result, status = {"error": "upload_uncertain"}, 502
    failure = None
    with database() as db:
        error = result.get("error")
        if status == 200 and result.get("ok") is True:
            db.execute("UPDATE sends SET state='pending' WHERE tx=?", (txid,))
            db.execute("UPDATE docs SET status='pending' WHERE id=?", (docid,))
            put(db, "due", "1")
            log(db, code + " · PDF transmis " + ("automatiquement" if automatic else "après validation") +
                " · confirmation Qonto en attente · " + docid[:8])
        elif error in ERRORS:
            db.execute("DELETE FROM sends WHERE tx=?", (txid,))
            db.execute("UPDATE docs SET status='ready' WHERE id=?", (docid,))
            if error in ("already_attached", "transaction_changed"):
                put(db, "due", "1")
            failure = ERRORS[error]
            log(db, code + " · " + failure)
        else:
            failure = "Envoi à vérifier dans Qonto. Renvoi bloqué pour éviter un doublon."
            log(db, code + " · " + failure)
    if failure:
        raise Problem(failure)


def record_failure(key, err):
    safe = isinstance(err, (Problem, achats_mail.MailError))
    message = str(err) if safe else "Lecture interrompue. Vérifie la connexion."
    with database() as db:
        if key in ADDRESSES and isinstance(err, achats_mail.MailError) and message.startswith("Connexion Gmail refusée"):
            put(db, "disabled:" + key, "denied")
        put(db, "state:" + key, "Échec · " + message)
        log(db, key + " · " + message)
    tag = key if key in NAMES else "mail" + str(ADDRESSES.index(key))
    LOG.warning("Achats %s %s", tag, message if safe else type(err).__name__)


def sync():
    start = now()
    with database() as db:
        keys = [k for k in (*NAMES, *ADDRESSES) if enabled(db, k)]
        put(db, "due", "0")
        log(db, "Début du contrôle des 90 derniers jours")
        cutoff = (start.date() - timedelta(days=89)).isoformat()
        for table in ("debits", "notices", "seen"):
            db.execute("DELETE FROM " + table + " WHERE day<?", (cutoff,))
        db.execute("DELETE FROM docs WHERE created<?", (int(time.time()) - 90 * 86400,))
        db.execute("DELETE FROM sends WHERE created<?", (int(time.time()) - 180 * 86400,))
    good, complete = set(), True
    for key in keys:
        try:
            if key in NAMES:
                import_bank(key)
            elif not import_mail(key):
                complete = False
                continue
            good.add(key)
        except Exception as exc:
            record_failure(key, exc)
    with database() as db:
        rows, docs = dashboard_rows(db)
        fresh = {r["id"] for r in db.execute("SELECT id FROM docs WHERE created>?", (int(get(db, "auto_since", "0")),))}
        mail_docs = {d["id"] for d in docs if d.get("verified") and d["source"] in good.intersection(ADDRESSES)}
        auto = get(db, "auto") == "1"
        success = len(good) == len(keys) and complete
        if not complete:
            put(db, "due", "1")
        if "ISF" not in good and "ISF" in keys and not get(db, "audited") and int(get(db, "backoff", "0")) < 7:
            put(db, "due", "1")
        put(db, "last", stamp())
        put(db, "cycle", (start - timedelta(hours=6)).date().isoformat())
        put(db, "failures", int(not success))
        put(db, "backoff", 0 if success else min(7, 1 + int(get(db, "backoff", "0"))))
        count = sum(t["status"] == "review" for t in rows)
        label = "Contrôle terminé" if success else "Contrôle partiel · voir Connexions"
        log(db, f"{label} · {count} rapprochements proposés")
        if success and good.intersection(NAMES):
            put(db, "audited", "1")
            if good.intersection(ADDRESSES) and not get(db, "auto"):
                # The initial 90-day import is always read-only. Only later, new invoices qualify.
                put(db, "auto", "1")
                put(db, "auto_since", int(time.time()))
                log(db, "Contrôle initial terminé · association des nouvelles factures vérifiées activée")
    LOG.info("Achats sync sources=%d ok=%d documents=%d proposals=%d", len(keys), len(good), len(docs), count)
    if auto and success:
        for tx in rows:
            if (tx["score"] >= 90 and tx["company"] in good and tx["match"] in fresh & mail_docs
                    and tx["status"] == "review"):
                try:
                    submit(tx["id"], tx["match"], True)
                except Problem:
                    break


def run(app, handle):
    with handle, app.app_context():
        try:
            sync()
        except Exception as exc:
            LOG.error("Achats synchronisation interrompue (%s)", type(exc).__name__)
            with database() as db:
                log(db, "Synchronisation interrompue. Nouvelle tentative programmée.")
                put(db, "failures", "1")


def launch(scheduled=False):
    handle = lock()
    if handle is None:
        return False
    try:
        with database() as db:
            delta = int(time.time()) - int(get(db, "attempt", "0"))
            cycle = (now() - timedelta(hours=6)).date().isoformat()
            retry = min(4 * 3600, 180 * (2 ** min(int(get(db, "backoff", "0")), 7)))
            if scheduled and (delta < 60 or (get(db, "cycle") == cycle and get(db, "due") != "1"
                              and (get(db, "failures") != "1" or delta < retry))):
                handle.close()
                return False
            if not scheduled and delta < 15:
                raise Problem("Une synchronisation vient de démarrer. Réessaie dans quelques instants.")
            if not scheduled:
                for address in ADDRESSES:
                    if not get(db, "cursor:" + address):
                        put(db, "since:" + address, "")
            put(db, "attempt", int(time.time()))
        threading.Thread(target=run, args=(current_app._get_current_object(), handle),
                         name="achats-sync", daemon=True).start()
        return True
    except Exception:
        handle.close()
        raise


def start(app):
    """One durable daily cycle for all Gunicorn workers, with bounded retries."""
    def tick():
        time.sleep(12)
        while True:
            try:
                with app.app_context():
                    launch(scheduled=True)
            except Exception as exc:
                LOG.error("Achats planification interrompue (%s)", type(exc).__name__)
            time.sleep(60)

    if not app.testing and os.getenv("ACHATS_STORAGE_KEY"):
        threading.Thread(target=tick, name="achats-clock", daemon=True).start()


def view():
    handle = lock()
    if handle:
        handle.close()
    with database() as db:
        def state(k):
            on = enabled(db, k)
            return dict(connected=on, status=get(db, "state:" + k, "En attente de vérification") if on or get(db, "disabled:" + k) == "denied" or (k in ADDRESSES and get(db, "disabled:" + k) != "1" and get(db, "state:" + k).startswith("Échec")) else "À connecter")
        txs, docs = dashboard_rows(db)
        return dict(today=now().date().isoformat(), running=handle is None, last=get(db, "last"),
                    auto=get(db, "auto") == "1", waiting=not get(db, "auto"),
                    companies=[dict(code=k, name=v, bridge=k == "ISF", **state(k)) for k, v in NAMES.items()],
                    mailboxes=[dict(address=k, **state(k)) for k in ADDRESSES], transactions=txs, docs=docs,
                    notices=[json.loads(r[0]) for r in db.execute("SELECT payload FROM notices ORDER BY day DESC")],
                    events=[dict(r) for r in db.execute("SELECT at,label FROM history ORDER BY id DESC LIMIT 100")])


def change(payload):
    action = payload.get("action")
    if action == "sync":
        if not launch():
            raise Problem("Contrôle déjà en cours.")
        return "Contrôle lancé."
    handle = lock()
    if handle is None:
        raise Problem("Contrôle déjà en cours. Réessaie après la synchronisation.")
    with handle:
        def field(name, limit=200):
            value = payload.get(name)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise Problem("Information absente ou incorrecte.")
            return value.strip()

        if action == "attach":
            submit(field("tx"), field("doc"))
            return "Justificatif transmis. Confirmation de Qonto en attente."
        if action == "upload":
            try:
                data = base64.b64decode(field("pdf", 7 * 1024 * 1024), validate=True)
            except (ValueError, binascii.Error):
                raise Problem("Fichier illisible.") from None
            name = Path(field("filename", 255)).name
            if not data.startswith(b"%PDF-") or len(data) > 5 * 1024 * 1024 or b"%%EOF" not in data[-2048:]:
                raise Problem("Utilise un PDF de 5 Mo maximum.")
            status = ingest(name, data, "Import manuel")
            if status == "ignore":
                raise Problem("Ce document ne semble pas être une facture ou un reçu.")
            if status == "duplicate":
                return "Déjà enregistré. Aucun doublon ajouté."
            with database() as db:
                log(db, "Ajout manuel d’un justificatif")
            return "PDF ajouté. Vérifie le rapprochement."
        if action == "gmail":
            key = field("address").lower()
            if key not in ADDRESSES:
                raise Problem("Boîte mail inconnue.")
            values = {"password": field("password", 32).replace(" ", "")}
            achats_mail.verify(key, **values)
        elif action == "qonto":
            key = field("company")
            if key not in NAMES or key == "ISF":
                raise Problem("Cette connexion est gérée par Gestion Stagiaires.")
            values = {name: field(name) for name in ("login", "secret", "siren")}
            if (not re.fullmatch(r"[0-9]{9}", values["siren"]) or values["siren"] == "840899884"
                    or not all(re.fullmatch(r"[!-~]+", v) for v in values.values())):
                raise Problem("Vérifie le SIREN, l’identifiant et la clé API de la société.")
            page_of_debits(key, values, 1)
        if action in ("gmail", "qonto"):
            with database() as db:
                save_access(db, key, values)
                if get(db, "auto") != "0":
                    put(db, "auto", "")
            return "Connexion validée. Contrôle en lecture seule programmé dans la minute."
        with database() as db:
            if action == "disconnect":
                key = field("key")
                if key not in (*ADDRESSES, *NAMES) or key == "ISF":
                    raise Problem("Connexion non modifiable depuis cette page.")
                db.execute("DELETE FROM vault WHERE k=?", (key,))
                put(db, "disabled:" + key, "1")
                put(db, "auto", "0")
                log(db, "Déconnexion · " + key)
                return "Connexion supprimée. Les éléments déjà collectés restent visibles pendant 90 jours."
            if action == "auto" and type(payload.get("enabled")) is bool:
                on = payload["enabled"]
                if on and (get(db, "audited") != "1" or get(db, "failures") == "1"
                           or get(db, "due") == "1" or not any(enabled(db, x) for x in ADDRESSES)):
                    raise Problem("Connecte Gmail et termine un contrôle Qonto sans erreur avant l’activation.")
                put(db, "auto", int(on))
                put(db, "auto_since", int(time.time()))
                log(db, "Rattachement automatique " + ("activé" if on else "désactivé"))
                return "Paramètre enregistré."
            if action in ("ignore", "restore"):
                target, origin = ("ignored", "ready") if action == "ignore" else ("ready", "ignored")
                if not db.execute("UPDATE docs SET status=? WHERE id=? AND status=?",
                                  (target, field("doc"), origin)).rowcount:
                    raise Problem("Document indisponible ou déjà traité.")
                log(db, "Document " + ("écarté" if action == "ignore" else "restauré") + " · " + field("doc")[:8])
                return "Document mis à jour."
        raise Problem("Action inconnue.")


def install(bp):
    @bp.get("/achats", strict_slashes=False)
    def achats_home():
        return render_template("cockpit/achats.html", csrf=session["cockpit_csrf"])

    @bp.get("/achats/api")
    def achats_read():
        return view()

    @bp.get("/achats/pdf/<docid>")
    def achats_pdf_view(docid):
        with database() as db:
            try:
                data = pdf_data(db, docid)
            except Problem:
                abort(409)
        return send_file(io.BytesIO(data), mimetype="application/pdf", download_name="justificatif.pdf",
                         conditional=False, etag=False)

    @bp.post("/achats/api")
    def achats_write():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or (request.content_length > 32768 and payload.get("action") != "upload"):
            abort(400)
        try:
            return dict(ok=True, message=change(payload))
        except (Problem, achats_mail.MailError) as exc:
            return dict(error=str(exc)), 400
