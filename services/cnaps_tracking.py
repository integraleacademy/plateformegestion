"""Private, read-only comparison with the last CNAPS observations.

The daily or manual operator records the result. No portal calls, no scheduler
and no writes to the training catalogue are performed by this module.
"""
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, redirect, render_template, request, session, url_for

from services import cnaps_runs, sync_timing

PARIS = ZoneInfo("Europe/Paris")
KINDS = ("APS", "A3P")
RESULTS = {"initial": "Relevé initial", "stable": "Aucun envoi nécessaire",
           "suivi": "Contrôle terminé", "partiel": "Contrôle partiel", "erreur": "Échec du passage"}
ISSUES = {"acces": "Accès au portail à rétablir", "conflit": "Écart à examiner",
          "incomplet": "Informations à compléter", "incertain": "Envoi à confirmer",
          "retrait": "Retrait à valider", "indisponible": "Service indisponible"}


def _now():
    return datetime.now(PARIS)


def _path(services):
    return Path(services.DATA_DIR) / "cnaps_calendar.sqlite3"


def _read(db):
    last = db.execute("SELECT id, snapshot FROM reports ORDER BY id DESC LIMIT 1").fetchone()
    if not last:
        return 0, {}
    state = json.loads(last[1])
    if not isinstance(state.get("records"), dict):
        raise ValueError("Relevé illisible")
    return last[0], state


def _load(services):
    path = _path(services)
    if not path.exists():
        return 0, {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        return _read(db)


def _source(services, sessions):
    rows = {}
    for item in sessions:
        code = item.get("formation")
        sid = item.get("id")
        if not sid or code not in KINDS:
            continue
        if sid in rows:
            raise ValueError("Identifiant en double")
        start, end, exam = (services.session_input_date(item.get(k))
                            for k in ("date_debut", "date_fin", "date_exam"))
        venue = " ".join(services.training_location(item).split()).casefold()
        common = dict(code=code, lieu=venue, site=item.get("catalogue_venue") or "")
        training = dict(common, date=start, fin=end, mode=item.get("apsPlanningMode") or "",
                        distance=services.session_modality_date_range(item, "elearning"),
                        centre=services.session_modality_date_range(item, "presentiel"))
        test = dict(common, date=exam, salle=item.get("exam_room") or "",
                    debut=item.get("exam_start_time") or "", fin_heure=item.get("exam_end_time") or "")
        inactive = (item.get("archived") or item.get("cancelled") or item.get("draft")
                    or item.get("status") in ("draft", "cancelled", "annulee"))
        rows[sid] = dict(sid=sid, code=code, label=item.get("display_name") or code,
                         active=not inactive, F=training, E=test)
    return rows


def _revision(version, rows):
    return sha256(json.dumps([version, rows], sort_keys=True).encode()).hexdigest()


def _source_changed(source, previous, key):
    changed = {k for k, v in source.items() if k != "date" and previous.get(k) != v}
    if not changed:
        return False
    # A first APS timetable can make the mode explicit without changing the
    # periods already recorded. Never rewrite the evidence or the revision.
    if (changed != {"mode"} or key != "F" or source.get("code") != "APS"
            or previous.get("mode") not in (None, "") or source["date"] != previous.get("date")
            or "distance" not in previous):
        return True
    start, end = source["date"], source["fin"]
    remote, onsite = source.get("distance"), source.get("centre")
    if source["mode"] == "full_presentiel":
        return not (remote is None and onsite == {"start": start, "end": end})
    if source["mode"] == "elearning_presentiel" and isinstance(remote, dict) and isinstance(onsite, dict):
        return not (remote.get("start") == start and onsite.get("end") == end
                    and start <= (remote.get("end") or "") < (onsite.get("start") or "") <= end)
    return True


def _part(source, rec, key, withdrawn):
    target = source["date"]
    remote = rec.get("date", "")
    linked = bool(rec.get("ref"))
    previous = rec.get("source", {})
    reason = ISSUES.get(rec.get("issue"), "")
    if withdrawn:
        tone, label = "warn", "Retrait à valider"
    elif rec.get("action") == "erreur":
        tone, label = "bad", "Échec"
    elif not target or (key == "F" and (not source["fin"] or source["fin"] < target)):
        tone, label = "warn", "Date à compléter"
    elif linked and remote != target:
        tone, label = "warn", "Écart de date"
    elif rec.get("action") == "revoir":
        tone, label = "warn", "À vérifier"
    elif not linked:
        tone, label = "new", "À synchroniser"
    elif _source_changed(source, previous, key):
        tone, label = "warn", "À mettre à jour"
        if previous.get("fin") != source.get("fin"):
            reason = "Fin de formation modifiée"
        elif any(previous.get(k) != source.get(k) for k in ("lieu", "site", "salle")):
            reason = "Lieu modifié"
        else:
            reason = "Parcours ou modalités modifiés" if key == "F" else "Parcours ou horaires modifiés"
    else:
        tone, label = "ok", ("Synchronisée" if key == "F" else "Synchronisé")
    return dict(tone=tone, label=label, reason=reason, ref=rec.get("ref"), planned=target,
                remote=remote, checked=rec.get("checked"), sent=rec.get("sent"))


def _summary(rows, state, today, archived=()):
    records = state.get("records", {})
    visible, cards = [], {}
    for sid in sorted(rows.keys() | records.keys()):
        stored = records.get(sid, {})
        row = rows.get(sid) or stored.get("row")
        withdrawn = not rows.get(sid, {}).get("active")
        if withdrawn and not stored:
            continue
        start = row["F"]["date"]
        if not stored and (not start or start <= today):
            continue
        training, exam = (_part(row[k], stored.get(k, {}), k, withdrawn) for k in ("F", "E"))
        matched = training["tone"] == exam["tone"] == "ok"
        result = dict(sid=sid, exists=sid in rows, code=row["code"], label=row["label"],
                      start=start, end=row["F"]["fin"], F=training, E=exam, ok=matched,
                      withdrawn=withdrawn)
        cards[sid] = result
        # A later exam or remote date must not revive a finished course.
        # Preserve its card, references and ledger for the session archive.
        if sid in archived or (result["end"] and result["end"] < today):
            continue
        if max(start, result["end"], exam["planned"], training["remote"], exam["remote"]) >= today:
            visible.append(result)
    visible.sort(key=lambda r: (r["start"], r["sid"]))
    count = sum(r["ok"] for r in visible)
    isolated = [v for v in state.get("isolated", []) if v["date"] >= today]
    latest = cnaps_runs.last_day(state)
    return dict(rows=visible, cards=cards, ok=count, todo=len(visible)-count,
                isolated=isolated, log=state.get("log", []), last=state.get("auto"), manual=state.get("manual"),
                checked=state.get("checked"), sent=state.get("sent"),
                stale=bool(latest and latest[:10] < (date.fromisoformat(today)-timedelta(days=1)).isoformat()))


def _can_report(services):
    return bool(services.is_admin_session_valid() and services.ADMIN_USER
                and session.get("admin_email") == services.ADMIN_USER)


def overview(services, sessions):
    try:
        version, state = _load(services)
        now = _now()
        data = _summary(_source(services, sessions), state, now.date().isoformat(),
                        archived={s.get("id") for s in sessions if s.get("archived")})
        run = cnaps_runs.status(_path(services), state, now)
        return dict(data, initialized=bool(version), can_report=_can_report(services),
                    run=run, next_sync=sync_timing.cnaps_window(now, run))
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        current_app.logger.exception("Suivi CNAPS indisponible")
        return {"unavailable": True, "cards": {}}


def _require(condition, message="Relevé incomplet ou invalide."):
    if not condition:
        raise ValueError(message)


def _day(value):
    _require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value)
    return value


def _ref(value):
    _require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,14}", value), "Référence CNAPS invalide.")
    return value


def _report(state, rows, payload, now, mode="auto", ref=""):
    _require(isinstance(payload, dict) and set(payload) <= {"jour", "bilan", "fiches", "isoles", "motif"})
    day, result = _day(payload["jour"]), payload["bilan"]
    first = result == "initial"
    today = now.date().isoformat()
    _require(result in RESULTS and first == (not state), "Relevé initial déjà enregistré ou manquant.")
    _require(day <= today if first else day == today, "Vérifiez le jour du contrôle à Paris.")
    if not first:
        _require(day >= cnaps_runs.last_day(state), "Ce relevé est antérieur au dernier passage.")
        if mode == "manual":
            _require(bool(ref), "Référence de demande manuelle manquante.")
        else:
            _require(mode == "auto" and day > (state.get("auto") or "")[:10],
                     "Le passage automatique est déjà enregistré.")
    stamp = day if first else now.isoformat(timespec="minutes")
    records = state.setdefault("records", {})
    isolated = state.setdefault("isolated", [])
    refs = {part["ref"] for rec in records.values() for part in (rec.get("F", {}), rec.get("E", {})) if part.get("ref")}
    refs.update(item["ref"] for item in isolated)
    entries = payload.get("fiches", [])
    issue = payload.get("motif", "")
    _require(not issue or issue in ISSUES)
    _require(isinstance(entries, list) and len(entries) <= 500)
    _require((not first or entries) and (first or "isoles" not in payload))
    _require(result != "stable" or (not entries and not issue))
    _require(result != "suivi" or entries)
    _require(result not in ("partiel", "erreur") or issue)
    _require(isinstance(payload.get("isoles", []), list))
    for code, ref, when in payload.get("isoles", []):
        _require(code in KINDS and _ref(ref) not in refs)
        isolated.append(dict(code=code, ref=ref, date=_day(when)))
        refs.add(ref)
    seen = set()
    checked = len(isolated) if first else 0
    sent = 0
    for entry in entries:
        _require(isinstance(entry, list) and len(entry) in (4, 5))
        sid, key, action, *detail = entry
        _require(key in ("F", "E") and sid in rows and (sid, key) not in seen,
                 "Session inconnue ou fiche en double.")
        seen.add((sid, key))
        row = rows[sid]
        rec = records.setdefault(sid, {"row": row})
        part = rec.setdefault(key, {})
        _require(row["active"], "Session retirée du calendrier actif.")
        if action in ("lu", "envoye"):
            _require(result != "erreur" and len(detail) == 2)
            ref, remote = _ref(detail[0]), _day(detail[1])
            _require(part.get("ref", ref) == ref, "La référence ne correspond pas au suivi.")
            _require(ref == part.get("ref") or ref not in refs, "Référence déjà affectée.")
            refs.add(ref)
            part.update(action=action, ref=ref, date=remote, source=row[key], checked=stamp, issue="")
            rec["row"] = row
            checked += 1
            if action == "envoye":
                part["sent"] = stamp
                sent += 1
        else:
            _require(result in ("partiel", "erreur") and action in ("revoir", "erreur")
                     and len(detail) == 1 and detail[0] in ISSUES)
            part.update(action=action, issue=detail[0])
    state["initial" if first else mode] = stamp
    if checked:
        state["checked"] = stamp
    if sent:
        state["sent"] = stamp
    log = dict(at=stamp, result=result, title=RESULTS[result], detail=ISSUES.get(issue),
               checked=checked, sent=sent, mode="initial" if first else mode, request_ref=ref)
    state["log"] = [log] + state.get("log", [])[:6]
    return state


def _save(services, revision, payload, claim):
    with closing(sqlite3.connect(_path(services), timeout=4)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        version, state = _read(db)
        rows = _source(services, services.load_sessions()["sessions"])
        if not hmac.compare_digest(_revision(version, rows), revision):
            abort(409, "Le planning ou le suivi a changé. Rechargez la page.")
        now = _now()
        mode, ref = cnaps_runs.finish(db, now, claim) if version else ("initial", "")
        updated = _report(state, rows, payload, now, mode, ref)
        db.execute("INSERT INTO reports(snapshot) VALUES (?)", (json.dumps(updated, ensure_ascii=False),))


def register(app, services):
    cnaps_runs.register(app, services, sys.modules[__name__])

    @app.route("/sessions/cnaps/releve", methods=["GET", "POST"])
    def cnaps_report():
        if not _can_report(services):
            abort(403)
        if request.method == "POST":
            if (request.content_length or 0) > 160000:
                abort(413)
            token = session.get("session_location_csrf")
            if not token or not hmac.compare_digest(token.encode(), request.form.get("csrf", "").encode()):
                abort(403)
            try:
                _save(services, request.form.get("revision", ""), json.loads(request.form.get("report", "")),
                      request.form.get("claim", ""))
            except (TypeError, KeyError, ValueError, RecursionError) as exc:
                message = str(exc) if type(exc) is ValueError and str(exc).endswith(".") else "Format ou contenu du relevé invalide."
                return render_template("cnaps_report.html", error=message), 400
            except (OSError, sqlite3.Error):
                current_app.logger.exception("Échec du stockage du relevé CNAPS")
                abort(503)
            flash("Suivi CNAPS enregistré. Le calendrier reste inchangé.", "success")
            return redirect(url_for("sessions_home", cnaps="toutes", _anchor="cnaps"), code=303)
        version, state = _load(services)
        rows = _source(services, services.load_sessions()["sessions"])
        now = _now()
        sender = (getattr(services, "BREVO_SENDER_EMAIL", "") or getattr(services, "BREVO_FROM_EMAIL", "")
                  or getattr(services, "FROM_EMAIL", ""))
        return render_template("cnaps_report.html", revision=_revision(version, rows),
                               today=now.date().isoformat(), initialized=bool(version), issues=ISSUES,
                               run=cnaps_runs.status(_path(services), state, now, include_test=True),
                               recipient=cnaps_runs.RECIPIENT, sender=sender)
