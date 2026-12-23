"""One admin-approved catch-up during today's connection, after an independent read."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import time

from . import edof_daily as daily


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS edof_recovery (
        day TEXT PRIMARY KEY, requested REAL NOT NULL, plan TEXT NOT NULL, completed TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, last_read REAL NOT NULL DEFAULT 0, cancelled INTEGER NOT NULL DEFAULT 0)""")


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def candidate(r, catalogue, today, policy):
    """A proposal can reserve a new check, never prove absence on a partial read."""
    if (r["excluded"] or not r["in_scope"] or r["creation_hold"] or not r["city"] or not r["start"] or r["start"]<=today
            or not r["end"] or r["end"]<=r["start"] or r["course"] not in daily.CODES or policy=="check"):
        return
    target=r["remote"]
    if target:
        if (r["status"]!="Écart de dates" or not (r["linked"] or r["previous"])
                or daily.period_issue(target["offer"], r["start"])
                or target["city"]!=r["city"] or target["state"] in ("archivee","brouillon")):
            return
        kind="update"
        ref=target["ref"]
        previous=(target["start"],target["end"])
    else:
        if policy!="sync" or r["linked"] or r["status"] not in ("À vérifier","Non trouvée à ces dates"):
            return
        target, _ = daily.creation_model(r, catalogue, today, daily.models(r, catalogue, today))
        if not target:
            return
        kind="create"
        ref=daily.reference(r)
        previous=None
    # A previous creation may become the latest model for the same action.
    # A change of action, course, centre, dates or source of an edit voids consent.
    return dict(kind=kind,ref=ref,offer=target["offer"],action=target["action"],
                signature=digest([r["slot"],r["course"],r["city"],r["start"],r["end"],previous]))


def decorate(db,view,data,now):
    clock=datetime.fromtimestamp(now,daily.PARIS)
    today=clock.date().isoformat()
    job=db.execute("SELECT requested,plan,completed,attempts,cancelled FROM edof_recovery WHERE day=?",(today,)).fetchone()
    view.update(catchup=None, proposed_batch=[], batch_key="")
    if job:
        plan=json.loads(job[1])
        done=json.loads(job[2])
        view["catchup"]=dict(requested=job[0],slots=set(plan),left=len(plan)-len(done),total=len(plan),cancelled=bool(job[4]),
                             retry_slots=set() if job[4] else {s for s,v in done.items() if v=="reserved"},
                             exhausted=job[3]>=3,skipped=sum(v=="skip" for v in done.values()))
        return
    if (not view["current"] or view["busy"] or view["policy"]=="check" or clock.hour>=19
            or (view["online"] and view["complete"] and view["fresh"])
            or view["last"].get("code")=="catalogue_uncertain"):
        return
    proposals=[]
    for r in view["items_by_slot"].values():
        c=candidate(r,data["rows"],today,view["policy"])
        if c and (c["kind"]!="create" or view["create_supported"]):
            proposals.append(dict(row=r,**c))
    view["proposed_batch"]=sorted(proposals,key=lambda x:x["row"]["start"])
    view["batch_key"]=digest([today,view["policy"],view["internal"],plan_for(view)])


def plan_for(view):
    return {entry["row"]["slot"]:{k:v for k,v in entry.items() if k!="row"} for entry in view["proposed_batch"]}


def schedule(db,view,form):
    now=time.time()
    clock=datetime.fromtimestamp(now,daily.PARIS)
    today=clock.date().isoformat()
    if (form.get("confirmed")!="yes" or view["policy"]!=daily.mode(db)
            or view["internal"] != daily.internal_mode(db)):
        raise ValueError("Vérifie le réglage avant de confirmer.")
    if form.get("operation")=="cancel_catchup":
        if not db.execute("UPDATE edof_recovery SET cancelled=1 WHERE day=? AND cancelled=0 AND requested=?",
                          (today,form.get("requested"))).rowcount:
            raise ValueError("Cette demande a changé. Actualise le suivi.")
        return "Reprise annulée. Les éventuels envois déjà transmis restent à vérifier."
    plan=plan_for(view)
    if (not plan or clock.hour>=19 or view["batch_key"]!=form.get("batch_key")
            or any(db.execute("SELECT 1 FROM edof_exclusions WHERE slot=?",(s,)).fetchone() for s in plan)
            or not db.execute("""INSERT OR IGNORE INTO edof_recovery(day,requested,plan,completed)
                          VALUES(?,?,?,'{}')""",(today,now,json.dumps(plan))).rowcount):
        raise ValueError("La sélection a changé. Actualise le suivi avant de programmer la reprise.")
    return "Reprise programmée après une nouvelle lecture complète."


def scan(services,api,now,data,view):
    """Claim each item once. A lost receipt is never an instruction to replay it."""
    day=now.date().isoformat()
    pending=None
    with closing(api.connect(services)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        stored=db.execute("""SELECT requested,plan,completed,attempts,last_read FROM edof_recovery
                            WHERE day=? AND cancelled=0""",(day,)).fetchone()
        if not stored:
            return False
        requested,plan,done,attempts,last_read=stored
        plan,done=json.loads(plan),json.loads(done)
        if len(done)==len(plan):
            return False
        if (view["busy"] or not view["online"] or daily.mode(db)!=view["policy"] or
                17*60+40<=now.hour*60+now.minute<18*60+5):
            return True
        if (not view["fresh"] or not view["complete"] or view["checked"]<=requested or
                view["last"].get("code") not in ("catalogue_ready","catalogue_confirmed")):
            if attempts>=3 or time.time()-last_read<5*60 or time.time()-view["last"].get("at",0)<32:
                return True
            db.execute("UPDATE edof_recovery SET attempts=attempts+1,last_read=? WHERE day=?",(time.time(),day))
            pending=({"operation":"check"},"","")
        else:
            for slot,approved in plan.items():
                if slot in done:
                    continue
                r=view["items_by_slot"].get(slot)
                actual=candidate(r,data["rows"],day,view["policy"]) if r else None
                if (actual!=approved or not r or r["automatic"]!=approved["kind"]
                        or not daily.allowed_at_dispatch(db,r)):
                    done[slot]="skip"
                    continue
                intent=daily.automatic_intent(r,data["version"])
                if not intent:
                    done[slot]="skip"
                    continue
                fingerprint=daily.reservation(r,intent)
                previous=db.execute("""SELECT day,fingerprint FROM edof_auto_requests
                                    WHERE fingerprint IN (?,?) OR (slot=? AND day=?)""",
                                    (fingerprint,daily.reservation(r,intent,intent["key"]),slot,day)).fetchall()
                if any(d!=day or not fp.startswith("unsent:") for d,fp in previous):
                    done[slot]="skip"
                    continue
                # Claim the same daily lock even for a separately confirmed
                # catch-up. The old unsent receipt must not unlock this new attempt.
                if previous:
                    claimed = db.execute("""UPDATE OR IGNORE edof_auto_requests SET fingerprint=?,started=?,kind=?
                        WHERE slot=? AND day=? AND fingerprint LIKE 'unsent:%'""",
                        (fingerprint,time.time(),intent["operation"],slot,day)).rowcount
                else:
                    claimed = db.execute("""INSERT OR IGNORE INTO edof_auto_requests VALUES(?,?,?,?,?)""",
                               (fingerprint,slot,day,intent["operation"],time.time())).rowcount
                if not claimed:
                    done[slot]="skip"
                    continue
                done[slot]="reserved"
                pending=(intent,slot,r["revision"])
                break
            db.execute("UPDATE edof_recovery SET completed=?,attempts=0 WHERE day=?",(json.dumps(done),day))
    if pending:
        api.issue(services,*pending)
        daily.LOG.info("EDOF_AUTO catchup operation=%s",pending[0]["operation"])
    return True
