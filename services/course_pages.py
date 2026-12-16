"""Public course detail pages, including pages with no events in a selected period."""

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


def catalogue(pages):
    """Include new course detail pages measured under existing catalogue sections."""
    courses = {path: (family, name) for family, group in COURSES.items() for path, name in group.items()}
    for page in pages:
        path = page["path"]
        if path in courses or path == "/formations-securite/ssiap" or path.count("/") != 2:
            continue
        for prefix, family in FAMILIES.items():
            if path.startswith(prefix):
                courses[path] = family, page["name"]
                break
    return courses


def journeys(report, by_page, forms):
    """Keep distinct page audiences separate, even in the all-courses view."""
    pages = {row["path"]: row for row in report["pages"]}
    courses = []
    for path, (family, name) in catalogue(report["pages"]).items():
        metrics = pages.get(path, {})
        clicks = report["actions_by_page"][path]
        courses.append({
            "path": path,
            "family": family,
            "name": name,
            "unique": None if by_page is None else by_page.get(path, 0),
            "views": metrics.get("views", 0),
            "entries": metrics.get("entries", 0),
            "clicks": metrics.get("clicks", 0),
            "leads": metrics.get("leads", 0),
            "information": clicks["information"] + clicks["vtc_form"],
            "applications": clicks["application"],
            "appointments": clicks["appointment"],
            "brochures": clicks["brochure"],
            "calls": clicks["phone"],
            "forms": forms.get(path),
        })
    return courses
