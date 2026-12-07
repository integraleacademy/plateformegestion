"""Anonymous, hourly counters for the public Intégrale Academy website."""
import csv
import fcntl
import hmac
import io
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, abort, current_app, render_template, request, url_for

PARIS = ZoneInfo("Europe/Paris")
KEEP_DAYS = 395
SOURCES = {
    "direct": "Direct ou origine inconnue", "google": "Google", "search": "Autres moteurs de recherche",
    "social": "Réseaux sociaux", "partner": "Partenaires et services de formation", "other": "Autres sites",
}
DEVICES = {"desktop": "Ordinateur", "mobile": "Mobile", "tablet": "Tablette"}
ZONES = {"header": "En-tête", "menu": "Menu", "content": "Contenu", "footer": "Pied de page",
         "dialog": "Fenêtre", "floating": "Barre flottante", "form": "Formulaire"}
ACTIONS = {
    "navigation": "Lien vers une page", "information": "Demande d’informations", "phone": "Appeler",
    "email": "Envoyer un e-mail", "appointment": "Prendre un RDV", "application": "Candidater",
    "brochure": "Consulter ou demander une brochure", "session": "Choisir une session",
    "calendar": "Consulter le calendrier", "funding": "Consulter le financement", "download": "Télécharger un document",
    "maps": "Voir l’itinéraire", "video": "Vidéo", "social": "Réseaux sociaux", "external": "Lien externe",
    "whatsapp": "Ouvrir WhatsApp", "program": "Consulter le programme", "prices": "Consulter les tarifs", "faq": "Consulter une question",
    "section": "Lien vers une rubrique", "menu": "Ouvrir ou fermer le menu", "filter": "Filtrer ou rechercher",
    "carousel": "Parcourir le carrousel", "submit": "Envoyer le formulaire", "button": "Autre bouton",
}
LEADS = {"bts_brochure": "Brochure BTS", "planning": "Demande pour une session", "visit": "Visite de l’école",
         "partnership": "Adhésion au Club Partenaires", "chat": "Demande via le chat"}
METRICS = {"views": "Pages vues", "entries": "Entrées sur le site", "clicks": "Clics", "leads": "Demandes confirmées"}
MONTHS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")
PUBLIC_PATH = re.compile(r"/(?:[a-z0-9-]+(?:/[a-z0-9-]+)*)?")
bp = Blueprint("site_audience", __name__)


def number(value):
    return f"{value:,}".replace(",", " ")


def datelabel(day, year=False):
    return f"{day.day} {MONTHS[day.month - 1]}" + (f" {day.year}" if year else "")


def install_site_audience(app, data_dir):
    app.config["SITE_AUDIENCE_DB"] = os.path.join(data_dir, "site-audience.sqlite3")
    app.register_blueprint(bp)


@lru_cache(maxsize=8)
def initialize(path):
    # The first requests can reach separate Gunicorn workers at the same time.
    with open(path + ".init.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with closing(sqlite3.connect(path, timeout=8)) as db:
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS audience (
                    day TEXT NOT NULL, hour INTEGER NOT NULL, kind TEXT NOT NULL,
                    page TEXT NOT NULL, label TEXT NOT NULL, action TEXT NOT NULL,
                    target TEXT NOT NULL, target_label TEXT NOT NULL, zone TEXT NOT NULL,
                    device TEXT NOT NULL, source TEXT NOT NULL, n INTEGER NOT NULL,
                    PRIMARY KEY(day,hour,kind,page,action,target,zone,device,source)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS audience_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)


def connect():
    path = current_app.config["SITE_AUDIENCE_DB"]
    initialize(path)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def fields(event):
    if not isinstance(event, dict) or not all(isinstance(v, str) and len(v) <= 180 for v in event.values()):
        return None
    kind, page, label = (event.get(k, "") for k in ("kind", "page", "label"))
    if not PUBLIC_PATH.fullmatch(page) or not label.strip():
        return None
    action, target, dest, zone, device, source = (event.get(k, "") for k in ("action", "target", "targetLabel", "zone", "device", "source"))
    if kind == "view" and device in DEVICES and (source in SOURCES or source == "internal"):
        return kind, page, label, "", "", "", "", device, source
    if kind == "lead" and action in LEADS:
        return kind, page, label, action, "", "", "", "", ""
    if kind == "click" and action in ACTIONS and zone in ZONES and (not target or PUBLIC_PATH.fullmatch(target)):
        return kind, page, label, action, target, dest if target else "", zone, "", ""
    return None


def increment(values, now):
    today = now.date().isoformat()
    with closing(connect()) as db, db:
        db.execute("""INSERT INTO audience VALUES(?,?,?,?,?,?,?,?,?,?,?,1)
                      ON CONFLICT(day,hour,kind,page,action,target,zone,device,source)
                      DO UPDATE SET n=n+1, label=excluded.label,target_label=excluded.target_label""",
                   (today, now.hour, *values))
        db.execute("INSERT OR IGNORE INTO audience_meta VALUES('first',?)", (now.isoformat(timespec="minutes"),))
        last = db.execute("SELECT value FROM audience_meta WHERE key='pruned'").fetchone()
        if not last or last[0] != today:
            cutoff = (now.date() - timedelta(days=KEEP_DAYS - 1)).isoformat()
            db.execute("DELETE FROM audience WHERE day < ?", (cutoff,))
            db.execute("INSERT OR REPLACE INTO audience_meta VALUES('pruned',?)", (today,))


@bp.post("/api/integrations/audience-site")
def ingest():
    key = os.getenv("SITE_AUDIENCE_INGEST_KEY")
    auth = request.headers.get("Authorization", "").encode()
    if not key or not hmac.compare_digest(auth, ("Bearer " + key).encode()):
        abort(403)
    if request.content_length is None or request.content_length > 2400:
        abort(413)
    values = fields(request.get_json(silent=True))
    if values is None:
        abort(400)
    increment(values, datetime.now(PARIS))
    return "", 204


def selected_period(args, today):
    first_allowed = today - timedelta(days=KEEP_DAYS - 1)
    if args.get("du") or args.get("au"):
        try:
            start, end = date.fromisoformat(args["du"]), date.fromisoformat(args["au"])
            if first_allowed <= start <= end <= today and (end - start).days < 366:
                return start, end, "custom", None
        except (ValueError, KeyError):
            pass
        return today - timedelta(days=6), today, "7", "Choisissez deux dates dans les 395 derniers jours, sur une période de 366 jours maximum."
    preset = args.get("periode", "7")
    if preset not in {"1", "7", "30", "90"}:
        preset = "7"
    return today - timedelta(days=int(preset) - 1), today, preset, None


def metrics():
    return dict.fromkeys(METRICS, 0)


def accumulate(totals, kind, source, n):
    totals[{"view": "views", "click": "clicks", "lead": "leads"}[kind]] += n
    if kind == "view" and source in SOURCES:
        totals["entries"] += n


def breakdown(counts, labels):
    total = sum(counts.values())
    return [{"name": labels[key], "count": n, "percent": round(100 * n / total), "key": key}
            for key, n in counts.most_common()]


def read_report(db, start, end, page, now):
    days = (end - start).days + 1
    prev_start = start - timedelta(days=days)
    first = db.execute("SELECT value FROM audience_meta WHERE key='first'").fetchone()
    since = datetime.fromisoformat(first[0]) if first else None
    retained = now.date() - timedelta(days=KEEP_DAYS - 1)
    # A previous period is comparable only when all its days were covered.
    baseline = bool(since and prev_start >= retained and prev_start > since.date())
    page_options = dict(db.execute("""SELECT page, MAX(label) FROM audience WHERE day BETWEEN ? AND ?
                                      GROUP BY page ORDER BY MAX(label) COLLATE NOCASE""", (start.isoformat(), end.isoformat())))
    if page and page not in page_options:
        page_label = db.execute("SELECT label FROM audience WHERE page=? ORDER BY day DESC LIMIT 1", (page,)).fetchone()
        if page_label:
            page_options[page] = page_label[0]
    totals, previous = metrics(), metrics()
    pages, buckets = defaultdict(metrics), defaultdict(metrics)
    channels, devices, confirmed, buttons = Counter(), Counter(), Counter(), Counter()
    query = """SELECT day, {hour} AS h, kind, page, action, target, MAX(target_label) AS dest,
                      zone, device, source, SUM(n) AS n FROM audience WHERE day BETWEEN ? AND ?"""
    params = [prev_start.isoformat(), end.isoformat()]
    if page:
        query += " AND page=?"
        params.append(page)
    query += " GROUP BY day, h, kind, page, action, target, zone, device, source"
    for row in db.execute(query.format(hour="hour" if days == 1 else "0"), params):
        day, hr, kind, path, action, target, dest, zone, device, source, n = row
        if day < start.isoformat():
            accumulate(previous, kind, source, n)
            continue
        accumulate(totals, kind, source, n)
        accumulate(pages[path], kind, source, n)
        accumulate(buckets[hr if days == 1 else day], kind, source, n)
        if kind == "view":
            devices[device] += n
            if source in SOURCES:
                channels[source] += n
        elif kind == "lead":
            confirmed[action] += n
        else:
            title = dest if action == "navigation" and dest else ACTIONS[action]
            buttons[(title, path, zone)] += n

    series = []
    for i in range(24 if days == 1 else days):
        day = start if days == 1 else start + timedelta(days=i)
        key = i if days == 1 else day.isoformat()
        covered = bool(since and day >= max(since.date(), retained) and (days != 1 or
                       (day != now.date() or i <= now.hour) and (day != since.date() or i >= since.hour)))
        series.append({"label": f"{i:02} h" if days == 1 else datelabel(day), "covered": covered, **buckets[key]})
    ranked = [{"path": path, "name": page_options.get(path, path), **counts} for path, counts in pages.items()]
    for row in ranked:
        row["rate"] = round(100 * row["leads"] / row["views"], 1) if row["views"] else None
    ranked.sort(key=lambda row: (-row["views"], -row["leads"], row["name"]))
    click_rows = [{"name": title, "path": path, "page": page_options.get(path, path), "zone": ZONES[zone], "count": n}
                  for (title, path, zone), n in buttons.most_common()]
    comparisons = {}
    for key in METRICS:
        old = previous[key]
        comparisons[key] = round((totals[key] - old) * 100 / old) if baseline and old else None
    return dict(totals=totals, comparisons=comparisons, previous=previous, baseline=baseline, since=since,
                series=series, pages=ranked, clicks=click_rows, page_options=page_options,
                channels=breakdown(channels, SOURCES), devices=breakdown(devices, DEVICES), leads=breakdown(confirmed, LEADS),
                previous_from=prev_start, previous_to=start-timedelta(days=1))


def csv_pages(rows):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Page", "Chemin", "Pages vues", "Entrées sur le site", "Clics", "Demandes confirmées", "Demandes pour 100 vues"])
    for row in rows:
        writer.writerow([row[k] for k in ("name", "path", "views", "entries", "clicks", "leads")]
                        + [str(row["rate"]).replace(".", ",") if row["rate"] is not None else ""])
    return "\ufeff" + buf.getvalue()


@bp.get("/statistiques-site")
def dashboard():
    now = datetime.now(PARIS)
    start, end, preset, warning = selected_period(request.args, now.date())
    page = request.args.get("page", "")
    if len(page) > 180 or (page and not PUBLIC_PATH.fullmatch(page)):
        abort(400)
    try:
        with closing(connect()) as db:
            db.execute("BEGIN")
            report = read_report(db, start, end, page, now)
    except sqlite3.Error:
        current_app.logger.exception("Compteurs du site indisponibles")
        html = render_template("site_audience.html", offline=True)
        return Response(html, status=503, headers={"Cache-Control": "private, no-store", "Retry-After": "30"})
    if request.args.get("export") == "pages":
        return Response(csv_pages(report["pages"]), content_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="pages-{start}-{end}.csv"',
                                 "Cache-Control": "private, no-store"})
    def link(**changes):
        args = {k: request.args[k] for k in ("periode", "du", "au", "page") if request.args.get(k)}
        args.update(changes)
        return url_for(".dashboard", **{k: v for k, v in args.items() if v not in (None, "")})
    html = render_template("site_audience.html", **report, metrics=METRICS, num=number, fmt=datelabel,
                           start=start, end=end, preset=preset, warning=warning, page=page, now=now,
                           min_date=now.date()-timedelta(days=KEEP_DAYS-1), link=link, offline=False)
    return Response(html, headers={"Cache-Control": "private, no-store"})
