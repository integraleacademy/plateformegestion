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

PARIS = ZoneInfo("Europe/Paris")
MODES = {"check":"Vérifier uniquement", "dates":"Vérifier et corriger les dates",
         "sync":"Vérifier, corriger les dates et créer les sessions manquantes"}
CODES = {"APS":"APS","A3P":"A3P","DIRIGEANT initial":"DESPINITIAL","SSIAP 1 + SST":"SSIAP1SST",
         "SSIAP 1":"SSIAP1","SSIAP 2":"SSIAP2","SSIAP 3":"SSIAP3"}
LOG = logging.getLogger(__name__)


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
    db.execute("""CREATE TABLE IF NOT EXISTS edof_local_log (
        slot TEXT NOT NULL, action TEXT NOT NULL, at REAL NOT NULL)""")


def mode(db):
    item=db.execute("SELECT mode FROM edof_mode WHERE id=1").fetchone()
    return item[0] if item and item[0] in MODES else "check"


def set_mode(db,choice,previous):
    if choice not in MODES or previous!=mode(db):
        raise ValueError("Le réglage a changé. Actualise le suivi.")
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


def decorate(view, data, excluded, policy, now):
    today=datetime.fromtimestamp(now,PARIS).date().isoformat()
    catalogue=data["rows"]
    locals_=list(view["items_by_slot"].values())
    starts=Counter((r["course"],r["city"],r["start"]) for r in locals_)
    keys=Counter(r["key"] for r in catalogue)
    latest=next((event for event in data["history"] if event.get("automatic")),None)
    view.update(policy=policy, modes=MODES, daily_check=data.get("daily_check"),
                latest_auto=latest or data.get("daily_check"),
                create_supported=bool(data.get("create_supported")))
    for r in locals_:
        r.update(excluded=r["slot"] in excluded, models=[], proposed="", automatic="")
        r["pending"]=bool(view["busy"] and view["last"].get("sid")==r["sid"] and
                          view["last"].get("operation") in ("create","update","open","close","delete"))
        if r["excluded"]:
            r.update(tone="excluded",status="Exclue du contrôle",operations=[],options=[])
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
        if (policy not in ("sync","dates") or not view["complete"] or not view["fresh"]
                or r["gestion_only"] or not view["online"] or view["busy"]):
            continue
        if (remote and r["status"]=="Écart de dates" and "update" in r["operations"] and
                remote["city"]==r["city"] and remote["start"]>today and
                remote["state"] not in ("archivee","brouillon") and (r["linked"] or r["previous"])):
            r["automatic"]="update"
        if (policy=="sync" and "create" in r["operations"] and len(r["models"])==1
                and r["models"][0]["start"]>=today and not any(x["city"]=="" for x in siblings)
                and len({(x["offer"],x["action"]) for x in siblings})==1
                and not any(x["ref"].casefold()==r["proposed"].casefold() for x in siblings)
                and not any(x["start"]>=today for x in r["options"])):
            r["automatic"]="create"
    auto=view["latest_auto"] or {}
    # Evidence for the status text only. A partial read cannot prove absence
    # or authorise an automatic change.
    view["auto_dates_seen"]=bool(view["current"] and not view["previous_read"] and
        view["checked"]>auto.get("at",0) and auto.get("operation") in ("create","update") and
        auto.get("code")!="catalogue_confirmed" and any(
          r["sid"]==auto.get("sid") and r["remote"] and r["remote"]["ref"]==auto.get("ref") and
          r["remote"]["start"]==auto.get("start") and r["remote"]["end"]==auto.get("end") and
          r["tone"]=="ok" for r in locals_))


def automatic_intent(row,version):
    op=row["automatic"]
    if op not in ("update","create") or row["excluded"] or row["gestion_only"]:
        return None
    target=row["models"][0] if op=="create" else row["remote"]
    intent=dict(operation=op,automatic=True,key=target["key"],sid=row["sid"],version=version,
                start=row["start"],end=row["end"])
    if op=="create":
        intent["reference"]=row["proposed"]
    return intent


def reservation(row,intent,model=None):
    # A different template tomorrow must not turn a lost creation receipt
    # into a second request for the same dates.
    target=model or intent.get("reference") or intent["key"]
    return hashlib.sha256(repr((row["slot"],intent["operation"],target,
                 intent["start"],intent["end"],intent.get("reference"))).encode()).hexdigest()


def record_unsent(db,view):
    """Release only requests explicitly stopped BEFORE submission on EDOF.

    Keep the unique reservation for the whole Paris day. A later day still
    requires a new complete catalogue, the unchanged slot and a certain match.
    Missing, interrupted, successful and uncertain replies remain reserved.
    """
    for event in view["history"]:
        if (not event.get("automatic") or event.get("operation") not in ("update","create")
                or event.get("code") not in ("catalogue_stale","catalogue_blocked","catalogue_offline")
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
        db.execute("""UPDATE edof_auto_requests SET fingerprint='unsent:' || day || ':' || fingerprint
                   WHERE slot=? AND day=? AND kind=? AND started<=? AND started>=?
                     AND fingerprint NOT LIKE 'unsent:%'""",
                   (row["slot"],day,event["operation"],event["at"],event["at"]-600))


def reserve_readback(db, view, now):
    """Retry a catalogue read after the last automatic write, never the write.

    A running catch-up already schedules its own checks. Once it is done, or
    after a regular daily write, an interrupted read-back can otherwise leave
    every course unverified until the next day.
    """
    if (view["busy"] or not view["online"] or (view.get("catchup") or {}).get("cancelled")
            or 17*60+40 <= now.hour*60+now.minute < 18*60+5):
        return False
    for event in view["history"]:
        if event.get("operation") != "check":
            break
        if event.get("code") not in ("catalogue_unavailable","catalogue_partial","catalogue_expired"):
            return False
    else:
        return False
    stamp = event.get("at")
    if (not event.get("automatic") or event.get("operation") not in ("update","create")
            or event.get("code") != "catalogue_uncertain" or not stamp
            or datetime.fromtimestamp(stamp,PARIS).date() != now.date()
            or time.time()-view["last"].get("at",0) < 32):
        return False
    db.execute("BEGIN IMMEDIATE")
    if view["policy"] == "check" or mode(db) != view["policy"]:
        return False
    previous = db.execute("SELECT event,attempts,last_read FROM edof_readback WHERE id=1").fetchone()
    attempts = 0
    if previous and previous[0] == stamp:
        attempts = previous[1]
        if attempts >= 3 or time.time()-previous[2] < 300:
            return False
    db.execute("INSERT OR REPLACE INTO edof_readback VALUES(1,?,?,?)",(stamp,attempts+1,time.time()))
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
    if policy=="check":
        return
    data,view,_=api.current_view(services)
    if not view["busy"]:
        with closing(api.connect(services)) as db,db:
            record_unsent(db,view)
    if view.get("catchup"):
        from . import edof_recovery
        if edof_recovery.scan(services,api,now,data,view):
            return
    if not view["current"] or not view["complete"]:
        with closing(api.connect(services)) as db,db:
            readback = reserve_readback(db,view,now)
        if readback:
            api.issue(services, {"operation":"check"})
            LOG.info("EDOF_AUTO readback operation=check")
        return
    automatic=view.get("daily_check") or {}
    if (view["policy"]!=policy or view["busy"] or not view["fresh"] or not view["complete"] or not view["online"]
            or not automatic.get("at") or datetime.fromtimestamp(automatic["at"],PARIS).date()!=now.date()
            or datetime.fromtimestamp(view["checked"],PARIS).date()!=now.date()
            or view["last"].get("code") not in ("catalogue_ready","catalogue_confirmed")):
        return
    rows=sorted(view["items_by_slot"].values(),key=lambda r:(r["automatic"]!="update", r["start"],r["slot"]))
    handled=(view.get("catchup") or {}).get("slots",set())
    for row in rows:
        if row["slot"] in handled:
            continue
        intent=automatic_intent(row,data["version"])
        if not intent:
            continue
        fingerprint=reservation(row,intent)
        with closing(api.connect(services)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if mode(db)!=policy or db.execute("SELECT 1 FROM edof_exclusions WHERE slot=?",(row["slot"],)).fetchone():
                return
            if intent["operation"]=="create" and db.execute(
                    "SELECT 1 FROM edof_auto_requests WHERE fingerprint=?",
                    (reservation(row,intent,intent["key"]),)).fetchone():
                continue
            if not db.execute("INSERT OR IGNORE INTO edof_auto_requests VALUES(?,?,?,?,?)",
                              (fingerprint,row["slot"],today,intent["operation"],time.time())).rowcount:
                continue
        api.issue(services,intent,row["slot"],row["revision"])
        LOG.info("EDOF_AUTO queued operation=%s",intent["operation"])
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
