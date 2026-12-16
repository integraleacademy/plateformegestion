"""Presentation of the daily Paris windows. Reading a schedule never starts a job."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def _window(now, started, start, end):
    tomorrow = started or now.hour >= end
    day = now.date() + timedelta(days=int(tomorrow))
    return dict(day=day.isoformat(), relative="Demain" if tomorrow else "Aujourd’hui",
                waiting=not tomorrow and now.hour >= start)


def cnaps_window(now, run):
    now = now.astimezone(PARIS)
    started = run["auto_done"] or run["job"].get("slot") == run["today"]
    # The daily task has a flexible start. A manual run doesn't consume it.
    slot = _window(now, started, 17, 18)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    refresh = midnight if started or now.hour >= 18 else now.replace(hour=17, minute=0, second=0, microsecond=0)
    if slot["waiting"]:
        refresh = min(now + timedelta(minutes=5), now.replace(hour=18, minute=0, second=0, microsecond=0))
    return dict(slot, time="vers 17 h", missing=not started and now.hour >= 18,
                refresh_at=int(refresh.timestamp()))


def edof_window(now, daily_check):
    now = now.astimezone(PARIS)
    at = (daily_check or {}).get("at")
    started = bool(at and datetime.fromtimestamp(at, PARIS).date() == now.date())
    # Only the daily catalogue read counts. A retry or a correction can still
    # happen separately, depending on the connection and the previous result.
    slot = _window(now, started, 7, 19)
    return dict(slot, time="dès 7 h", missing=not started and now.hour >= 19)
