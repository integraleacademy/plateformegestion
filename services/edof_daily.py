"""Daily catalogue corrections. Only a scoped admin setting can authorise writes."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import fcntl
import hashlib
import logging
import os
from pathlib import Path
import threading
import time
from zoneinfo import ZoneInfo

from .cpf_visibility import period_issue

PARIS = ZoneInfo("Europe/Paris")
MODES = {"check":"Vérifier uniquement", "dates":"Vérifier et corriger les dates",
         "sync":"Vérifier, corriger les dates et créer les sessions manquantes"}
INTERNAL = {"local_read":"Vérifier uniquement les sessions internes",
            "local_included":"Synchroniser les sessions internes réintégrées dans EDOF"}
CODES = {"APS":"APS","A3P":"A3P","DIRIGEANT initial":"DESPINITIAL","SSIAP 1 + SST":"SSIAP1SST",
         "SSIAP 1":"SSIAP1","SSIAP 2":"SSIAP2","SSIAP 3":"SSIAP3"}
LOG = logging.getLogger(__name__)
READBACK_LIMIT = 3
READBACK_INTERVAL = 300
CREATE_DELAYS = (5*60, 15*60, 30*60)


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS edof_exclusions (
        slot TEXT PRIMARY KEY, changed REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_mode (
        id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL, changed REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_auto_requests (
        fingerprint TEXT PRIMARY KEY, slot TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
        started REAL NOT NULL, UNIQUE(slot,day))""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_readback (
        id INTEGER PRIMARY KEY CHECK(id=1), event REAL NOT NULL, attempts INTEGER NOT NULL, last_read REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_create_holds (
        slot TEXT PRIMARY KEY, ref TEXT NOT NULL, sent REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_create_retries (
        slot TEXT NOT NULL, day TEXT NOT NULL, fingerprint TEXT NOT NULL, model TEXT NOT NULL,
        failed REAL NOT NULL, failures INTEGER NOT NULL, message TEXT NOT NULL,
        PRIMARY KEY(slot,day))""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_plan_reads (
        id INTEGER PRIMARY KEY CHECK(id=1), plan TEXT NOT NULL, attempts INTEGER NOT NULL, last_read REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edof_local_log (
        slot TEXT NOT NULL, action TEXT NOT NULL, at REAL NOT NULL)""")


def mode(db):
    item=db.execute("SELECT mode FROM edof_mode WHERE id=1").fetchone()
    return item[0] if item and item[0] in MODES else "check"


def internal_mode(db):
    row = db.execute("""SELECT action FROM edof_local_log WHERE slot='' AND action GLOB 'local_*'
                        ORDER BY rowid DESC LIMIT 1""").fetchone()
    return row[0] if row and row[0] in INTERNAL else "local_read"


def included_slots(db):
    # Read the full log. The ten events displayed in the UI are not a permissions list.
    return {slot for slot,action in db.execute("""SELECT slot,action FROM edof_local_log
        WHERE rowid IN (SELECT MAX(rowid) FROM edof_local_log
                        WHERE slot<>'' AND action IN ('exclude','include') GROUP BY slot)""")
            if action == "include"}


def in_scope(row, rule, included):
    return (not row["gestion_only"]
            or (rule == "local_included" and row["slot"] in included))


def allowed_at_dispatch(db, row):
    if db.execute("SELECT 1 FROM edof_exclusions WHERE slot=?", (row["slot"],)).fetchone():
        return False
    return not row["gestion_only"] or in_scope(row, internal_mode(db), included_slots(db))


def set_mode(db,choice,previous,internal=None,prior_internal=None):
    if choice not in MODES or previous!=mode(db):
        raise ValueError("Le réglage a changé. Actualise le suivi.")
    if internal is not None or prior_internal is not None:
        if internal not in INTERNAL or prior_internal != internal_mode(db):
            raise ValueError("Le réglage des sessions internes a changé. Actualise le suivi.")
        if internal != prior_internal:
            db.execute("INSERT INTO edof_local_log VALUES('',?,?)", (internal,time.time()))
    db.execute("INSERT OR REPLACE INTO edof_mode VALUES(1,?,?)",(choice,time.time()))
    db.execute("INSERT INTO edof_local_log VALUES('',?,?)",(choice,time.time()))


def set_excluded(db,slot,exclude):
    if exclude:
        db.execute("INSERT OR REPLACE INTO edof_exclusions VALUES(?,?)",(slot,time.time()))
    else:
        db.execute("DELETE FROM edof_exclusions WHERE slot=?",(slot,))
    db.execute("INSERT INTO edof_local_log VALUES(?,?,?)",(slot,"exclude" if exclude else "include",time.time()))


def reference(local):
    return CODES[local["course"]]+local["city"].upper()+local["start"].replace("-","")


def models(local, catalogue, today):
    """Offer one model per action. Prefer a recent upcoming session.
    Never copy another centre, level or course variant, even after a manual link.
    """
    eligible=[r for r in catalogue if local["city"] and r["city"]==local["city"]
              and r["course"]==local["course"] and r["start"] and r["end"]
              and r["state"] not in ("archivee","brouillon") and r["offer"] and r["action"]]
    groups={}
    for row in sorted(eligible,key=lambda r:(r["start"]>=today, r["start"]<local["start"],r["start"],r["ref"])):
        groups[(row["offer"],row["action"])]=row
    return list(groups.values())


def creation_model(local, catalogue, today, templates):
    """Only expired sessions may be ignored when comparing offer/action pairs.

    Keep the complete history for manual selection and collision checks.
    A running session on another action, or a gap in the catalogue data,
    prevents an automatic choice even if one future template looks usable.
    """
    upcoming = [row for row in templates if row["start"] >= today]
    if not upcoming:
        return None, "Aucune session à venir ne peut servir de modèle."
    ambiguous = "Plusieurs offres ou actions EDOF sont possibles. Choisis le modèle à utiliser."
    if len(upcoming) != 1:
        return None, ambiguous
    target = upcoming[0]
    mismatch = period_issue(target["offer"], local["start"])
    if mismatch:
        return None, mismatch
    proposed = reference(local).casefold()
    for row in catalogue:
        if row["ref"].casefold() == proposed:
            return None, "La référence proposée existe déjà sur EDOF."
        if row["course"] != local["course"] or row["city"] not in ("", local["city"]):
            continue
        if not row["city"] or not row["start"] or not row["end"] or row["end"] < row["start"]:
            return None, "Le centre ou les dates d’une fiche EDOF restent à vérifier."
        if row["start"] == local["start"] or row["end"] in (local["end"], local.get("exam")):
            return None, "Une fiche EDOF reprend déjà une de ces dates."
        if row["end"] >= today and (row["offer"], row["action"]) != (target["offer"], target["action"]):
            return None, ambiguous
    if any(row["start"] >= today for row in local["options"]):
        return None, "Une autre session à venir reste à associer au planning."
    return target, ""


def decorate(view, data, excluded, policy, now, *, holds=None, internal="local_read", included=()):
    today=datetime.fromtimestamp(now,PARIS).date().isoformat()
    catalogue=data["rows"]
    locals_=list(view["items_by_slot"].values())
    starts=Counter((r["course"],r["city"],r["start"]) for r in locals_)
    keys=Counter(r["key"] for r in catalogue)
    latest=next((event for event in data["history"] if event.get("automatic")),None)
    view.update(policy=policy, modes=MODES, internal=internal, internal_modes=INTERNAL,
                daily_check=data.get("daily_check"),
                latest_auto=latest or data.get("daily_check"),
                create_supported=bool(data.get("create_supported")))
    for r in locals_:
        r.update(excluded=r["slot"] in excluded, models=[], creation_model=None, creation_note="",
                 proposed="", automatic="", planned="")
        r["in_scope"] = not r["excluded"] and in_scope(r, internal, included)
        r["creation_hold"] = (holds or {}).get(r["slot"]) if not r["remote"] else None
        r["pending"]=bool(view["busy"] and view["last"].get("sid")==r["sid"] and
                          (view["last"].get("operation")!="create" or
                           (view["last"].get("start"), view["last"].get("end")) == (r["start"], r["end"])) and
                          view["last"].get("operation") in ("create","update","open","close","delete"))
        if r["excluded"]:
            r.update(tone="excluded",status="Exclue du contrôle",operations=[],options=[])
            continue
        if r["creation_hold"]:
            r.update(tone="warn", status="Création à confirmer", operations=[])
            continue
        if not (r["city"] and r["start"]>today and r["end"]>r["start"]):
            continue
        if starts[r["course"],r["city"],r["start"]]!=1:
            continue
        remote=r["remote"]
        siblings=[x for x in catalogue if x["course"]==r["course"] and x["city"] in ("",r["city"])]
        collision=any((not remote or x["key"]!=remote["key"])
                      and (x["start"]==r["start"] or x["end"] in (r["end"],r.get("exam")))
                      for x in siblings if x["start"] and x["end"])
        if collision:
            continue
        if (not remote and not r["linked"] and r["tone"]=="bad" and view["complete"]
                and view.get("create_supported")):
            templates=models(r,catalogue,today)
            r["models"]=[x for x in templates if keys[x["key"]]==1]
            r["proposed"]=reference(r)
            if r["models"] and view["online"] and view["fresh"] and not view["busy"]:
                r["operations"]=["create"]
        if (policy not in ("sync","dates") or not view["complete"] or not view["current"]
                or not r["in_scope"] or view["busy"]):
            continue
        if (remote and r["status"]=="Écart de dates" and
                remote["city"]==r["city"] and remote["start"]>today and
                not period_issue(remote["offer"], r["start"]) and
                remote["state"] not in ("archivee","brouillon") and (r["linked"] or r["previous"])):
            r["planned"]="update"
        if policy == "sync" and r["models"]:
            r["creation_model"], r["creation_note"] = creation_model(r, catalogue, today, r["models"])
            if r["creation_model"]:
                r["planned"] = "create"
        # A stale comparison may trigger a new read, never an EDOF write.
        if view["fresh"] and view["online"] and r["planned"] in r["operations"]:
            r["automatic"]=r["planned"]
    auto=view["latest_auto"] or {}
    # Evidence for the status text only. A partial read cannot prove absence
    # or authorise an automatic change.
    view["auto_dates_seen"]=bool(view["current"] and not view["previous_read"] and
        view["checked"]>auto.get("at",0) and auto.get("operation") in ("create","update") and
        auto.get("code")!="catalogue_confirmed" and any(
          r["sid"]==auto.get("sid") and r["remote"] and r["remote"]["ref"]==auto.get("ref") and
          r["remote"]["start"]==auto.get("start") and r["remote"]["end"]==auto.get("end") and
          r["dates_confirmed"] and not r["excluded"] for r in locals_))


def plan_details(row, op):
    target=row["creation_model"] if op=="create" else row["remote"]
    intent=dict(operation=op,key=target["key"],sid=row["sid"],start=row["start"],end=row["end"])
    if op=="create":
        intent["reference"]=row["proposed"]
    return intent


def automatic_intent(row,version):
    op=row["automatic"]
    if (op not in ("update","create") or row["excluded"] or not row["in_scope"]
            or row.get("creation_hold")):
        return None
    return dict(plan_details(row,op), automatic=True, version=version)


def reservation(row,intent,model=None):
    # A different template tomorrow must not turn a lost creation receipt
    # into a second request for the same dates.
    target=model or intent.get("reference") or intent["key"]
    return hashlib.sha256(repr((row["slot"],intent["operation"],target,
                 intent["start"],intent["end"],intent.get("reference"))).encode()).hexdigest()


def no_create_sent(event):
    """Only explicit pre-dispatch failures. A timeout alone is never permission to retry."""
    return event.get("operation") == "create" and (
        event.get("code") in ("catalogue_stale", "catalogue_blocked", "catalogue_offline", "catalogue_expired")
        or (event.get("code") == "catalogue_unavailable" and event.get("unsent") is True))


def reconcile_creations(db, view):
    """A missing row after a send is not permission to create it a second time.

    Protect manual references too, even if they differ from the generated one.
    Only a positive observation or a definite refusal before dispatch clears a hold.
    """
    for slot, ref, sent in db.execute("SELECT slot,ref,sent FROM edof_create_holds").fetchall():
        row = view["items_by_slot"].get(slot)
        if not row:
            continue
        remote = row.get("remote")
        observed = (view["current"] and view["complete"] and view["checked"] > sent
                    and remote and remote["ref"] == ref)
        unsent = any(no_create_sent(event) and event.get("sid") == row["sid"]
                     and event.get("ref") == ref and event.get("at", 0) >= sent
                     and event.get("requested", sent) >= sent - 2
                     for event in view["history"])
        if observed or unsent:
            db.execute("DELETE FROM edof_create_holds WHERE slot=? AND sent=?", (slot, sent))


def record_unsent(db,view):
    """Release only requests explicitly stopped BEFORE submission on EDOF.

    Keep the unique reservation for the whole Paris day. Only the matching
    unsent creation can reclaim it. Never reset a missing or uncertain receipt.
    """
    for event in view["history"]:
        failed_update = event.get("operation") == "update" and event.get("code") in (
            "catalogue_stale", "catalogue_blocked", "catalogue_offline")
        if (not event.get("automatic") or not (no_create_sent(event) or failed_update)
                or not event.get("ref") or not event.get("sid") or not event.get("at")):
            continue
        matching=[r for r in view["items_by_slot"].values()
                  if (r["sid"],r["start"],r["end"])==(event["sid"],event.get("start"),event.get("end"))]
        if len(matching)!=1:
            continue
        row=matching[0]
        if not (row["city"] and row["start"] and row["course"] in CODES):
            continue
        expected=(row.get("remote") or {}).get("ref") if event["operation"]=="update" else reference(row)
        if expected!=event["ref"]:
            continue
        day=datetime.fromtimestamp(event["at"],PARIS).date().isoformat()
        if event["operation"] == "create":
            failed = event["at"]
            fp = reservation(row, dict(operation="create", reference=expected,
                                       start=row["start"], end=row["end"]))
            # Also recover a preflight that the previous release already marked unsent.
            request = db.execute("""SELECT started FROM edof_auto_requests WHERE slot=? AND day=?
                AND kind='create' AND fingerprint IN (?,?)""",
                (row["slot"],day,fp,f"unsent:{day}:{fp}")).fetchone()
            if (not request or not failed-600 <= request[0] <= failed
                    or event.get("requested", failed) < request[0]-2):
                continue
            if event.get("model_key"):
                db.execute("""INSERT INTO edof_create_retries VALUES(?,?,?,?,?,1,?)
                    ON CONFLICT(slot,day) DO UPDATE SET failed=excluded.failed,
                    failures=failures+1, message=excluded.message
                    WHERE failed<excluded.failed AND fingerprint=excluded.fingerprint
                    AND model=excluded.model""",
                    (row["slot"],day,fp,event["model_key"],failed,event.get("message") or "Aucun envoi à EDOF."))
        db.execute("""UPDATE edof_auto_requests SET fingerprint='unsent:' || day || ':' || fingerprint
                   WHERE slot=? AND day=? AND kind=? AND started<=? AND started>=?
                     AND fingerprint NOT LIKE 'unsent:%'""",
                   (row["slot"],day,event["operation"],event["at"],event["at"]-600))


def retry_states(db, view, now):
    """Rebuild the queue from proven failures. A successful or pending send has no unsent marker."""
    day = datetime.fromtimestamp(now, PARIS).date().isoformat()
    view["next_retry"] = None
    if view["policy"] != "sync":
        return
    batch = view.get("catchup") or {}
    for slot, fp, model, failed, count, reason in db.execute("""
            SELECT r.slot,r.fingerprint,r.model,r.failed,r.failures,r.message
            FROM edof_create_retries r JOIN edof_auto_requests a USING(slot,day)
            WHERE r.day=? AND a.kind='create' AND a.started<=r.failed
              AND a.fingerprint='unsent:' || r.day || ':' || r.fingerprint""", (day,)):
        row = view["items_by_slot"].get(slot)
        if (not row or not row["in_scope"] or row["remote"] or row["creation_hold"] or row["linked"]
                or (slot in batch.get("slots", ()) and slot not in batch.get("retry_slots", ()))):
            continue
        intent = dict(operation="create", reference=reference(row), start=row["start"], end=row["end"])
        if fp != reservation(row,intent):
            continue
        due = failed + CREATE_DELAYS[count-1] if 1 <= count <= len(CREATE_DELAYS) else None
        if due:
            local = datetime.fromtimestamp(due, PARIS)
            if 17*60+40 <= local.hour*60+local.minute < 18*60+5:
                due = local.replace(hour=18,minute=5,second=0,microsecond=0).timestamp()
        state = dict(failed=failed, attempt=count, due=due, message=reason, ready=False,
                     deferred=bool(due and datetime.fromtimestamp(max(due,now),PARIS).hour >= 19))
        row["retry"] = state
        if row["planned"] == "create" and row["creation_model"]["key"] != model:
            row.update(creation_note="Le modèle EDOF a changé depuis la tentative.", planned="", automatic="")
            continue
        if not due or state["deferred"] or row["planned"] != "create":
            continue
        state["ready"] = now >= due and view["checked"] > failed
        if view["next_retry"] is None or due < view["next_retry"]["due"]:
            view["next_retry"] = state


def reserve_retry(db, row, intent, day, fingerprint, checked, now):
    """Called under BEGIN IMMEDIATE. Consume exactly one failed attempt before issuing the ticket."""
    state = row.get("retry")
    if not state or intent["operation"] != "create" or not state["ready"]:
        return False
    count = state["attempt"]
    if not 1 <= count <= len(CREATE_DELAYS) or checked <= state["failed"] or now < state["failed"] + CREATE_DELAYS[count-1]:
        return False
    return bool(db.execute("""UPDATE OR IGNORE edof_auto_requests SET fingerprint=?,started=?
        WHERE day=? AND slot=? AND fingerprint=? AND kind='create' AND started<=?
          AND NOT EXISTS (SELECT 1 FROM edof_create_holds WHERE slot=?)
          AND EXISTS (SELECT 1 FROM edof_create_retries WHERE day=? AND slot=? AND fingerprint=?
                      AND model=? AND failed=? AND failures=?)""",
        (fingerprint,now,day,row["slot"],f"unsent:{day}:{fingerprint}",state["failed"],row["slot"],
         day,row["slot"],fingerprint,intent["key"],state["failed"],count)).rowcount)


def unconfirmed_change(view):
    """Keep the original event across retries. A successful read ends the chain."""
    for event in view["history"]:
        if event.get("operation") != "check":
            # EDOF can confirm a new session but fail to list a different
            # course on that same read (e.g. SSIAP 1 succeeds, SST returns
            # HTTP 500). Refresh the catalogue, never repeat that write.
            if (not view.get("complete") and event.get("automatic") and event.get("at")
                    and event.get("operation") in ("create", "update")
                    and event.get("code") == "catalogue_confirmed"
                    and view["policy"] in ("sync", "dates")):
                return event
            # The next operation must be a complete independent read, even when
            # the failed creation is not due yet. This frees the other sessions.
            if (event.get("automatic") and no_create_sent(event) and event.get("at")
                    and view["policy"] == "sync"):
                return event
            if (event.get("operation") in ("create", "update") and
                    event.get("code") == "catalogue_uncertain" and event.get("at")):
                return event
            break
        if event.get("code") not in ("catalogue_unavailable", "catalogue_partial", "catalogue_expired",
                                      "catalogue_offline", "queued", "running"):
            break
    return None


def readback_state(db, view, now):
    change = unconfirmed_change(view)
    if not change:
        return None
    stamp = change["at"]
    previous = db.execute("SELECT event,attempts,last_read FROM edof_readback WHERE id=1").fetchone()
    attempts, last_read = previous[1:] if previous and previous[0] == stamp else (0, 0)
    scheduled = (datetime.fromtimestamp(stamp, PARIS).date() == now.date() and now.hour < 19
                 and not (view.get("catchup") or {}).get("cancelled") and attempts < READBACK_LIMIT)
    # Gestion Stagiaires declines an immediate follow-up for the first 30 s.
    due = max(view["last"].get("at", stamp) + 32, last_read + READBACK_INTERVAL)
    matches = [r for r in view["items_by_slot"].values()
               if r["sid"] == change.get("sid") and ((
                   change["operation"] == "create" and r["start"] == change.get("start")
                   and r["end"] == change.get("end")) or
                   (r["remote"] and r["remote"]["ref"] == change.get("ref")))]
    return dict(change=change, scheduled=scheduled, due=due, attempts=attempts, unsent=no_create_sent(change),
                target=matches[0] if len(matches) == 1 else None)


def reserve_readback(db, view, now):
    """An uncertain receipt, including a manual one, only authorises a read."""
    if (view["busy"] or not view["online"] or not 7 <= now.hour < 19
            or 17*60+40 <= now.hour*60+now.minute < 18*60+5):
        return False
    db.execute("BEGIN IMMEDIATE")
    state = readback_state(db, view, now)
    if (not state or not state["scheduled"] or mode(db) != view["policy"]
            or time.time() < state["due"]):
        return False
    db.execute("INSERT OR REPLACE INTO edof_readback VALUES(1,?,?,?)",
               (state["change"]["at"], state["attempts"]+1, time.time()))
    return True


def reserve_plan_read(db, view, today):
    """Revalidate a new candidate that appeared after the morning freshness window."""
    if (view["fresh"] or (view.get("catchup") or {}).get("left") or view["last"].get("code") not in
            ("catalogue_ready", "catalogue_confirmed", "catalogue_expired", "catalogue_unavailable")
            or time.time()-view["last"].get("at", 0) < 32):
        return False
    handled = (view.get("catchup") or {}).get("slots", set())
    candidates = [row for row in view["items_by_slot"].values() if row["planned"] and
                  (row["slot"] not in handled or row.get("retry"))]
    if not candidates:
        return False
    db.execute("BEGIN IMMEDIATE")
    if mode(db) != view["policy"]:
        return False
    pending = []
    for row in candidates:
        if not allowed_at_dispatch(db, row):
            continue
        intent = plan_details(row,row["planned"])
        fp = reservation(row, intent)
        if row.get("retry"):
            if row["retry"]["ready"]:
                pending.append(fp + ":" + str(row["retry"]["attempt"]))
            continue
        if db.execute("""SELECT 1 FROM edof_auto_requests WHERE fingerprint IN (?,?)
                      OR (slot=? AND day=?)""", (fp, reservation(row,intent,intent["key"]),
                                                row["slot"], today)).fetchone():
            continue
        pending.append(fp)
    if not pending:
        return False
    signature = hashlib.sha256(repr((today, sorted(pending))).encode()).hexdigest()
    previous = db.execute("SELECT plan,attempts,last_read FROM edof_plan_reads WHERE id=1").fetchone()
    attempts = previous[1] if previous and previous[0] == signature else 0
    if attempts >= READBACK_LIMIT or (previous and time.time()-previous[2] < READBACK_INTERVAL):
        return False
    db.execute("INSERT OR REPLACE INTO edof_plan_reads VALUES(1,?,?,?)",
               (signature, attempts+1, time.time()))
    return True


def scan(services,api,now):
    """One operation at a time, followed by EDOF's independent read-back.
    A persisted reservation is consumed even if the network reply is lost.
    """
    now=now.astimezone(PARIS)
    if not 7<=now.hour<19:
        return
    today=now.date().isoformat()
    with closing(api.connect(services)) as db:
        policy=mode(db)
    data,view,_=api.current_view(services)
    if not view["busy"]:
        with closing(api.connect(services)) as db,db:
            record_unsent(db,view)
            reconcile_creations(db,view)
    if policy != "check" and view.get("catchup"):
        from . import edof_recovery
        if edof_recovery.scan(services,api,now,data,view):
            return
    if not view["current"] or not view["complete"] or view.get("readback"):
        with closing(api.connect(services)) as db,db:
            readback = reserve_readback(db,view,now)
        if readback:
            api.issue(services, {"operation":"check"})
            LOG.info("EDOF_AUTO readback operation=check")
        return
    if policy == "check" or 17*60+40 <= now.hour*60+now.minute < 18*60+5:
        return
    automatic=view.get("daily_check") or {}
    if (view["policy"]!=policy or view["busy"] or not view["online"]
            or not automatic.get("at") or datetime.fromtimestamp(automatic["at"],PARIS).date()!=now.date()
            or datetime.fromtimestamp(view["checked"],PARIS).date()!=now.date()):
        return
    if not view["fresh"]:
        with closing(api.connect(services)) as db,db:
            refresh = reserve_plan_read(db,view,today)
        if refresh:
            api.issue(services, {"operation":"check"})
            LOG.info("EDOF_AUTO plan operation=check")
        return
    if view["last"].get("code") not in ("catalogue_ready","catalogue_confirmed"):
        return
    rows=sorted(view["items_by_slot"].values(),key=lambda r:(bool(r.get("retry")), r["automatic"]!="update", r["start"],r["slot"]))
    handled=(view.get("catchup") or {}).get("slots",set())
    for row in rows:
        if row["slot"] in handled and not row.get("retry"):
            continue
        intent=automatic_intent(row,data["version"])
        if not intent:
            continue
        fingerprint=reservation(row,intent)
        with closing(api.connect(services)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if mode(db)!=policy or not allowed_at_dispatch(db,row):
                return
            if intent["operation"]=="create" and db.execute(
                    "SELECT 1 FROM edof_auto_requests WHERE fingerprint=?",
                    (reservation(row,intent,intent["key"]),)).fetchone():
                continue
            if row.get("retry"):
                if not reserve_retry(db,row,intent,today,fingerprint,view["checked"],time.time()):
                    continue
            elif not db.execute("INSERT OR IGNORE INTO edof_auto_requests VALUES(?,?,?,?,?)",
                              (fingerprint,row["slot"],today,intent["operation"],time.time())).rowcount:
                continue
        api.issue(services,intent,row["slot"],row["revision"])
        LOG.info("EDOF_AUTO queued operation=%s retry=%s",intent["operation"],(row.get("retry") or {}).get("attempt",0))
        return


def tick(app,services,api):
    with (Path(services.DATA_DIR)/"edof_daily.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        now=time.time()
        lock.seek(0)
        if float(lock.read().strip() or 0) <= now-25:
            lock.seek(0)
            lock.truncate()
            lock.write(str(now))
            lock.flush()
            with app.app_context():
                scan(services,api,datetime.now(PARIS))


def start(app,services,api):
    if not services.IS_RENDER or app.extensions.get("edof_daily_pid")==os.getpid():
        return
    app.extensions["edof_daily_pid"]=os.getpid()

    def loop():
        while True:
            try:
                tick(app,services,api)
            except BlockingIOError:
                pass
            except Exception as exc:
                LOG.warning("EDOF_AUTO unavailable type=%s",type(exc).__name__)
            time.sleep(30)
    threading.Thread(target=loop,name="edof-planning",daemon=True).start()
