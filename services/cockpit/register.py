"""Independent director's register. No writes to any source system."""

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import abort, current_app, session

PARIS = ZoneInfo("Europe/Paris")
KINDS = ("Tâche", "Projet", "Échéance", "Objectif", "Décision")
CENTRES = ("Groupe", "Var", "Paris", "Cantal", "À préciser")
ENTITIES = (
    "Intégrale Group",
    "Intégrale Academy",
    "Intégrale Sécurité Formations",
    "Intégrale Sécurité Privée",
    "Agence Intégrale",
    "Intégrale Développement",
)


@contextmanager
def database():
    path = Path(current_app.config["COCKPIT_STORE"])
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS access_tokens(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY, version INTEGER NOT NULL,
            origin TEXT NOT NULL, payload TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS once_only ON actions(origin) WHERE origin != '';
        CREATE TABLE IF NOT EXISTS journal(sequence INTEGER PRIMARY KEY, item TEXT NOT NULL,
            event TEXT NOT NULL, actor TEXT NOT NULL, moment TEXT NOT NULL, version INTEGER NOT NULL);
        """)
        with db:
            yield db


def digest():
    return hashlib.sha256(str(session.get("cockpit_access", "")).encode()).hexdigest()


def start_access():
    """Only invoked after the platform has validated both credentials."""
    session["cockpit_access"] = secrets.token_urlsafe(32)
    session["cockpit_csrf"] = secrets.token_urlsafe(32)
    try:
        with database() as db:
            db.execute("DELETE FROM access_tokens WHERE expires <= ?", (int(time.time()),))
            db.execute("INSERT INTO access_tokens VALUES(?,?)", (digest(), int(time.time()) + 43200))
    except (OSError, sqlite3.Error):
        # A storage incident must never break login to unrelated tools.
        session.pop("cockpit_access", None)
        session["cockpit_unavailable"] = True
        current_app.logger.error("Cockpit : registre inaccessible à la connexion")


def end_access():
    if session.get("cockpit_access"):
        try:
            with database() as db:
                db.execute("DELETE FROM access_tokens WHERE digest=?", (digest(),))
        except (OSError, sqlite3.Error):
            current_app.logger.error("Cockpit : révocation indisponible")


def has_access():
    if not session.get("cockpit_access") or not session.get("cockpit_csrf"):
        return False
    with database() as db:
        return bool(
            db.execute(
                "SELECT 1 FROM access_tokens WHERE digest=? AND expires>?", (digest(), int(time.time()))
            ).fetchone()
        )


def get_items():
    with database() as db:
        return [
            dict(
                json.loads(row["payload"]),
                id=row["id"],
                version=row["version"],
                updated=row["updated"],
                origin=row["origin"],
            )
            for row in db.execute("SELECT * FROM actions ORDER BY updated DESC")
        ]


def audit():
    with database() as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT moment,item,event,version FROM journal ORDER BY sequence DESC LIMIT 100"
            )
        ]


def save(payload):
    if not isinstance(payload, dict):
        abort(400)

    def field(name, limit=120):
        value = payload.get(name, "")
        if not isinstance(value, str) or len(value) > limit or "\0" in value:
            abort(400)
        return value.strip()

    kind, title = field("kind"), field("title", 200)
    centre, entity = field("centre"), field("entity")
    if kind not in KINDS or not title or centre not in CENTRES or entity not in ENTITIES:
        abort(400)
    due = field("due", 10)
    try:
        if due:
            due = date.fromisoformat(due).isoformat()
    except ValueError:
        abort(400)
    obj = {
        "title": title,
        "kind": kind,
        "due": due,
        "owner": field("owner"),
        "notes": field("notes", 3000),
        "entity": entity,
        "centre": centre,
        "done": payload.get("done") is True,
    }
    if kind == "Projet":
        milestones = payload.get("milestones", [])
        if not isinstance(milestones, list) or len(milestones) > 40:
            abort(400)
        obj["milestones"] = []
        for step in milestones:
            if (
                not isinstance(step, dict)
                or not isinstance(step.get("name"), str)
                or not 1 <= len(step["name"].strip()) <= 160
            ):
                abort(400)
            obj["milestones"].append({"name": step["name"].strip(), "done": step.get("done") is True})
        if milestones:
            obj["done"] = all(s["done"] for s in obj["milestones"])
        obj.update(risk=field("risk", 500), budget=field("budget", 50), dependency=field("dependency", 300))
    if kind == "Objectif":
        for key in ("target", "actual"):
            value = payload.get(key)
            if type(value) not in (int, float) or not 0 <= value <= 1e12 or (key == "target" and not value):
                abort(400)
            obj[key] = value
        obj.update(unit=field("unit", 48), done=obj["actual"] >= obj["target"])
    item_id, origin = field("id", 64), field("origin", 250)
    now = datetime.now(PARIS).isoformat(timespec="seconds")
    encoded = json.dumps(obj, ensure_ascii=False)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if item_id:
            row = db.execute("SELECT * FROM actions WHERE id=?", (item_id,)).fetchone()
            if not row:
                abort(404)
            if row["version"] != payload.get("version") or row["origin"] != origin:
                abort(409)
            version = row["version"] + 1
            db.execute(
                "UPDATE actions SET payload=?,updated=?,version=? WHERE id=?",
                (encoded, now, version, item_id),
            )
            event = "Clôture" if obj["done"] else "Modification"
        else:
            if origin and db.execute("SELECT 1 FROM actions WHERE origin=?", (origin,)).fetchone():
                abort(409)
            item_id, version, event = secrets.token_hex(12), 1, "Création"
            db.execute("INSERT INTO actions VALUES(?,?,?,?,?)", (item_id, version, origin, encoded, now))
        db.execute(
            "INSERT INTO journal(item,event,actor,moment,version) VALUES(?,?,?,?,?)",
            (item_id, event, session["admin_email"], now, version),
        )
    return {"id": item_id, "version": version}
