"""Read the EDOF catalogue through Gestion Stagiaires. Only an explicit,
authenticated admin action can issue a single-use ticket for a catalogue change.
"""
from collections import Counter
from contextlib import closing
from datetime import date, datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from zoneinfo import ZoneInfo

from flask import abort, jsonify, render_template, request, session
import requests

from services import session_catalogue, edof_daily, edof_display, edof_recovery, sync_timing, cpf_visibility

PARIS = ZoneInfo("Europe/Paris")
BRIDGE = "https://gestionstagiaires-r5no.onrender.com/api/integrations/edof-sessions"
CLAIM = "/api/integrations/edof-sessions/claim"
COURSES = {"aps":"APS", "a3p-apr":"A3P", "desp-dssp":"DIRIGEANT initial",
           "ssiap-1":"SSIAP 1", "ssiap-2":"SSIAP 2", "ssiap-3":"SSIAP 3"}
CITIES = {"puget":"Puget-sur-Argens", "paris":"Paris", "arpajon":"Arpajon-sur-Cère"}
OPERATIONS = {"create":"Créer sur EDOF","update":"Modifier les dates", "open":"Ouvrir les inscriptions",
              "close":"Fermer les inscriptions", "delete":"Supprimer sur EDOF"}
STATES = {"active":"Active", "validee":"Validée", "brouillon":"Brouillon", "archivee":"Archivée"}
REGISTRATIONS = {"open":"Inscriptions ouvertes", "closed":"Inscriptions fermées",
                 "unknown":"Ouverture à confirmer"}


class Unavailable(Exception):
    pass


def can_manage(services):
    return bool(services.ADMIN_USER and services.is_admin_session_valid() and session.get("admin_email") == services.ADMIN_USER)


def connect(services):
    path = Path(services.DATA_DIR) / "edof_planning.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=4)
    db.execute("""CREATE TABLE IF NOT EXISTS edof_links (
        slot TEXT PRIMARY KEY, target TEXT NOT NULL UNIQUE, updated REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_tickets (
        hash TEXT PRIMARY KEY, expires REAL NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_display_check (
        id INTEGER PRIMARY KEY CHECK(id=1), checked REAL NOT NULL, matches TEXT NOT NULL)""")
    edof_display.install(db)
    edof_daily.install(db)
    edof_recovery.install(db)
    return db


def exchange(ticket=None):
    token = os.environ.get("SESSION_CATALOG_TOKEN")
    if not token:
        raise Unavailable("La liaison avec Gestion Stagiaires n’est pas configurée.")
    options = dict(headers={"Authorization": "Bearer " + token}, timeout=(3, 14 if ticket else 7), allow_redirects=False)
    try:
        reply = requests.post(BRIDGE, json={"ticket":ticket}, **options) if ticket else requests.get(BRIDGE, **options)
        if ticket and reply.status_code == 409:
            raise ValueError(reply.json()["message"])
        if reply.status_code != (202 if ticket else 200):
            raise Unavailable("Le service Intégrale EDOF est indisponible. Réessayez dans quelques instants.")
        data = reply.json()
        if not isinstance(data, dict) or (not ticket and (not isinstance(data.get("rows"), list)
                or not isinstance(data.get("history"), list) or type(data.get("online")) is not bool)):
            raise Unavailable("Le relevé EDOF est illisible. Relancez le contrôle.")
        return data
    except (requests.RequestException, KeyError) as exc:
        raise Unavailable("Réponse EDOF indisponible. Consultez l’historique avant de renouveler la demande.") from exc


def slots(services, records):
    result = {}
    for item in records:
        sid = item.get("id")
        identity = session_catalogue.identity(services, item)
        course = COURSES.get(identity["slug"])
        if not sid or not course or item.get("archived") or item.get("cancelled") or item.get("draft"):
            continue
        if item.get("status") in ("draft","cancelled","annulee"):
            continue
        start = identity["start"]
        variants = [("base", course, start)]
        if course == "SSIAP 1":
            if identity["standard_start"]:
                variants = [("base", course, identity["standard_start"]), ("sst", "SSIAP 1 + SST", start)]
            elif re.search(r"\bsst\b", item.get("display_name") or "", re.I):
                variants = [("sst", "SSIAP 1 + SST", start)]
        for variant, name, begin in variants:
            slot = f"{sid}.{variant}"
            previous = []
            for alias in item.get("catalogue_aliases") or []:
                if not isinstance(alias, dict) or (alias.get("slug"), alias.get("centre")) != (identity["slug"],identity["centre"]):
                    continue
                former = alias.get("standard_start") if variant == "base" and course == "SSIAP 1" else ""
                previous.append((former or alias.get("start"), alias.get("end"), alias.get("exam")))
            result[slot] = dict(slot=slot, sid=sid, course=name, label="DESP" if name == "DIRIGEANT initial" else name,
                                city=identity["centre"], start=begin, end=identity["end"], exam=identity["exam"],
                                previous=previous, formation=item.get("formation"),
                                gestion_only=bool(item.get("catalogue_gestion_only")))
    return result


def same_family(local, row):
    return bool(local["city"] and local["course"] == row["course"]
                and row["city"] in ("", local["city"]))


def matches_dates(row, begin, end, exam):
    return bool(row["start"] and row["end"] and begin == row["start"] and row["end"] in (end, exam))


def revision(local, version):
    body = json.dumps([local, version], sort_keys=True).encode()
    return hashlib.sha256(body).hexdigest()


def compare(planning, data, links, now, *, observations=None):
    """Match only by course/variant, centre and both dates or a known earlier range.
    A collision requires a deliberate local link. Never choose by proximity alone.
    """
    sources, proposals = {}, {}
    duplicates = Counter(row["key"] for row in data["rows"])
    claimed = {value:slot for slot,value in links.items()}
    for slot, local in planning.items():
        candidates = [r for r in data["rows"] if same_family(local, r) and r["start"] and r["end"]
                      and duplicates[r["key"]] == 1 and claimed.get(r["key"],slot) == slot]
        sources[slot] = candidates
        if not (local["start"] and local["end"] and local["city"]):
            sources[slot] = []
            proposals[slot] = []
        elif slot in links:
            proposals[slot] = [r for r in candidates if r["key"] == links[slot]]
        else:
            exact = [r for r in candidates if matches_dates(r, local["start"],local["end"],local["exam"])]
            previous = [r for r in candidates if any(matches_dates(r, *p) for p in local["previous"])]
            proposals[slot] = exact or previous
    counts = Counter(items[0]["key"] for items in proposals.values() if len(items) == 1)
    assigned = {items[0]["key"]:slot for slot,items in proposals.items()
                if len(items) == 1 and counts[items[0]["key"]] == 1 and items[0]["city"]}
    last = next(iter(data["history"]), {})
    busy = last.get("code") in ("queued","running")
    successes = ("catalogue_ready","catalogue_partial","catalogue_confirmed")
    verified = last.get("code") in successes
    # Keep the last reading visible while a new one runs. Never reopen
    # write controls until the latest verification itself has finished.
    # A rejected preflight is known not to have changed EDOF. Keep the last
    # comparison visible with its timestamp until a write is uncertain.
    previous = next((event for event in data["history"] if event.get("code") in
                     (*successes,"catalogue_uncertain")),{})
    showing_previous = not verified and previous.get("code") in successes
    checked = data.get("checked") or 0
    fresh = verified and checked >= now - 1800
    current = (verified or showing_previous) and checked >= now - 86400
    output = {}
    for slot, local in planning.items():
        candidates, selected = sources[slot], proposals[slot]
        linked = slot in links
        remote = selected[0] if len(selected) == 1 and counts[selected[0]["key"]] == 1 and (selected[0]["city"] or linked) else None
        options = [r for r in candidates if assigned.get(r["key"],slot) == slot]
        options.sort(key=lambda r: (not matches_dates(r,local["start"],local["end"],local["exam"]),
                                    r["start"],r["ref"]))
        # A session can remain active after registration closes. Presence and
        # dates are independent of whether someone can currently register.
        registration = ""
        dates_confirmed = False
        if remote and checked:
            registration = remote.get("registration")
            if registration not in ("open", "closed"):
                registration = "unknown"
            if remote["state"] in ("archivee", "brouillon", "validee") and registration == "open":
                registration = "unknown"
            dates_confirmed = (remote["state"] not in ("archivee", "brouillon")
                               and matches_dates(remote, local["start"], local["end"], local["exam"]))
        tone, label = "warn", "À vérifier"
        if not (local["start"] and local["end"] and local["city"]):
            label = "Planning à compléter"
        elif not checked:
            tone, label = "new", "En attente de contrôle"
        elif linked and not remote:
            label = "Lien à vérifier"
        elif len(selected) > 1 or (selected and counts[selected[0]["key"]] > 1):
            label = "Plusieurs correspondances"
        elif remote:
            if not matches_dates(remote,local["start"],local["end"],local["exam"]):
                label = "Écart de dates"
            elif remote["state"] in ("archivee","brouillon"):
                label = "Présente · " + STATES[remote["state"]].lower()
            elif registration == "closed":
                label = "Présente · inscriptions fermées"
            elif registration != "open":
                label = "Présente · ouverture à confirmer"
            else:
                tone, label = "ok", "Présente sur EDOF · inscriptions ouvertes"
        elif selected:
            label = "Centre à confirmer"
        elif any(r["start"] == local["start"] or r["end"] == local["end"] for r in options):
            label = "Dates à rapprocher"
        elif data.get("complete") and not any(duplicates[r["key"]] > 1 for r in data["rows"] if same_family(local,r)):
            tone, label = "bad", "Non trouvée à ces dates"
        # Save only the observation, before applying the existing freshness
        # rules. Stale data must not confirm a write or influence automation.
        if observations is not None and checked:
            observations[slot] = edof_display.observation(remote, tone, label, registration, dates_confirmed)
        if not current:
            registration, dates_confirmed = "", False
            if checked and local["start"] and local["end"] and local["city"]:
                tone, label = "warn", "Contrôle en cours" if busy else "À revérifier"
        operations = []
        if remote and fresh and data["online"] and not busy:
            if remote["state"] != "archivee":
                operations.append("update")
                if remote.get("registration") != "open" and remote["state"] in ("active","validee"):
                    operations.append("open")
                if remote.get("registration") != "closed" and remote["state"] == "active":
                    operations.append("close")
            operations.append("delete")
        output[slot] = dict(**local, tone=tone, status=label, remote=remote, linked=linked,
                            registration=registration, dates_confirmed=dates_confirmed,
                            options=options if not remote and not linked and current and not busy else [],
                            revision=revision(local,data["version"]), operations=operations)
    undated = [row for row in data["rows"] if not (row["start"] and row["end"])]
    return dict(items_by_slot=output, busy=busy, fresh=fresh, current=current, online=data["online"],
                uncertain=previous if previous.get("code") == "catalogue_uncertain" else None,
                undated=undated, dated_count=len(data["rows"])-len(undated), previous_read=current and showing_previous,
                history=data["history"], last=last, complete=data.get("complete"), checked=checked)


def dates_seen(view, event):
    return bool(view["checked"] > event["at"] and event.get("ref")
                and any(r["sid"] == event.get("sid") and r["dates_confirmed"] and not r["excluded"]
                        and all(r["remote"][key] == event.get(key) for key in ("ref", "start", "end"))
                        for r in view["items_by_slot"].values()))


def last_catalogue_change(view):
    """Display only. A later check must never replace a write's timestamp."""
    for event in view["history"]:  # Newest first, manual and automatic together.
        if not event.get("at") or event.get("operation") not in OPERATIONS:
            continue
        if event.get("code") == "catalogue_confirmed":
            return event
        # A lost receipt may be followed by a successful catalogue read.
        # Require the same linked session, reference and both requested dates.
        if (event.get("code") == "catalogue_uncertain" and event["operation"] in ("create", "update")
                and view["complete"] and dates_seen(view, event)):
            return event
    return None


def ticket_hash(ticket):
    return hashlib.sha256(ticket.encode()).hexdigest()


def display_last_complete(db, view, data, planning, links, now):
    """Keep only fingerprints for display when EDOF omits a whole course.

    Never merge snapshots. No old catalogue record, identifier, or permission
    is available to the matching or write paths.
    """
    if not view["current"]:
        return
    checked = view["checked"]
    prior = db.execute("SELECT checked,matches FROM edof_display_check WHERE id=1").fetchone()
    rows = view["items_by_slot"]
    if view["complete"]:
        if view["previous_read"] or (prior and checked <= prior[0]):
            return
        matches = [revision(planning[s], links.get(s)) for s,r in rows.items()
                   if r["tone"] == "ok" and not r["excluded"] and r["remote"]]
        db.execute("""INSERT INTO edof_display_check VALUES(1,?,?)
            ON CONFLICT(id) DO UPDATE SET checked=excluded.checked, matches=excluded.matches
            WHERE excluded.checked>edof_display_check.checked""", (checked, json.dumps(matches)))
        return
    if not prior or not now-86400 <= prior[0] < checked:
        return
    seen_courses = {item["course"] for item in data["rows"]}
    changed = {event.get("sid") for event in view["history"]
               if event.get("operation") in OPERATIONS and (event.get("at") or 0) > prior[0]}
    matches = set(json.loads(prior[1]))
    for slot, row in rows.items():
        if (row["course"] not in seen_courses and row["sid"] not in changed
                and not (row["excluded"] or row["pending"] or row["creation_hold"] or row["remote"])
                and revision(planning[slot], links.get(slot)) in matches):
            row["previously_seen"] = prior[0]


def current_view(services, *, for_display=False):
    try:
        data=exchange()
    except Unavailable:
        if not for_display:
            raise
        # An admin can still consult the last results if the bridge itself
        # is offline. Never use a saved snapshot to build a job or a POST.
        data=dict(rows=[], history=[], online=False, version="", bridge_down=True)
    if not data["rows"]:
        # EDOF sometimes briefly shows zero offers before its catalogue loads.
        data["complete"]=False
        if data.get("history") and data["history"][0]["code"]=="catalogue_ready":
            data["history"][0].update(code="catalogue_unavailable",
                  message="Le catalogue est vide ou en cours de chargement. Relance le contrôle.")
    records=services.load_sessions()["sessions"]
    planning=slots(services,records)
    with closing(connect(services)) as db:
        links=dict(db.execute("SELECT slot,target FROM edof_links"))
        excluded={r[0] for r in db.execute("SELECT slot FROM edof_exclusions")}
        holds=dict(db.execute("SELECT slot,ref FROM edof_create_holds"))
        policy=edof_daily.mode(db)
        internal=edof_daily.internal_mode(db)
        included=edof_daily.included_slots(db)
        changes=db.execute("SELECT slot,action,at FROM edof_local_log ORDER BY at DESC LIMIT 10").fetchall()
    now=time.time()
    observations = {}
    view=compare(planning,data,links,now,observations=observations)
    edof_daily.decorate(view,data,excluded,policy,now,holds=holds,internal=internal,included=included)
    with closing(connect(services)) as db,db:
        edof_recovery.decorate(db,view,data,now)
        edof_daily.retry_states(db,view,now)
        view["readback"]=edof_daily.readback_state(db,view,datetime.fromtimestamp(now,PARIS))
        if view["readback"]:
            view["readback"]["seen"] = dates_seen(view,view["readback"]["change"])
        display_last_complete(db,view,data,planning,links,now)
        signatures = {slot: revision(local, links.get(slot)) for slot, local in planning.items()}
        edof_display.remember(db, data, observations, signatures, now)
        if for_display:
            view["change"] = last_catalogue_change(view)
            view["bridge_down"] = data.get("bridge_down", False)
            edof_display.present(db, view, data, signatures)
            if view["bridge_down"] and not view["historical"]:
                raise Unavailable("Connexion indisponible. Aucun relevé EDOF enregistré.")
    view["changes"]=[dict(item=planning.get(s),action=a,at=t) for s,a,t in changes]
    return data,view,records


def issue(services,intent,slot="",expected=""):
    ticket=secrets.token_hex(32)
    payload=dict(intent,_slot=slot,_expected=expected)
    with closing(connect(services)) as db,db:
        db.execute("DELETE FROM edof_tickets WHERE expires<=?",(time.time(),))
        db.execute("INSERT INTO edof_tickets VALUES(?,?,?)",(ticket_hash(ticket),time.time()+60,json.dumps(payload)))
    return exchange(ticket)


def register(app, services):
    @app.post(CLAIM)
    def edof_claim():
        token = os.environ.get("SESSION_CATALOG_TOKEN")
        if not token or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()):
            abort(401)
        body = request.get_json(silent=True)
        ticket = body.get("ticket") if isinstance(body,dict) else None
        if not isinstance(ticket,str) or not re.fullmatch("[a-f0-9]{64}", ticket):
            abort(400)
        with closing(connect(services)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM edof_tickets WHERE hash=? AND expires>?", (ticket_hash(ticket),time.time())).fetchone()
            if not row:
                abort(403)
            db.execute("DELETE FROM edof_tickets WHERE hash=?", (ticket_hash(ticket),))
        intent=json.loads(row[0])
        slot, expected=intent.pop("_slot",""),intent.pop("_expected","")
        if intent["operation"]!="check":
            local=slots(services,services.load_sessions()["sessions"]).get(slot)
            if not local or revision(local,intent["version"])!=expected:
                abort(409)
            with closing(connect(services)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM edof_exclusions WHERE slot=?",(slot,)).fetchone():
                    abort(409)
                if intent.get("automatic"):
                    mode=edof_daily.mode(db)
                    if (intent["operation"] not in ("create", "update")
                            or (mode!="sync" and not (mode=="dates" and intent["operation"]=="update"))
                            or not edof_daily.allowed_at_dispatch(db,local)):
                        abort(409)
                    current_link=db.execute("SELECT target FROM edof_links WHERE slot=?",(slot,)).fetchone()
                    if current_link and (intent["operation"]=="create" or current_link[0]!=intent["key"]):
                        abort(409)
                elif intent["operation"]=="delete":
                    # Do not recreate a session that the admin asked to remove,
                    # even if the outcome of the remote request is not yet known.
                    edof_daily.set_excluded(db,slot,True)
                if intent["operation"]=="create":
                    if not db.execute("INSERT OR IGNORE INTO edof_create_holds VALUES(?,?,?)",
                                      (slot,intent["reference"],time.time())).rowcount:
                        abort(409)
        response = jsonify(intent)
        response.headers["Cache-Control"] = "no-store"
        return response

    def submit(form):
        operation = form.get("operation")
        intent = {"operation":operation}
        slot=expected=""
        if operation in ("catchup","cancel_catchup"):
            _,view,_=current_view(services)
            with closing(connect(services)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                return dict(message=edof_recovery.schedule(db,view,form))
        if operation=="policy":
            if form.get("confirmed")!="yes":
                raise ValueError("Confirme le fonctionnement quotidien choisi.")
            with closing(connect(services)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                edof_daily.set_mode(db,form.get("policy"),form.get("previous"),
                                    form.get("internal"),form.get("prior_internal"))
                if (form.get("policy")!=form.get("previous")
                        or form.get("internal")!=form.get("prior_internal")):
                    db.execute("UPDATE edof_recovery SET cancelled=1 WHERE day=?",(datetime.now(PARIS).date().isoformat(),))
            return dict(message="Réglage quotidien enregistré.")
        if operation != "check":
            data, view, _ = current_view(services)
            slot = form.get("slot", "")
            local = view["items_by_slot"].get(slot)
            if not local or local["revision"] != form.get("revision"):
                raise ValueError("Le planning ou le catalogue a changé. Actualisez le suivi.")
            expected=local["revision"]
            if operation in ("exclude","include"):
                if form.get("confirmed")!="yes" or (operation=="include")!=local["excluded"]:
                    raise ValueError("Confirme ce changement sur la fiche à jour.")
                with closing(connect(services)) as db,db:
                    db.execute("BEGIN IMMEDIATE")
                    edof_daily.set_excluded(db,slot,operation=="exclude")
                return dict(message="Session exclue du contrôle." if operation=="exclude" else "Session réintégrée au contrôle.")
            if local["excluded"] or view["busy"]:
                raise ValueError("Vérifiez le suivi de cette session avant toute action.")
            target = form.get("key")
            if operation in ("link","unlink"):
                with closing(connect(services)) as db, db:
                    if operation == "unlink":
                        db.execute("DELETE FROM edof_links WHERE slot=?", (slot,))
                    else:
                        if not any(r["key"] == target for r in local["options"]):
                            raise ValueError("La session sélectionnée ne correspond pas au parcours.")
                        try:
                            db.execute("INSERT INTO edof_links VALUES(?,?,?)",(slot,target,time.time()))
                        except sqlite3.IntegrityError:
                            raise ValueError("Cette fiche est déjà associée. Actualisez le suivi.") from None
                return dict(message="Association locale enregistrée." if operation=="link" else "Association locale retirée.")
            row = local["remote"]
            if operation=="create":
                row=next((x for x in local["models"] if x["key"]==target),None)
                ref=form.get("reference","").strip()
                if (not row or not re.fullmatch(r"[a-zA-Z0-9]{1,32}",ref) or any(
                        (x["offer"],x["action"])==(row["offer"],row["action"]) and x["ref"].casefold()==ref.casefold()
                        for x in data["rows"])):
                    raise ValueError("Vérifie le modèle et choisis une référence unique de 1 à 32 lettres ou chiffres.")
                intent.update(reference=ref,start=local["start"],end=local["end"])
            if not row or operation not in local["operations"] or row["key"] != target:
                raise ValueError("Relancez la vérification pour confirmer la fiche EDOF.")
            if form.get("confirmed") != "yes" or operation=="delete" and form.get("reference","").strip() != row["ref"]:
                raise ValueError("Confirmez l’opération et vérifiez la référence de la session.")
            intent.update(version=data["version"], key=target, sid=local["sid"])
            if operation == "update":
                try:
                    start, end = [date.fromisoformat(form.get(k,"")) for k in ("start","end")]
                except ValueError:
                    raise ValueError("Renseignez les deux dates.") from None
                if start <= datetime.now(PARIS).date() or end <= start:
                    raise ValueError("Le début doit être après aujourd’hui et la fin après le début.")
                if (start.isoformat(),end.isoformat()) == (row["start"],row["end"]):
                    raise ValueError("Les dates sont déjà identiques.")
                intent.update(start=start.isoformat(), end=end.isoformat())
        result = issue(services,intent,slot,expected)
        # Keep the association even when both EDOF dates move. The planning
        # record and the next observed catalogue dates remain independent.
        if operation == "update":
            with closing(connect(services)) as db, db:
                db.execute("INSERT OR IGNORE INTO edof_links VALUES(?,?,?)",(slot,target,time.time()))
        return dict(message=result["message"])

    @app.route("/sessions/edof", methods=["GET","POST"])
    def edof_sessions():
        if not can_manage(services):
            abort(403)
        if request.method == "POST":
            expected = session.get("session_location_csrf")
            if not expected or not hmac.compare_digest(expected.encode(), request.form.get("csrf","").encode()):
                abort(403)
        try:
            if request.method == "POST":
                response = jsonify(submit(request.form))
            else:
                data, view, records = current_view(services, for_display=True)
                # Filter only the presentation, after matching against the full
                # catalogue. Never narrow daily processing to the selected course.
                now = datetime.fromtimestamp(time.time(), PARIS)
                today = now.date()
                periods = {
                    record["id"]: services.session_dashboard_status(record,
                        services.parse_date(record.get("date_debut")),
                        services.parse_date(record.get("date_fin")), today)
                    for record in records if record.get("id")
                }
                groups = {"a-venir": [], "incomplet": [], "en-cours": []}
                rows = sorted((r for r in view["items_by_slot"].values() if periods[r["sid"]] in groups),
                              key=lambda row: (row["start"], row["label"]))
                # Exclusions belong to individual pathways, not to the whole
                # planning session. Keep them accessible outside all totals.
                groups["hors-controle"] = []
                for row in rows:
                    row["family"] = row["label"].removesuffix(" + SST")
                    key = "hors-controle" if row["excluded"] else periods[row["sid"]]
                    groups[key].append(row)
                families = sorted({row["family"] for row in rows}, key=lambda name: (name != "APS", name))
                upcoming = groups["a-venir"]
                cpf_visibility.annotate(rows, view, data, records, now)
                all_ok = bool(upcoming) and all(r["display_tone"] == "ok" for r in upcoming)
                response = jsonify(busy=view["busy"] or view["cpf_busy"],html=render_template("session_edof.html",view=view, rows=rows,
                    groups=groups, upcoming=upcoming, families=families, all_ok=all_ok,
                    change=view["change"],
                    next_sync=sync_timing.edof_window(now, view["daily_check"]),
                    cities=CITIES, states=STATES, registrations=REGISTRATIONS, actions=OPERATIONS,
                    stamp=lambda t:datetime.fromtimestamp(t,PARIS).strftime("%d/%m/%Y à %H h %M") if t else "En attente"))
        except (Unavailable, sqlite3.Error, OSError) as exc:
            message = str(exc) if isinstance(exc,Unavailable) else "Le suivi EDOF est temporairement indisponible."
            response = jsonify(message=message)
            response.status_code = 503
        except ValueError as exc:
            response = jsonify(message=str(exc))
            response.status_code = 409
        response.headers["Cache-Control"] = "private, no-store"
        return response
