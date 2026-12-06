"""Independent, surprise-safe Christmas wishlist. No access to other application data."""
import os
import sqlite3
import time
import secrets
import hashlib
import hmac
import json
from contextlib import contextmanager
from urllib.parse import urlparse
from flask import Blueprint, request, render_template, jsonify, make_response, abort, url_for

CATEGORIES = ("Cuisine", "Arts de la table", "Rangement", "Gourmandises", "Expériences", "Jardin & piscine")
COOKIE = "noel_2026_guest"
OWNER_COOKIE = "noel_2026_owner"
COOKIE_PATH = "/noel"
MAX_AGE = 60 * 60 * 24 * 60

def install_noel(app, data_dir, is_platform_admin):
    bp = Blueprint("noel", __name__, url_prefix="/noel")
    folder = os.path.join(data_dir, "noel-2026")
    with open(os.path.join(os.path.dirname(__file__), "noel_catalogue.json"), encoding="utf-8") as f:
        initial = json.load(f)
    catalog_by_id = {g["id"]: g for g in initial}

    @contextmanager
    def database():
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, "wishlist.sqlite3")
        conn = sqlite3.connect(path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS reservations(
                gift_id TEXT NOT NULL, visitor TEXT NOT NULL, name TEXT NOT NULL,
                mode TEXT NOT NULL CHECK(mode IN ('full','group')),
                amount INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
                PRIMARY KEY(gift_id, visitor)
            );
            CREATE TABLE IF NOT EXISTS catalogue(id TEXT PRIMARY KEY, item TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS auth_limits(bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, until_at INTEGER NOT NULL);
            """)
            for key in ("signing", "invite"):
                if not conn.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone():
                    conn.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", (key, secrets.token_urlsafe(32)))
            yield conn
        finally:
            conn.close()

    def setting(conn, key):
        return conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()[0]

    def catalog(conn):
        items = {key: dict(item) for key, item in catalog_by_id.items()}
        for row in conn.execute("SELECT id,item FROM catalogue ORDER BY rowid"):
            items[row["id"]] = json.loads(row["item"])
        for item in items.values():
            # Only use a local photo if it corresponds to the original catalogue image.
            base = catalog_by_id.get(item["id"], {})
            filename = "noel2026/" + item["id"] + ".jpg"
            if item.get("image") and item.get("image") == base.get("image") and os.path.isfile(os.path.join(app.static_folder, filename)):
                item["display_image"] = url_for("static", filename=filename)
            else:
                item["display_image"] = item.get("image", "")
        return list(items.values())

    def sign(conn, role, identity):
        expires = str(int(time.time()) + MAX_AGE)
        payload = ".".join((role, identity, expires))
        digest = hmac.new(setting(conn, "signing").encode(), payload.encode(), hashlib.sha256).hexdigest()
        return payload + "." + digest

    def identity(conn, role):
        name = OWNER_COOKIE if role == "owner" else COOKIE
        value = request.cookies.get(name, "")
        if len(value) > 250:
            return None
        try:
            actual_role, visitor, expires, signature = value.split(".")
            if actual_role != role or int(expires) < int(time.time()) or len(visitor) != 32:
                return None
            expected = hmac.new(setting(conn, "signing").encode(), ".".join((actual_role, visitor, expires)).encode(), hashlib.sha256).hexdigest()
            return visitor if hmac.compare_digest(expected, signature) else None
        except (ValueError, TypeError):
            return None

    def owner_view(conn):
        return bool(is_platform_admin() or identity(conn, "owner"))

    def guest(conn):
        if owner_view(conn):
            return None
        return identity(conn, "guest")

    def signed_cookie(response, name, value):
        response.set_cookie(name, value, max_age=MAX_AGE, httponly=True, secure=request.is_secure or os.environ.get("RENDER","").lower()=="true", samesite="Strict", path=COOKIE_PATH)
        return response

    def error(message, code=400):
        return jsonify(error=message), code

    def body():
        if not request.is_json or request.headers.get("X-Noel-Request") != "1":
            abort(403)
        if request.content_length is None or request.content_length > 12000:
            abort(413)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            abort(400)
        return payload

    @bp.after_request
    def privacy(response):
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' https:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'"
        return response

    @bp.get("")
    @bp.get("/")
    @bp.get("/famille")
    def index():
        family = request.path.rstrip("/").endswith("/famille")
        with database() as conn:
            visitor = guest(conn) if family else None
            items = catalog(conn)
            # Critically, a recipient/anonymous view never queries or serializes reservations.
            if visitor:
                for g in items:
                    rows = conn.execute("SELECT visitor,name,mode,amount FROM reservations WHERE gift_id=? ORDER BY created_at", (g["id"],)).fetchall()
                    total = sum(r["amount"] for r in rows)
                    full = any(r["mode"] == "full" for r in rows)
                    g["reserved"] = full or bool(rows and g["price"] and total >= g["price"])
                    g["pledged"] = total
                    g["people"] = [{"name":r["name"],"amount":r["amount"],"mode":r["mode"]} for r in rows]
                    g["mine"] = any(r["visitor"] == visitor for r in rows)
                    g["in_group"] = bool(rows and not full)
            return render_template("noel_2026.html", items=items, categories=CATEGORIES, guest=bool(visitor), owner=owner_view(conn), manage=False, authorized=False, invite=None, family=family)

    @bp.post("/invitation")
    def invitation():
        payload = body()
        token = payload.get("token")
        with database() as conn:
            if owner_view(conn):
                return error("Mode surprise : les réservations restent masquées sur ton accès.", 403)
            accepted = [setting(conn,"invite")]
            configured = os.environ.get("NOEL_FAMILY_INVITE")
            if configured:
                accepted.append(configured)
            if not isinstance(token,str) or len(token)>100 or not any(hmac.compare_digest(token.encode(), candidate.encode()) for candidate in accepted):
                return error("Invitation invalide. Demande le lien original.", 403)
            visitor = identity(conn,"guest") or secrets.token_hex(16)
            return signed_cookie(make_response(jsonify(ok=True)), COOKIE, sign(conn,"guest",visitor))

    @bp.get("/gestion")
    def manage():
        with database() as conn:
            authorized = bool(identity(conn,"owner"))
            return render_template("noel_2026.html", items=catalog(conn) if authorized else [], categories=CATEGORIES, guest=False, owner=True, manage=True, authorized=authorized, invite=(os.environ.get("NOEL_FAMILY_INVITE") or setting(conn,"invite")) if authorized else None, family=False)

    @bp.post("/gestion/connexion")
    def owner_login():
        payload = body()
        username, password = payload.get("username"), payload.get("password")
        expected_user, expected_password = os.environ.get("ADMIN_USER"), os.environ.get("ADMIN_PASSWORD")
        if not isinstance(username,str) or not isinstance(password,str) or len(username)>300 or len(password)>500:
            return error("Identifiants invalides.",403)
        if not expected_user or not expected_password:
            return error("La connexion à la gestion n’est pas configurée.",503)
        with database() as conn:
            now = int(time.time())
            bucket = hashlib.sha256((request.remote_addr or "unknown").encode()).hexdigest()
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM auth_limits WHERE until_at<=?", (now,))
            row = conn.execute("SELECT count FROM auth_limits WHERE bucket=?", (bucket,)).fetchone()
            if row and row[0]>=8:
                conn.rollback()
                return error("Trop de tentatives. Réessaie dans 15 minutes.",429)
            valid = hmac.compare_digest(username.encode(),expected_user.encode()) and hmac.compare_digest(password.encode(),expected_password.encode())
            if not valid:
                conn.execute("INSERT INTO auth_limits VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET count=count+1", (bucket,now+900))
                conn.commit()
                return error("Identifiants incorrects.",403)
            conn.execute("DELETE FROM auth_limits WHERE bucket=?", (bucket,))
            conn.commit()
            response = signed_cookie(make_response(jsonify(ok=True)), OWNER_COOKIE, sign(conn,"owner",secrets.token_hex(16)))
            response.delete_cookie(COOKIE,path=COOKIE_PATH)
            return response

    @bp.post("/gestion/cadeau")
    def save_gift():
        payload = body()
        with database() as conn:
            if not identity(conn,"owner"):
                return error("Connexion nécessaire.",403)
            existing = {g["id"]:g for g in catalog(conn)}
            item_id = payload.get("id")
            if not isinstance(item_id,str):
                return error("Cadeau inconnu.")
            if item_id and item_id not in existing:
                return error("Cadeau inconnu.",404)
            def field(k, limit, required=True):
                value=payload.get(k,"")
                if not isinstance(value,str) or len(value.strip())>limit or (required and not value.strip()):
                    raise ValueError(k)
                return value.strip()
            try:
                title=field("title",150); brand=field("brand",80); note=field("note",300,False)
                category=field("category",50); url=field("url",1800)
                if category not in CATEGORIES or urlparse(url).scheme!="https" or not urlparse(url).hostname or urlparse(url).username:
                    raise ValueError("url")
                price=payload.get("price")
                if price is not None and (type(price) is not int or not 1<=price<=1000000):
                    raise ValueError("price")
                if type(payload.get("group")) is not bool:
                    raise ValueError("group")
                old=existing.get(item_id,{})
                image=old.get("image","") if url==old.get("url") else ""
                item={"id":item_id or secrets.token_hex(8),"title":title,"brand":brand,"note":note,"category":category,"url":url,"price":price,"image":image,"group":payload["group"],"icon":old.get("icon","✦")}
            except (ValueError,TypeError):
                return error("Vérifie les champs et le lien HTTPS.")
            # Do not expose reservation-derived conditions to the owner.
            conn.execute("INSERT INTO catalogue VALUES(?,?) ON CONFLICT(id) DO UPDATE SET item=excluded.item", (item["id"],json.dumps(item,ensure_ascii=False)))
            return jsonify(ok=True)

    @bp.post("/reservation")
    def reserve():
        payload = body()
        with database() as conn:
            visitor = guest(conn)
            if not visitor:
                return error("Accès réservé aux proches invités.",403)
            gift_id = payload.get("id")
            if not isinstance(gift_id,str):
                return error("Cadeau inconnu.")
            conn.execute("BEGIN IMMEDIATE")
            g = next((x for x in catalog(conn) if x["id"]==gift_id),None)
            if not g:
                conn.rollback()
                return error("Cadeau inconnu.",404)
            if payload.get("action") == "cancel":
                conn.execute("DELETE FROM reservations WHERE gift_id=? AND visitor=?", (gift_id,visitor))
                conn.commit()
                return jsonify(ok=True)
            name, mode, amount = payload.get("name"), payload.get("mode"), payload.get("amount",0)
            if not isinstance(name,str) or not 1<=len(name.strip())<=60 or mode not in ("full","group"):
                conn.rollback()
                return error("Indique ton prénom et le type de cadeau.")
            if mode=="group" and (not g["group"] or type(amount) is not int or not 100<=amount<=1000000):
                conn.rollback()
                return error("Indique une participation valide (1 € minimum).")
            rows=conn.execute("SELECT visitor,mode,amount FROM reservations WHERE gift_id=?", (gift_id,)).fetchall()
            if any(r["visitor"]==visitor for r in rows):
                conn.rollback()
                return error("Tu as déjà une réservation pour ce cadeau.",409)
            total=sum(r["amount"] for r in rows)
            if any(r["mode"]=="full" for r in rows) or (mode=="full" and rows) or (g["price"] and total>=g["price"]) or (mode=="group" and g["price"] and total+amount>g["price"]):
                conn.rollback()
                return error("Ce cadeau vient d’être réservé ou le montant restant a changé. Actualise la page.",409)
            conn.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?)",(gift_id,visitor,name.strip(),mode,amount if mode=="group" else 0,int(time.time())))
            conn.commit()
            return jsonify(ok=True)

    app.register_blueprint(bp)
