"""Read-only public CPF presentation. Never used to issue EDOF actions."""
from collections import defaultdict
import re

from . import session_catalogue

BASE = "https://www.moncompteformation.gouv.fr/espace-prive/html/#/formation/recherche/"
SIRET = "84089988400026"
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,139}")
# Known offers at this establishment. Do not infer the certification of any
# future offer from its title or flag a new reference as the old one.
CERTIFICATES = {
    "ssiap12022": ("RS5641", "2022-01-01", "2026-12-31"),
    "ssiap3": ("RS5643", "2022-01-01", "2026-12-31"),
    "ssiap1rs7845": ("RS7845", "2027-01-01", "2027-12-31"),
    "ssiap3rs7850": ("RS7850", "2027-01-01", "2027-12-31"),
}


def link(pair):
    if not all(isinstance(s, str) and IDENT.fullmatch(s) for s in pair):
        return ""
    return f"{BASE}{SIRET}_{pair[0]}/{SIRET}_{pair[1]}?contexteFormation=ACTIVITE_PROFESSIONNELLE"


def period_issue(offer, start):
    cert = CERTIFICATES.get(str(offer).lower())
    if cert and start and not cert[1] <= start <= cert[2]:
        return f"{cert[0]} ne couvre pas ce début de formation."
    return ""


def action_pair(row):
    return row.get("offer"), row.get("action")


def evidence(data, now, *, historical=False):
    report = data.get("cpf")
    if not isinstance(report, dict):
        return {}, None, False
    if report.get("busy") is True:
        return {}, None, True
    stamp = report.get("checked")
    if (not data.get("version") or report.get("version") != data["version"]
            or type(stamp) not in (float, int) or stamp > now + 60
            or (stamp < (data.get("checked") or 0) - 60 if historical else now - stamp >= 86400)
            or not isinstance(report.get("actions"), list)):
        return {}, None, False
    seen = defaultdict(list)
    for result in report["actions"]:
        if isinstance(result, dict) and link(action_pair(result)):
            seen[action_pair(result)].append(result)
    return {pair: items[0] for pair, items in seen.items() if len(items) == 1}, stamp, False


def classify(action, dates):
    state = action.get("result")
    if state == "unavailable":
        return "absent", "Fiche CPF indisponible"
    if state == "empty":
        return "absent", "Aucune date sur le CPF"
    if state in ("complete", "partial") and isinstance(action.get("dates"), list):
        if dates in action["dates"]:
            return "visible", "Date proposée sur le CPF"
        if isinstance(action.get("disabled"), list) and dates in action["disabled"]:
            return "absent", "Date désactivée sur le CPF"
        if state == "complete":
            return "absent", "Date absente de la fiche CPF"
    return "unknown", "Visibilité CPF à vérifier"


def details(remote, actions, catalogue):
    pair = action_pair(remote)
    dates = [remote["start"], remote["end"]]
    action = actions.get(pair, {})
    state, label = classify(action, dates)
    r = dict(price="", price_issue=False, cpf_other="", cpf_link=link(pair), cpf_state=state, cpf_label=label,
             cpf_issue=period_issue(pair[0], dates[0]))
    # A session displayed only on the predecessor is not proof of
    # publication on the matched action. Keep its separate warning and URL.
    if state != "visible" and not r["cpf_issue"] and remote["course"] in ("SSIAP 1", "SSIAP 3"):
        others = {action_pair(s) for s in catalogue
                  if s["course"] == remote["course"] and s["city"] == remote["city"]
                  and action_pair(s) != pair and str(s["offer"]).lower() in CERTIFICATES
                  and CERTIFICATES[s["offer"].lower()][2] < dates[0]
                  and classify(actions.get(action_pair(s), {}), dates)[0] == "visible"}
        if len(others) == 1:
            r["cpf_other"] = link(others.pop())
            r.update(cpf_state="other", cpf_label="Date sur l’ancienne fiche CPF")
    cents = action.get("price_cents")
    if type(cents) is int and cents > 0:
        euros, centimes = divmod(cents, 100)
        r["price"] = f"{euros:,}".replace(",", " ") + (f",{centimes:02}" if centimes else "") + " €"
        r["price_issue"] = remote["course"] == "SSIAP 1" and dates[0] >= "2027-01-01" and cents != 123000
    return r


def annotate(rows, view, data, records, now):
    """Only invoked after matching and synchronisation, on the admin GET."""
    actions, checked, busy = evidence(data, now.timestamp())
    if view.get("historical"):
        # Never combine a historical EDOF row with results from another public check.
        actions, checked = {}, view["saved_cpf_at"]
    view.update(cpf_checked=checked, cpf_busy=busy)
    sessions = {record["id"]: record for record in records if record.get("id")}
    counts = (session_catalogue.registered_counts() or {}) if rows else {}
    for r in rows:
        r.update(cpf_state="", cpf_label="", cpf_link="", cpf_other="", cpf_issue="",
                 cpf_note="", price="", price_issue=False, full=False, seats="", display_tone=r["tone"])
        if r["excluded"]:
            continue
        local = sessions[r["sid"]]
        cap, default = session_catalogue.card_capacity(local)
        count = counts.get("platform-" + r["sid"])
        if count is None and local.get("catalogue_target_id"):
            count = counts.get("gestion-" + local["catalogue_target_id"])
        if cap and type(count) is int:
            r["seats"] = f"{count} / {cap} inscrits" + (" · capacité par défaut" if default else "")
            r["full"] = count >= cap
        remote = r["remote"]
        if not remote or not r["dates_confirmed"]:
            continue
        r.update(r.get("saved_cpf") or details(remote, actions, data["rows"]))
        if busy and not r.get("saved_cpf"):
            r["cpf_label"] = "Contrôle CPF en cours"
        cert = CERTIFICATES.get(str(remote["offer"]).lower())
        if cert and not r["cpf_issue"] and now.date().isoformat() < cert[1]:
            r["cpf_note"] = f"{cert[0]} active à partir du 01/01/{cert[1][:4]}."
        if r["tone"] == "ok":
            if r["cpf_issue"] or r["cpf_state"] == "absent":
                r["display_tone"] = "bad"
            elif r["cpf_state"] != "visible" or r["price_issue"] or r["full"]:
                r["display_tone"] = "warn"
