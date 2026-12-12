"""Serve the finance demo under the platform's administrator session."""
from pathlib import Path

from flask import Blueprint, abort, send_from_directory


finance_blueprint = Blueprint("integrale_finance", __name__, url_prefix="/finance")
WEB_ROOT = Path(__file__).resolve().parents[1] / "finance_demo"
ASSETS = frozenset({
    "analysis.js", "app.js", "base.js", "engine.js", "export.js", "fixture.js",
    "icons.js", "ui.js", "styles.css", "mark.svg", "inter-400Regular.woff2",
    "inter-700Bold.woff2", "Inter-OFL.txt", "Lucide-LICENSE.txt",
})


@finance_blueprint.after_request
def protect_demo_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'none'; frame-ancestors 'none'; "
        "object-src 'none'; base-uri 'none'; form-action 'none'"
    )
    return response


@finance_blueprint.get("/")
def home():
    return send_from_directory(WEB_ROOT, "index.html")


@finance_blueprint.get("/<filename>")
def asset(filename):
    if filename not in ASSETS:
        abort(404)
    return send_from_directory(WEB_ROOT, filename)
