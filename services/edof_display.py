"""Single read-only copy of EDOF results for the admin dashboard."""
import json
import logging

from . import cpf_visibility


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS edof_last_display (
        id INTEGER PRIMARY KEY CHECK(id=1), checked REAL NOT NULL, version TEXT NOT NULL,
        complete INTEGER NOT NULL, matches TEXT NOT NULL, cpf_checked REAL NOT NULL, cpf TEXT NOT NULL)""")


def observation(remote, tone, label, registration, dates_confirmed):
    # No operation keys, tickets, model lists, credentials or student records.
    fields = ("ref", "offer", "action", "course", "city", "start", "end", "state")
    return dict(remote={k: remote.get(k, "") for k in fields} if remote else None,
                tone=tone, status=label, registration=registration, dates_confirmed=dates_confirmed)


def remember(db, data, observations, signatures, now):
    """Also called by the background scan, without making any further network requests."""
    checked, version = data.get("checked"), data.get("version")
    if not (data["rows"] and observations and version and checked and 0 < checked <= now + 60):
        return
    prior = db.execute("SELECT checked,version,cpf_checked FROM edof_last_display WHERE id=1").fetchone()
    actions, stamp, _ = cpf_visibility.evidence(data, now, historical=True)
    # A refresh of the public report may finish after the catalogue read.
    # It must never replace a newer catalogue or rebase a changed local planning.
    if prior and checked <= prior[0]:
        if (checked == prior[0] and version == prior[1] and actions and stamp > prior[2]):
            public = public_results(observations, signatures, actions, data["rows"])
            if public:
                db.execute("""UPDATE edof_last_display SET cpf_checked=?,cpf=?
                    WHERE id=1 AND checked=? AND version=? AND cpf_checked<?""",
                    (stamp, json.dumps(public), checked, version, stamp))
        return
    matches = {signatures[slot]: row for slot, row in observations.items()}
    public = public_results(observations, signatures, actions, data["rows"])
    saved = db.execute("""INSERT INTO edof_last_display VALUES(1,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET checked=excluded.checked,version=excluded.version,
        complete=excluded.complete,matches=excluded.matches,cpf_checked=excluded.cpf_checked,cpf=excluded.cpf
        WHERE excluded.checked > edof_last_display.checked""",
        (checked, version, bool(data.get("complete")), json.dumps(matches),
         stamp if public else 0, json.dumps(public)))
    if saved.rowcount:
        logging.getLogger("gunicorn.error").info(
            "EDOF_DISPLAY saved checked=%d complete=%s matched=%d registration_known=%d cpf=%d",
            checked, bool(data.get("complete")), sum(bool(r["remote"]) for r in matches.values()),
            sum(r["registration"] in ("open", "closed") for r in matches.values()), len(public))


def public_results(observations, signatures, actions, catalogue):
    results = {}
    if actions:
        for slot, row in observations.items():
            if row["dates_confirmed"]:
                remote = row["remote"]
                details = cpf_visibility.details(remote, actions, catalogue)
                if details["cpf_state"] != "unknown" or details["price"]:
                    results[signatures[slot]] = details
    return results


def present(db, view, data, signatures):
    """Restore only on an admin GET, after all operational decisions have been made."""
    view.update(display_checked=view["checked"], display_complete=view["complete"],
                saved_cpf_at=None, historical=False)
    if view["current"] and view["online"] and not view["previous_read"] and data["rows"]:
        return
    saved = db.execute("""SELECT checked,complete,matches,cpf_checked,cpf
                          FROM edof_last_display WHERE id=1""").fetchone()
    if not saved:
        return
    checked, complete, matches, stamp, public = saved
    view.update(historical=True, display_checked=checked, display_complete=bool(complete))
    matches, public = json.loads(matches), json.loads(public)
    for slot, row in view["items_by_slot"].items():
        row.update(operations=[], options=[], models=[], planned="", automatic="")
        if row["excluded"] or row["creation_hold"]:
            continue
        key = signatures[slot]
        if key not in matches:
            row.update(remote=None, registration="", dates_confirmed=False, tone="warn",
                       status="Parcours nouveau ou modifié depuis le relevé")
            continue
        row.update(matches[key])
        if key in public and row["dates_confirmed"]:
            row["saved_cpf"] = public[key]
            view["saved_cpf_at"] = stamp
