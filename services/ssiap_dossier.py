"""Dossier d'impression SSIAP, isolé du suivi des déclarations et des invitations."""
import base64
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from datetime import datetime
from io import BytesIO
from pathlib import Path

from flask import abort, flash, redirect, request, send_file, url_for
from reportlab.lib.utils import ImageReader
from werkzeug.utils import secure_filename

from services import ssiap_documents as pdf, ssiap_stationery as stationery
from services.session_storage import _locked

DESTINATION = "SDIS DU VAR\nGroupement Prévention\n24 allée de Vaugrenier\nZAC Les Ferrières\n83490 LE MUY"
ARTWORK = ("trainer_full", "juror_mark", "center_head", "juror_head", "juror_foot")
SCOPE = {"SSIAP", "SSIAP1", "SSIAP2", "SSIAP3"}
PARTS = {"courrier": "Demande de présidence de jury", "planning": "Planning détaillé de la formation",
         "engagement": "Lettre d’engagement du membre du jury"}


def identity(value):
    clean = unicodedata.normalize("NFKD", str(value or "").lower())
    return re.sub(r"[^a-z0-9]", "", clean)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def clean(value, size, label, required=True):
    text = " ".join(str(value or "").split())
    if (required and not text) or len(text) > size or any(ord(c) < 32 for c in text):
        raise ValueError(f"{label} à vérifier ({size} caractères maximum).")
    try:
        text.encode("cp1252")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{label} contient un caractère non imprimable.") from exc
    return text


def model_path(services):
    return Path(services.DATA_DIR) / "ssiap_prefecture" / "modele.json"


def model(services):
    path = model_path(services)
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def store_model(services, today):
    if request.form.get("authorized") != "yes":
        raise ValueError("Confirmez l’accord des deux signataires pour les sessions SSIAP.")
    path = model_path(services)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with _locked(str(path), exclusive=True):
        old = model(services)
        if request.form.get("version") != digest(old):
            raise ValueError("Les modèles ont changé. Rechargez la fiche.")
        values = dict(trainer=clean(request.form.get("trainer"), 80, "Formateur"),
                      juror=clean(request.form.get("juror"), 80, "Membre du jury"),
                      position=clean(request.form.get("position"), 120, "Fonction"), updated=today)
        same_trainer = identity(values["trainer"]) == identity(old.get("trainer"))
        same_juror = (identity(values["juror"]) == identity(old.get("juror"))
                      and values["position"] == old.get("position"))
        for key in ARTWORK:
            upload = request.files.get(key)
            if upload and upload.filename:
                content = pdf.validated_image(upload.stream.read(3 * 1024 * 1024 + 1))
                values[key] = base64.b64encode(content).decode("ascii")
            elif (key == "center_head" or (key.startswith("trainer_") and same_trainer)
                  or (key.startswith("juror_") and same_juror)):
                values[key] = old.get(key, "")
        if not identity(values["trainer"]) or not identity(values["juror"]):
            raise ValueError("Vérifiez les identités des signataires.")
        if not values.get("trainer_full") or not values.get("juror_mark"):
            raise ValueError("Joignez la signature complète du formateur et la signature du membre de jury correspondant aux noms indiqués.")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            try:
                json.dump(values, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(handle.name, path)
            finally:
                Path(handle.name).unlink(missing_ok=True)


def artwork(profile, key):
    if profile.get(key):
        return ImageReader(BytesIO(base64.b64decode(profile[key])))
    return None


def session_info(services, tracking, s, profile):
    level, exam = tracking.target(services, s)
    start, end = [services.session_input_date(s.get(k)) for k in ("date_debut", "date_fin")]
    today = tracking.today().isoformat()
    rows = s.get("apsPlanningData") or []
    sessions = [(day.get("date"), slot) for day in rows for slot in day.get("slots", [])]
    exams = [(day, slot) for day, slot in sessions
             if slot.get("modality") in ("exam", "examen") or slot.get("uv") == "EXAMEN"]
    classes = [(day, slot) for day, slot in sessions if slot.get("modality") == "presentiel"]
    exam_slot = exams[0][1] if exams else {}
    names = {slot["trainer"].strip() for _, slot in classes if slot.get("trainer")}
    fallback = (s.get("ssiapTrainer") or s.get("apsTrainer") or s.get("formateur") or profile.get("trainer") or "")
    trainer = ", ".join(sorted(names)) if names else str(fallback).strip()
    standard = (classes[0][0] if classes else s.get("catalogue_standard_start")) or ""
    venue = (exam_slot.get("room") or s.get("exam_room") or s.get("ssiapExamRoom")
             or services.training_location(s))
    begin = exam_slot.get("start") or s.get("exam_start_time") or s.get("ssiapExamStartTime") or "08:30"
    until = exam_slot.get("end") or s.get("exam_end_time") or s.get("ssiapExamEndTime") or "16:30"
    roster = [(f"{j.get('prenom') or ''} {j.get('nom') or ''}".strip(), j.get("status"))
              for j in s.get("jurys") or []]
    present = [name for name, status in roster if status != "absent" and name]
    default = profile.get("juror", "")
    match = next((name for name in present if identity(name) == identity(default)), None)
    juror = default if match or not roster else (present[0] if len(present) == 1 else "")
    juror_ok = bool(juror and juror == default and profile.get("juror_mark"))
    trainer_ok = bool(trainer and identity(trainer) == identity(profile.get("trainer"))
                      and profile.get("trainer_full") and len(names) <= 1)
    problem = ""
    if s.get("cancelled") or s.get("status") == "cancelled":
        problem = "La session est annulée."
    elif not (start and end and exam and start <= end < exam):
        problem = "Renseignez la période de formation et une date d’examen postérieure dans la fiche session."
    elif standard and not start <= standard <= end:
        problem = "Le début du module SSIAP est hors de la période de formation."
    elif rows and (len(exams) != 1 or exams[0][0] != exam
                   or any(not day or not start <= day <= end for day, _ in sessions if day != exam)
                   or (s.get("exam_date") and services.session_input_date(s["exam_date"]) != exam)):
        problem = "Le planning et les dates de la session diffèrent. Vérifiez le planning avant l’impression."
    elif rows and level != "SSIAP 1":
        problem = "Le planning automatique SSIAP 1 ne correspond pas au niveau de cette session."
    elif level not in {"SSIAP 1", "SSIAP 2", "SSIAP 3"}:
        problem = "Précisez le niveau SSIAP dans la fiche session."
    manual = not rows and bool(s.get("planning_pdf"))
    generated = not rows and not manual and level == "SSIAP 1"
    if not problem and not rows and not manual and not generated:
        problem = "Ajoutez le planning détaillé de ce niveau dans l’onglet Planning."
    if generated and start and end and exam and not problem:
        excluded = set(services.ssiap1_excluded_dates_from_payload(s))
        days = [d.isoformat() for d in services.aps_working_days_between(
            datetime.fromisoformat(start).date(), datetime.fromisoformat(end).date(), exam)
                if d.isoformat() not in excluded]
        if len(days) != 2 + services._ssiap1_required_training_days() or days[-1] != end:
            problem = "Les dates ne permettent pas de générer le parcours avec SST. Ajoutez le planning correspondant dans l’onglet Planning."
        else:
            standard = days[2]
    revision = digest([s["id"], level, start, end, exam, standard, begin, until, venue, trainer,
                       rows, roster, s.get("planning_pdf"), s.get("planning_generated_at"),
                       services.training_location(s), digest(profile), today])
    return dict(level=level, start=start, end=end, standard=standard, exam=exam, time=begin, until=until,
                venue=venue, recipient=DESTINATION, today=today, trainer=trainer, juror=juror,
                position=profile.get("position", "") if juror_ok else "", trainer_ok=trainer_ok,
                juror_ok=juror_ok, manual=manual, generated=generated, problem=problem,
                version=digest(profile), revision=revision, has_full=bool(profile.get("trainer_full")),
                profile={key: profile.get(key, "") for key in ("trainer", "juror", "position", "updated")})


def read_fields(info):
    form = request.form
    if form.get("revision") != info["revision"]:
        raise ValueError("La session, la date ou les modèles ont changé. Rechargez la fiche.")
    if info["problem"]:
        raise ValueError(info["problem"])
    count = form.get("count", "")
    if not re.fullmatch(r"[1-9]|1[0-2]", count):
        raise ValueError("Précisez un effectif prévisionnel de 1 à 12 candidats.")
    recipient = [clean(line, 72, "Destinataire") for line in form.get("recipient", "").splitlines() if line.strip()]
    if not 1 <= len(recipient) <= 6:
        raise ValueError("Précisez le destinataire sur 1 à 6 lignes.")
    for value in (info["time"], info["until"]):
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("Vérifiez les horaires d’examen dans le planning.")
    if info["time"] >= info["until"]:
        raise ValueError("Les horaires d’examen sont incohérents.")
    role = form.get("role")
    if role not in ("member", "president"):
        raise ValueError("Choisissez la qualité du signataire de l’engagement.")
    return dict(juror=clean(form.get("juror"), 80, "Signataire", required=role == "president"),
                position=clean(form.get("position"), 120, "Fonction", required=False),
                role=role, count=count, city="Puget-sur-Argens", recipient="\n".join(recipient),
                time=info["time"], until=info["until"], venue=clean(info["venue"], 300, "Lieu d’examen"),
                day=info["today"], signed_on=info["today"])


def schedule(services, training, info, profile, signed):
    if info["manual"]:
        filename = os.path.basename(training["planning_pdf"])
        path = Path(services.PLANNING_DIR) / filename
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 15 * 1024 * 1024:
            raise ValueError("Planning importé introuvable ou trop volumineux. Vérifiez l’onglet Planning.")
        raw = path.read_bytes()
        if signed and request.form.get("checked_plan") != "yes":
            raise ValueError("Vérifiez les dates et le formateur du planning importé avant d’y apposer un paraphe.")
    else:
        data = training.get("apsPlanningData")
        if not data:
            if not info["trainer"]:
                raise ValueError("Renseignez le formateur dans le planning de cette session.")
            exam = services.ssiap1_exam_payload(training, {"examDate": info["exam"]})
            data, _, _ = services.build_ssiap1_planning_data(
                datetime.fromisoformat(info["start"]).date(), info["trainer"], services.training_location(training),
                end_date=datetime.fromisoformat(info["end"]).date(), exam_iso=info["exam"],
                exam_payload=exam, excluded_dates=services.ssiap1_excluded_dates_from_payload(training))
        stream = BytesIO()
        services.generate_aps_planning_pdf(training, info["trainer"], stream, planning_data=data,
                                           planning_mode="ssiap1", document_profile={"validate": "ssiap1"})
        raw = stream.getvalue()
    return pdf.planning(raw, info["trainer"],
                        full_signature=artwork(profile, "trainer_full") if signed else None,
                        generated=not info["manual"])


def generate(services, training, info, profile):
    fields = read_fields(info)
    kind = request.form.get("part")
    if kind not in (*PARTS, "dossier", "download"):
        abort(400)
    automatic = request.form.get("sign") == "yes"
    trainer_signed = automatic and info["trainer_ok"]
    juror_signed = (automatic and info["juror_ok"] and fields["role"] == "member"
                    and fields["juror"] == profile["juror"] and fields["position"] == profile["position"])
    if automatic and ((not juror_signed and kind in ("engagement", "dossier", "download"))
                      or (not trainer_signed and kind in ("planning", "dossier", "download"))):
        raise ValueError("Les signataires ne correspondent pas aux modèles. Choisissez la signature sur papier.")
    heading = artwork(profile, "center_head")
    docs = []
    sections = PARTS
    if fields["role"] == "president":
        sections = {**PARTS, "courrier": "Confirmation de la présidence du jury",
                    "engagement": "Lettre d’engagement du président du jury"}
    for key, label in sections.items():
        if kind in PARTS and key != kind:
            continue
        if key == "courrier":
            raw = stationery.letter(services, info, fields, heading)
        elif key == "planning":
            raw = schedule(services, training, info, profile, trainer_signed)
        else:
            raw = pdf.engagement(info, fields, artwork(profile, "juror_mark") if juror_signed else None,
                                 artwork(profile, "juror_head") if juror_signed else None,
                                 artwork(profile, "juror_foot") if juror_signed else None)
        docs.append((label, raw))
    title = f"Dossier préfecture – {info['level']} – {pdf.french(info['exam'])}"
    payload = docs[0][1] if len(docs) == 1 else pdf.combine(
        docs, title, lambda index: stationery.cover(services, info, fields, heading, index))
    prefix = kind if kind in PARTS else "Dossier-prefecture"
    filename = secure_filename(f"{prefix}-{info['level'].replace(' ', '')}-{info['exam']}-{training['id']}.pdf")
    result = send_file(BytesIO(payload), mimetype="application/pdf", download_name=filename,
                       as_attachment=kind == "download", conditional=False, max_age=0)
    result.headers["Cache-Control"] = "private, no-store"
    result.headers["X-Content-Type-Options"] = "nosniff"
    return result


def register(app, services, tracking):
    def eligible(s):
        return str(s.get("formation", "")).upper().replace(" ", "") in SCOPE

    @app.template_global()
    def ssiap_dossier_context(s):
        if not eligible(s) or request.args.get("key") or not services.is_admin_session_valid():
            return None
        try:
            return session_info(services, tracking, s, model(services))
        except Exception:
            app.logger.exception("Lecture du dossier SSIAP impossible")
            return {"unavailable": True}

    def back(sid):
        return redirect(url_for("session_detail", sid=sid, _anchor="dossier-prefecture"), code=303)

    @app.post("/sessions/<sid>/dossier-prefecture")
    def ssiap_dossier_pdf(sid):
        if not services.is_admin_session_valid() or request.args.get("key"):
            abort(403)
        if request.content_length and request.content_length > 12 * 1024 * 1024:
            abort(413)
        tracking.check_csrf()
        s = services.find_session(services.load_sessions(), sid)
        if not s or not eligible(s):
            abort(404)
        settings = request.form.get("part") == "model"
        try:
            if settings:
                store_model(services, tracking.today().isoformat())
                flash("Modèles de signature enregistrés pour les sessions SSIAP.", "success")
                return back(sid)
            profile = model(services)
            info = session_info(services, tracking, s, profile)
            return generate(services, s, info, profile)
        except ValueError as exc:
            message = str(exc)
        except (OSError, RuntimeError):
            app.logger.exception("Dossier SSIAP indisponible")
            message = "Impossible de préparer le dossier. Vérifiez le planning et les modèles."
        flash(message, "error")
        return back(sid)
