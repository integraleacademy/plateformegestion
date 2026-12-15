"""Plateforme Gestion • direction only."""

import hmac
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from . import register, sources
from .register import PARIS, end_access, start_access

__all__ = ["end_access", "install", "start_access"]
bp = Blueprint("cockpit", __name__, url_prefix="/cockpit", static_folder="assets", static_url_path="/assets")


def install(app, host):
    app.extensions["cockpit_host"] = host
    app.config["COCKPIT_STORE"] = str(Path(host.DATA_DIR) / "cockpit" / "direction.sqlite3")
    app.register_blueprint(bp)


@bp.before_request
def director():
    host = current_app.extensions["cockpit_host"]
    if (
        not host.is_admin_session_valid()
        or not host.ADMIN_USER
        or session.get("admin_email") != host.ADMIN_USER
    ):
        abort(403)
    if request.endpoint == "cockpit.static":
        return
    if not register.has_access():
        if session.get("cockpit_unavailable"):
            return "Accès au registre indisponible. Reconnectez-vous dans quelques minutes.", 503
        if request.endpoint in {"cockpit.home", "cockpit.achats_home"}:
            return redirect(url_for("login", next=url_for(request.endpoint)))
        abort(401)
    if request.method == "POST":
        limit = 7 * 1024 * 1024 if request.endpoint == "cockpit.achats_write" else 32768
        if not request.is_json or not request.content_length or request.content_length > limit:
            abort(400)
        supplied = request.headers.get("X-Cockpit-Token", "")
        if (
            request.headers.get("Sec-Fetch-Site") not in (None, "same-origin")
            or not supplied.isascii()
            or not hmac.compare_digest(session["cockpit_csrf"], supplied)
        ):
            abort(403)


@bp.after_request
def headers(response):
    response.headers.update(
        {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-Robots-Tag": "noindex, nofollow",
            "Referrer-Policy": "no-referrer",
            "X-Cockpit-Version": "1",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
        }
    )
    return response


@bp.errorhandler(sqlite3.Error)
@bp.errorhandler(OSError)
def storage_error(error):
    current_app.logger.error("Cockpit : stockage indisponible (%s)", type(error).__name__)
    return {"error": "Le registre de direction est temporairement indisponible."}, 503


@bp.get("/", strict_slashes=False)
def home():
    return render_template(
        "cockpit/index.html",
        csrf=session["cockpit_csrf"],
        kinds=register.KINDS,
        centres=register.CENTRES,
        entities=register.ENTITIES,
    )


def read_section(name, reader):
    try:
        return reader()
    except Exception as exc:  # noqa: BLE001 - each source is an independent failure boundary
        current_app.logger.warning("Cockpit : %s indisponible (%s)", name, type(exc).__name__)
        return None


@bp.get("/api/view")
def view():
    period = request.args.get("period", "7")
    if period not in {"jour", "veille", "7", "30", "semaine", "mois"}:
        abort(400)
    host = current_app.extensions["cockpit_host"]
    now = datetime.now(PARIS)
    start, end = sources.period_dates(period, now.date())
    path = current_app.config["SITE_AUDIENCE_DB"]
    return {
        "at": now.isoformat(timespec="seconds"),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "site": read_section("audience", lambda: sources.audience(path, start, end, now)),
        "planning": read_section("sessions", lambda: sources.planning(host, now)),
        "local": {
            name: read_section(name, lambda key=name: sources.local_summary(host, key))
            for name in ("formateurs", "dotations")
        },
        "items": register.get_items(),
    }


@bp.get("/api/feeds")
def feeds():
    return sources.remote(current_app.extensions["cockpit_host"], current_app.config["SITE_AUDIENCE_DB"])


@bp.post("/api/items")
def save():
    return register.save(request.get_json())


@bp.get("/api/journal")
def journal():
    return {"events": register.audit()}


from . import achats

achats.install(bp)
