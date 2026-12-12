import {day, add, fr, money, group, sum, pct, normal} from './base.js'
import {e, icon, act, btn, square, pill, muted, note, empty, card, grid, select, options, table, bar, summary} from './ui.js'

const $ = selector => document.querySelector(selector)
const pages = {
  home: ['Vue d’ensemble', 'LayoutDashboard'],
  sales: ['Ventes CRM', 'TrendingUp'],
  sessions: ['Sessions et inscrits', 'GraduationCap'],
  invoices: ['Factures', 'ReceiptText'],
  assistant: ['Assistant financier', 'Sparkles'],
  sources: ['Connexions', 'Plug']
}
const periods = {7:'7 derniers jours', 30:'30 derniers jours', 90:'90 derniers jours',
                 year:'Cette année', previous:'Année précédente'}
const state = {page:'home', period:'30', centre:'', course:'', dates:'open', question:'', filter:'', busy:false}
let crm = {kind:'loading'}
let admin = {kind:'loading'}
const euros = n => money(n, 2)
const current = () => day()
const stamp = date => new Date(date).toLocaleString('fr-FR', {
  timeZone:'Europe/Paris', dateStyle:'short', timeStyle:'short'
})
const pending = () => state.busy ? 'Lecture…' : 'Indisponible'

function period() {
  const today = current()
  const year = Number(today.slice(0,4))
  if (state.period === 'previous') return [year - 1 + '-01-01', year - 1 + '-12-31']
  return [state.period === 'year' ? year + '-01-01' : add(today, 1 - Number(state.period)), today]
}

function view() {
  const [start, end] = period()
  const within = row => row.date >= start && row.date <= end
  const sales = crm.sales && end >= crm.since ? crm.sales.filter(within) : null
  const invoices = admin.invoices && end >= admin.since ? admin.invoices.filter(within) : null
  const sessions = admin.sessions?.filter(row => row.end >= current()).sort((a,b) => a.start.localeCompare(b.start))
  const forms = crm.forms && end >= crm.since
    ? Object.entries(crm.forms).filter(([date]) => within({date})).sort(([a],[b]) => b.localeCompare(a)) : null
  return {start, end, sales, invoices, sessions, forms}
}

function sourceRow(name, data, details) {
  const enabled = Boolean(data.as_of)
  const status = enabled ? pill('Lu', 'teal') : pill(data.kind === 'loading' ? 'Lecture…' : 'Indisponible', 'amber')
  return grid('between source', '<div class="details"><b>' + e(name) + '</b>' +
    muted(enabled ? details + ' · ' + stamp(data.as_of) : 'Aucune donnée reçue') + '</div>', status)
}

function sources() {
  const rows = [
    sourceRow('CRM', crm, crm.sales ? 'Conversions valorisées' : 'Formulaires VTC uniquement'),
    sourceRow('Gestion stagiaires', admin, admin.invoices ? 'Sessions et factures' : 'Catalogue et effectifs'),
    grid('between source', '<div class="details"><b>Qonto</b>' + muted('Soldes, mouvements et encaissements') + '</div>',
         pill('Non connecté'))
  ]
  return card('État des sources', rows.join(''), '', 'Lecture seule · heure de Paris')
}

function coverage(data, start, end) {
  if (!data.since || !data.as_of) return ''
  const warnings = []
  if (end < data.since) warnings.push('Période antérieure aux données disponibles.')
  else if (start < data.since) warnings.push('Couverture partielle à partir du ' + fr(data.since, true) + '.')
  if (data.excluded) warnings.push(data.excluded + ' ligne(s) écartée(s) sur le registre lu. Voir Connexions.')
  const name = data === crm ? 'CRM' : 'Gestion stagiaires'
  return warnings.length ? note(name + ' · ' + warnings.join(' '), 'warm') : ''
}

function metric(title, value, detail, name, page) {
  const visual = value == null ? '<span class="unavailable">' + pending() + '</span>' : e(value)
  return summary(title, visual, muted(detail), name, '', 'go', page)
}

function sessionRows(rows) {
  return table(['Formation','Centre','Début','Fin','>Inscrits','>Remplissage'], rows.map(row => [
    '<b>' + e(row.course) + '</b>', e(row.centre), fr(row.start,true), fr(row.end,true),
    row.count + (row.capacity ? ' / ' + row.capacity : ''),
    row.capacity ? pill(pct(row.count / row.capacity,0), row.count > row.capacity ? 'amber' : 'blue') : '—'
  ]))
}

function ranking(sessions) {
  if (!sessions?.length) return empty(sessions ? 'Aucune session ouverte.' : pending())
  const values = group(sessions, row => row.centre).map(([name, list]) => [name, sum(list,'count')])
  const max = Math.max(1,...values.map(r => r[1]))
  return grid('stack',...values.sort((a,b) => b[1] - a[1]).map(([name,count]) =>
    grid('rank', '<span>' + e(name) + '</span>', bar(count / max), '<strong>' + count + '</strong>')))
}

function overview(v) {
  const {sales, sessions, invoices, forms} = v
  const upcoming = sessions?.filter(r => r.start > current())
  const formCard = forms ? metric('Demandes VTC', sum(forms,r => r[1]), 'Formulaires reçus · CRM', 'Users', 'sales') :
    metric('Ventes CRM', sales ? euros(sum(sales)) : null, sales ? sales.length + (sales.length === 1 ? ' conversion' : ' conversions') + ' · valeur indicative' : 'Conversions avec prix', 'TrendingUp', 'sales')
  const kpis = grid('metrics',
    formCard,
    metric('Factures émises TTC', invoices ? euros(sum(invoices)) : null, invoices ? invoices.length + (invoices.length === 1 ? ' pièce retenue' : ' pièces retenues') : 'Gestion stagiaires', 'ReceiptText', 'invoices'),
    metric('Inscriptions', sessions ? sum(sessions,'count') : null, 'Sessions en cours et à venir', 'Users', 'sessions'),
    metric('Prochaines sessions', upcoming?.length, 'Début après aujourd’hui', 'CalendarDays', 'sessions'))
  const sessionBody = sessions ? sessionRows(sessions.slice(0,7)) : empty(pending())
  return kpis + coverage(crm, v.start, v.end) + coverage(admin, v.start, v.end) +
    grid('split',card('Sessions en cours et à venir', sessionBody,
       btn('Tout voir','go','sessions','ChevronRight','link'), 'Effectifs enregistrés dans Gestion stagiaires'),
       grid('stack',card('Inscriptions par centre',ranking(sessions)), sources())) +
    note('Les ventes commerciales et les factures se recoupent. Elles ne sont jamais additionnées. Les soldes bancaires, encaissements et marges sont indisponibles.')
}

function sessionsPage(v) {
  if (!admin.sessions) return card('Gestion stagiaires',empty(pending()))
  const rows = state.dates === 'open' ? v.sessions : admin.sessions.filter(row => row.start >= v.start && row.start <= v.end)
  const selected = rows.filter(row => (!state.centre || state.centre === row.centre) && (!state.course || state.course === row.course))
    .sort((a,b) => a.start.localeCompare(b.start))
  const filters = grid('toolbar',
    admin.kind === 'billing' ? select('dates',{open:'En cours et à venir',period:'Début sur la période'},state.dates,'Dates des sessions') : '',
    select('centre',options(admin.sessions.map(r=>r.centre),'Tous les centres'),state.centre,'Centre'),
    select('course',options(admin.sessions.map(r=>r.course),'Toutes les formations'),state.course,'Formation'))
  const capacities = selected.filter(row => row.capacity)
  const occupancy = capacities.length ? pct(sum(capacities,'count') / sum(capacities,'capacity')) : 'Indisponible'
  return filters + grid('three',
    summary('Sessions',selected.length),summary('Inscriptions',sum(selected,'count')),
    summary('Remplissage',occupancy,muted('Capacité connue pour ' + capacities.length + ' session(s)'))) +
    card('Détail des effectifs',sessionRows(selected),'','Une inscription par session. Les annulations sont exclues.') +
    note('Le montant facturé dépend des pièces rattachées. La marge par session nécessite aussi les coûts directs et indirects.')
}

function salesPage(v) {
  if (v.forms) {
    return coverage(crm,v.start,v.end) + note('Le CRM partage actuellement les formulaires VTC. Le montant des ventes est indisponible.', 'warm') +
      card('Demandes VTC reçues',table(['Date','>Demandes'],v.forms.map(([date,n]) => [fr(date,true),n])))
  }
  if (!v.sales) return coverage(crm,v.start,v.end) + card('Ventes CRM',empty(pending()))
  const selected = v.sales.filter(row => !state.filter || row.course === state.filter)
  const filter = select('filter',options(v.sales.map(r=>r.course),'Toutes les formations'),state.filter,'Formation vendue')
  return coverage(crm,v.start,v.end) +
    card(euros(sum(selected)) + ' · ' + selected.length + ' vente(s)',
      table(['Référence interne','Conversion','Formation','>Prix de vente'],
        selected.sort((a,b)=>b.date.localeCompare(a.date)).map(r=>[e(r.ref),fr(r.date,true),e(r.course),euros(r.amount)])),filter,
      'Dossiers convertis avec un prix positif. Le CRM peut reprendre un tarif catalogue et une date historique reconstituée.')
}

function invoicePage(v) {
  if (!v.invoices) return coverage(admin,v.start,v.end) + card('Facturation',empty(pending()))
  const courses = new Map(admin.sessions.map(r=>[r.ref,r.course]))
  const selected = v.invoices.filter(r=>!state.filter || r.status === state.filter)
  return coverage(admin,v.start,v.end) + card(euros(sum(selected)) + ' TTC · ' + selected.length + ' facture(s)',
    table(['Facture','Émission','Formation','Financement','Échéance','Suivi administratif','>Montant TTC'],
     selected.sort((a,b)=>b.date.localeCompare(a.date)).map(r=>[
        e(r.ref),fr(r.date,true),e(courses.get(r.session) || '—'),e(r.channel),r.due ? fr(r.due,true) : '—',
        pill(r.status,r.status === 'Marquée payée' ? 'teal' : ''),euros(r.amount)])),
    select('filter',options(v.invoices.map(r=>r.status),'Tous les statuts'),state.filter,'Statut'),
    'Registre des factures enregistrées dans Gestion stagiaires. Le statut de paiement est déclaratif. Les pièces avec avoir identifié sont écartées.')
}

function answer(v) {
  const q = normal(state.question)
  if (!q) return ''
  if (/paris|puget|aurillac|cantal|var\b|\d|hier|demain|aujourd|mois|semaine|annee|janvier|fevrier|mars|avril|mai\b|juin|juillet|aout|septembre|octobre|novembre|decembre|aps\b|desp|ssiap|vtc|bts|formation la|par formation|pourquoi|quel client|detail/.test(q)) {
    return 'Je peux calculer les totaux du périmètre affiché. Pour une autre période, utilise le sélecteur. Les filtres par centre et formation sont dans Sessions et inscrits.'
  }
  if (/solde|banque|tresor|encaiss|profit|marge|rentab|salair|charge|impaye|benefice|depense/.test(q)) {
    return 'Les mouvements bancaires et les coûts complets sont indisponibles. Ce calcul est impossible avec les sources actuelles.'
  }
  if (/stagiaire|inscri|session|centre|remplis/.test(q) && v.sessions) {
    const details = group(v.sessions,r=>r.centre).map(([name,rows])=> name + ' · ' + sum(rows,'count')).join(' / ')
    return 'Gestion stagiaires recense ' + sum(v.sessions,'count') + ' inscriptions sur ' + v.sessions.length +
      ' sessions en cours et à venir. ' + details + '. Détail dans Sessions et inscrits.'
  }
  if (/factur/.test(q) && v.invoices) {
    return 'Gestion stagiaires · ' + v.invoices.length + ' facture(s) retenue(s), soit ' + euros(sum(v.invoices)) +
      ' TTC sur la période couverte. Les références figurent dans Factures.'
  }
  if (/vente|vendu|converti|commercial/.test(q) && v.sales) {
    return 'CRM · ' + v.sales.length + ' conversion(s) valorisée(s) à ' + euros(sum(v.sales)) +
      ' sur la période couverte. Les tarifs peuvent être préremplis. Détail dans Ventes CRM.'
  }
  return 'Je ne peux pas établir ce résultat à partir des sources lues. Consulte Connexions pour vérifier la couverture.'
}

function assistantPage(v) {
  const prompts = ['Combien d’inscriptions ?', 'Quel montant de ventes ?', 'Quel total facturé ?']
  const controls = grid('actions',...prompts.map(q=>btn(q,'ask',q))) +
    '<form class="toolbar" id="ask"><input id="question" maxlength="200" required aria-label="Question" placeholder="Ta question sur les indicateurs…">' +
    '<button class="btn primary">Demander</button></form>'
  return coverage(crm,v.start,v.end) + coverage(admin,v.start,v.end) +
    card('Assistant financier',grid('stack',controls,
      state.question ? muted(state.question) + '<p class="lead">' + e(answer(v)) + '</p>' : ''),
      '', 'Calculs locaux sur les totaux affichés. Utilise le sélecteur pour changer la période.')
}

function connections() {
  return sources() + card('Périmètre et contrôles',grid('stack',
    note('Intégrale Academy uniquement. Les autres sociétés et la consolidation bancaire sont indisponibles.'),
    muted('CRM · Les conversions datées avec un prix positif sont suivies par référence unique. Les doublons, dates absentes ou futures et les prix invalides sont écartés.'),
    muted('Gestion stagiaires · Seules les pièces identifiées, émises, datées et valorisées en euros sont retenues. Brouillons, annulations, avoirs identifiés et factures sans session interne sont exclus. Les pièces externes et les registres séparés, dont les PDF Chorus isolés, peuvent manquer.'),
    muted('Les données sont relues à l’ouverture puis toutes les cinq minutes lorsque cette page est visible. L’application garde les réponses en mémoire jusqu’à 90 secondes.')))
}

function render() {
  const v = view()
  $('nav').innerHTML = Object.entries(pages).map(([id,[label,ic]]) =>
    '<button class="navItem ' + (id === state.page ? 'selected ' : '') + (id === 'assistant' ? 'assist' : '') +
    '" ' + act('go',id) + '>' + icon(ic) + e(label) + '</button>').join('')
  $('#actions').innerHTML = pill('Lecture seule','blue') + square('RefreshCw','refresh','Actualiser') +
    square('Moon','theme','Changer de thème') + square('FileText','print','Imprimer ou enregistrer en PDF')
  $('h1').textContent = pages[state.page][0]
  const showPeriod = state.page !== 'sources' && (state.page !== 'sessions' || state.dates === 'period')
  $('#subtitle').textContent = state.busy ? 'Lecture des sources…' : showPeriod ?
    'Du ' + fr(v.start,true) + ' au ' + fr(v.end,true) + ' · Europe/Paris' : 'Situation au ' + fr(current(),true)
  $('#tools').innerHTML = showPeriod ? select('period',periods,state.period,'Période') : ''
  const sections = {home:overview, sessions:sessionsPage, invoices:invoicePage, sales:salesPage, sources:connections, assistant:assistantPage}
  $('#content').innerHTML = sections[state.page](v)
}

async function retrieve(name) {
  const response = await fetch('./lecture/' + name,{cache:'no-store',signal:AbortSignal.timeout(21000)})
  if (response.redirected || [401,403].includes(response.status)) {
    location.replace('./')
    return {kind:'unavailable'}
  }
  if (!response.ok) return {kind:'unavailable'}
  return response.json()
}

async function refresh() {
  if (state.busy) return
  const typed = $('#question')?.value
  state.busy = true
  $('#subtitle').textContent = 'Lecture des sources…'
  const results = await Promise.allSettled([retrieve('crm'),retrieve('billing')])
  const values = results.map(r => r.status === 'fulfilled' ? r.value : {kind:'unavailable'})
  crm = values[0]
  admin = values[1]
  state.busy = false
  if (admin.kind === 'catalogue') state.dates = 'open'
  const question = $('#question')?.value ?? typed
  render()
  if ($('#question') && question) $('#question').value = question
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-do]')
  if (!button) return
  const {do: action,id} = button.dataset
  if (action === 'go') {
    state.page = id
    state.filter = ''
    document.body.classList.remove('menu')
    render()
    window.scrollTo(0,0)
  }
  if (action === 'menu') document.body.classList.toggle('menu')
  if (action === 'theme') document.documentElement.classList.toggle('dark')
  if (action === 'refresh') refresh()
  if (action === 'print') window.print()
  if (action === 'ask') {
    state.question = id
    render()
  }
})
document.addEventListener('change', event => {
  const key = event.target.dataset.key
  if (!['dates','filter','centre','course','period'].includes(key)) return
  state[key] = event.target.value
  if (key === 'period') state.filter = ''
  render()
})
document.addEventListener('submit', event => {
  event.preventDefault()
  state.question = $('#question').value.trim()
  render()
})
window.addEventListener('pageshow', event => { if (event.persisted) location.reload() })
setInterval(() => { if (!document.hidden) refresh() }, 300000)
render()
refresh()
