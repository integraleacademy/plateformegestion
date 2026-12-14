"""Personal exam schedules. Only an explicit, authenticated reply changes attendance."""
from collections import Counter
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import date
from pathlib import Path
import re
import secrets
import sqlite3

from flask import Blueprint, abort, current_app, jsonify, render_template, request

from services import jury_exams, jury_workflow
from services.session_storage import SessionStorageError


WEEKDAYS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre")
CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


@contextmanager
def links(services):
    # Independent from sessions.json, which is also read by the notification worker.
    path = Path(services.DATA_DIR) / "jury_links.sqlite3"
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS links (person TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL)")
        yield db


def personal_link(services, key):
    """Share the same revocable token across the directory and all mailings."""
    with links(services) as db:
        db.execute("INSERT INTO links VALUES (?, ?) ON CONFLICT(person) DO NOTHING",
                   (key, secrets.token_urlsafe(32)))
        token, = db.execute("SELECT token FROM links WHERE person=?", (key,)).fetchone()
    # The reminder worker has an application context but no HTTP request.
    path = current_app.url_map.bind("localhost").build("jury_schedules.shared", {})
    return path + "#" + token, jury_workflow.fingerprint(token)


def address(person):
    return (person.get("email") or "").strip().casefold()


def identifier(person):
    value = person.get("id")
    return str(value) if value is not None else ""


def person_key(person):
    # Renames keep their link. A reassigned address or directory ID must not inherit it.
    return jury_workflow.fingerprint([identifier(person), address(person)])


def full_name(person):
    return " ".join((person.get(k) or "").strip() for k in ("prenom", "nom")).strip()


def exam_details(services, exam, day):
    """Only take hours from the matching exam, never from a training day."""
    key = exam.get("jury_exam_key")
    slots = []
    for row in exam.get("apsPlanningData") or []:
        if not day or not row.get("slots") or services.session_input_date(row.get("date")) != day:
            continue
        for slot in row.get("slots") or []:
            category = slot.get("afcCategory") or slot.get("category") or slot.get("uv")
            if key:
                if category != jury_exams.AFC_EXAMS[key][1]:
                    continue
            elif not (row.get("exam") or slot.get("modality") in ("exam", "examen") or category == "EXAMEN"):
                continue
            slots.append(slot)
    # A previous SSIAP timetable can still be on file after an exam is moved.
    stored_day = services.session_input_date(exam.get("exam_date"))
    if not slots and not key and day and (not stored_day or stored_day == day):
        slots.append({"start": exam.get("exam_start_time") or exam.get("ssiapExamStartTime"),
                      "end": exam.get("exam_end_time") or exam.get("ssiapExamEndTime"),
                      "room": exam.get("exam_room") or exam.get("ssiapExamRoom")})
    times = sorted({(s["start"], s["end"]) for s in slots
                    if CLOCK.fullmatch(s.get("start") or "") and CLOCK.fullmatch(s.get("end") or "")
                    and s["start"] < s["end"]})
    rooms = list(dict.fromkeys(s["room"].strip() for s in slots if (s.get("room") or "").strip()))
    site = {"PARIS": "Paris", "PUGET": "Puget-sur-Argens"}.get(exam.get("dirigeant_location"))
    location = exam.get("a3pRoom") or exam.get("salle") or exam.get("room") or ""
    if site and site.split("-")[0].casefold() not in location.casefold():
        location = site
    venue = " / ".join(rooms) or exam.get("catalogue_venue") or location or exam.get("dirigeant_location_label") or ""
    label = jury_exams.level(services, exam) or exam.get("display_name") or services.formation_label(exam.get("formation"))
    when = date.fromisoformat(day) if day else None
    return dict(day=day, weekday=WEEKDAYS[when.weekday()] if when else "",
                month=MONTHS[when.month - 1] if when else "", year=when.year if when else "",
                number=when.day if when else "", label=label or "Examen", afc=bool(key),
                hours=" · ".join(f"{start} – {end}" for start, end in times), venue=venue)


def _schedule_rosters(services, data, today):
    """Join the directory and assignments in memory, including legacy session IDs."""
    people = list(data.get("jurys", []))
    ids = Counter(identifier(p) for p in people if identifier(p))
    addresses = Counter(address(p) for p in people if address(p))
    result = {}
    rosters = []

    def add(person):
        key = person_key(person)
        result[key] = dict(key=key, name=full_name(person) or "Juré", email=person.get("email") or "",
                           events=[], declined=[])
        return key

    for p in people:
        unique = ids[identifier(p)] == 1 if identifier(p) else addresses[address(p)] == 1
        if unique:
            add(p)

    def resolve(member):
        # Use the same ID / unique email rule as invitations. Never join on a name.
        jid = identifier(member)
        email = address(member)
        if ids[jid] > 1 or (not jid and not email):
            return None
        if jid:
            person = services.directory_juror({"jurys": people}, member)
        else:
            matches = [p for p in people if address(p) == email]
            if len(matches) > 1:
                return None
            person = matches[0] if matches else None
        if person is not None:
            if email and address(person) and email != address(person):
                return None
            legacy = not jid or identifier(person) != jid or not email or not address(person)
            if (legacy and full_name(person) and full_name(member)
                    and full_name(person).casefold() != full_name(member).casefold()):
                return None
            return person_key(person)
        if addresses[email] > 1:
            return None
        # Older sessions may predate the global directory.
        people.append(member)
        return add(member)

    for training in data.get("sessions", []):
        if not training.get("jurys") and not training.get("afc_exam_jurys"):
            continue
        if any(training.get(k) for k in ("archived", "cancelled", "canceled", "deleted")):
            continue
        # views() can migrate old AFC rosters. Looking up one reply must not
        # change any other session in the snapshot that will be saved.
        if services.is_afc_aps_ssiap_session(training):
            training = dict(training, jurys=deepcopy(training.get("jurys") or []),
                            afc_exam_jurys=deepcopy(training.get("afc_exam_jurys") or {}))
        for exam in jury_exams.views(services, training):
            day = services.session_input_date(exam.get("date_exam"))
            end = day or services.session_input_date(exam.get("date_fin"))
            if end and end < today:
                continue
            members = {}
            for member in exam.get("jurys") or []:
                key = resolve(member)
                if key in result:
                    members.setdefault(key, []).append(member)
            if members:
                rosters.append((exam, day, members))
    return result, rosters


def mail_recipient(services, data, exam, member, now):
    """Only share the planning that includes this exact assignment and email address."""
    today = now.astimezone(jury_workflow.PARIS).date().isoformat()
    people, rosters = _schedule_rosters(services, data, today)
    email = address(member)
    recipients = [key for key, person in people.items() if email and address(person) == email]
    if len(recipients) != 1:
        return None
    key, = recipients
    target = (exam["id"], exam.get("jury_exam_key", ""))
    matches = [person for row, _, members in rosters
               if (row.get("id"), row.get("jury_exam_key", "")) == target
               for person in members.get(key, []) if identifier(person) == identifier(member)]
    if len(matches) == 1 and address(matches[0]) == email:
        return key
    return None


def schedules(services, data, today, *, reply_index=None):
    result, rosters = _schedule_rosters(services, data, today)
    session_ids = Counter(identifier(row) for row in data.get("sessions", []))
    for exam, day, members in rosters:
        details = exam_details(services, exam, day)
        for key, group in members.items():
            if any(m.get("status") == "absent" for m in group):
                if day:
                    result[key]["declined"].append(details)
                continue
            state = ("confirmed" if any(m.get("status") == "present" for m in group)
                     else "waiting" if any(m.get("notified_at") for m in group) else "planned")
            event = dict(details, state=state, today=day == today)
            result[key]["events"].append(event)
            member = group[0]
            jid = identifier(member)
            if (not day or not exam.get("id") or session_ids[identifier(exam)] != 1
                    or not jid or len(group) != 1
                    or member.get("status") not in (None, "", "pending")
                    or sum(identifier(m) == jid for m in exam["jurys"]) != 1):
                continue
            # Bind each choice to exactly what the person saw. A changed
            # time, venue, date or replacement assignment invalidates it.
            target = (exam["id"], exam.get("jury_exam_key", ""), jid)
            ref = jury_workflow.fingerprint([key, target, member.get("token"), details])
            event["reply_ref"] = ref
            if reply_index is not None:
                reply_index.setdefault((key, ref), []).append(target)
    for person in result.values():
        person["events"].sort(key=lambda e: (not e["day"], e["day"], e["hours"], e["label"]))
        person["declined"].sort(key=lambda e: (e["day"], e["label"]))
    return result


def register(app, services):
    bp = Blueprint("jury_schedules", __name__)

    @bp.after_request
    def privacy(response):
        response.headers.update({
            "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow, noarchive", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
        })
        return response

    @bp.errorhandler(sqlite3.Error)
    @bp.errorhandler(SessionStorageError)
    def unavailable(error):
        app.logger.error("JURY_SCHEDULE_READ_FAILED %s", type(error).__name__)
        return "Les plannings sont momentanément indisponibles. Réessayez dans quelques instants.", 503

    def current():
        now = jury_workflow.utcnow().astimezone(jury_workflow.PARIS)
        return schedules(services, services.load_sessions(), now.date().isoformat()), now

    @bp.get("/sessions/jurys")
    def directory():
        people, _ = current()
        with links(services) as db:
            versions = {key: jury_workflow.fingerprint(token) for key, token in db.execute("SELECT person,token FROM links")}
        rows = sorted(people.values(), key=lambda p: (not p["events"], p["name"].casefold()))
        return render_template("jury_directory.html", people=rows, versions=versions, csrf=services.jury_link_nonce())

    @bp.post("/sessions/jurys/<key>/lien")
    def link(key):
        jury_workflow.check_admin_nonce()
        action = request.form.get("action")
        if action not in ("copy", "revoke"):
            abort(400)
        if key not in current()[0]:
            abort(404)
        if action == "copy":
            path, version = personal_link(services, key)
            return jsonify(path=path, version=version)
        with links(services) as db:
            row = db.execute("SELECT token FROM links WHERE person=?", (key,)).fetchone()
            if not row or request.form.get("version") != jury_workflow.fingerprint(row[0]):
                abort(409)
            deleted = db.execute("DELETE FROM links WHERE person=? AND token=?", (key, row[0]))
            if not deleted.rowcount:
                abort(409)
            return jsonify(revoked=True)

    def view(key, preview=False):
        people, now = current()
        if key not in people:
            abort(404)
        person = people[key]
        # Whitelist the public data. Never pass the underlying session, contact or reply URLs.
        return render_template("jury_schedule.html" if preview else "jury_dates.html",
                               name=person["name"], events=person["events"], declined=person["declined"],
                               updated=now, preview=preview)

    @bp.get("/sessions/jurys/<key>/apercu")
    def preview(key):
        return view(key, preview=True)

    def authorized_person(db):
        token = request.headers.get("X-Jury-Planning", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
            abort(404)
        row = db.execute("SELECT person FROM links WHERE token=?", (token,)).fetchone()
        if not row:
            abort(404)
        return row[0]

    @bp.route("/planning-jury", methods=["GET", "POST"])
    def shared():
        # Keep the secret in the fragment, out of server access logs and link previews.
        if request.method != "POST":
            return render_template("jury_schedule.html", preview=False)
        with links(services) as db:
            key = authorized_person(db)
        return view(key)

    @bp.post("/planning-jury/reponse")
    def reply():
        with links(services) as db:
            key = authorized_person(db)
        if not request.content_length or request.content_length > 1024:
            abort(400)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or payload.get("confirmed") is not True:
            abort(400)
        answer, ref = payload.get("answer"), payload.get("exam")
        if answer not in ("present", "absent") or not isinstance(ref, str) or not re.fullmatch("[a-f0-9]{64}", ref):
            abort(400)

        def find_target(data):
            index = {}
            today = jury_workflow.utcnow().astimezone(jury_workflow.PARIS).date().isoformat()
            schedules(services, data, today, reply_index=index)
            matches = index.get((key, ref), [])
            if len(matches) != 1:
                abort(409)
            return matches[0]

        target = find_target(services.load_sessions())
        sid, exam_key, jid = target

        def resolve(data):
            # Re-check the current roster on every version-conflict retry.
            if find_target(data) != target:
                abort(409)
            exam = jury_workflow.reload_exam(services, data, sid, exam_key)
            member = jury_workflow.assigned(exam, jid) if exam else None
            if not member or jury_workflow.closed(services, exam, jury_workflow.utcnow()):
                abort(409)
            return exam, member

        with jury_workflow.member_lock(services, sid, jid):
            # Serialize revocation with the local write, never with the remote sync.
            with links(services) as db:
                db.execute("BEGIN IMMEDIATE")
                if authorized_person(db) != key:
                    abort(404)
                exam, member, _ = jury_workflow.record_response(services, resolve, answer)
            jury_workflow.sync_response(services, exam, member)
        return view(key)

    app.register_blueprint(bp)
