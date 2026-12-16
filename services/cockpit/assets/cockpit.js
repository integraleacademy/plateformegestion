"use strict";
const $ = (q) => document.querySelector(q),
  $$ = (q) => Array.from(document.querySelectorAll(q));
const icon = (name) =>
  `<svg class="ico" aria-hidden="true"><use href="/cockpit/assets/icons.svg#${name}"/></svg>`;
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const number = (x) => (x == null ? "—" : Number(x).toLocaleString("fr-FR", { maximumFractionDigits: 1 }));
const pct = (x, y) => (x == null || !y ? "—" : number(Math.round((100 * x) / y)) + " %");
const day = (d, full = false) =>
  d
    ? new Date(d.slice(0, 10) + "T12:00Z").toLocaleDateString("fr-FR", {
        timeZone: "Europe/Paris",
        day: "numeric",
        month: "short",
        year: full ? "numeric" : undefined,
      })
    : "À dater";
const clock = (d) =>
  d
    ? new Date(d).toLocaleTimeString("fr-FR", {
        timeZone: "Europe/Paris",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "—";
const delta = (a, b) => Math.round((Date.parse(a) - Date.parse(b)) / 86400000);
const sum = (list, f) => list.reduce((n, r) => n + f(r), 0);
const fold = (s) =>
  String(s)
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
const pill = (v, c = "") => `<span class="pill ${c}">${esc(v)}</span>`;
const blank = (m) => `<div class="empty">${esc(m)}</div>`;
const link = (url, label = "Ouvrir", cls = "textlink") =>
  `<a class="${cls}" href="${esc(url)}" ${url.startsWith("#") ? "" : 'target="_blank" rel="noopener noreferrer"'}>${esc(label)} ${icon(url.startsWith("#") ? "ArrowRight" : "ArrowUpRight")}</a>`;
const meter = (v, cls = "") =>
  `<div class="meter"><i class="${cls}" style="width:${Math.max(0, Math.min(v, 100))}%"></i></div>`;
const panel = (title, body, right = "", sub = "") =>
  `<section class="panel"><div class="panel-head"><div><h2>${esc(title)}</h2>${sub ? `<small>${esc(sub)}</small>` : ""}</div>${right}</div>${body}</section>`;
const stat = (title, value, sub, url, glyph, style = "") =>
  `<a class="stat" href="${esc(url)}"><div class="label"><span class="symbol ${style}">${icon(glyph)}</span>${esc(title)}<span class="arrow">${icon("ArrowUpRight")}</span></div><div class="value">${esc(value)}</div><small>${esc(sub)}</small></a>`;
const table = (heads, rows) =>
  `<div class="table-wrap"><table><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
const tabs = (list, value, action) =>
  `<div class="tabs">${Object.entries(list)
    .map(
      ([k, v]) =>
        `<button data-act="${action}" data-key="${k}" class="tab ${k === value ? "selected" : ""}">${v}</button>`,
    )
    .join("")}</div>`;
const action = (a, label, key = "", cls = "outline") =>
  `<button class="${cls}" data-act="${a}" data-key="${esc(key)}">${esc(label)}</button>`;
const nav = [
  ["accueil", "Vue d’ensemble", "LayoutDashboard", "Direction"],
  ["priorites", "Priorités", "Bell"],
  ["briefing", "Briefing", "NotebookText"],
  ["commercial", "Commercial", "ChartNoAxesCombined", "Intégrale Academy"],
  ["formations", "Formations", "GraduationCap"],
  ["admissions", "CFA et admissions", "BookOpen"],
  ["audience", "Acquisition", "MousePointerClick"],
  ["conformite", "Conformité", "ShieldCheck"],
  ["agenda", "Agenda", "CalendarDays", "Organisation"],
  ["actions", "Tâches et projets", "FolderKanban"],
  ["equipe", "Équipe et objectifs", "UsersRound"],
  ["sources", "Sources et suivi", "Database"],
];
const urls = {
  assistance: ["Assistance", "https://assistance-alw9.onrender.com/admin"],
  devis: ["Devis", "https://assistance-alw9.onrender.com/admin-devis"],
  hebergement: ["Hébergement", "https://assistance-alw9.onrender.com/admin_hebergement"],
  admissions: ["Admissions", "https://inscriptionsbts.onrender.com/admin"],
  contrats: ["Contrats CFA", "https://bts-wpfy.onrender.com/admin"],
  cnaps: ["Suivi CNAPS", "https://cnapsv3.onrender.com/a-traiter"],
  dossiers: ["Gestion Stagiaires", "https://gestionstagiaires-r5no.onrender.com/admin/sessions"],
  factures: ["Factures", "https://factures-jx8r.onrender.com/admin"],
  formateurs: ["Formateurs", "/formateurs"],
  dotations: ["Dotations", "/dotations"],
  effectifs: ["Effectifs", "https://gestionstagiaires-r5no.onrender.com/admin/sessions"],
  site: ["Statistiques du site", "/statistiques-site"],
  planning: ["Planning", "/sessions"],
  crm: ["CRM", "https://assistance-alw9.onrender.com/CRM"],
};
const metrics = [
  ["assistance", "a_traiter", "Demandes d’assistance à traiter", "commercial", 2],
  ["devis", "a_envoyer", "Devis à envoyer", "commercial", 1],
  ["hebergement", "non_payes", "Hébergements non payés", "commercial", 2],
  ["hebergement", "payes", "Hébergements payés", "commercial"],
  ["factures", "count", "Factures déposées", "commercial"],
  ["admissions", "a_traiter", "Préinscriptions à traiter", "admissions", 1],
  ["admissions", "total", "Candidatures au total", "admissions"],
  ["contrats", "a_traiter", "Contrats à traiter", "admissions", 2],
  ["contrats", "signature_en_cours", "Signatures en cours", "admissions"],
  ["contrats", "transmis_opco", "Dossiers transmis à l’OPCO", "admissions"],
  ["contrats", "valide_opco", "Dossiers validés par l’OPCO", "admissions"],
  ["contrats", "anomalie", "Anomalies de contrat", "admissions", 0],
  ["cnaps", "documents_a_controler", "Documents CNAPS à contrôler", "conformite", 1],
  ["cnaps", "demandes_a_faire", "Demandes CNAPS à préparer", "conformite", 1],
  ["cnaps", "comptes_cnaps_a_creer", "Comptes CNAPS à créer", "conformite", 2],
  ["cnaps", "instruction", "Dossiers en instruction", "conformite"],
  ["dossiers", "pending_count", "Documents stagiaires à contrôler", "conformite", 1],
  ["formateurs", "non_conformes", "Documents formateurs non conformes", "conformite", 0],
  ["formateurs", "a_controler", "Documents formateurs à contrôler", "conformite", 2],
  ["dotations", "a_distribuer", "Dotations à distribuer", "conformite", 2],
  ["dotations", "non_restituees", "Dotations non restituées", "conformite", 2],
];
let data,
  feeds = {},
  remoteError = false,
  localError = false,
  sequence = 0,
  fetching = false,
  today = "",
  centre = "",
  page = "accueil";
let selected = "leads",
  selectedCourse = "",
  showAllCourses = false,
  filterSession = "toutes",
  filterKind = "Tout",
  entity = "",
  showDone = false,
  task,
  alertList = [],
  searchIndex = [];
const form = $("#form"),
  field = (n) => form.elements.namedItem(n);
const byCentre = (r) => !centre || r.centre === centre;
const scope = (r) => byCentre(r) && (!entity || entity === r.entity);
const count = (k, c) => source(k)?.values?.[c] ?? null;
const source = (k) =>
  ["formateurs", "dotations", "site", "planning"].includes(k)
    ? { values: data.local[k] ?? data[k], at: data.at }
    : feeds[k];
const stamp = (k) => {
  const s = source(k);
  return !s
    ? remoteError
      ? "Connexion interrompue"
      : "Lecture en cours…"
    : s.values == null
      ? "Indisponible"
      : (s.stale ? "Dernière lecture · " : "Lu à ") + clock(s.at);
};
const itemById = (id) => data.items.find((i) => i.id === id);
const known = (i) => i.sold != null;
const closeToStart = (r) => r.state === "a-venir" && delta(r.start, today) <= 30;
const risk = (r) => closeToStart(r) && known(r) && r.capacity && r.sold / r.capacity < 0.7;
const stateNames = { "a-venir": "À venir", "en-cours": "En cours", incomplet: "À vérifier" };
function sessions() {
  return (data.planning?.rows || []).filter(byCentre).map((r) => ({ ...r, sold: count("effectifs", r.id) }));
}
function trainingSummary(rows) {
  const valid = rows.filter(known);
  const withCap = valid.filter((r) => r.capacity);
  return {
    total: rows.length,
    known: valid.length,
    sold: valid.length ? sum(valid, (r) => r.sold) : null,
    fill: pct(
      sum(withCap, (r) => r.sold),
      sum(withCap, (r) => r.capacity),
    ),
    covered: withCap.length,
  };
}
function priorities() {
  const list = [];
  const add = (id, title, sourceName, url, rank, due = "", location = "Groupe", item = "") =>
    list.push({ id, title, sourceName, url, rank, due, centre: location, item });
  for (const r of data.items.filter((i) => !i.done && byCentre(i))) {
    const left = r.due ? delta(r.due, today) : Infinity;
    if (left <= 7 || r.kind === "Décision" || r.risk)
      add(
        r.id,
        r.title,
        r.kind + " · " + (r.owner || r.entity),
        "#actions",
        left < 0 ? 0 : left === 0 || r.risk ? 1 : 2,
        r.due,
        r.centre,
        r.id,
      );
  }
  for (const s of (data.planning?.steps || []).filter(byCentre)) {
    const days = delta(s.due, today);
    if (days <= 7)
      add(
        s.id,
        s.title,
        s.name + " · " + s.centre + " · " + day(s.start),
        s.url,
        days < 0 ? 0 : days === 0 ? 1 : 2,
        s.due,
        s.centre,
      );
  }
  if (!source("effectifs")?.stale)
    for (const r of sessions().filter(risk)) {
      const needed = Math.ceil(0.7 * r.capacity) - r.sold;
      add(
        "fill-" + r.id,
        "Relancer pour " +
          r.name +
          " · " +
          needed +
          " place" +
          (needed > 1 ? "s" : "") +
          " pour atteindre 70 %",
        r.centre + " · " + r.sold + "/" + r.capacity + " inscrits · début " + day(r.start),
        r.url,
        delta(r.start, today) <= 7 ? 1 : 2,
        r.start,
        r.centre,
      );
    }
  if (!centre) {
    for (const [k, c, title, , rank] of metrics) {
      const n = count(k, c);
      if (n > 0 && rank != null && !source(k).stale)
        add(
          "queue-" + k + "-" + c + "-" + today,
          title + " (" + number(n) + ")",
          urls[k][0] + " · " + stamp(k),
          urls[k][1],
          rank,
        );
    }
    for (const p of (data.site?.pages || []).filter((r) => r.views >= 100 && r.leads === 0).slice(0, 3)) {
      add(
        "web-" + p.path + "-" + today,
        "Vérifier le parcours sur " + p.name,
        p.views + " vues sans demande mesurée · vérifier aussi le marquage",
        urls.site[1],
        3,
      );
    }
  }
  return list.sort(
    (a, b) =>
      a.rank - b.rank ||
      (a.due || "9999").localeCompare(b.due || "9999") ||
      a.title.localeCompare(b.title, "fr"),
  );
}
function topAlerts(maximum) {
  const selected = [],
    seen = new Set();
  for (const a of alertList) {
    if (a.url.startsWith("/sessions/") && seen.has(a.url)) continue;
    selected.push(a);
    seen.add(a.url);
    if (selected.length === maximum) break;
  }
  return selected;
}
function alertRows(list, limit = 1000) {
  return (
    list
      .slice(0, limit)
      .map((a) => {
        const linked =
          a.item ||
          data.items.find(
            (i) =>
              i.origin === a.id ||
              (!i.done && a.id.startsWith("queue-") && i.origin.startsWith(a.id.slice(0, -10))),
          )?.id;
        const tag = a.due
          ? a.due < today
            ? "En retard"
            : a.due === today
              ? "Aujourd’hui"
              : day(a.due)
          : ["Prioritaire", "À traiter", "À suivre", "À examiner"][a.rank];
        const text = `<strong class="${limit < 10 ? "clip" : ""}">${esc(a.title)}</strong><small>${esc(a.sourceName)}</small>`;
        return `<div class="row"><i class="priority ${["bad", "warn", "", "neutral"][a.rank]}"></i>${a.item ? `<button class="grow" data-act="edit" data-key="${esc(a.item)}">${text}</button>` : `<a class="grow" href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">${text}</a>`}${pill(tag, ["bad", "warn", "", "neutral"][a.rank])}<button class="icon" data-act="${linked ? "edit" : "assign"}" data-key="${esc(linked || a.id)}" aria-label="${linked ? "Voir la tâche" : "Créer une tâche"}" title="${linked ? "Voir le suivi" : "Affecter une tâche"}">${icon(linked ? "SquareCheckBig" : "Plus")}</button></div>`;
      })
      .join("") || blank("Aucune priorité détectée dans les sources disponibles.")
  );
}
function queueRows(entries) {
  return entries
    .map(([k, c, title, , rank]) => {
      const v = count(k, c),
        s = source(k);
      return `<a class="row" href="${urls[k][1]}" target="_blank" rel="noopener noreferrer"><span class="grow"><strong>${title}</strong><small>${urls[k][0]} · ${stamp(k)}</small></span>${pill(number(v), v == null ? "neutral" : s.stale ? "warn" : v > 0 && rank != null ? (rank === 0 ? "bad" : "warn") : rank != null ? "ok" : "")}${icon("ArrowUpRight")}</a>`;
    })
    .join("");
}
function chart() {
  const site = data.site;
  if (!site)
    return panel(
      "Activité du site",
      blank("Mesure du site indisponible sur cette période."),
      link("/statistiques-site"),
    );
  const names = { leads: "Demandes", views: "Vues", clicks: "Clics", entries: "Entrées" };
  const points = site.series,
    max = Math.max(1, ...points.map((d) => d[selected]));
  const bars = points
    .map(
      (d, i) =>
        `<button class="bar" data-i="${i}" aria-label="${esc(d.label)} · ${d.covered ? number(d[selected]) : "non mesuré"}"><i class="${d.covered ? "" : "miss"}" style="height:${d.covered ? (100 * d[selected]) / max : 0}%"></i></button>`,
    )
    .join("");
  const previous = site.baseline
    ? `Période précédente · ${number(site.previous[selected])} ${names[selected].toLowerCase()}`
    : "Historique insuffisant pour comparer";
  const note =
    data.start <= site.since.slice(0, 10) ? "Mesure partielle depuis le " + day(site.since) : previous;
  return panel(
    "Activité du site",
    `<div class="chart-label" id="chart-value"><b>${number(site.totals[selected])}</b> ${names[selected].toLowerCase()} · ${note}</div><div class="chart">${bars}</div><div class="axis">${points.map((d, i) => (i === 0 || i === points.length - 1 || (i % Math.ceil(points.length / 5) === 0 && i < points.length - 2) ? `<span>${esc(d.label)}</span>` : "")).join("")}</div><div class="between" style="margin-top:20px">${pill(number(site.active) + " en ligne · 2 min", site.active == null ? "neutral" : "ok")}${link("#audience", "Analyser")}</div>`,
    tabs(names, selected, "chart"),
    "Intégrale Academy · " + day(data.start) + " – " + day(data.end),
  );
}
function trainingRows(rows) {
  if (!data.planning) return blank("Le planning n’est pas accessible.");
  if (!rows.length) return blank("Aucune session dans cette sélection.");
  return (
    table(
      ["Formation", "Centre", "Dates", "Examen", "Inscrits / places", "État", ""],
      rows
        .map((r) => {
          const used = known(r) && r.capacity ? (r.sold / r.capacity) * 100 : null;
          return `<tr><td class="name"><a class="link" href="${esc(r.url)}">${esc(r.name)}</a><small>${esc(r.room)}</small></td><td>${esc(r.centre)}</td><td>${day(r.start, true)}<small>au ${day(r.end, true)}</small></td><td>${r.exams.map((d) => day(d, true)).join("<br>") || "—"}</td><td>${number(r.sold)} / ${number(r.capacity)}${r.default_capacity ? "*" : ""}${used == null ? "" : meter(used, used >= 100 ? "ok" : used < 70 ? "warn" : "") + `<small>${Math.max(0, r.capacity - r.sold)} libres · ${pct(r.sold, r.capacity)}</small>`}</td><td>${pill(used > 100 ? "Surcapacité" : risk(r) ? "À remplir" : stateNames[r.state], used > 100 ? "bad" : risk(r) ? "warn" : r.state === "en-cours" ? "ok" : "")}</td><td>${link(r.url, "Fiche")}</td></tr>`;
        })
        .join(""),
    ) +
    `<p class="fine" style="margin-top:16px">Gestion Stagiaires · ${stamp("effectifs")} · — indique une valeur non reçue. * Capacité par défaut du catalogue.</p>`
  );
}
function overview() {
  const s = data.site,
    r = sessions(),
    active = trainingSummary(r.filter((x) => x.state === "en-cours")),
    next = trainingSummary(r.filter(closeToStart));
  const list = r.filter((x) => x.state === "a-venir").slice(0, 5);
  const warnings = [];
  if (!data.planning) warnings.push("Planning inaccessible");
  if (data.planning?.errors) warnings.push(data.planning.errors + " fiches à vérifier");
  if (s?.crm?.stale) warnings.push("Synchronisation des formulaires à vérifier");
  return `<div class="stats">${stat("Demandes du site", number(s?.totals.leads), s ? number(s.totals.views) + " pages vues · tous centres" : "Mesure indisponible", "#audience", "MousePointerClick")}
 ${stat("Visiteurs uniques", number(s?.unique), s?.visitors_since && s.visitors_since.slice(0, 10) >= data.start ? "Depuis le " + day(s.visitors_since) : "Site · tous centres", "#audience", "UsersRound", "purple")}
 ${stat("Inscrits en cours", number(active.sold), data.planning ? active.known + " / " + active.total + " sessions renseignées" : "Planning indisponible", "#formations", "GraduationCap", "green")}
 ${stat("Remplissage à 30 j", next.fill, data.planning ? next.covered + " / " + next.total + " sessions renseignées" : "Planning indisponible", "#formations", "Gauge", "goldtone")}</div>
 ${warnings.length ? `<p class="notice warn">${esc(warnings.join(" · "))}</p>` : ""}
 <div class="split">${chart()}${panel("À traiter", alertRows(topAlerts(4), 4), link("#priorites", "Tout voir"), alertList.length + " priorités détectées")}</div>
 <div class="thirds">${["commercial", "admissions", "conformite"].map((p, i) => panel(["Relation client", "Admissions et contrats", "Contrôles"][i], queueRows(metrics.filter((m) => m[3] === p && m[4] != null).slice(0, 3)), link("#" + p, "Détail"))).join("")}</div>
 ${journeys()}
 ${panel("Prochains démarrages", trainingRows(list), link("#formations", "Toutes les sessions"))}`;
}
function journeyDetail(course) {
  const f = course.forms;
  const details = new URLSearchParams({ page: course.path, du: data.start, au: data.end });
  const primary = [
    ["Vues de la fiche", course.views],
    ["Visiteurs uniques de la fiche", course.unique],
    ["Arrivées depuis l’extérieur du site", course.entries],
    ["Clics sur la fiche", course.clicks],
    ["Formulaires commencés", course.started],
    ["Demandes confirmées au total", course.leads],
  ];
  const actions = [
    ["Demande d’informations", course.information],
    ["Candidature", course.applications],
    ["Brochure", course.brochures],
    ["Prise de RDV", course.appointments],
    ["Téléphone", course.calls],
  ];
  const rows = (items) => {
    const max = Math.max(1, ...items.map(([, n]) => n || 0));
    return items.map(([label, n]) =>
      `<div class="row"><div class="grow">${label}${n == null ? "" : meter((100 * n) / max)}</div><b class="num">${number(n)}</b></div>`
    ).join("");
  };
  const crm = f ? `<div><h3>Formulaire de renseignements</h3>${rows([
    ["Clics vers le formulaire", f.clicks],
    ["Formulaires commencés", f.started],
    ["Formulaires reçus par le CRM", f.received],
  ])}</div>` : "";
  const native = (course.native || []).map((item) => `<div><h3>${esc(item.label)}</h3>${rows([
    ["Formulaires commencés", item.started],
    ["Demandes confirmées", item.received],
  ])}</div>`).join("");
  const note = [
    "Les demandes de renseignements sont rattachées à la fiche qui a ouvert le formulaire.",
    course.shared ? number(course.shared) + (course.shared === 1 ? " demande vient" : " demandes viennent") + " du catalogue ou du planning." : "",
    f?.updated ? "CRM synchronisé le " + day(f.updated) + " à " + clock(f.updated) + "." : "En attente de synchronisation avec le CRM.",
    f?.stale ? " La dernière synchronisation a échoué." : "",
    f?.since && f.since.slice(0, 10) >= data.start ? "Suivi CRM depuis le " + day(f.since, true) + "." : "",
  ].filter(Boolean).join(" ");
  return `<div class="half journey-detail">
    <div><h3>${esc(course.name)}</h3>${rows(primary)}</div>
    <div><h3>Clics sur les boutons</h3>${rows(actions)}</div>
    ${crm}${native}
    </div><p class="fine journey-note">${esc(note)} Un clic ne confirme ni une inscription ni un rendez-vous. Un tiret indique une donnée indisponible.</p>
    <div class="between journey-links">${action("course", "Toutes les formations", "", "textlink")}${link(urls.site[1] + "?" + details, "Statistiques de la fiche")}</div>`;
}
function journeys() {
  const courses = data.site?.courses;
  const title = "Parcours par formation";
  if (!courses?.length) return panel(title, blank("Données du site indisponibles pour cette période."));
  const chosen = courses.find((c) => c.path === selectedCourse);
  const families = new Map();
  for (const c of courses) {
    if (!families.has(c.family)) families.set(c.family, []);
    families.get(c.family).push(`<option value="${esc(c.path)}"${c === chosen ? " selected" : ""}>${esc(c.name)}</option>`);
  }
  const select = `<select id="course" aria-label="Choisir une formation">
    <option value="">Toutes les formations (${courses.length})</option>
    ${Array.from(families, ([family, options]) => `<optgroup label="${esc(family)}">${options.join("")}</optgroup>`).join("")}
  </select>`;
  const range = day(data.start) + " – " + day(data.end) + " · Tous les centres";
  if (chosen) return panel(title, journeyDetail(chosen), select, range);
  const ranked = [...courses].sort((a, b) => b.views - a.views || b.leads - a.leads || a.name.localeCompare(b.name, "fr"));
  const peak = Math.max(1, ranked[0].views);
  const rows = ranked.map((c, i) => `<tr${i >= 6 && !showAllCourses ? " hidden" : ""}>
    <td class="name">${action("course", c.name, c.path, "link")}</td>
    <td>${number(c.unique)}</td>
    <td><div class="journey-views">${meter(100 * c.views / peak)}${number(c.views)}</div></td>
    <td>${number(c.information)}</td><td>${number(c.applications)}</td>
    <td>${number(c.started)}</td>
    <td>${pill(number(c.leads), c.leads ? "ok" : "neutral")}</td>
  </tr>`).join("");
  const crmSince = courses.find((c) => c.path !== "/vtc" && c.forms?.since)?.forms.since;
  const crmNote = crmSince && crmSince.slice(0, 10) >= data.start
    ? " Le suivi CRM par formation a commencé le " + day(crmSince, true) + "." : "";
  const coverage = data.site.visitors_since;
  const note = coverage && coverage.slice(0, 10) >= data.start && coverage.slice(0, 10) <= data.end
    ? " Visiteurs uniques mesurés depuis le " + day(coverage, true) + "." : "";
  return panel(title, `<div class="journey-list">${table(
    ["Formation", "Visiteurs<span> uniques</span>", "Vues", "Clics infos", "Clics candidature", "<span>Formulaires </span>commencés", "Demandes<span> confirmées</span>"], rows,
  )}</div>
    <button class="textlink journey-toggle" data-act="courses" aria-expanded="${showAllCourses}">${showAllCourses ? "Réduire la liste" : "Voir les " + courses.length + " formations"}</button>
    <p class="fine journey-note">Cliquez sur une formation pour voir les envois reçus par le CRM et les autres demandes. Les brochures BTS et les demandes du planning sont rattachées à la formation choisie.${crmNote}${note} Un tiret indique une donnée indisponible.</p>`,
    select, range + " · Par nombre de vues");
}
function audience() {
  const s = data.site;
  if (!s)
    return panel(
      "Audience du site",
      blank("Pas de mesure disponible sur cette période."),
      link(urls.site[1]),
    );
  const weak = s.pages.filter((p) => p.views >= 100 && p.leads === 0);
  const list = (rows, label) =>
    panel(
      label,
      rows
        .map(
          (r) =>
            `<div class="row"><div class="grow">${esc(r.name)}${meter(r.percent)}</div><b>${number(r.count)} · ${number(r.percent)} %</b></div>`,
        )
        .join("") || blank("Aucune mesure dans cette catégorie."),
    );
  return `${journeys()}${chart()}
 <div class="half">${list(s.channels, "Origine des entrées")}${list(s.leads, "Demandes confirmées")}</div>
 ${weak.length ? `<div class="notice warn">${weak.length} page(s) au-delà de 100 vues sans demande mesurée. Vérifier le formulaire et le suivi avant de réaffecter un budget.</div>` : ""}
 ${panel("Pages consultées", table(["Page", "Vues", "Uniques", "Clics", "Demandes", "Demandes / vues"], s.pages.map((p) => `<tr><td class="name">${esc(p.name)}<small>${esc(p.path)}</small></td><td>${number(p.views)}</td><td>${number(p.unique)}</td><td>${number(p.clicks)}</td><td>${number(p.leads)}</td><td>${pill(p.rate == null ? "—" : number(p.rate) + " %", weak.includes(p) ? "warn" : "neutral")}</td></tr>`).join("")), link(urls.site[1], "Source"), "Mesure du site depuis le " + day(s.since, true) + " · Uniques depuis le " + (s.visitors_since ? day(s.visitors_since, true) : "début du suivi indisponible"))}
 ${panel("Actions sur le site", s.clicks.map((c) => `<div class="row"><span class="grow">${esc(c.name)}<small>${esc(c.page)} · ${esc(c.zone)}</small></span><b>${number(c.count)}</b></div>`).join("") || blank("Aucun clic mesuré."), "", "30 actions principales. Les clics sur le téléphone ou l’agenda ne confirment ni un appel ni un rendez-vous.")}`;
}
function trainings() {
  const list = sessions(),
    ar = list.filter((r) => r.state === "a-venir"),
    next = ar.filter(closeToStart),
    atRisk = ar.filter(risk);
  const filtered = list.filter(
    (r) => filterSession === "toutes" || r.state === filterSession || (filterSession === "risque" && risk(r)),
  );
  return `<div class="thirds">${["Paris", "Var", "Cantal"]
    .map((c) => {
      const rows = (data.planning?.rows || [])
        .filter((r) => r.centre === c && closeToStart(r))
        .map((r) => ({ ...r, sold: count("effectifs", r.id) }));
      const stats = trainingSummary(rows);
      return `<button class="stat" data-act="centre" data-key="${c}"><div class="between"><b>${c}</b>${icon("MapPin")}</div><div class="value">${stats.fill}</div><small>Prochains 30 jours · ${data.planning ? stats.covered + " / " + stats.total + " sessions renseignées" : "Indisponible"}</small></button>`;
    })
    .join("")}</div>
 ${atRisk.length ? panel("Sessions à remplir", alertRows(alertList.filter((a) => a.id.startsWith("fill-"))) + '<p class="fine" style="margin-top:15px">Vérifiez les places, puis rappelez en priorité les demandes avec devis pour ces sessions. Le seuil d’alerte de 70 % à 30 jours est indicatif, sans lien avec le seuil de rentabilité.</p>', link(urls.crm[1], "Ouvrir le CRM")) : ""}
 ${panel("Planning des formations", trainingRows(filtered), tabs({ toutes: "Toutes", "en-cours": "En cours", "a-venir": "À venir", risque: "À remplir" }, filterSession, "session"), data.planning ? ar.length + " sessions à venir · " + next.length + " dans les 30 jours" : "Planning indisponible")}
 ${panel("Étapes à réaliser", deadlineList((data.planning?.steps || []).filter(byCentre).map((s) => ({ ...s, label: s.title, sub: s.name + " · " + s.centre }))), link("/sessions", "Planning"))}`;
}
function deadlineList(rows) {
  return (
    rows
      .map(
        (r) =>
          `<a class="row" href="${esc(r.url || "#actions")}" ${r.item ? `data-act="edit" data-key="${r.item}"` : ""}><span class="day">${Number(r.due.slice(-2))}<small>${day(r.due).split(" ").slice(1).join(" ")}</small></span><span class="grow"><strong>${esc(r.label)}</strong><small>${esc(r.sub)} · ${day(r.due, true)}</small></span>${r.due < today ? pill("Retard", "bad") : r.due === today ? pill("Aujourd’hui", "warn") : icon("ChevronRight")}</a>`,
      )
      .join("") || blank("Aucune échéance renseignée.")
  );
}
function agenda() {
  const events = data.items
    .filter((i) => byCentre(i) && i.due && !i.done)
    .map((i) => ({ due: i.due, label: i.title, sub: i.kind + " · " + (i.owner || i.entity), item: i.id }));
  const schedule = [];
  for (const r of sessions()) {
    for (const [d, t] of [
      [r.start, "Démarrage"],
      [r.end, "Fin de session"],
      ...r.exams.map((d) => [d, "Examen"]),
    ]) {
      if (d && d >= today) schedule.push({ due: d, label: t + " · " + r.name, sub: r.centre, url: r.url });
    }
  }
  const ordered = (list) => deadlineList(list.sort((a, b) => a.due.localeCompare(b.due)));
  return `<div class="half">${panel("Prochaines dates", ordered(schedule), link("/sessions", "Planning"))}${panel("Échéances internes", ordered(events), action("new", "Ajouter", "Échéance"))}</div>`;
}
function itemCards(rows) {
  return rows.length
    ? `<div class="board">${rows
        .map((i) => {
          const step = i.milestones,
            progress = step?.length
              ? (100 * step.filter((s) => s.done).length) / step.length
              : i.target
                ? (100 * i.actual) / i.target
                : null;
          return `<button class="item" data-act="edit" data-key="${i.id}"><div class="between">${pill(i.kind)}${i.done ? pill("Terminé", "ok") : i.due && i.due < today ? pill("En retard", "bad") : icon("Pencil")}</div><h3>${esc(i.title)}</h3><small>${esc(i.entity)} · ${esc(i.centre)}</small>
   ${progress == null ? "" : meter(progress, i.done ? "ok" : "") + `<strong>${number(Math.round(progress))} %</strong> <small>${i.target ? number(i.actual) + " / " + number(i.target) + " " + esc(i.unit) + " · Reste " + number(Math.max(0, i.target - i.actual)) : step.filter((s) => s.done).length + " / " + step.length + " étapes"}</small>`}
   ${i.risk ? `<p class="notice warn">${esc(i.risk)}</p>` : ""}${i.notes ? `<p class="clip">${esc(i.notes)}</p>` : ""}<small>${esc(i.owner || "À attribuer")} · ${day(i.due, true)}</small></button>`;
        })
        .join("")}</div>`
    : blank("Aucun élément dans cette sélection. Utilisez Ajouter pour commencer.");
}
function work() {
  const rows = data.items.filter(
    (i) => scope(i) && (filterKind === "Tout" || filterKind === i.kind) && Boolean(i.done) === showDone,
  );
  const companies = Array.from(field("entity").options).map((o) => o.value);
  return panel(
    "Registre de direction",
    `<div class="between" style="margin-bottom:18px;flex-wrap:wrap">${tabs(Object.fromEntries(["Tout", "Tâche", "Projet", "Décision", "Objectif", "Échéance"].map((k) => [k, k])), filterKind, "kind")}<select class="filter" id="company" aria-label="Société"><option value="">Toutes les sociétés</option>${companies.map((c) => `<option ${c === entity ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>${itemCards(rows)}`,
    action("history", showDone ? "Voir les actions en cours" : "Voir les éléments terminés"),
    "Affectations et décisions internes · " + rows.length + " élément(s)",
  );
}
function team() {
  const rows = data.items.filter(byCentre),
    owners = [...new Set(rows.map((i) => i.owner || "À attribuer"))];
  return (
    panel(
      "Engagements par responsable",
      owners.length
        ? table(
            ["Équipe ou responsable", "Attribués", "Terminés", "En cours", "En retard"],
            owners
              .map((o) => {
                const r = rows.filter((i) => (i.owner || "À attribuer") === o),
                  active = r.filter((i) => !i.done),
                  late = active.filter((i) => i.due && i.due < today);
                return `<tr><td>${esc(o)}</td><td>${r.length}</td><td>${r.length - active.length}</td><td>${active.length}</td><td>${pill(late.length, late.length ? "warn" : "ok")}</td></tr>`;
              })
              .join(""),
          )
        : blank("Aucune affectation enregistrée."),
      action("new", "Attribuer une tâche", "Tâche"),
      "Éléments consignés dans le cockpit uniquement. Ces volumes ne mesurent pas la difficulté ni la performance individuelle.",
    ) +
    panel(
      "Objectifs individuels et collectifs",
      itemCards(rows.filter((i) => i.kind === "Objectif")),
      action("new", "Définir un objectif", "Objectif"),
      "Saisie interne · réalisation mise à jour par la direction",
    )
  );
}
function queues(p) {
  const entries = metrics.filter((m) => m[3] === p);
  if (p === "commercial")
    return `<div class="split">${panel("Demandes et opérations", queueRows(entries), link(urls.crm[1], "Accéder au CRM"), "Dossiers en cours · tous centres")}${panel("Suivi des ventes", "<p>Les devis à envoyer et demandes d’assistance sont comptés séparément. Le CRM reste la référence pour les relances nominatives.</p>", link(urls.crm[1], "Fiches CRM"))}</div>${journeys()}`;
  if (p === "admissions")
    return `<div class="half">${panel("Candidatures", queueRows(entries.slice(0, 2)), link(urls.admissions[1], "Admissions"), "Cumul du portail, toutes promotions confondues")}${panel("Contrats d’apprentissage", queueRows(entries.slice(2)), link(urls.contrats[1], "Contrats"))}</div>${panel("Objectifs par promotion", itemCards(data.items.filter((i) => i.kind === "Objectif" && i.entity === "Intégrale Academy")), action("new", "Créer un objectif", "Objectif"), "Précisez la formation, la rentrée et le nombre de contrats déjà signés. Les compteurs globaux ne sont pas affectés à une promotion.")}`;
  return `<div class="half">${panel("Suivi interne CNAPS", queueRows(entries.filter((m) => m[0] === "cnaps")), link(urls.cnaps[1], "Dossiers"), "Lecture des compteurs internes. Aucune déclaration transmise.")}${panel("Pièces et dotations", queueRows(entries.filter((m) => m[0] !== "cnaps")))}</div>${panel("Échéances réglementaires", itemCards(data.items.filter((i) => i.kind === "Échéance" && !i.done)), action("new", "Ajouter une échéance", "Échéance"), "Suivi manuel des obligations et renouvellements · alerte à 7 jours")}`;
}
function sourcesPage() {
  const groups = Object.keys(urls).filter((k) => k !== "crm");
  return (
    panel(
      "État des connexions",
      groups
        .map((k) => {
          const s = source(k);
          return `<a class="row" href="${urls[k][1]}" target="_blank" rel="noopener noreferrer"><span class="symbol">${icon("Database")}</span><div class="grow"><strong>${urls[k][0]}</strong><small>${stamp(k)}</small></div>${pill(!s && !remoteError ? "Lecture…" : !s?.values ? "Indisponible" : s.stale ? "Cache ancien" : "Disponible", !s?.values || s.stale ? "warn" : "ok")}${icon("ExternalLink")}</a>`;
        })
        .join(""),
      action("refresh", "Relire les sources"),
      "Les heures indiquent la dernière lecture disponible. Les applications d’origine peuvent avoir leur propre délai.",
    ) +
    panel(
      "Périmètre des données",
      `<div class="stack"><p>La période choisie s’applique au site Intégrale Academy et aux parcours par formation. Chaque fiche compte ses visiteurs uniques séparément. Une même personne peut consulter plusieurs fiches. Les pages communes restent dans les statistiques du site. Les compteurs métier indiquent l’état actuel de tous les centres.</p><p>Le centre filtre le planning, les tâches et les priorités locales. Les alertes globales restent visibles dans « Tous les centres ». Le taux de remplissage porte sur les sessions dont l’effectif et la capacité sont connus. Un stagiaire présent sur deux sessions compte deux inscriptions.</p><p>Les soldes bancaires, dépenses publicitaires et données nominatives de prospection ne sont pas alimentés ici. Aucune estimation de vente n’est utilisée.</p><p>La saisie de direction reste dans le registre. Aucun envoi à une équipe ou à une administration n’est effectué.</p></div>`,
      action("audit", "Journal des modifications"),
    )
  );
}
function briefing() {
  const site = data.site,
    next = sessions()
      .filter((s) => s.state === "a-venir")
      .slice(0, 4);
  const urgent = alertList.filter((a) => a.rank <= 1);
  const flags = Object.keys(urls)
    .filter((k) => k !== "crm" && (!source(k)?.values || source(k).stale))
    .map((k) => urls[k][0]);
  return (
    panel(
      "Point de direction du " + day(today, true),
      `<p>Du ${day(data.start)} au ${day(data.end)}, le site a enregistré <b>${number(site?.totals.leads)} demandes</b> pour ${number(site?.unique)} visiteurs uniques. Les services remontent ${number(count("devis", "a_envoyer"))} devis à envoyer, ${number(count("admissions", "a_traiter"))} préinscriptions à traiter et ${number(count("contrats", "signature_en_cours"))} contrats en signature.</p>
 <p style="margin-top:12px"><b>${urgent.length} priorités immédiates</b> et ${sessions().filter(risk).length} sessions sous le seuil de 70 % à 30 jours, sur les données disponibles.</p>
 ${flags.length ? `<p class="notice warn" style="margin-top:14px">À vérifier · ${esc(flags.join(", "))}</p>` : ""}`,
      action("print", "Imprimer / PDF"),
      "Les compteurs de dossiers et les échéances correspondent à la situation actuelle. — indique une valeur indisponible.",
    ) +
    panel(
      "Les cinq premières actions",
      alertRows(topAlerts(5), 5),
      action("message", "Préparer un message"),
    ) +
    panel("À venir", trainingRows(next), link("#agenda", "Agenda")) +
    panel(
      "Décisions et objectifs ouverts",
      itemCards(
        data.items.filter((i) => byCentre(i) && !i.done && ["Décision", "Objectif"].includes(i.kind)),
      ),
    )
  );
}
function render() {
  if (!data) return;
  page = nav.find((r) => r[0] === location.hash.slice(1))?.[0] || "accueil";
  const name = nav.find((r) => r[0] === page)[1];
  document.title = name + " · Intégrale Cockpit";
  $("#page-title").textContent = name;
  $("#nav").innerHTML = nav
    .map(
      ([key, label, glyph, cat]) =>
        `${cat ? `<div class="label">${cat}</div>` : ""}<a href="#${key}" ${page === key ? 'class="active" aria-current="page"' : ""}>${icon(glyph)}${label}</a>`,
    )
    .join("");
  $("#range").hidden = ![
    "accueil",
    "commercial",
    "audience",
    "briefing",
    "sources",
    "priorites",
  ].includes(page);
  $("#location").hidden = ![
    "accueil",
    "formations",
    "agenda",
    "priorites",
    "briefing",
    "actions",
    "equipe",
  ].includes(page);
  $("#date").textContent = new Date(data.at).toLocaleDateString("fr-FR", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "Europe/Paris",
  });
  today = data.at.slice(0, 10);
  alertList = priorities();
  $("#dot").hidden = !alertList.some((a) => a.rank < 2);
  const unavailable = Object.keys(urls).filter((k) => k !== "crm" && (!source(k)?.values || source(k).stale));
  $("#status").innerHTML =
    `<i class="live"></i>Lecture à ${clock(data.at)} · Paris ${localError ? pill("Actualisation en échec · ancienne lecture", "bad") : ""}${fetching ? pill("Synchronisation…", "neutral") : unavailable.length ? `<a href="#sources">${unavailable.length} source(s) à vérifier</a>` : link("#sources", "État des sources")}${$("#range").hidden ? "" : "<span>Période du site</span>"}${centre && !$("#location").hidden ? "<span>Centre · planning et suivi interne</span>" : ""}`;
  const pages = {
    accueil: overview,
    formations: trainings,
    agenda,
    actions: work,
    equipe: team,
    briefing,
    audience,
    sources: sourcesPage,
    priorites: () =>
      panel(
        "File de décision",
        alertRows(alertList),
        action("new", "Nouvelle décision", "Décision"),
        "Échéances dépassées ou à sept jours, opérations en attente et sessions à remplir. Le bouton + crée une tâche de suivi.",
      ),
  };
  $("#content").innerHTML = pages[page] ? pages[page]() : queues(page);
}
function modal(title, body) {
  $("#detail-inner").innerHTML =
    `<div class="modal-top"><h2>${esc(title)}</h2><button class="icon" data-act="close" aria-label="Fermer">${icon("X")}</button></div>${body}`;
  if (!$("#detail").open) $("#detail").showModal();
}
function search() {
  searchIndex = [
    ...nav.map(([key, t]) => [t, "Module", "#" + key]),
    ...Object.values(urls).map(([t, url]) => [t, "Source", url]),
    ...(data.planning?.rows.map((r) => [r.name, r.centre + " · " + day(r.start, true), r.url]) || []),
    ...data.items.map((i) => [i.title, i.kind + " · " + i.owner + " · " + i.entity, "", i.id]),
    ...alertList.map((i) => [i.title, i.sourceName, i.url, i.item]),
  ];
  modal(
    "Rechercher",
    '<input class="query" id="searchBox" aria-label="Rechercher" placeholder="Une formation, une tâche, un outil…"><div id="results"></div>',
  );
  $("#searchBox").focus();
  results("");
}
function results(q) {
  $("#results").innerHTML =
    searchIndex
      .filter((r) => fold(r[0] + " " + r[1]).includes(fold(q)))
      .slice(0, 35)
      .map(
        ([t, sub, url, id]) =>
          `<a class="row" href="${esc(url || "#actions")}" ${id ? `data-act="edit" data-key="${esc(id)}"` : ""}><div class="grow"><b>${esc(t)}</b><small>${esc(sub)}</small></div>${icon("ArrowUpRight")}</a>`,
      )
      .join("") || blank("Aucun résultat.");
}
function assistant() {
  modal(
    "Aide à la décision",
    `<div class="stack"><p class="muted">Analyse locale par règles sur les sources disponibles. Aucun envoi de données à un service d’IA.</p>
 <form id="ask"><input class="query" id="question" placeholder="Quelles formations risquent de manquer d’inscrits ?" aria-label="Question" maxlength="400">
 <div class="group">${["Priorités", "Formations", "Contrats", "Devis", "Projets", "Acquisition"].map((q) => action("ask", q, q)).join("")}</div></form><div id="answer"></div></div>`,
  );
  answer("Priorités");
  $("#question").focus();
}
function answer(q) {
  let response = "",
    rows = [],
    check = "";
  const query = fold(q);
  if (/format|session|rempli|stagiaire/.test(query)) {
    rows = alertList.filter((a) => a.id.startsWith("fill-"));
    const r = sessions().filter(closeToStart),
      stats = trainingSummary(r);
    response = `${rows.length} session(s) sous 70 % parmi ${stats.covered} mesurées sur ${stats.total} à 30 jours. Vérifier les disponibilités puis rappeler les candidats ayant demandé un devis pour ces dates.`;
    check = "Planning et Gestion Stagiaires · seuil indicatif, " + stamp("effectifs");
  } else if (/projet|decision|retard|objectif/.test(query)) {
    rows = alertList.filter((a) => a.item);
    response = `${rows.length} engagement(s) à examiner. Confirmer le responsable, le prochain jalon et la date de résolution.`;
    check = "Registre de direction · suivi saisi manuellement";
  } else if (/acquisition|cout|trafic|site|publicit|marketing/.test(query)) {
    rows = alertList.filter((a) => a.id.startsWith("web-"));
    response = `${number(data.site?.totals.leads)} demandes mesurées pour ${number(data.site?.totals.views)} vues. Contrôler le marquage et tester les formulaires des pages sans demande avant de revoir les budgets.`;
    check =
      "Statistiques du site · les dépenses publicitaires et l’attribution des ventes manquent pour calculer un coût.";
  } else if (/contrat|apprent|admission|cfa/.test(query)) {
    rows = alertList.filter((a) => /queue-(admissions|contrats)/.test(a.id));
    const goals = data.items.filter(
      (i) =>
        i.kind === "Objectif" &&
        i.entity === "Intégrale Academy" &&
        /contrat/.test(fold(i.unit + " " + i.title)) &&
        !i.done,
    );
    response = `${number(count("contrats", "signature_en_cours"))} en signature et ${number(count("contrats", "anomalie"))} en anomalie. Vérifier les anomalies avant de relancer les signatures. ${goals.map((i) => i.title + " · " + number(i.target - i.actual) + " à obtenir").join(" / ")}`;
    check = "Contrats CFA et objectifs saisis · les signatures en cours ne valent pas contrat signé.";
  } else if (/devis|appel|commercial|prospec|vente|inscription|chiffre/.test(query)) {
    rows = alertList.filter((a) => a.id.startsWith("queue-devis"));
    response = `${number(count("devis", "a_envoyer"))} devis à envoyer. Examiner d’abord les candidats des sessions à moins de 30 jours. Les données disponibles ne permettent pas d’attribuer une baisse des ventes ou de désigner les prospects à rappeler.`;
    check = "Devis · " + stamp("devis") + " · suivi nominatif dans le CRM.";
  } else if (/priori|aujourd|action|probleme|bloqu|urgent/.test(query)) {
    rows = alertList;
    response =
      "Commencez par les retards, les anomalies puis les échéances proches. Chaque ligne ouvre sa source ou la tâche de suivi.";
    check = "Planning, compteurs métier et saisies internes · sources non disponibles exclues";
  } else {
    response =
      "Je peux analyser les priorités, le remplissage, les contrats, les devis, les projets ou l’acquisition. Cette question dépasse les données reliées.";
    check = "Aucune conclusion automatique.";
  }
  $("#answer").innerHTML =
    `<p>${esc(response)}</p><p class="muted" style="margin:10px 0">${esc(check)}</p>${rows.length ? alertRows(rows, 5) : ""}`;
}
function step(s = {}) {
  if ($$(".step").length >= 40) return;
  $("#milestones").insertAdjacentHTML(
    "beforeend",
    `<div class="step"><input type="checkbox" aria-label="Étape réalisée" ${s.done ? "checked" : ""}><input type="text" maxlength="160" placeholder="Nom de l’étape" aria-label="Nom de l’étape" value="${esc(s.name)}"><button type="button" class="icon" data-act="remove" aria-label="Retirer l’étape">${icon("X")}</button></div>`,
  );
}
function updateFields() {
  const kind = field("kind").value;
  $("#project").hidden = $("#project").disabled = kind !== "Projet";
  $("#goal").hidden = $("#goal").disabled = kind !== "Objectif";
  field("target").required = field("actual").required = kind === "Objectif";
  $("#done-slot").hidden = kind === "Objectif" || (kind === "Projet" && $$(".step").length > 0);
}
function edit(i = {}) {
  $("#detail").close();
  task = i;
  form.reset();
  $("#form-error").textContent = "";
  $("#editor-title").textContent = i.id ? "Modifier le suivi" : "Nouvel élément";
  field("entity").value =
    entity ||
    (["admissions", "formations", "conformite", "commercial"].includes(page)
      ? "Intégrale Academy"
      : "Intégrale Group");
  field("centre").value = centre || "Groupe";
  for (const k of [
    "kind",
    "entity",
    "centre",
    "title",
    "owner",
    "due",
    "notes",
    "risk",
    "budget",
    "dependency",
    "target",
    "actual",
    "unit",
  ]) {
    if (i[k] != null) field(k).value = i[k];
  }
  field("state").value = i.done ? "closed" : "open";
  $("#milestones").innerHTML = "";
  (i.milestones || []).forEach(step);
  updateFields();
  $("#edit").showModal();
  field("title").focus();
}
async function request(path, body) {
  const opts = {
    cache: "no-store",
    redirect: "follow",
    mode: "same-origin",
    headers: { Accept: "application/json" },
  };
  if (body) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.headers["X-Cockpit-Token"] = $('meta[name="cockpit-token"]').content;
    opts.body = JSON.stringify(body);
  }
  const r = await fetch("/cockpit/api/" + path, opts);
  if (r.redirected || r.status === 401 || r.status === 403) {
    location.assign("/login?next=/cockpit/");
    throw Error("Reconnexion requise.");
  }
  if (r.status === 409)
    throw Error("Cette fiche a déjà été créée ou modifiée. Fermez la fenêtre et actualisez le suivi.");
  if (!r.ok || !r.headers.get("content-type")?.includes("json"))
    throw Error("Données indisponibles. Vérifiez les champs ou réessayez.");
  return r.json();
}
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = form.querySelector("[type=submit]");
  button.disabled = true;
  const obj = Object.fromEntries(new FormData(form));
  obj.id = task.id || "";
  obj.origin = task.origin || "";
  obj.version = task.version;
  obj.done = obj.state === "closed";
  obj.target = Number(obj.target);
  obj.actual = Number(obj.actual);
  obj.milestones = $$(".step")
    .map((row) => ({
      name: row.querySelector("[type=text]").value.trim(),
      done: row.querySelector("[type=checkbox]").checked,
    }))
    .filter((s) => s.name);
  try {
    await request("items", obj);
    $("#edit").close();
    toast("Suivi enregistré");
    if (page === "actions") {
      entity = "";
      centre = "";
      $("#centre").value = "";
      filterKind = "Tout";
      showDone =
        obj.kind === "Projet" && obj.milestones.length
          ? obj.milestones.every((s) => s.done)
          : obj.kind === "Objectif"
            ? obj.actual >= obj.target
            : obj.done;
    }
    await refreshLocal();
  } catch (err) {
    $("#form-error").textContent = err.message;
  } finally {
    button.disabled = false;
  }
});
let toastTimer;
function toast(message) {
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 3200);
}
async function refreshLocal() {
  const id = ++sequence;
  try {
    const fresh = await request("view?period=" + encodeURIComponent($("#period").value));
    if (id !== sequence) return;
    data = fresh;
    localError = false;
    render();
  } catch (err) {
    if (id !== sequence) return;
    localError = true;
    if (data) render();
    else {
      $("#status").textContent = "La lecture du cockpit a échoué.";
      $("#content").innerHTML = panel(
        "Vérifiez votre connexion",
        `<div class="group">${action("refresh", "Réessayer")}<a class="primary" href="/login?next=/cockpit/">Se reconnecter</a></div>`,
      );
    }
  }
}
async function refresh() {
  if (fetching) {
    await refreshLocal();
    return;
  }
  fetching = true;
  $("#refresh").disabled = true;
  await refreshLocal();
  if (!data) {
    fetching = false;
    $("#refresh").disabled = false;
    return;
  }
  try {
    const batch = await request("feeds");
    feeds = batch.feeds;
    remoteError = false;
    const previous = data.site?.crm?.updated;
    if (batch.synced && (!previous || Date.parse(previous) < batch.synced * 1000)) await refreshLocal();
  } catch (err) {
    remoteError = true;
    for (const s of Object.values(feeds)) s.stale = true;
  } finally {
    fetching = false;
    $("#refresh").disabled = false;
    render();
  }
}
function theme(mode) {
  document.documentElement.classList.toggle("dark", mode === "dark");
  $("#theme").innerHTML = icon(mode === "dark" ? "Sun" : "Moon");
  try {
    localStorage.setItem("cockpit-v1-theme", mode);
  } catch {}
}
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-act],a");
  if (!el) return;
  const { act, key } = el.dataset;
  if (el.tagName === "A") {
    document.body.classList.remove("open");
    if (el.closest("#detail")) $("#detail").close();
  }
  if (!act) return;
  e.preventDefault();
  if (act === "menu") {
    document.body.classList.toggle("open");
    return;
  }
  if (act === "close") {
    el.closest("dialog").close();
    return;
  }
  if (act === "theme") {
    theme(document.documentElement.classList.contains("dark") ? "light" : "dark");
    return;
  }
  if (act === "refresh") {
    await refresh();
    return;
  }
  if (!data) return;
  switch (act) {
    case "new":
      edit({ kind: key || "Tâche" });
      break;
    case "edit":
      if (itemById(key)) edit(itemById(key));
      break;
    case "assign": {
      const a = alertList.find((a) => a.id === key);
      if (a)
        edit({
          title: a.title.slice(0, 200),
          origin: a.id.slice(0, 250),
          due: !a.due || a.due < today ? today : a.due,
          notes: a.sourceName + "\n" + a.url,
          centre: a.centre,
          entity: "Intégrale Academy",
        });
      break;
    }
    case "step":
      step();
      updateFields();
      break;
    case "remove":
      el.closest(".step").remove();
      updateFields();
      break;
    case "centre":
      centre = centre === key ? "" : key;
      $("#centre").value = centre;
      render();
      break;
    case "chart":
      selected = key;
      render();
      break;
    case "courses":
      showAllCourses = !showAllCourses;
      render();
      if (showAllCourses) $$(".journey-list tbody button")[6]?.focus({ preventScroll: true });
      else $("#course")?.focus();
      break;
    case "course":
      selectedCourse = key;
      render();
      $("#course")?.focus();
      break;
    case "session":
      filterSession = key;
      render();
      break;
    case "kind":
      filterKind = key;
      render();
      break;
    case "history":
      showDone = !showDone;
      render();
      break;
    case "search":
      search();
      break;
    case "assistant":
      assistant();
      break;
    case "ask":
      answer(key);
      break;
    case "print":
      window.print();
      break;
    case "audit": {
      try {
        const j = await request("journal");
        modal(
          "Journal de direction",
          j.events
            .map(
              (r) =>
                `<div class="row"><div class="grow"><b>${esc(itemById(r.item)?.title)}</b><small>${day(r.moment, true)} · ${clock(r.moment)} · version ${r.version}</small></div>${pill(r.event)}</div>`,
            )
            .join("") || blank("Aucune modification enregistrée."),
        );
      } catch {
        toast("Journal temporairement indisponible");
      }
      break;
    }
    case "message": {
      const draft =
        "Bonjour,\n\nVoici les priorités du " +
        day(today, true) +
        " à coordonner ensemble.\n\n" +
        topAlerts(5)
          .map((a, i) => `${i + 1}. ${a.title} — ${a.sourceName}`)
          .join("\n") +
        "\n\nMerci de confirmer les prochaines actions et de me signaler les blocages.";
      modal(
        "Brouillon interne",
        `<textarea rows="12" class="query" aria-label="Message à relire">${esc(draft)}</textarea><p class="fine">Relisez les destinataires et le contenu avant de partager ce texte. Aucun message envoyé.</p>`,
      );
      break;
    }
  }
});
document.addEventListener("change", (e) => {
  if (e.target === field("kind")) updateFields();
  if (e.target.id === "period") refreshLocal();
  if (e.target.id === "centre") {
    centre = e.target.value;
    render();
  }
  if (e.target.id === "course") {
    selectedCourse = e.target.value;
    render();
    $("#course")?.focus({ preventScroll: true });
  }
  if (e.target.id === "company") {
    entity = e.target.value;
    render();
  }
});
document.addEventListener("input", (e) => {
  if (e.target.id === "searchBox") results(e.target.value);
});
document.addEventListener("submit", (e) => {
  if (e.target.id === "ask") {
    e.preventDefault();
    answer($("#question").value);
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.body.classList.remove("open");
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k" && data && !$("dialog[open]")) {
    e.preventDefault();
    search();
  }
});
function hoverBar(e) {
  const bar = e.target.closest(".bar");
  if (!bar || !data?.site) return;
  $$(".bar.current").forEach((i) => i.classList.remove("current"));
  bar.classList.add("current");
  const p = data.site.series[Number(bar.dataset.i)];
  $("#chart-value").innerHTML =
    `<b>${p.covered ? number(p[selected]) : "—"}</b> ${esc(p.label)} · ${p.covered ? { leads: "Demandes", views: "Vues", clicks: "Clics", entries: "Entrées" }[selected] : "Mesure indisponible"}`;
}
["mouseover", "focusin", "click"].forEach((k) => document.addEventListener(k, hoverBar));
window.addEventListener("hashchange", () => {
  document.body.classList.remove("open");
  render();
  window.scrollTo(0, 0);
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
$$("[data-icon]").forEach((el) => (el.innerHTML = icon(el.dataset.icon)));
try {
  theme(localStorage.getItem("cockpit-v1-theme") || "light");
} catch {
  theme("light");
}
refresh();
setInterval(() => {
  if (!document.hidden && !fetching && !$("dialog[open]")) refresh();
}, 120000);
