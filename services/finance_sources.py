"""Private, read-only views. The browser never receives provider credentials or raw payloads."""
from collections import defaultdict
from datetime import date, datetime, timedelta
import hashlib
import hmac
import logging
import os
import threading
import time
from zoneinfo import ZoneInfo

import requests

from services import session_catalogue, vtc_funnel

PARIS = ZoneInfo("Europe/Paris")
CRM = "https://assistance-alw9.onrender.com/api/integrations/finance/sales"
BILLING = "https://gestionstagiaires-r5no.onrender.com/api/integrations/finance/overview"
COURSES = {
    "aps": "APS", "a3p-apr": "A3P", "ssiap-1": "SSIAP 1", "ssiap-2": "SSIAP 2",
    "ssiap-3": "SSIAP 3", "vtc": "VTC", "desp-dssp": "DESP / DSSP", "desp-vae": "DESP VAE",
    "afc": "AFC", "general": "Général",
}
CENTRES = {"paris": "Paris", "puget": "Var", "auvergne": "Cantal", "cantal": "Cantal"}
logger = logging.getLogger(__name__)


def _fetch(url, token):
    if not token:
        raise ValueError("unconfigured")
    response = requests.get(url, headers={"Authorization": "Bearer " + token},
                            timeout=(2.5, 12), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("unavailable")
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("format")
    return payload


def _count(number):
    if type(number) is not int or not 0 <= number <= 10**12:
        raise ValueError("invalid number")
    return number


def _text(value):
    if not isinstance(value, str) or not value or len(value) > 100:
        raise ValueError("invalid label")
    return value


def _date(value):
    return date.fromisoformat(value).isoformat()


def _rows(data, key):
    rows = data[key]
    if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
        raise ValueError("invalid rows")
    return rows


def _coverage(data, source):
    stamp = datetime.fromisoformat(data["as_of"])
    if data["version"] != 1 or data["source"] != source or stamp.tzinfo is None:
        raise ValueError("invalid source")
    return {"as_of": stamp.isoformat(), "since": _date(data["since"]), "excluded": _count(data["excluded"])}


def _sale_rows(data):
    sales = []
    refs = set()
    for row in _rows(data, "sales"):
        ref = _text(row["ref"])
        amount = _count(row["amount"])
        if ref in refs or not amount:
            raise ValueError("invalid sale")
        refs.add(ref)
        sales.append({"ref": ref, "course": _text(row["course"]), "amount": amount, "date": _date(row["date"])})
    return sales


def _crm():
    token = os.environ.get("FINANCE_CRM_READ_KEY")
    if token:
        data = _fetch(CRM, token)
        return {**_coverage(data, "crm"), "sales": _sale_rows(data), "kind": "sales"}
    # A VTC lead is never a sale. This older feed measures forms only.
    key = os.environ.get("VTC_FUNNEL_KEY")
    if not key:
        raise ValueError("unconfigured")
    token = hmac.new(key.encode(), b"vtc-hourly-summary-v1", hashlib.sha256).hexdigest()
    data = _fetch(vtc_funnel.CRM_SUMMARY, token)
    since = datetime.fromisoformat(data["since"]).astimezone(PARIS)
    counts = defaultdict(int)
    for hour, _, received in data["hours"]:
        day = datetime.strptime(hour, "%Y-%m-%dT%H").date().isoformat()
        counts[day] += _count(received)
    coverage = max(since.date(), datetime.now(PARIS).date() - timedelta(days=394))
    return {"kind": "forms", "since": coverage.isoformat(), "forms": dict(counts),
            "as_of": datetime.now(PARIS).isoformat()}


def _catalogue():
    data = _fetch(session_catalogue.AVAILABILITY_URL, os.environ.get("SESSION_CATALOG_TOKEN"))
    if data.get("version") != 1:
        raise ValueError("invalid catalogue")
    sessions = []
    seen = set()
    today = datetime.now(PARIS).date().isoformat()
    for row in _rows(data, "sessions"):
        # SSIAP pathways repeat the whole roster, not just their own enrolments.
        if (row.get("deleted") or row.get("slug") not in COURSES
                or row.get("visibility") == "closed" or _date(row["end"]) < today):
            continue
        ref = _text(row["id"])
        if ref in seen:
            raise ValueError("duplicate session")
        seen.add(ref)
        capacity = row.get("capacity")
        sessions.append({"ref": ref, "course": COURSES[row["slug"]],
                         "centre": CENTRES.get(row.get("centre"), "À préciser"),
                         "start": _date(row["start"]), "end": _date(row["end"]),
                         "capacity": _count(capacity) if capacity else None, "count": _count(row["sold"])})
    return {"kind": "catalogue", "sessions": sessions, "as_of": datetime.now(PARIS).isoformat()}


def _billing():
    token = os.environ.get("FINANCE_BILLING_READ_KEY")
    if not token:
        return _catalogue()
    data = _fetch(BILLING, token)
    result = _coverage(data, "billing")
    sessions = []
    for row in _rows(data, "sessions"):
        capacity = row.get("capacity")
        sessions.append({"ref": _text(row["ref"]), "course": _text(row["course"]), "centre": _text(row["centre"]),
                         "start": _date(row["start"]), "end": _date(row["end"]),
                         "capacity": _count(capacity) if capacity else None, "count": _count(row["count"])})
    invoices = []
    for row in _rows(data, "invoices"):
        invoices.append({"ref": _text(row["ref"]), "date": _date(row["date"]), "amount": _count(row["amount"]),
                         "session": _text(row["session"]) if row.get("session") else None,
                         "status": _text(row["status"]), "due": _date(row["due"]) if row.get("due") else None,
                         "channel": _text(row["channel"])})
    for rows in (sessions, invoices):
        if len(set(r["ref"] for r in rows)) != len(rows):
            raise ValueError("duplicate reference")
    return {**result, "kind": "billing", "sessions": sessions, "invoices": invoices}


_READERS = {"crm": _crm, "billing": _billing}
_locks = {name: threading.Lock() for name in _READERS}
_cache = {}


def read(name):
    """Short, in-process cache. A failed refresh never substitutes invented amounts."""
    with _locks[name]:
        now = time.monotonic()
        if name in _cache and now < _cache[name][0]:
            return _cache[name][1]
        try:
            result = _READERS[name]()
        except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError, AttributeError):
            logger.warning("finance_read source=%s state=unavailable", name)
            result = {"kind": "unavailable"}
        else:
            logger.info("finance_read source=%s state=%s", name, result["kind"])
        _cache[name] = (now + (20 if result["kind"] == "unavailable" else 90), result)
        return result


def warm_up():
    """Warm the short-lived read cache after Gunicorn forks, without delaying startup."""
    if os.getenv("RENDER") != "true":
        return

    def prime():
        for name in _READERS:
            try:
                status = read(name)["kind"]
            except Exception:
                # A warm-up must never disrupt the other modules or log source data.
                status = "unavailable"
            logger.info("finance_startup source=%s state=%s", name, status)

    threading.Thread(target=prime, name="finance-read", daemon=True).start()
