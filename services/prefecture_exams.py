"""Private record of SSIAP exam notifications, separate from session opening."""
from calendar import monthrange
from datetime import date, datetime
from hashlib import sha256
import hmac
import sys
from zoneinfo import ZoneInfo

from flask import abort, flash, redirect, request, session, url_for

from services import jury_exams, ssiap_dossier

PARIS = ZoneInfo("Europe/Paris")
LABEL = "Déclarer l’examen SSIAP en préfecture au moins 2 mois avant sa date"
OLD_LABEL = "La préfecture a été avisée de la date d'examen 2 mois avant le démarrage (65 jours avant début de session)"
RULE = {"name": LABEL, "relative_to": "exam", "offset_type": "before", "months": 2}
HISTORY = "prefecture_ssiap_history"


def _now():
    return datetime.now(PARIS)


def today():
    return _now().date()


def target(services, training):
    code = str(training.get("formation") or "").upper().replace(" ", "")
    if code == "AFC_APS_SSIAP":
        return "SSIAP 1 · AFC", jury_exams.exam_dates(services, training)["ssiap1"]
    if code in ("SSIAP", "SSIAP1", "SSIAP2", "SSIAP3"):
        level = code[-1] if code[-1].isdigit() else services.session_catalogue.level(training)
        return "SSIAP " + level, services.session_input_date(training.get("date_exam"))
    return None, ""


def deadline(exam):
    if not exam:
        return None
    d = date.fromisoformat(exam)
    year, month = divmod(d.year * 12 + d.month - 1 - 2, 12)
    return datetime(year, month + 1, min(d.day, monthrange(year, month + 1)[1]))


def _step(training):
    return next((s for s in training.get("steps", []) if s.get("name") in (LABEL, OLD_LABEL)), {})


def _matches(entry, level, exam):
    return bool(exam and entry.get("exam") == exam and entry.get("level") == level)


def apply_to_step(services, training, step):
    """Preserve old checked steps and tie every new confirmation to a dated exam."""
    level, exam = target(services, training)
    history = training.get(HISTORY, [])
    if not history and step.get("done") and exam:
        history = training[HISTORY] = [dict(exam=exam, level=level, declared=True,
                                            recorded=step.get("done_at"), sent_on="")]
    if history:
        previous = history[-1]
        step["done"] = previous["declared"] and _matches(previous, level, exam)
        step["done_at"] = previous.get("recorded") if step["done"] else None


def describe(services, training, today):
    level, exam = target(services, training)
    if not level:
        return None
    history = training.get(HISTORY, [])
    previous = history[-1] if history else {}
    changed = bool(previous.get("declared") and not _matches(previous, level, exam))
    declared = bool(exam and (previous["declared"] and not changed if history else _step(training).get("done")))
    due = deadline(exam)
    remaining = (due.date() - today).days if due else None
    sent_on = previous.get("sent_on") if declared else ""
    if not exam:
        tone, label, detail = "warn", "Date à préciser", "Examen non daté"
    elif declared:
        tone, label = "ok", "Déclaré"
        detail = "Date d’envoi non précisée"
        if sent_on:
            detail = "Envoyé le " + date.fromisoformat(sent_on).strftime("%d/%m/%Y")
            if sent_on > due.date().isoformat():
                tone, detail = "warn", detail + " · après l’échéance"
    else:
        tone = "bad" if remaining < 0 else ("warn" if remaining <= 14 or changed else "new")
        label = "À reconfirmer" if changed else "À déclarer"
        if remaining < 0:
            detail = f"Échéance dépassée de {-remaining} j"
        else:
            detail = {0: "Dernier jour", 1: "Échéance demain"}.get(remaining, f"Dans {remaining} jours")
    revision = sha256(str((training["id"], exam, level, declared, len(history), previous.get("recorded"))).encode()).hexdigest()
    return dict(sid=training["id"], name=training.get("display_name") or level, level=level,
                exam=exam, due=due.date().isoformat() if due else "", declared=declared,
                tone=tone, label=label, detail=detail, revision=revision, remaining=remaining,
                previous=previous.get("exam") if changed else None, sent_on=sent_on,
                active=not training.get("archived") and not training.get("cancelled")
                       and not training.get("draft") and training.get("status") not in ("draft", "cancelled")
                       and (exam or services.session_input_date(training.get("date_fin")) or "9999") >= today.isoformat())


def overview(services, sessions):
    today = _now().date()
    cards, rows = {}, []
    for training in sessions:
        item = describe(services, training, today)
        # An exam can fall after the final day of class. Keep the declaration
        # on file, but omit finished courses from this panel and its totals.
        if not item or not item["active"]:
            continue
        end = services.session_input_date(training.get("date_fin"))
        if end and end < today.isoformat():
            continue
        cards[item["sid"]] = item
        rows.append(item)
    rows.sort(key=lambda i: (i["exam"] or "9999", i["sid"]))
    pending = [row for row in rows if not row["declared"]]
    return dict(cards=cards, rows=rows, declared=len(rows)-len(pending), pending=len(pending),
                last_sent=max((r["sent_on"] for r in rows if r["sent_on"]), default=""),
                overdue=sum((r["remaining"] or 0) < 0 for r in pending),
                nearest=next((r for r in pending if r["due"]), None), today=today.isoformat())


def check_csrf():
    csrf = session.get("session_location_csrf")
    if not csrf or not hmac.compare_digest(csrf.encode(), request.form.get("csrf", "").encode()):
        abort(403)


def record(services, training, action, revision, sent_on=""):
    now = _now()
    current = describe(services, training, now.date())
    if not current or not current["exam"] or not current["active"]:
        abort(409, "Cet examen doit être daté et actif.")
    if current["revision"] != revision:
        abort(409, "La date ou le suivi a changé. Rechargez la page.")
    if action not in ("declare", "reopen") or (action == "reopen" and not current["declared"]):
        abort(400)
    if sent_on:
        if action != "declare" or services.session_input_date(sent_on) != sent_on or sent_on > now.date().isoformat():
            abort(400, "La date de déclaration doit être valide et ne peut pas être future.")
    services.sync_steps(training)
    training.setdefault(HISTORY, []).append(dict(level=current["level"], exam=current["exam"],
        declared=action == "declare", recorded=now.strftime("%Y-%m-%d %H:%M:%S"), sent_on=sent_on))
    services.sync_steps(training)


def register(app, services):
    ssiap_dossier.register(app, services, sys.modules[__name__])
    app.jinja_env.globals["prefecture_step_label"] = LABEL
    @app.post("/sessions/<sid>/prefecture-examen")
    def prefecture_exam_record(sid):
        if not services.is_admin_session_valid():
            abort(403)
        check_csrf()
        data = services.load_sessions()
        training = services.find_session(data, sid)
        if not training:
            abort(404)
        record(services, training, request.form.get("action"), request.form.get("revision"),
               request.form.get("sent_on", "").strip() if request.form.get("action") == "declare" else "")
        services.save_sessions(data)
        flash("Suivi de l’examen mis à jour. Aucun envoi en préfecture.", "success")
        view = request.form.get("view")
        return redirect(url_for("sessions_home", prefecture=view if view in ("tous", "a-declarer", "declares") else "tous",
                                formation=request.form.get("formation") or None, statut=request.form.get("statut") or None,
                                _anchor="prefecture"), code=303)
