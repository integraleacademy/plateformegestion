"""One automatic run per Paris day and one run per explicit manual request.

Mail is only a wake-up signal. It has no URLs, credentials or calendar data.
The operator must authenticate and match the request on the platform itself.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
import hmac
import re
import secrets
import sqlite3

from flask import abort, current_app, jsonify, redirect, render_template, request, session, url_for

RECIPIENT = "clement@integraleacademy.com"
TEST = "test"
SCHEMA = """CREATE TABLE IF NOT EXISTS cnaps_runs(
    slot TEXT PRIMARY KEY, ref TEXT NOT NULL, requested TEXT NOT NULL, status TEXT NOT NULL,
    started TEXT, claim_hash TEXT, finished TEXT)"""


def last_day(state):
    return max((state.get(k) or "")[:10] for k in ("initial", "auto", "manual"))


def _find(db, slot):
    row = db.execute("SELECT ref,requested,status,started,finished FROM cnaps_runs WHERE slot=?", (slot,)).fetchone()
    if row:
        return dict(zip(("ref", "requested", "status", "started", "finished"), row))
    return {}


def _active(db, day):
    # Old versions used the date as slot for both kinds. Never reuse these
    # rows for a new manual request, and keep the original history intact.
    row = db.execute(
        """SELECT slot FROM cnaps_runs WHERE slot != ? AND substr(requested,1,10)=?
           AND status IN ('queued','running','send_failed')
           ORDER BY status='running' DESC, rowid DESC LIMIT 1""", (TEST, day)).fetchone()
    return dict(_find(db, row[0]), slot=row[0]) if row else {}


def _retryable(job, now):
    if not job or job["status"] == "running":
        return False
    return (job["status"] == "send_failed" or
            now - datetime.fromisoformat(job["requested"]) >= timedelta(minutes=15))


def _auto_done(state, day):
    return (state.get("auto") or "")[:10] >= day


def status(path, state, now, include_test=False):
    day = now.date().isoformat()
    job = test = {}
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cnaps_runs'").fetchone():
                job = _active(db, day)
                if include_test:
                    test = _find(db, TEST)
    since = job.get("started") or job.get("requested")
    overdue = bool(since and now - datetime.fromisoformat(since) > timedelta(hours=1))
    return dict(today=day, job=job, auto_done=_auto_done(state, day), retryable=_retryable(job, now),
                request_key=secrets.token_hex(16), delayed=overdue, test=test)


@contextmanager
def _exclusive(path):
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        yield db


def _subject(slot, ref, day):
    return f"IA CNAPS {'TEST' if slot == TEST else 'MANUEL'} {day} {ref}"


def _notify(services, tracking, now, test, request_key=""):
    day = now.date().isoformat()
    if not test and not re.fullmatch(r"[a-f0-9]{32}", request_key):
        abort(400, "Rechargez la page avant de lancer une synchronisation.")
    slot = TEST if test else "manual:" + request_key
    ref = secrets.token_hex(8).upper()
    path = tracking._path(services)
    with _exclusive(path) as db:
        version, _ = tracking._read(db)
        if not version:
            abort(409)
        # Replaying the same form never emits another signal, even after
        # completion. A fresh form is eligible as soon as the worker finishes.
        if _find(db, slot):
            return False
        if not test:
            previous = _active(db, day)
            if previous:
                if not _retryable(previous, now):
                    return False
                db.execute("UPDATE cnaps_runs SET status='superseded' WHERE slot=?", (previous["slot"],))
        db.execute("INSERT INTO cnaps_runs(slot,ref,requested,status) VALUES(?,?,?,'queued')",
                   (slot, ref, now.isoformat(timespec="minutes")))
    # Commit BEFORE the sole notification. A timeout does not imply non-delivery.
    try:
        ok, _ = services.send_email(RECIPIENT, _subject(slot, ref, day),
            "<p>Test du bouton de synchronisation. Aucune opération sur le portail.</p>" if test else
            "<p>Le passage manuel a été demandé depuis Plateforme Gestion. Aucune réponse n’est nécessaire.</p>")
    except Exception:
        current_app.logger.exception("Échec du signal de synchronisation")
        ok = False
    if not ok:
        with _exclusive(path) as db:
            db.execute("UPDATE cnaps_runs SET status='send_failed' WHERE slot=? AND ref=? AND status='queued'",
                       (slot, ref))
    return True


def _claim(services, tracking, now, expected):
    day = now.date().isoformat()
    token = secrets.token_urlsafe(32)
    with _exclusive(tracking._path(services)) as db:
        version, state = tracking._read(db)
        job = _active(db, day)
        if not version or job.get("status") == "running":
            abort(409, "Un passage est déjà en cours.")
        stamp = now.isoformat(timespec="minutes")
        if expected:
            # Even a late signal cannot take a different request or fall back
            # to the automatic run when its own reference is already consumed.
            if expected != job.get("ref"):
                abort(409, "La demande manuelle a changé ou a déjà été traitée.")
            slot = job["slot"]
        else:
            slot = day
            if _auto_done(state, day) or _find(db, slot) or (job and not _retryable(job, now)):
                abort(409, "Passage automatique déjà enregistré ou demande manuelle active.")
            if job:
                db.execute("UPDATE cnaps_runs SET status='superseded' WHERE slot=?", (job["slot"],))
            db.execute("INSERT INTO cnaps_runs(slot,ref,requested,status) VALUES(?, '', ?, 'queued')", (slot, stamp))
        db.execute("UPDATE cnaps_runs SET status='running',started=?,claim_hash=? WHERE slot=?",
                   (stamp, sha256(token.encode()).hexdigest(), slot))
    return token


def finish(db, now, token):
    if not token:
        abort(409, "Aucun passage réservé pour ce relevé.")
    row = db.execute(
        """SELECT claim_hash,ref,slot FROM cnaps_runs
           WHERE substr(requested,1,10)=? AND status='running'""", (now.date().isoformat(),)).fetchone()
    if not row or not hmac.compare_digest(row[0], sha256(token.encode()).hexdigest()):
        abort(409, "Le passage est déjà terminé ou ne correspond pas à cette réservation.")
    db.execute("UPDATE cnaps_runs SET status='done',finished=?,claim_hash=NULL WHERE slot=?",
               (now.isoformat(timespec="minutes"), row[2]))
    return ("manual" if row[1] else "auto"), row[1]


def register(app, services, tracking):
    @app.get("/sessions/cnaps/progression")
    def cnaps_progress():
        if not tracking._can_report(services):
            abort(403)
        run = status(tracking._path(services), {}, tracking._now())
        response = jsonify(phase=run["job"].get("status", "idle"), retryable=run["retryable"])
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/sessions/cnaps/passage")
    def cnaps_passage():
        if not tracking._can_report(services):
            abort(403)
        csrf = session.get("session_location_csrf")
        if not csrf or not hmac.compare_digest(csrf.encode(), request.form.get("csrf", "").encode()):
            abort(403)
        now = tracking._now()
        day = now.date().isoformat()
        if request.form.get("day") != day:
            abort(409, "Le jour a changé. Rechargez la page.")
        action = request.form.get("action")
        ref = request.form.get("ref", "")
        try:
            if action in ("manual", "test"):
                _notify(services, tracking, now, action == "test", request.form.get("request_key", ""))
                if action == "manual":
                    return redirect(url_for("sessions_home", statut=request.form.get("statut") or None,
                        formation=request.form.get("formation") or None,
                        cnaps=request.form.get("view") or None, _anchor="cnaps"), code=303)
            elif action == "ack":
                with _exclusive(tracking._path(services)) as db:
                    job = _find(db, TEST)
                    if not job or not ref or ref != job["ref"] or job["status"] not in ("queued", "send_failed"):
                        abort(409)
                    db.execute("UPDATE cnaps_runs SET status='received',finished=? WHERE slot=?",
                               (now.isoformat(timespec="minutes"), TEST))
            elif action == "claim":
                claim = _claim(services, tracking, now, ref)
                version, state = tracking._load(services)
                rows = tracking._source(services, services.load_sessions()["sessions"])
                return render_template("cnaps_report.html", claim=claim, today=day, initialized=True,
                    revision=tracking._revision(version, rows), issues=tracking.ISSUES)
            else:
                abort(400)
        except (sqlite3.Error, OSError):
            current_app.logger.exception("Réservation du passage CNAPS indisponible")
            abort(503)
        return redirect(url_for("cnaps_report"), code=303)
