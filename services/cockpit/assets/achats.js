'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const api = '/cockpit/achats/api';
  const token = document.querySelector('meta[name=cockpit-token]').content;
  const modal = $('modal');
  const tabs = ['depenses', 'factures', 'avis', 'historique', 'connexions'];
  const labels = {
    attached: 'Justifiée', missing: 'Manquante', review: 'À vérifier', pending: 'En attente',
    excluded: 'Dispensée', uncertain: 'Envoi à vérifier', ready: 'Disponible', ignored: 'Écartée'
  };
  const docLabels = {...labels, attached: 'Associée'};
  const size = 40;
  let data, tab, page = 0, submitting = false, timer, toastTimer, revision = 0, watchUntil = 0;
  let names, docs;

  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    node.append(...children.filter(c => c !== null && c !== undefined));
    return node;
  }
  const div = (cls, ...rows) => el('div', cls, ...rows);
  const text = s => el('p', '', s);
  const small = s => el('small', '', s);
  const strong = s => el('strong', '', s);
  const title = s => el('h2', '', s);
  const pill = (s, map = labels) => el('span', 'pill ' + s, map[s] || s);
  const group = (...items) => div('line actions end', ...items);
  const field = (label, input) => el('label', '', label, input);
  const section = (name, body, extra) => div('panel', div('line', title(name), extra), body);
  function button(label, fn, cls) {
    const action = el('button', cls, label);
    action.type = 'button';
    action.onclick = fn;
    return action;
  }
  function link(label, href, external = true) {
    const anchor = el('a', '', label + (external ? ' ↗' : ''));
    anchor.href = href;
    if (external) {
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
    }
    return anchor;
  }
  function messageLink(href) {
    if (!href || !href.startsWith('https://mail.google.com/')) return null;
    return link('Ouvrir Gmail', href);
  }
  const pdf = doc => link('Consulter le PDF', '/cockpit/achats/pdf/' + encodeURIComponent(doc.id));
  const options = (select, dict) => select.replaceChildren(...Object.entries(dict).map(([v, s]) => new Option(s, v)));
  const date = day => day ? day.slice(0, 10).split('-').reverse().join('/') : 'Date inconnue';
  const money = (cents, currency) => cents == null ? '—' :
    (cents / 100).toLocaleString('fr-FR', {minimumFractionDigits: 2, maximumFractionDigits: 2}) +
    ' ' + (currency === 'EUR' ? '€' : currency || '');
  const amount = obj => obj.cents ? money(obj.cents, obj.currency) : 'Montant inconnu';
  const fileLabel = doc => doc.supplier || doc.filename || 'Document';
  const normalize = s => String(s || '').replace(/[\s\u202f]+/g, '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
  const query = (...values) => normalize(values.join(' ')).includes(normalize($('search').value.trim()));
  const selectedCompany = code => !$('company').value || $('company').value === (code || 'unknown');
  const selectedStatus = status => !$('status').value || $('status').value === status;
  function inPeriod(day) {
    const period = $('period').value;
    if (!day || (tab === 'factures' && period === '90')) return period === '90';
    if (period === 'current') return day.slice(0, 7) === data.today.slice(0, 7);
    const start = new Date(data.today + 'T12:00:00Z');
    if (period === 'previous') {
      start.setUTCDate(1);
      start.setUTCMonth(start.getUTCMonth() - 1);
      return day.slice(0, 7) === start.toISOString().slice(0, 7);
    }
    start.setUTCDate(start.getUTCDate() - Number(period) + 1);
    return day >= start.toISOString().slice(0, 10) && day <= data.today;
  }

  function showError(msg, target = 'error') {
    const box = $(target);
    box.hidden = !msg;
    box.replaceChildren(msg || '');
    if (msg && target === 'error') {
      box.append(' ', button('Actualiser', () => load(), 'plain'));
      box.scrollIntoView({block: 'nearest'});
    } else if (msg) box.scrollIntoView({block: 'nearest'});
  }
  function toast(msg) {
    clearTimeout(toastTimer);
    $('toast').textContent = msg;
    $('toast').hidden = false;
    toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5500);
  }
  function updateButtons() {
    const busy = Boolean(data?.running);
    $('sync').disabled = $('import').disabled = !data || submitting || busy;
    $('sync').classList.toggle('busy', busy);
    $('sync').querySelector('span').textContent = busy ? 'En cours…' : 'Synchroniser';
    modal.querySelectorAll('button').forEach(b => { b.disabled = submitting; });
  }
  async function request(body) {
    const params = {cache: 'no-store', credentials: 'same-origin'};
    if (body) {
      params.method = 'POST';
      params.headers = {'Content-Type': 'application/json', 'X-Cockpit-Token': token};
      params.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(api, params);
    } catch {
      throw Error('Connexion interrompue. Vérifiez l’historique avant de renouveler une opération.');
    }
    if (response.redirected || [401, 403].includes(response.status)) {
      throw Error('Accès de direction expiré. Rechargez la page pour vous reconnecter.');
    }
    const result = await response.json().catch(() => null);
    if (!response.ok || !result || result.error || (body && !result.ok)) {
      throw Error(result?.error || 'Réponse indisponible. Vérifiez l’historique avant de réessayer.');
    }
    return result;
  }
  async function load() {
    const version = ++revision;
    clearTimeout(timer);
    try {
      const fresh = await request();
      if (version !== revision) return;
      data = fresh;
      names = Object.fromEntries(data.companies.map(c => [c.code, c.name]));
      docs = new Map(data.docs.map(d => [d.id, d]));
      showError('');
      $('fresh').textContent = data.running ? 'Synchronisation en cours…' :
        (data.last ? 'Dernière synchronisation · ' + data.last : 'Première synchronisation en attente') +
        '  ·  Tous les jours à 6 h (Paris)';
      if (!tab) changeTab();
      else render();
    } catch (error) {
      if (version !== revision) return;
      $('fresh').textContent = data ? 'Données non actualisées' : 'Données indisponibles';
      showError(error.message);
    } finally {
      if (version === revision) {
        updateButtons();
        if (data?.running || watchUntil > Date.now()) timer = setTimeout(load, data?.running ? 4500 : 12000);
      }
    }
  }
  async function send(body) {
    if (submitting) return;
    submitting = true;
    ++revision;
    clearTimeout(timer);
    updateButtons();
    showError('', modal.open ? 'failure' : 'error');
    try {
      const result = await request(body);
      if (modal.open) modal.close();
      if (result.message) toast(result.message);
      if (['attach', 'gmail', 'qonto'].includes(body.action)) watchUntil = Date.now() + 135000;
      await load();
      if (body.action === 'sync' && !data?.running) timer = setTimeout(load, 2500);
    } catch (error) {
      showError(error.message, modal.open ? 'failure' : 'error');
      if (data?.running && modal.open) timer = setTimeout(load, 4500);
    } finally {
      submitting = false;
      updateButtons();
    }
  }
  function openDialog(heading, ...children) {
    if (submitting) return;
    $('modal-title').textContent = heading;
    $('body').replaceChildren(div('stack', ...children));
    showError('', 'failure');
    if (!modal.open) modal.showModal();
    modal.scrollTop = 0;
  }
  $('close').onclick = () => modal.close();
  modal.oncancel = e => { if (submitting) e.preventDefault(); };
  modal.onclose = () => { $('body').replaceChildren(); };
  const cancel = () => button('Annuler', () => modal.close());
  function confirmAction(heading, detail, action, body) {
    openDialog(heading, text(detail), group(cancel(), button(action, () => send(body), 'primary')));
  }

  function renderMetrics(txs) {
    const eligible = txs.filter(t => t.status !== 'excluded');
    const total = eligible.length;
    const count = status => eligible.filter(t => t.status === status).length;
    const checked = count('attached');
    const ratio = total ? Math.floor(100 * checked / total) : 0;
    const bar = el('progress');
    bar.max = 100;
    bar.value = ratio;
    bar.setAttribute('aria-label', 'Taux de justification');
    function card(key, heading, value, note) {
      const btn = button('', () => { $('status').value = key; resetPage(); }, 'metric ' + (key || 'total'));
      btn.append(el('span', '', heading), el('b', '', value), note);
      btn.setAttribute('aria-pressed', String($('status').value === key));
      return btn;
    }
    $('metrics').replaceChildren(
      card('', 'Dépenses justifiées', total ? ratio + ' %' : '—', bar),
      card('attached', 'Avec justificatif', checked, small('Sur ' + total + ' à justifier')),
      card('review', 'À vérifier', count('review'), small('Facture proposée')),
      card('missing', 'Sans justificatif', count('missing'), small('Pièce à rechercher'))
    );
  }
  function table(name, rows, row, headings, emptyText, extra) {
    const count = rows.length;
    const last = Math.max(0, Math.ceil(count / size) - 1);
    page = Math.min(page, last);
    const panel = section(name, div('list'), small(count + (count === 1 ? ' résultat' : ' résultats')));
    const list = panel.lastElementChild;
    if (extra) panel.firstElementChild.append(extra);
    if (!count) {
      const empty = div('empty', strong('Aucun résultat'), text(emptyText));
      if (!$('filters').hidden) empty.append(button('Effacer les filtres', () => changeTab(true)));
      list.append(empty);
      return panel;
    }
    if (headings) list.append(div('head ' + headings[0], ...headings.slice(1).map(s => div(s === 'Montant' ? 'amount' : '', s))));
    rows.slice(page * size, (page + 1) * size).forEach(obj => list.append(row(obj)));
    if (last > 0) {
      const move = n => { page += n; render(); $('content').scrollIntoView(); };
      const prev = button('← Précédent', () => move(-1));
      const next = button('Suivant →', () => move(1));
      prev.disabled = !page;
      next.disabled = page === last;
      panel.append(div('line pager end', prev, small('Page ' + (page + 1) + ' sur ' + (last + 1)), next));
    }
    return panel;
  }
  function expenseRow(t) {
    const doc = docs.get(t.match);
    const editable = ['review', 'missing'].includes(t.status) && t.currency === 'EUR';
    return div('tx',
      div('date', date(t.day)),
      div('name', strong(t.label), small(names[t.company] || t.company),
        doc && t.status !== 'attached' ? small(fileLabel(doc)) : null),
      div('amount', amount(t)),
      div('badge', pill(t.status)),
      group(button(editable ? (doc ? 'Vérifier' : 'Associer') : 'Détails', () => expense(t),
        editable ? '' : 'plain'))
    );
  }
  function invoiceRow(d) {
    return div('doc',
      div('name', strong(fileLabel(d)), small([date(d.day), d.number, names[d.company] || 'Société à vérifier'].filter(Boolean).join(' · '))),
      div('amount', d.cents ? amount(d) : '—'),
      div('badge', pill(d.status, docLabels)),
      group(button('Détails', () => details(d)))
    );
  }
  const noticeRow = n => div('notice', div('date', date(n.day)), div('name', strong(n.subject), small(n.sender + ' · ' + n.source)), group(messageLink(n.link)));
  const eventRow = e => div('event', div('date', e.at), div('', e.label));
  function portalLinks() {
    return div('line links',
      link('Free Mobile', 'https://mobile.free.fr/account/'), link('Ulys', 'https://account.ulys.com/'),
      link('Canva', 'https://www.canva.com/settings/billing'),
      link('SFR', 'https://espace-client.sfr.fr/facture-fixe/consultation'),
      link('TotalEnergies', 'https://www.totalenergies.fr/clients/'), link('Qonto', 'https://app.qonto.com/'));
  }
  function render() {
    if (!data) return;
    const main = $('content');
    const hint = $('hint');
    const missing = [];
    if ([...data.companies, ...data.mailboxes].some(c => c.status?.startsWith('Échec'))) {
      missing.push('Échec de synchronisation. Les données affichées peuvent être incomplètes.');
    }
    if (!data.companies.some(c => c.connected)) missing.push('Aucune société connectée à Qonto.');
    if (!data.mailboxes.some(m => m.connected)) missing.push('Connectez une boîte Gmail pour collecter les factures par e-mail.');
    hint.hidden = tab === 'connexions' || !missing.length;
    hint.replaceChildren(missing.join(' ') + ' ', link('Gérer les connexions', '#connexions', false));
    if (tab === 'depenses') {
      const base = data.transactions.filter(t => selectedCompany(t.company) && inPeriod(t.day));
      renderMetrics(base);
      const rows = base.filter(t => selectedStatus(t.status) && query(t.label, names[t.company], amount(t), date(t.day), docs.get(t.match)?.number));
      main.replaceChildren(table('Opérations Qonto', rows, expenseRow,
        ['tx', 'Date', 'Dépense et société', 'Montant', 'Justificatif', ''],
        'Vérifiez les filtres, la connexion Qonto ou lancez une synchronisation.'));
    } else if (tab === 'factures') {
      const rows = data.docs.filter(d => selectedCompany(d.company) && inPeriod(d.day) && selectedStatus(d.status) &&
        query(d.supplier, d.filename, d.source, d.number, names[d.company], date(d.day), amount(d)));
      main.replaceChildren(table('Documents collectés', rows, invoiceRow,
        ['doc', 'Facture et société', 'Montant', 'Statut', ''],
        'Les PDF reçus par e-mail ou déposés manuellement apparaîtront ici.'));
    } else if (tab === 'avis') {
      const rows = data.notices.filter(n => inPeriod(n.day) && query(n.subject, n.sender, n.source));
      main.replaceChildren(section('Espaces clients', div('panel-body stack',
        text('Certains fournisseurs envoient uniquement un avis. Téléchargez la facture depuis votre espace client puis importez le PDF ici.'), portalLinks())),
        table('Avis reçus sans pièce jointe', rows, noticeRow, null, 'Aucun avis détecté sur cette période.'));
    } else if (tab === 'historique') {
      main.replaceChildren(table('Journal des opérations', data.events, eventRow, null, 'Aucune opération enregistrée.'));
    } else {
      main.replaceChildren(...settings());
    }
  }
  function docSummary(doc) {
    return div('summary', strong(fileLabel(doc)),
      text([doc.number, date(doc.day), names[doc.company] || 'Société à confirmer'].filter(Boolean).join(' · ')),
      div('', strong(amount(doc)), doc.vat != null ? '  ·  TVA ' + money(doc.vat, doc.currency) : ''),
      small(doc.filename + ' · ' + doc.source),
      doc.reason ? text(doc.reason) : null,
      div('line', pdf(doc), messageLink(doc.link)));
  }
  function details(doc) {
    const actions = group();
    if (doc.status === 'ready') {
      actions.append(button('Écarter', () => confirmAction('Écarter ce document ?',
        'Il restera consultable dans les factures écartées. Vous pourrez le rétablir.', 'Écarter',
        {action: 'ignore', doc: doc.id})));
      actions.append(button('Voir les dépenses', () => {
        modal.close();
        history.pushState(null, '', '#depenses');
        changeTab(true);
        $('company').value = doc.company || '';
        if (doc.cents) $('search').value = money(doc.cents, doc.currency).split(' ')[0];
        resetPage();
      }, 'primary'));
    } else if (doc.status === 'ignored') {
      actions.append(button('Rétablir', () => send({action: 'restore', doc: doc.id}), 'primary'));
    }
    openDialog('Détail du document', pill(doc.status, docLabels), docSummary(doc), actions);
  }
  function expense(tx) {
    const info = div('summary', strong(tx.label), text(names[tx.company]), strong(date(tx.day) + ' · ' + amount(tx)));
    const doc = docs.get(tx.match);
    if (tx.currency !== 'EUR' && ['review', 'missing'].includes(tx.status)) {
      openDialog('Dépense en devise étrangère', info, text('Associez le justificatif directement dans Qonto.'), link('Ouvrir Qonto', 'https://app.qonto.com/'));
      return;
    }
    if (!['review', 'missing'].includes(tx.status)) {
      const explain = {
        uncertain: 'La transmission reste incertaine. Contrôlez directement le justificatif sur Qonto avant toute nouvelle intervention.',
        pending: 'La demande a été transmise. La prochaine synchronisation vérifiera la présence du justificatif sur Qonto.',
        attached: 'Un justificatif est présent sur Qonto.',
        excluded: 'Qonto indique que cette dépense est dispensée de justificatif.'
      };
      openDialog('Détail de la dépense', info, pill(tx.status), text(explain[tx.status]),
        doc ? docSummary(doc) : null, link('Ouvrir Qonto', 'https://app.qonto.com/'));
      return;
    }
    const choices = data.docs.filter(d => d.status === 'ready' && (!d.company || d.company === tx.company) &&
      (!d.cents || d.cents === tx.cents) && (!d.currency || d.currency === tx.currency));
    if (!choices.length) {
      openDialog('Justificatif manquant', info, text('Aucun PDF disponible ne correspond à cette dépense. Vérifiez vos avis ou importez une facture, puis revenez sur la dépense.'),
        portalLinks(), group(button('Voir les avis', () => { modal.close(); location.hash = 'avis'; }),
          button('Importer un PDF', upload, 'primary')));
      return;
    }
    const select = el('select');
    select.append(new Option('Choisir un PDF…', ''));
    choices.sort((a, b) => Number(b.id === tx.match) - Number(a.id === tx.match)).forEach(d => {
      const label = [d.id === tx.match ? 'Suggestion' : '', fileLabel(d), d.number, date(d.day), amount(d)].filter(Boolean);
      select.append(new Option(label.join(' · '), d.id));
    });
    const preview = div('stack');
    const selectDoc = () => {
      const d = docs.get(select.value);
      preview.replaceChildren();
      if (!d) return;
      const verified = el('input');
      verified.type = 'checkbox';
      const error = text('Vérifiez les informations et cochez la case pour continuer.');
      error.hidden = true;
      error.setAttribute('role', 'alert');
      const action = button('Joindre à Qonto', () => {
        if (!verified.checked) { error.hidden = false; verified.focus(); return; }
        send({action: 'attach', tx: tx.id, doc: d.id});
      }, 'primary');
      preview.append(docSummary(d),
        el('label', 'check', verified, 'J’ai vérifié le PDF, le montant et la société. Je confirme le rattachement à cette dépense de ' + names[tx.company] + '.'),
        error, small('Cette action ajoute un justificatif à Qonto sans déclencher de paiement.'),
        group(cancel(), action));
    };
    select.onchange = selectDoc;
    if (choices.some(d => d.id === tx.match)) select.value = tx.match;
    selectDoc();
    openDialog('Vérifier le justificatif', info, field('Document à associer', select), preview);
  }
  function input(type = 'text') {
    const f = el('input');
    f.type = type;
    f.autocomplete = type === 'password' ? 'new-password' : 'off';
    f.autocapitalize = 'none';
    f.spellcheck = false;
    f.required = true;
    return f;
  }
  function upload() {
    const file = input('file');
    file.accept = 'application/pdf,.pdf';
    const submit = button('Importer', async () => {
      const chosen = file.files[0];
      if (!chosen || !chosen.size || chosen.size > 5 * 1024 * 1024 || !/\.pdf$/i.test(chosen.name)) {
        showError('Sélectionnez un fichier PDF de 5 Mo maximum.', 'failure');
        return;
      }
      submit.disabled = true;
      try {
        const reader = new FileReader();
        const base64 = await new Promise((resolve, reject) => {
          reader.onload = () => resolve(reader.result.split(',')[1]);
          reader.onerror = reject;
          reader.readAsDataURL(chosen);
        });
        if (modal.open && submit.isConnected) await send({action: 'upload', filename: chosen.name, pdf: base64});
      } catch {
        showError('Le navigateur n’a pas pu lire ce fichier.', 'failure');
      } finally {
        submit.disabled = false;
      }
    }, 'primary');
    openDialog('Importer une facture', text('Choisissez un PDF de 5 Mo maximum. Les documents déjà collectés sont écartés.'),
      field('Facture fournisseur', file), group(cancel(), submit));
  }
  function connect(item) {
    const mail = Boolean(item.address);
    const secret = input('password');
    const fields = [];
    let login, siren;
    if (mail) {
      fields.push(text('Le module utilise IMAP en lecture seule pour rechercher les factures dans les e-mails pertinents. Le mot de passe d’application est conservé sous forme chiffrée.'),
        link('Créer un mot de passe d’application Google', 'https://myaccount.google.com/apppasswords'),
        small('Choisissez la boîte ci-dessus dans Google. La validation en deux étapes doit être active et Google Workspace doit autoriser les mots de passe d’application.'),
        field('Mot de passe d’application Google (16 caractères)', secret));
    } else {
      login = input();
      siren = input();
      siren.inputMode = 'numeric';
      siren.pattern = '[0-9]{9}';
      siren.maxLength = 9;
      fields.push(text('Utilisez les identifiants API de cette organisation Qonto. Le SIREN permet de vérifier que la société est la bonne.'),
        link('Accéder à Qonto', 'https://app.qonto.com/'),
        field('SIREN de la société (9 chiffres)', siren), field('Identifiant API Qonto', login),
        field('Clé secrète API Qonto', secret));
    }
    const save = button('Vérifier et connecter', async () => {
      if (![login, siren, secret].filter(Boolean).every(f => f.reportValidity())) return;
      const password = secret.value;
      secret.value = '';
      save.textContent = 'Vérification…';
      await send(mail ? {action: 'gmail', address: item.address, password: password.replace(/\s/g, '')} :
        {action: 'qonto', company: item.code, login: login.value.trim(), siren: siren.value, secret: password.trim()});
      save.textContent = 'Vérifier et connecter';
    }, 'primary');
    openDialog(mail ? 'Connecter Gmail' : 'Connecter Qonto', strong(item.address || item.name), ...fields,
      small('Ne saisissez jamais votre mot de passe habituel.'), group(cancel(), save));
  }
  function connection(item) {
    const actions = group();
    if (item.bridge) {
      actions.append(small('Via Gestion Stagiaires'));
    } else {
      if (item.connected) {
        actions.append(button('Déconnecter', () => confirmAction('Déconnecter cet accès ?',
          'La synchronisation sera interrompue pour ' + (item.address || item.name) + '.',
          'Déconnecter', {action: 'disconnect', key: item.address || item.code}), 'plain danger'));
      }
      actions.append(button(item.connected ? 'Reconfigurer' : 'Connecter', () => connect(item)));
    }
    return div('connection', div('', strong(item.name || item.address), text(item.status ||
      (item.connected ? 'Accès configuré' : 'À connecter'))), actions);
  }
  function settings() {
    const auto = data.auto || data.waiting;
    const change = button(auto ? 'Désactiver' : 'Activer', () => {
      confirmAction(auto ? 'Désactiver l’association automatique ?' : 'Activer l’association automatique ?',
        auto ? 'La collecte quotidienne continuera. Vous devrez valider les rapprochements.' :
          'Les nouvelles factures reçues par e-mail dont le rapprochement est très fiable seront jointes automatiquement aux débits Qonto de la société concernée. Les cas ambigus resteront à vérifier. Aucun paiement ne sera déclenché.',
        auto ? 'Désactiver' : 'Activer', {action: 'auto', enabled: !auto});
    });
    return [
      section('Association automatique', div('panel-body', text(data.waiting ?
        'Le premier contrôle des 90 jours reste en lecture seule. Après connexion de Gmail et Qonto et un contrôle réussi, seules les nouvelles factures de fournisseurs vérifiés avec une correspondance unique seront transmises. Vous pouvez désactiver cette option dès maintenant.' : auto ?
        'Seules les nouvelles factures reçues par e-mail avec une correspondance très fiable sont transmises à Qonto. Les autres restent à vérifier.' :
        'La collecte reste active pour les sources connectées. Vérifiez les premières propositions avant d’activer l’envoi automatique.')),
        div('line', el('span', auto ? 'pill attached' : 'pill', data.waiting ? 'Après le premier contrôle' : auto ? 'Activée' : 'Désactivée'), change)),
      section('Boîtes Gmail', div('list', ...data.mailboxes.map(connection))),
      section('Comptes Qonto', div('list', ...data.companies.map(connection))),
      section('Portails fournisseurs', div('panel-body stack',
        text('Dans les intégrations de Qonto, vérifiez les connexions disponibles pour votre organisation. Google Ads nécessite un compte gestionnaire et une facturation mensuelle. La disponibilité de Meta dépend de votre compte.'),
        div('line links', link('Amazon Business dans Qonto', 'https://app.qonto.com/deeplinks?action=qonto-hub.hub-application&application_slug=amazon-business'),
          link('Aide Google Ads', 'https://support-fr.qonto.com/hc/fr/articles/36134042371473')),
        text('Pour les sites qui demandent une connexion, récupérez votre PDF et utilisez « Importer un PDF ».'),
        portalLinks()))
    ];
  }
  function resetPage() { page = 0; render(); }
  function changeTab(reset = false) {
    if (!data) return;
    const key = location.hash.slice(1);
    tab = tabs.includes(key) ? key : 'depenses';
    document.querySelectorAll('nav a').forEach(a => {
      if (a.hash === '#' + tab) {
        a.setAttribute('aria-current', 'page');
        if (a.parentElement.scrollWidth > a.parentElement.clientWidth) {
          a.parentElement.scrollLeft = a.offsetLeft - a.parentElement.offsetLeft - 14;
        }
      } else a.removeAttribute('aria-current');
    });
    $('filters').hidden = !['depenses', 'factures', 'avis'].includes(tab);
    $('company').hidden = $('status').hidden = tab === 'avis';
    $('metrics').hidden = tab !== 'depenses';
    const previous = reset ? '' : $('company').value;
    const companies = {'': 'Toutes les sociétés', ...names};
    if (tab === 'factures') companies.unknown = 'Société inconnue';
    options($('company'), companies);
    $('company').value = Object.hasOwn(companies, previous) ? previous : '';
    if (reset) $('period').value = '90';
    $('period').options[0].textContent = tab === 'factures' ? 'Tous les documents' : '90 derniers jours';
    options($('status'), {'': 'Tous les statuts', ...Object.fromEntries(
      (tab === 'depenses' ? ['missing', 'review', 'pending', 'uncertain', 'attached', 'excluded'] :
        ['ready', 'pending', 'uncertain', 'attached', 'ignored']).map(s => [s, (tab === 'depenses' ? labels : docLabels)[s]]))});
    $('search').value = '';
    resetPage();
  }
  window.addEventListener('hashchange', () => changeTab());
  ['period', 'company', 'status'].forEach(id => { $(id).onchange = resetPage; });
  $('search').oninput = resetPage;
  $('sync').onclick = () => send({action: 'sync'});
  $('import').onclick = upload;
  load();
})();
