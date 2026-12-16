"""Public course detail pages, including pages with no events in a selected period."""
import re
from collections import defaultdict

# Canonical paths from the Academy's seo-pages and upcoming-trainings catalogues.
# Shared indexes (e.g. /bts) and confirmations cannot be assigned to a single course.
COURSES = {
    "Sécurité et secourisme": {
        "/formations-securite/aps": "APS · Agent de prévention et de sécurité",
        "/formations-securite/a3p-apr": "A3P / APR · Protection rapprochée",
        "/dirigeant": "DESP · Formation initiale",
        "/vaedirigeant": "DESP · VAE",
        "/formations-securite/ssiap-1": "SSIAP 1",
        "/formations-securite/ssiap-2": "SSIAP 2",
        "/formations-securite/ssiap-3": "SSIAP 3",
        "/formations-securite/recyclage-remise-a-niveau-ssiap": "SSIAP · Recyclage et remise à niveau",
        "/formations-securite/sst": "SST · Sauveteur secouriste du travail",
        "/parcoursalternance": "Sécurité en alternance · APS, A3P et SSIAP 1",
    },
    "Transport": {"/vtc": "Chauffeur VTC"},
    "BTS": {
        "/bts/mos": "BTS MOS",
        "/bts/mco": "BTS MCO",
        "/bts/ndrc": "BTS NDRC",
        "/bts/commerce-international": "BTS CI · Commerce international",
        "/bts/professions-immobilieres": "BTS PI · Professions immobilières",
        "/bts/gpme": "BTS GPME",
        "/bts/comptabilite-gestion": "BTS CG · Comptabilité et gestion",
    },
    "Bachelors": {
        "/bachelors/dms": "Bachelor DMS",
        "/bachelors/eirc": "Bachelor EIRC",
    },
    "Mastères": {
        "/masteres/chef-de-produit-ia": "Mastère · Chef de produit IA",
        "/masteres/ingenierie-ia-generative": "Mastère · Ingénierie de l’IA générative",
    },
    "Titres professionnels": {
        "/titres-professionnels/formateur-professionnel-adultes": "TP FPA · Formateur professionnel d’adultes",
        "/titres-professionnels/gestionnaire-de-paie": "TP · Gestionnaire de paie",
        "/titres-professionnels/assistant-ressources-humaines": "TP · Assistant ressources humaines",
        "/titres-professionnels/secretaire-assistant-medico-administratif": "TP · Secrétaire assistant médico-administratif",
        "/titres-professionnels/charge-accueil-gestion-administrative": "TP · Chargé d’accueil et de gestion administrative",
        "/titres-professionnels/operateur-videoprotection-telesurveillance": "TP · Opérateur en vidéoprotection et télésurveillance",
    },
}

FAMILIES = {
    "/formations-securite/": "Sécurité et secourisme",
    "/bts/": "BTS",
    "/bachelors/": "Bachelors",
    "/masteres/": "Mastères",
    "/titres-professionnels/": "Titres professionnels",
}


NATIVE_FORMS = {"bts_brochure": "Brochure BTS", "planning": "Demande pour une session", "chat": "Demande via le chat"}


def is_course(path):
    if path in ("/vtc", "/dirigeant", "/vaedirigeant", "/parcoursalternance"):
        return True
    return (path != "/formations-securite/ssiap" and path.startswith(tuple(FAMILIES))
            and bool(re.fullmatch(r"/[a-z-]+/[a-z0-9-]{1,90}", path)))


def catalogue(pages):
    """Include new course detail pages measured under existing catalogue sections."""
    courses = {path: (family, name) for family, group in COURSES.items() for path, name in group.items()}
    for page in pages:
        path = page["path"]
        if path in courses or not is_course(path):
            continue
        for prefix, family in FAMILIES.items():
            if path.startswith(prefix):
                courses[path] = family, page["name"]
                break
    return courses


def native_counts(db, start, end):
    """Count first input separately and keep shared-page leads on their original page in site totals."""
    days = start.isoformat(), end.isoformat()
    rows = db.execute("""
        SELECT page,action,SUM(n),0,0 FROM course_form_starts WHERE day BETWEEN ? AND ? GROUP BY page,action
        UNION ALL
        SELECT CASE WHEN target<>'' THEN target ELSE page END AS course,action,0,SUM(n),
               SUM(CASE WHEN target<>'' AND target<>page THEN n ELSE 0 END)
        FROM audience WHERE day BETWEEN ? AND ? AND kind='lead' GROUP BY course,action
    """, days + days)
    counts = defaultdict(dict)
    for path, action, starts, leads, shared in rows:
        if action in NATIVE_FORMS and is_course(path):
            entry = counts[path].setdefault(action, dict(label=NATIVE_FORMS[action], started=0, received=0, shared=0))
            entry["started"] += starts
            entry["received"] += leads
            entry["shared"] += shared
    since = db.execute("SELECT value FROM audience_meta WHERE key='course_starts_since'").fetchone()[0]
    for path in COURSES["BTS"]:
        counts[path].setdefault("bts_brochure", dict(label=NATIVE_FORMS["bts_brochure"], started=0, received=0, shared=0))
    if end.isoformat() < since[:10]:
        for group in counts.values():
            for item in group.values():
                item["started"] = None
    return counts


def journeys(report, by_page, forms, native):
    """Keep distinct page audiences separate, even in the all-courses view."""
    pages = {row["path"]: row for row in report["pages"]}
    courses = []
    for path, (family, name) in catalogue(report["pages"]).items():
        metrics = pages.get(path, {})
        clicks = report["actions_by_page"][path]
        crm = forms.get(path)
        local = list(native[path].values())
        starts = [item["started"] for item in local] + [crm["started"] if crm else None]
        shared = sum(item["shared"] for item in local)
        courses.append({
            "path": path,
            "family": family,
            "name": name,
            "unique": None if by_page is None else by_page.get(path, 0),
            "views": metrics.get("views", 0),
            "entries": metrics.get("entries", 0),
            "clicks": metrics.get("clicks", 0),
            "leads": metrics.get("leads", 0) + shared,
            "shared": shared,
            "native": local,
            "started": sum(n or 0 for n in starts) if any(n is not None for n in starts) else None,
            "information": clicks["information"] + clicks["vtc_form"] + clicks["course_form"],
            "applications": clicks["application"],
            "appointments": clicks["appointment"],
            "brochures": clicks["brochure"],
            "calls": clicks["phone"],
            "forms": crm,
        })
    return courses
