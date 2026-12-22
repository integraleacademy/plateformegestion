"""A3P travel expenses. A classroom link is write-only. No claims in sessions.json."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
import hmac
import json
import re
import secrets
import shutil
import sqlite3
import threading
import time

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import RequestEntityTooLarge

from .a3p_fees_pdf import InvalidReceipt, sheet

bp = Blueprint("a3p_fees", __name__)
PARIS = ZoneInfo("Europe/Paris")
STATUSES = {"pending": "À contrôler", "approved": "Validée", "paid": "Remboursée", "rejected": "Refusée"}
LIMIT = 32 * 1024 * 1024
FILE_LIMIT = 8 * 1024 * 1024
MAX_TRIPS = 12
MAX_RECEIPTS = 10
DEFAULT_RATE = 30  # cents per kilometre, unless overridden for the session
ALERT_RECIPIENT = "aurelie@integraleacademy.com"
PLATFORM_URL = "https://plateformegestion.onrender.com"
BASE = "/remboursements-a3p"
SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (
    id TEXT PRIMARY KEY, sid TEXT UNIQUE, start TEXT NOT NULL, end TEXT NOT NULL,
    rate INTEGER NOT NULL, deadline TEXT NOT NULL, token TEXT UNIQUE NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY, space TEXT NOT NULL REFERENCES spaces(id), created TEXT NOT NULL,
    firstname TEXT NOT NULL, lastname TEXT NOT NULL, email TEXT NOT NULL, plate TEXT NOT NULL,
    rate INTEGER NOT NULL, distance INTEGER NOT NULL, allowance INTEGER NOT NULL, toll INTEGER NOT NULL,
    parking INTEGER NOT NULL, total INTEGER NOT NULL, rib_on_file INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT '',
    reviewed TEXT, paid TEXT, reviewer TEXT);
CREATE INDEX IF NOT EXISTS fee_overview ON claims(space,status,created);
CREATE INDEX IF NOT EXISTS fee_vehicle ON claims(plate);
CREATE TABLE IF NOT EXISTS trips (
    claim TEXT NOT NULL REFERENCES claims(id), position INTEGER NOT NULL, day TEXT NOT NULL,
    origin TEXT NOT NULL, destination TEXT NOT NULL, departing INTEGER NOT NULL, [returning] INTEGER NOT NULL,
    distance INTEGER NOT NULL, allowance INTEGER NOT NULL, toll INTEGER NOT NULL, parking INTEGER NOT NULL,
    total INTEGER NOT NULL, PRIMARY KEY(claim,position));
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, claim TEXT NOT NULL REFERENCES claims(id), position INTEGER NOT NULL,
    kind TEXT NOT NULL, mime TEXT NOT NULL, payload BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS fee_proofs ON files(claim);
CREATE TABLE IF NOT EXISTS events (
    claim TEXT REFERENCES claims(id), moment TEXT NOT NULL, actor TEXT NOT NULL, state TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS portal (
    id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL UNIQUE);
INSERT OR IGNORE INTO portal(id,token) VALUES(1,lower(hex(randomblob(32))));
CREATE TABLE IF NOT EXISTS claim_alerts (
    claim TEXT PRIMARY KEY REFERENCES claims(id), attempts INTEGER NOT NULL DEFAULT 0,
    due INTEGER NOT NULL DEFAULT 0, sent TEXT);
CREATE INDEX IF NOT EXISTS fee_alert_due ON claim_alerts(due) WHERE sent IS NULL;
"""
PROOFS = {"receipt": "Justificatif", "rib": "RIB"}


def install(app, data_dir, load_sessions, send_email):
    app.config.setdefault("A3P_FEES_DB", str(Path(data_dir) / "frais-a3p" / "registre.sqlite3"))
    app.extensions["fees_services"] = (load_sessions, send_email)
    app.jinja_env.globals["a3p_pending_count"] = pending_count
    app.register_blueprint(bp)


def today():
    return datetime.now(PARIS).date()


def now():
    return datetime.now(PARIS).isoformat(timespec="seconds")


def frday(value):
    return date.fromisoformat(value[:10]).strftime("%d/%m/%Y")


def amount(cents):
    return f"{cents // 100},{cents % 100:02d}"


def km(tenths):
    return f"{tenths // 10},{tenths % 10}" if tenths % 10 else str(tenths // 10)


def row_dict(cursor, row):
    return dict(zip((col[0] for col in cursor.description), row))


@contextmanager
def database(write=False):
    path = Path(current_app.config["A3P_FEES_DB"])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = row_dict
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        if conn.execute("PRAGMA user_version").fetchone()["user_version"] < 3:
            conn.executescript("BEGIN IMMEDIATE;" + SCHEMA + "PRAGMA user_version=3; COMMIT;")
        with conn:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def pending_count():
    try:
        if Path(current_app.config["A3P_FEES_DB"]).is_file():
            with database() as db:
                return db.execute("SELECT COUNT(*) AS n FROM claims WHERE status='pending'").fetchone()["n"]
    except (OSError, sqlite3.Error):
        current_app.logger.warning("A3P fees counter unavailable")
    return 0


def deliver_alert(ref=None):
    """Lease one committed alert across workers. Never hold the DB lock during delivery."""
    stamp = int(time.time())
    with database(True) as db:
        row = db.execute("""
            SELECT c.id, a.attempts, c.firstname, c.lastname, c.total, c.distance, s.start, s.end
            FROM claim_alerts a JOIN claims c ON c.id=a.claim JOIN spaces s ON s.id=c.space
            WHERE a.sent IS NULL AND a.due<=? AND (? IS NULL OR a.claim=?)
            ORDER BY a.due, a.rowid LIMIT 1""", (stamp, ref, ref)).fetchone()
        if not row:
            return False
        ref = row["id"]
        attempt = row["attempts"] + 1
        db.execute("UPDATE claim_alerts SET due=?, attempts=? WHERE claim=?", (stamp + 300, attempt, ref))
    try:
        # Never construct a private link from the public request's Host header.
        html = current_app.jinja_env.get_template("fees/new_claim.html").render(
            claim=row, link=f"{PLATFORM_URL}{BASE}/fiche/{ref}", amount=amount, km=km, frday=frday)
        ok, _ = current_app.extensions["fees_services"][1](
            ALERT_RECIPIENT, f"A3P · Nouvelle demande de remboursement à traiter · {ref}", html)
    except Exception as error:
        current_app.logger.error("A3P alert delivery failed (%s)", type(error).__name__)
        ok = False
    with database(True) as db:
        if ok:
            db.execute("UPDATE claim_alerts SET sent=? WHERE claim=? AND attempts=?", (now(), ref, attempt))
        else:
            delays = (60, 300, 1800, 7200, 21600)
            retry = int(time.time()) + delays[min(attempt-1, len(delays)-1)]
            db.execute("UPDATE claim_alerts SET due=? WHERE claim=? AND attempts=?", (retry, ref, attempt))
            current_app.logger.warning("A3P alert retry scheduled for %s after attempt %s", ref, attempt)
    return True


def start_alerts(app):
    """Drain saved alerts after each Gunicorn start and wake immediately on a new deposit."""
    if "fees_alert_wake" in app.extensions:
        return
    wake = threading.Event()

    def run():
        app.logger.info("A3P fee notifications started")
        while True:
            wake.clear()
            try:
                with app.app_context():
                    while deliver_alert():
                        pass
            except Exception:
                app.logger.exception("A3P alert queue unavailable")
            wake.wait(60)

    worker = threading.Thread(target=run, daemon=True, name="a3p-fee-alerts")
    worker.start()
    app.extensions["fees_alert_wake"] = wake


@bp.before_request
def guard():
    if request.endpoint != "a3p_fees.deposit" and not session.get("admin_logged"):
        abort(403)
    if request.method == "POST":
        if request.content_length is None or request.content_length > (LIMIT if request.endpoint == "a3p_fees.deposit" else 16384):
            raise RequestEntityTooLarge()
        supplied = request.headers.get("X-Fees-CSRF") if request.endpoint == "a3p_fees.deposit" else request.form.get("csrf")
        if (request.headers.get("Sec-Fetch-Site") not in (None, "same-origin")
                or not supplied or not supplied.isascii() or not hmac.compare_digest(supplied, session.get("fees_csrf", ""))):
            return fail("La page a expiré. Rechargez-la avant de continuer.", 403)
    else:
        session.setdefault("fees_csrf", secrets.token_urlsafe(24))


@bp.context_processor
def common():
    return dict(csrf=session.get("fees_csrf"), frday=frday, amount=amount, km=km,
                statuses=STATUSES, proofs=PROOFS, today=today().isoformat(), max_trips=MAX_TRIPS,
                max_receipts=MAX_RECEIPTS, default_rate=DEFAULT_RATE)


@bp.after_request
def headers(response):
    response.headers.update({
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow, noarchive",
        "X-Frame-Options": "DENY", "X-A3P-Frais": "1",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; object-src 'none'; "
                                   "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    })
    return response


def fail(message, status=400):
    if request.endpoint == "a3p_fees.deposit" and request.method == "POST":
        return jsonify(error=message), status
    return render_template("fees/message.html", message=message), status


@bp.errorhandler(RequestEntityTooLarge)
def too_large(error):
    return fail("Fichiers trop volumineux. Limite de 32 Mo par envoi. Déposez les trajets séparément.", 413)


@bp.errorhandler(sqlite3.Error)
@bp.errorhandler(OSError)
def database_error(error):
    current_app.logger.error("A3P fees unavailable (%s)", type(error).__name__)
    return fail("Stockage momentanément indisponible. Merci de réessayer.", 503)


class Invalid(ValueError):
    pass


@bp.errorhandler(Invalid)
@bp.errorhandler(InvalidReceipt)
def invalid(error):
    return fail(str(error), 422)


def field(name, label, size, source=None):
    value = (request.form if source is None else source).get(name, "")
    if not isinstance(value, str) or not value.strip() or len(value) > size or any(ord(c) < 32 for c in value):
        raise Invalid(f"{label} à vérifier.")
    return " ".join(value.split())


def email_field():
    email = field("email", "Adresse e-mail", 160)
    if not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_{}|~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", email):
        raise Invalid("Adresse e-mail incorrecte.")
    return email


def day(value):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise Invalid("Date incorrecte.")


def units(value, precision, label):
    # Work in tenths of a km and cents. Round each individual trip half up.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,7}([.,][0-9]{1," + str(precision) + "})?", value):
        raise Invalid(f"{label} à vérifier.")
    whole, _, decimals = value.replace(",", ".").partition(".")
    return int(whole + decimals.ljust(precision, "0"))


def catalogue():
    result = {}
    for s in current_app.extensions["fees_services"][0]().get("sessions", []):
        if (s.get("formation") != "A3P" or not s.get("id") or s.get("archived")
                or s.get("cancelled") or s.get("deleted")):
            continue
        try:
            start, end = day(s.get("date_debut")), day(s.get("date_fin"))
        except Invalid:
            continue
        if start > end:
            continue
        students = s.get("a3pAttendanceStudents") or s.get("apsAttendanceStudents") or []
        sid = str(s["id"])
        result[sid] = dict(sid=sid, start=start, end=end, label=s.get("display_name") or "A3P",
                           students=[u for u in students if isinstance(u, dict) and u.get("email")])
    return result


def active(space):
    return space["enabled"] and space["deadline"] >= today().isoformat()


def get_space(db, code):
    return db.execute("SELECT * FROM spaces WHERE id=?", (code,)).fetchone() or abort(404)


def portal_token(db):
    return db.execute("SELECT token FROM portal WHERE id=1").fetchone()["token"]


def public_url(db):
    path = url_for("a3p_fees.deposit", token=portal_token(db))
    return (PLATFORM_URL if not current_app.testing else request.host_url.rstrip("/")) + path


def periods(db):
    """Public choices expose dates and rates only. Reserve closed periods, too."""
    sessions = catalogue()
    existing = db.execute("SELECT id,sid,start,end,rate,enabled,revision FROM spaces ORDER BY start DESC").fetchall()
    by_period, known = {}, set()
    for row in existing:
        known.add(row["sid"])
        if row["sid"] is None or row["sid"] in sessions:
            by_period.setdefault((row["start"], row["end"]), row)
    for sid, training in sessions.items():
        if sid not in known:
            start, end = training["start"], training["end"]
            by_period.setdefault((start, end), dict(id=None, sid=sid, start=start, end=end,
                                                  rate=DEFAULT_RATE, revision=1, enabled=True))
    # Include the terms in the option value to detect a stale submission. Always
    # look it up server-side, including after file processing, never parse a rate.
    return {
        f"{s['start']}_{s['end']}_{s['rate']}_{s['revision']}": s
        for _, s in sorted(by_period.items(), reverse=True) if s["enabled"]
    }


def insert_space(db, sid, start, end, rate, deadline):
    code = secrets.token_hex(8)
    db.execute("INSERT INTO spaces(id,sid,start,end,rate,deadline,token) VALUES (?,?,?,?,?,?,?)",
               (code, sid, start, end, rate, deadline, secrets.token_urlsafe(32)))
    return code


def redirect_space(code, message, category="success"):
    flash(message, "fees-" + category)
    return redirect(url_for("a3p_fees.home", space=code), code=303)


@bp.get(BASE)
def home():
    sessions = catalogue()
    sid = request.args.get("sid", "")
    with database() as db:
        spaces = db.execute("SELECT * FROM spaces ORDER BY start DESC").fetchall()
        link = public_url(db)
        current = next((s for s in spaces if (s["sid"] == sid if sid else s["id"] == request.args.get("space"))), None)
        if request.args.get("space") and not current:
            abort(404)
        sql = "SELECT c.*,s.start,s.end FROM claims c JOIN spaces s ON s.id=c.space"
        args = ()
        if current:
            sql += " WHERE c.space=?"
            args = (current["id"],)
        claims = db.execute(sql + " ORDER BY c.created DESC, c.rowid DESC", args).fetchall()
    known = {s["sid"] for s in spaces}
    available = sorted((s for key,s in sessions.items() if key not in known),
                       key=lambda s: (s["end"] < today().isoformat(), abs((date.fromisoformat(s["start"])-today()).days)))
    return render_template("fees/home.html", spaces=spaces, selected=current, choices=available, claims=claims,
                           sid=sid, link=link,
                           trainees=sessions.get(current["sid"], {}).get("students", []) if current else [])


def settings(start, legacy_deadline=None):
    rate = units(request.form.get("rate"), 2, "Tarif")
    if not 1 <= rate <= 500:
        raise Invalid("Le tarif doit être compris entre 0,01 € et 5,00 € par kilomètre.")
    # A rate change must never reactivate a previously expired private link.
    if not request.form.get("deadline"):
        return rate, legacy_deadline or date.max.isoformat()
    deadline = day(request.form["deadline"])
    if deadline < today().isoformat():
        raise Invalid("La clôture ne peut pas être antérieure à aujourd’hui.")
    if deadline < start:
        raise Invalid("La clôture doit suivre le début de la formation.")
    return rate, deadline


@bp.post(BASE + "/creer")
def create():
    sid = request.form.get("sid") or None
    if sid:
        training = catalogue().get(sid)
        if not training:
            raise Invalid("Sélectionnez une session A3P disponible.")
        start, end = training["start"], training["end"]
    else:
        start, end = day(request.form.get("start")), day(request.form.get("end"))
    if start > end or not "2000" <= start[:4] <= end[:4] <= "2100":
        raise Invalid("Vérifiez la période de formation.")
    rate, deadline = settings(start)
    with database(True) as db:
        match = db.execute("SELECT id FROM spaces WHERE sid=? OR (start=? AND end=?)",
                           (sid, start, end)).fetchone()
        if match:
            return redirect_space(match["id"], "Un espace existe déjà pour cette session.")
        code = insert_space(db, sid, start, end, rate, deadline)
    return redirect_space(code, "Espace créé. Vous pouvez partager le lien avec les conducteurs.")


@bp.post(BASE + "/<code>/regler")
def configure(code):
    with database(True) as db:
        space = get_space(db, code)
        if request.form.get("revision") != str(space["revision"]):
            return fail("Les paramètres ont changé. Rechargez la page.", 409)
        action = request.form.get("action")
        if action == "save":
            rate, deadline = settings(space["start"], space["deadline"])
            db.execute("UPDATE spaces SET rate=?,deadline=?,revision=revision+1 WHERE id=?", (rate, deadline, code))
        elif action == "rotate":
            db.execute("UPDATE spaces SET token=?,revision=revision+1 WHERE id=?", (secrets.token_urlsafe(32), code))
        elif action in ("close", "open"):
            db.execute("UPDATE spaces SET enabled=?,revision=revision+1 WHERE id=?", (int(action=="open"), code))
        else:
            abort(400)
    return redirect_space(code, "Paramètres enregistrés. Les fiches reçues restent inchangées.")


@bp.post(BASE + "/inviter")
@bp.post(BASE + "/<code>/inviter")
def invite(code=None):
    with database() as db:
        space = get_space(db, code) if code else None
        link = public_url(db)
    if space and (not space["enabled"] or request.form.get("revision") != str(space["revision"])):
        return fail("Le lien a changé ou n’est plus actif.", 409)
    email = email_field()
    html = render_template("fees/invite.html", space=space, link=link)
    ok, _ = current_app.extensions["fees_services"][1](email, "A3P | Votre fiche de remboursement des déplacements", html)
    if not ok:
        return redirect_space(code, "Envoi impossible. Copiez le lien pour le transmettre directement.", "error")
    return redirect_space(code, "Invitation envoyée à " + email + ".")


def checked_file(upload):
    data = upload.stream.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise Invalid("Un justificatif dépasse 8 Mo. Réduisez sa taille ou choisissez une autre image.")
    if data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]:
        if re.search(rb"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia|OpenAction|Encrypt)\b", data):
            raise Invalid("Choisissez un PDF simple sans protection ou une photo du justificatif.")
        return "application/pdf", data
    try:
        # Keep only pixels. This also strips phone GPS/EXIF and trailing data.
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > 26000000 or getattr(img, "is_animated", False):
                raise Invalid("Image trop grande ou animée. Choisissez une photo de moins de 26 mégapixels.")
            img.thumbnail((2000, 2000))
            result = BytesIO()
            ImageOps.exif_transpose(img).convert("RGB").save(result, format="JPEG", quality=86)
            return "image/jpeg", result.getvalue()
    except Invalid:
        raise
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise Invalid("Pièce illisible. Choisissez un fichier JPEG, PNG, WebP ou PDF.") from error


def submission(space):
    rate = space["rate"]
    who = {
        "firstname": field("firstname", "Prénom", 64),
        "lastname": field("lastname", "Nom", 64),
        "email": email_field(),
        "plate": re.sub(r"[\s.-]", "", field("plate", "Immatriculation", 20)).upper(),
        "rib_on_file": int(request.form.get("rib_on_file") == "yes"),
    }
    if not re.fullmatch(r"[A-Z0-9]{3,15}", who["plate"]):
        raise Invalid("Vérifiez l’immatriculation du véhicule.")
    if request.form.get("certify") != "yes":
        raise Invalid("Confirmez l’exactitude des informations.")
    try:
        rows = json.loads(request.form.get("trips", ""))
    except (ValueError, RecursionError):
        raise Invalid("Trajet illisible. Merci de vérifier les informations.") from None
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TRIPS:
        raise Invalid(f"Ajoutez de 1 à {MAX_TRIPS} trajets.")
    trips, files = [], []
    def add_files(name, pos, kind, maximum=1, required=True):
        chosen = [f for f in request.files.getlist(name) if f.filename]
        if len(chosen) > maximum:
            raise Invalid(f"Trajet {pos} – maximum de {maximum} justificatifs." if kind == "receipt"
                          else f"Un seul fichier attendu pour {PROOFS[kind]}.")
        if required and not chosen:
            if kind == "receipt":
                raise Invalid(f"Trajet {pos} – ajoutez les tickets de péage ou de parking pour les frais indiqués.")
            raise Invalid(f"{PROOFS[kind]} à joindre" + (f" pour le trajet {pos}." if pos else "."))
        for f in chosen:
            files.append((pos, kind, *checked_file(f)))

    if not who["rib_on_file"]:
        add_files("rib", 0, "rib")
    for pos, entry in enumerate(rows, 1):
        if not isinstance(entry, dict):
            raise Invalid("Trajet incorrect.")
        trip = dict(position=pos, day=day(entry.get("day")),
                    origin=field("origin", "Départ", 90, entry),
                    destination=field("destination", "Destination", 140, entry))
        if not space["start"] <= trip["day"] <= min(space["end"], today().isoformat()):
            raise Invalid(f"Trajet {pos} – la date doit être comprise dans la session et ne peut pas être future.")
        for key in ("departing", "returning"):
            trip[key] = units(entry.get(key), 1, f"Compteur du trajet {pos}")
        for key in ("toll", "parking"):
            trip[key] = units(entry.get(key) or "0", 2, f"Frais du trajet {pos}")
            if trip[key] > 99999:
                raise Invalid(f"Vérifiez les frais du trajet {pos}.")
        trip["distance"] = trip["returning"] - trip["departing"]
        if not 0 < trip["distance"] <= 20000:
            raise Invalid(f"Trajet {pos} – le compteur au retour doit être supérieur à celui du départ. Maximum 2 000 km.")
        trip["allowance"] = (trip["distance"] * rate + 5) // 10
        trip["total"] = trip["allowance"] + trip["toll"] + trip["parking"]
        if any(t["day"] == trip["day"] and t["departing"] < trip["returning"] and
               trip["departing"] < t["returning"] for t in trips):
            raise Invalid(f"Les kilomètres du trajet {pos} figurent déjà dans un autre trajet de cette fiche.")
        trips.append(trip)
        add_files(f"receipt_{pos}", pos, "receipt", MAX_RECEIPTS,
                  required=bool(trip["toll"] or trip["parking"]))
    totals = {k: sum(t[k] for t in trips) for k in ("distance", "allowance", "toll", "parking", "total")}
    return dict(id=secrets.token_hex(6).upper(), space=space["id"], created=now(), status="pending", rate=rate,
                **who, **totals), trips, files


def pdf_response(content, filename, *, inline=False):
    return send_file(BytesIO(content), mimetype="application/pdf", as_attachment=not inline,
                     download_name=filename, conditional=False, etag=False)


@bp.route("/public/frais-a3p/<token>", methods=["GET", "POST"])
def deposit(token):
    with database() as db:
        shared = token == portal_token(db)
        if shared:
            choices = periods(db)
            if request.method != "POST":
                return render_template("fees/deposit.html", space=None, periods=choices)
            period = request.form.get("period", "")
            space = choices.get(period)
            if not space:
                return fail("Sélectionnez une session disponible. Si les dates ou le tarif ont changé, rechargez la page.", 409)
        else:
            # Previously distributed links stay limited to their own session.
            space = db.execute("SELECT * FROM spaces WHERE token=?", (token,)).fetchone()
            if not space or not active(space):
                return fail("Ce lien de dépôt est fermé ou introuvable. Demandez le lien permanent à votre formateur.", 410)
            if request.method != "POST":
                return render_template("fees/deposit.html", space=space)
            if request.form.get("revision") != str(space["revision"]):
                return fail("Le tarif ou les dates ont changé. Rechargez la page pour les vérifier.", 409)
        # Limit the worst-case storage exposure of a leaked group link.
        cutoff = (datetime.now(PARIS) - timedelta(hours=1)).isoformat()
        if db.execute("SELECT count(*) AS n FROM claims WHERE space=? AND created>?", (space["id"], cutoff)).fetchone()["n"] >= 60:
            return fail("Trop de dépôts rapprochés. Merci de réessayer un peu plus tard.", 429)
    claim, trips, files = submission(space)
    receipts = [(pos, mime, data) for pos, kind, mime, data in files if kind == "receipt"]
    receipt = sheet(space, claim, trips, receipts)
    with database(True) as db:
        if shared:
            current = periods(db).get(period)
            if (not current or current["sid"] != space["sid"] or token != portal_token(db)):
                return fail("La session a changé pendant le dépôt. Rechargez la page pour vérifier le tarif et les dates.", 409)
        else:
            current = get_space(db, space["id"])
            if not active(current) or current["revision"] != space["revision"] or current["token"] != token:
                return fail("Le lien a changé pendant le dépôt. Vérifiez auprès du formateur.", 409)
        # Leave room for the rest of the platform on the shared persistent disk.
        storage = shutil.disk_usage(Path(current_app.config["A3P_FEES_DB"]).parent)
        if storage.free < 128 * 1024**2 + 2 * sum(len(f[-1]) for f in files):
            return fail("Espace de stockage insuffisant. Contactez votre formateur.", 507)
        for t in trips:
            match = db.execute("""SELECT 1 FROM trips t JOIN claims c ON c.id=t.claim
                WHERE c.status!='rejected' AND c.plate=? AND t.day=? AND t.departing<? AND t.[returning]>? LIMIT 1""",
                (claim["plate"], t["day"], t["returning"], t["departing"])).fetchone()
            if match:
                return fail("Ces kilomètres ont déjà été déclarés pour ce véhicule. Vérifiez les trajets avec votre formateur.", 409)
        if shared:
            # Create an unconfigured session only after a real, valid submission.
            claim["space"] = current["id"] or insert_space(
                db, current["sid"], current["start"], current["end"], current["rate"], date.max.isoformat())
        db.execute("""INSERT INTO claims(id,space,created,firstname,lastname,email,plate,rate,distance,allowance,toll,parking,total,rib_on_file)
                   VALUES(:id,:space,:created,:firstname,:lastname,:email,:plate,:rate,:distance,:allowance,:toll,:parking,:total,:rib_on_file)""", claim)
        db.executemany("""INSERT INTO trips(claim,position,day,origin,destination,departing,[returning],distance,allowance,toll,parking,total)
                       VALUES(:claim,:position,:day,:origin,:destination,:departing,:returning,:distance,:allowance,:toll,:parking,:total)""",
                       [dict(t, claim=claim["id"]) for t in trips])
        db.executemany("INSERT INTO files(claim,position,kind,mime,payload) VALUES(?,?,?,?,?)",
                       [(claim["id"], *proof) for proof in files])
        db.execute("INSERT INTO claim_alerts(claim) VALUES(?)", (claim["id"],))
    # The alert is durable before signalling the worker. A mail outage must not
    # make a trainee resubmit a claim which has already been saved.
    wake = current_app.extensions.get("fees_alert_wake")
    if wake is not None:
        wake.set()
    else:
        try:
            deliver_alert(claim["id"])  # Standalone Flask without Gunicorn.
        except Exception:
            current_app.logger.exception("A3P alert remains queued")
    # The PDF travels only in this POST response. The link never serves a saved claim.
    result = pdf_response(receipt, "Frais-A3P-" + claim["id"] + ".pdf")
    result.headers["X-Reference"] = claim["id"]
    result.headers["X-Amount"] = amount(claim["total"])
    return result


@bp.get(BASE + "/<code>/vierge.pdf")
def blank(code):
    with database() as db:
        space = get_space(db, code)
    return pdf_response(sheet(space), "Fiche-A3P-" + space["start"] + ".pdf")


def fetch_claim(db, ref):
    return db.execute("SELECT * FROM claims WHERE id=?", (ref,)).fetchone() or abort(404)


@bp.get(BASE + "/fiche/<ref>")
@bp.get(BASE + "/fiche/<ref>/pdf", endpoint="pdf")
def detail(ref):
    with database() as db:
        claim = fetch_claim(db, ref)
        space = get_space(db, claim["space"])
        trips = db.execute("SELECT * FROM trips WHERE claim=? ORDER BY position", (ref,)).fetchall()
        if request.endpoint == "a3p_fees.pdf":
            receipts = [(r["position"], r["mime"], r["payload"]) for r in db.execute(
                "SELECT position,mime,payload FROM files WHERE claim=? AND kind='receipt' ORDER BY position,id", (ref,))]
            return pdf_response(sheet(space, claim, trips, receipts), "Frais-A3P-" + ref + ".pdf",
                                inline=request.args.get("preview") == "1")
        files = db.execute("SELECT id,position,kind,mime FROM files WHERE claim=? AND kind IN ('receipt','rib') ORDER BY id",
                           (ref,)).fetchall()
        events = db.execute("SELECT rowid,* FROM events WHERE claim=? ORDER BY rowid", (ref,)).fetchall()
        alert = db.execute("SELECT sent,attempts FROM claim_alerts WHERE claim=?", (ref,)).fetchone()
    return render_template("fees/detail.html", claim=claim, space=space, trips=trips, files=files, events=events,
                           last_trip=max(t["day"] for t in trips), alert=alert)


@bp.get(BASE + "/fiche/<ref>/justificatif/<int:file_id>")
def proof(ref, file_id):
    with database() as db:
        f = db.execute("SELECT * FROM files WHERE claim=? AND id=? AND kind IN ('receipt','rib')",
                       (ref, file_id)).fetchone() or abort(404)
    ext = "jpg" if f["mime"] == "image/jpeg" else "pdf"
    return send_file(BytesIO(f["payload"]), mimetype=f["mime"], as_attachment=request.args.get("download") == "1", conditional=False,
                     etag=False, download_name=f"A3P-{ref}-{f['kind']}-{file_id}.{ext}")


@bp.post(BASE + "/fiche/<ref>/statut")
def review(ref):
    action = request.form.get("status")
    allowed = {"pending": ("approved", "rejected", "approve_paid"),
               "approved": ("paid", "pending"), "paid": ("correct_paid",)}
    actor = session.get("admin_email") or "Administration"
    stamp = now()
    with database(True) as db:
        claim = fetch_claim(db, ref)
        if claim["status"] != request.form.get("previous") or action not in allowed.get(claim["status"], ()):
            return fail("Ce changement n’est plus possible. Rechargez la fiche pour vérifier son état.", 409)
        reviewer, reviewed, paid = claim["reviewer"], claim["reviewed"], None
        reason = note = ""
        if action in ("approved", "approve_paid"):
            reviewer = field("reviewer", "Nom du formateur ayant validé la mission", 90)
            reviewed, note = stamp, reviewer
        elif action == "rejected":
            reason = field("reason", "Motif de refus", 300)
            reviewed, note = stamp, reason
        elif action == "pending":
            reviewer = reviewed = None
        if action in ("paid", "approve_paid", "correct_paid"):
            paid = day(request.form.get("paid_on"))
            last_trip = db.execute("SELECT MAX(day) AS day FROM trips WHERE claim=?", (ref,)).fetchone()["day"]
            if not last_trip <= paid <= today().isoformat():
                raise Invalid("La date de remboursement doit être comprise entre la dernière mission et aujourd’hui.")
            reference = (field("payment_ref", "Référence de paiement", 90)
                         if request.form.get("payment_ref", "").strip() else "")
            if action == "correct_paid":
                last = db.execute("SELECT MAX(rowid) AS n FROM events WHERE claim=?", (ref,)).fetchone()["n"]
                if request.form.get("event_id") != str(last):
                    return fail("Le remboursement a déjà été modifié. Rechargez la fiche.", 409)
            if action == "approve_paid":
                db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (ref, stamp, actor, "approved", reviewer))
            note = ("Correction · " if action == "correct_paid" else "") + "Versement du " + frday(paid)
            if reference:
                note += " · Réf. " + reference
        next_status = "paid" if paid else action
        db.execute("UPDATE claims SET status=?,reason=?,reviewer=?,reviewed=?,paid=? WHERE id=?",
                   (next_status, reason, reviewer, reviewed, paid, ref))
        db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (ref,stamp,actor,next_status,note))
    flash(f"Remboursement du {frday(paid)} enregistré. Aucun virement déclenché." if paid else "Statut enregistré.", "fees-success")
    return redirect(url_for("a3p_fees.detail", ref=ref), code=303)
