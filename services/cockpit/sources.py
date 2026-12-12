"""Read the Academy's existing aggregates. Never forward a raw business response."""

import fcntl
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import quote

import requests

from services import jury_exams, session_catalogue, site_audience, vtc_funnel

from .register import PARIS


def period_dates(period, today):
    if period == "veille":
        end = today - timedelta(days=1)
        return end, end
    if period == "mois":
        return today.replace(day=1), today
    if period == "semaine":
        return today - timedelta(days=today.weekday()), today
    return today - timedelta(days={"jour": 0, "7": 6, "30": 29}[period]), today


def audience(path, start, end, now):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        report = site_audience.read_report(db, start, end, "", now)
        if not report["since"] or report["since"].date() > end:
            return None
        visitors = site_audience.visitor_counts(db, start, end, "", now)
        by_page = site_audience.period_visitors(db, start, end) if visitors["unique"] is not None else None
        for row in report["pages"]:
            row["unique"] = by_page.get(row["path"], 0) if by_page is not None else None
        funnel = vtc_funnel.report(
            db, start, end, by_page.get("/vtc", 0) if by_page is not None else None, PARIS
        )
        for key in ("since", "updated"):
            funnel[key] = funnel[key].isoformat() if funnel[key] else None
        return dict(
            **{
                k: report[k]
                for k in (
                    "totals",
                    "series",
                    "channels",
                    "pages",
                    "leads",
                    "comparisons",
                    "previous",
                    "baseline",
                )
            },
            since=report["since"].isoformat(),
            unique=visitors["unique"],
            active=visitors["active"],
            visitors_since=visitors["since"].isoformat() if visitors["since"] else None,
            funnel=funnel,
            clicks=report["clicks"][:30],
        )


def get_centre(row):
    for key in (
        "catalogue_venue",
        "dirigeant_location",
        "centre",
        "lieu",
        "a3pRoom",
        "salle",
        "room",
        "display_name",
    ):
        label = str(row.get(key) or "").lower()
        if re.search("paris|poissonnière|poissonniere", label):
            return "Paris"
        if re.search("aurillac|arpajon|cantal", label):
            return "Cantal"
        if re.search(r"puget|argens|azur|\bvar\b", label):
            return "Var"
    if session_catalogue.centre(row) == "puget" and (
        row.get("formation") in session_catalogue.SLUGS or row.get("formation") == "SSIAP"
    ):
        return "Var"
    return "À préciser"


def planning(host, now):
    sessions, alerts, seen = [], [], set()
    errors = 0
    for original in host.load_sessions()["sessions"]:
        row = deepcopy(original)
        try:
            sid = str(row.get("id") or "")
            if not sid or sid in seen or row.get("archived"):
                continue
            seen.add(sid)
            start, end = [host.parse_date(row.get(field)) for field in ("date_debut", "date_fin")]
            state = host.session_dashboard_status(row, start, end, now.date())
            if state == "terminees":
                continue
            name = str(session_catalogue.name(host, row) or "Session sans intitulé")
            exams = [host.session_input_date(row.get("date_exam"))]
            if row.get("formation") == "AFC_APS_SSIAP":
                exams = list(jury_exams.exam_dates(host, row).values()) + exams
            capacity = row.get("catalogue_capacity")
            default_capacity = capacity is None and bool(session_catalogue.identity(host, row)["slug"])
            if default_capacity:
                capacity = 12  # same convention as session_catalogue.rows
            capacity = int(capacity) if str(capacity).isdigit() and 0 < int(capacity) < 10000 else None
            if end and start and start > end:
                state = "incomplet"
            centre = get_centre(row)
            link = "/sessions/" + quote(sid, safe="")
            sessions.append(
                {
                    "id": sid,
                    "name": name,
                    "centre": centre,
                    "state": state,
                    "start": start.date().isoformat() if start else "",
                    "end": end.date().isoformat() if end else "",
                    "exams": sorted(set(filter(None, exams))),
                    "capacity": capacity,
                    "default_capacity": default_capacity,
                    "url": link,
                    "room": str(row.get("salle") or row.get("room") or row.get("a3pRoom") or "")[:180],
                }
            )
            host.sync_steps(row)
            for i, step in enumerate(row.get("steps", [])):
                status, deadline = host.status_for_step(i, row, now.replace(tzinfo=None))
                if not deadline or status in ("done", "n/a"):
                    continue
                alerts.append(
                    {
                        "id": f"session-{sid}-{i}-{deadline.date()}",
                        "title": step["name"],
                        "name": name,
                        "centre": centre,
                        "due": deadline.date().isoformat(),
                        "url": link,
                        "start": start.date().isoformat() if start else "",
                    }
                )
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
            errors += 1
    return {
        "rows": sorted(sessions, key=lambda x: x["start"] or "9999"),
        "errors": errors,
        "steps": sorted(alerts, key=lambda x: x["due"]),
    }


def local_summary(host, kind):
    filename = host.FORMATEURS_FILE if kind == "formateurs" else host.DOTATIONS_FILE
    rows = json.loads(Path(filename).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise TypeError
    if kind == "formateurs":
        results = [host.formateur_document_view(r)["conformite"] for r in rows]
        return {key: sum(r[key] for r in results) for key in ("non_conformes", "a_controler")}
    return {
        key: sum(r.get("statut") == status for r in rows)
        for key, status in [
            ("a_distribuer", "Dotation à distribuer"),
            ("non_restituees", "Dotation non restituée"),
        ]
    }


# Allowlist fixed in code. The returned browser payload contains only the named counters.
FEEDS = {
    "assistance": ("assistance-alw9", "data.json", ("a_traiter",)),
    "devis": ("assistance-alw9", "devis_data.json", ("a_envoyer",)),
    "hebergement": ("assistance-alw9", "hebergement_data.json", ("non_payes", "payes", "total")),
    "admissions": ("inscriptionsbts", "data.json", ("a_traiter", "total")),
    "contrats": (
        "bts-wpfy",
        "data.json",
        ("a_traiter", "signature_en_cours", "saisi_entreprise", "transmis_opco", "valide_opco", "anomalie"),
    ),
    "cnaps": (
        "cnapsv3",
        "summary.json",
        ("documents_a_controler", "demandes_a_faire", "comptes_cnaps_a_creer", "instruction"),
    ),
    "factures": ("factures-jx8r", "data.json", ("count",)),
    "dossiers": ("gestionstagiaires-r5no", "docs_to_control.json", ("pending_count",)),
}


def counters(host, name):
    server, resource, keys = FEEDS[name]
    url = f"https://{server}.onrender.com/{resource}"
    headers = host.stagiaires_docs_request_headers() if name == "dossiers" else {"Accept": "application/json"}
    with requests.get(url, headers=headers, allow_redirects=False, timeout=(2, 5), stream=True) as response:
        if response.status_code != 200:
            raise ValueError
        body = bytearray()
        for block in response.iter_content(chunk_size=65536):
            if len(body) + len(block) > 4_000_000:
                raise ValueError
            body.extend(block)
        payload = json.loads(body)
    if not isinstance(payload, dict) or payload.get("ok") is False or payload.get("error"):
        raise ValueError
    data = payload.get("summary", payload)
    if name == "dossiers":
        if not any(
            str(data.get(k)).isdigit()
            for k in ("pending_count", "docs_to_control", "documents_to_control", "total", "count")
        ) and not isinstance(data.get("items"), list):
            raise ValueError
        data = {"pending_count": host.count_pending_stagiaires_documents(data)}
    result = {k: data.get(k) for k in keys if type(data.get(k)) is int and data.get(k) >= 0}
    if not result:
        raise ValueError
    return result


_cache = {}
_lock = Lock()


def cached(name, reader):
    """Retain a successful aggregate at most 15 minutes, explicitly mark fallback."""
    previous = _cache.get(name)
    if previous and previous["next"] > time.monotonic():
        return previous
    try:
        values = reader()
        if values is None:
            raise ValueError
        result = {
            "values": values,
            "at": datetime.now(PARIS).isoformat(timespec="seconds"),
            "stale": False,
            "next": time.monotonic() + 90,
        }
    except (
        OSError,
        sqlite3.Error,
        TypeError,
        KeyError,
        AttributeError,
        ValueError,
        OverflowError,
        requests.RequestException,
    ):
        if previous and time.monotonic() - previous["success"] < 900:
            result = dict(previous, stale=True, next=time.monotonic() + 60)
        else:
            result = {
                "values": None,
                "at": None,
                "stale": True,
                "next": time.monotonic() + 60,
                "success": -1000,
            }
    result.setdefault("success", time.monotonic())
    _cache[name] = result
    return result


def sync_vtc(path):
    if not Path(path).exists():
        return None
    with closing(sqlite3.connect(path, timeout=2)) as db:
        vtc_funnel.refresh(db)
        return db.execute("SELECT synced FROM vtc_form_sync WHERE id=1").fetchone()[0]


def remote(host, path):
    with _lock, ThreadPoolExecutor(max_workers=8) as pool:
        futures = {k: pool.submit(cached, k, lambda key=k: counters(host, key)) for k in FEEDS}
        futures["effectifs"] = pool.submit(cached, "effectifs", session_catalogue.registered_counts)
        for name in ("ventes", "facturation"):
            futures[name] = pool.submit(cached, name, lambda key=name: finance_read(key))
        vtc = pool.submit(cached, "vtc", lambda: sync_vtc(path))
        response = {}
        for key, future in futures.items():
            batch = future.result()
            data = batch["values"]
            if key == "effectifs" and data is not None:
                data = {k[9:]: n for k, n in data.items() if k.startswith("platform-")}
            response[key] = {"values": data, "at": batch["at"], "stale": batch["stale"]}
        return {"feeds": response, "synced": vtc.result()["values"]}


def finance_read(name):
    """Reuse the validated Finance feed, discard all references and non-financial fields."""
    from services import finance_sources

    kind, rows_key, env = {
        "ventes": ("sales", "sales", "FINANCE_CRM_READ_KEY"),
        "facturation": ("billing", "invoices", "FINANCE_BILLING_READ_KEY"),
    }[name]
    if not os.environ.get(env):
        return {"available": False}
    snapshot = finance_sources.read("crm" if name == "ventes" else "billing")
    if snapshot.get("kind") != kind:
        raise ValueError
    days = {}
    for entry in snapshot[rows_key]:
        day = days.setdefault(entry["date"], {"count": 0, "amount": 0})
        day["count"] += 1
        day["amount"] += entry["amount"]
    return {
        "available": True,
        "days": days,
        "since": snapshot["since"],
        "as_of": snapshot["as_of"],
        "excluded": snapshot["excluded"],
    }


def warm_up(host):
    """Validate availability after a release. Log states only, never counts or rows."""
    if os.environ.get("RENDER") != "true":
        return

    def prime():
        try:
            path = Path(host.DATA_DIR) / "cockpit"
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (path / "startup.lock").open("a+") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
                lock.seek(0)
                if time.time() - float(lock.read() or "0") < 45:
                    return
                lock.seek(0)
                lock.truncate()
                lock.write(str(time.time()))
                lock.flush()
                now = datetime.now(PARIS)
                site_path = host.app.config["SITE_AUDIENCE_DB"]

                def check(key, fn):
                    try:
                        result = fn()
                        state = "available" if result is not None else "unavailable"
                    except Exception:  # noqa: BLE001 - optional sources must not interrupt start-up
                        state = "unavailable"
                    host.app.logger.info("cockpit_read source=%s state=%s", key, state)

                check("planning", lambda: planning(host, now))
                check("site", lambda: audience(site_path, now.date() - timedelta(days=6), now.date(), now))
                for name in ("formateurs", "dotations"):
                    check(name, lambda key=name: local_summary(host, key))
                results = remote(host, site_path)
                for key, batch in results["feeds"].items():
                    status = "available" if batch["values"] is not None else "unavailable"
                    if (
                        key in ("ventes", "facturation")
                        and batch["values"]
                        and batch["values"].get("available") is False
                    ):
                        status = "unconfigured"
                    host.app.logger.info("cockpit_read source=%s state=%s", key, status)
        except Exception as exc:  # noqa: BLE001 - background readiness is non-blocking
            host.app.logger.warning("cockpit_read state=unavailable (%s)", type(exc).__name__)

    Thread(target=prime, name="cockpit-read", daemon=True).start()
