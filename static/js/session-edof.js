(() => {
  'use strict';
  const panel = document.querySelector('#edof');
  if (!panel) return;
  const dialog = document.querySelector('#ed-dialog');
  const head = panel.querySelector('#ed-head');
  const body = panel.querySelector('#ed-content');
  const feedback = panel.querySelector('#ed-feedback');
  const linkedRow = () => location.hash.startsWith('#edof-');
  let timer, loading = false, sending = false, expanded = location.hash === '#edof' || linkedRow(), history = false;
  let scrollToRow = linkedRow();
  let family = '', order = 'date', statusFilter = '';
  const templates = new Map();

  // A service restart may interrupt a read. Retry only the local status GET,
  // never a request to check or change the remote catalogue.
  function scheduleRead(delay) {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (dialog.open) scheduleRead(6000);
      else if (!document.hidden) refresh();
    }, delay);
  }

  function notice(msg) {
    const destination = dialog.open ? dialog.querySelector('[role=alert]') : feedback;
    destination.textContent = msg || '';
    destination.hidden = !msg;
  }

  // Only filter the EDOF table. The schedule, session cards and global
  // catalogue actions always keep their original scope.
  function applySelection() {
    const summaries = Array.from(body.querySelectorAll('template[data-ed-head]'));
    if (!summaries.length) return;
    const summary = summaries.find(t => t.dataset.edHead === family) || summaries[0];
    family = summary.dataset.edHead;
    head.replaceChildren(summary.content.cloneNode(true));
    for (const button of body.querySelectorAll('[data-ed-course]')) {
      button.setAttribute('aria-pressed', String(button.dataset.edCourse === family));
    }
    const sort = body.querySelector('[data-ed-sort]');
    if (sort) sort.value = order;
    const filter = body.querySelector('[data-ed-status]');
    if (filter) filter.value = statusFilter;
    let visible = 0;
    for (const group of body.querySelectorAll('tbody[data-ed-period]')) {
      const rows = Array.from(group.querySelectorAll('[data-ed-family]'));
      rows.sort((a, b) => {
        const byFamily = order === 'formation' && a.dataset.edFamily.localeCompare(b.dataset.edFamily, 'fr');
        return byFamily || Number(a.dataset.edIndex) - Number(b.dataset.edIndex);
      });
      let total = 0;
      for (const row of rows) {
        const matches = statusFilter === 'issues'
          ? !['ok','excluded'].includes(row.dataset.edTone)
          : !statusFilter || row.dataset.edRegistration === statusFilter ||
              (row.dataset.edFlags || '').split(' ').includes(statusFilter);
        row.hidden = !matches || (!!family && row.dataset.edFamily !== family);
        if (!row.hidden) total++;
      }
      group.append(...rows);
      visible += total;
      group.hidden = !total;
      if (!group.hasAttribute('data-ed-excluded')) {
        group.querySelector('.ed-period th').textContent = group.dataset.edPeriod + ' · ' + total + ' parcours';
      }
    }
    const empty = body.querySelector('[data-ed-no-match]');
    if (empty) empty.hidden = visible > 0;
  }

  function showDetails() {
    const detail = body.querySelector('#ed-detail');
    if (!detail) return;
    detail.hidden = !expanded;
    // Reveal a direct link even if a different formation was selected.
    const row = linkedRow() && document.getElementById(location.hash.slice(1));
    if (scrollToRow && row && detail.contains(row) && row.hidden) {
      family = '';
      statusFilter = '';
      applySelection();
    }
    const toggle = head.querySelector('[data-ed-toggle]');
    if (toggle) {
      toggle.setAttribute('aria-expanded', String(expanded));
      toggle.textContent = expanded ? 'Réduire ↑' : 'Voir le détail ↓';
    }
    // The target may arrive after the browser has resolved the URL fragment.
    detail.querySelector('.ed-selected')?.classList.remove('ed-selected');
    if (row && detail.contains(row)) {
      row.classList.add('ed-selected');
      if (scrollToRow) row.scrollIntoView({block:'start'});
    }
    scrollToRow = false;
    body.querySelector('#ed-history').hidden = !history;
    body.querySelector('[data-ed-history]')?.setAttribute('aria-expanded', String(history));
  }

  window.addEventListener('hashchange', () => {
    scrollToRow = linkedRow();
    if (scrollToRow || location.hash === '#edof') expanded = true;
    showDetails();
  });

  function display(result) {
    // All markup is rendered and escaped by the same-origin Jinja template.
    const active = document.activeElement;
    body.innerHTML = result.html;
    applySelection();
    templates.clear();
    for (const template of body.querySelectorAll('[data-ed-modal]')) {
      templates.set(template.dataset.edModal, template);
    }
    const cards = new Map(Array.from(body.querySelectorAll('[data-ed-source]'), t => [t.dataset.edSource,t]));
    for (const card of document.querySelectorAll('[data-ed-card]')) {
      const template = cards.get(card.dataset.edCard);
      card.hidden = !template;
      card.replaceChildren(template ? template.content.cloneNode(true) : '');
    }
    showDetails();
    if (active.hasAttribute('data-ed-course')) {
      Array.from(body.querySelectorAll('[data-ed-course]')).find(b => b.dataset.edCourse === active.dataset.edCourse)?.focus({preventScroll:true});
    } else if (active.hasAttribute('data-ed-sort')) {
      body.querySelector('[data-ed-sort]')?.focus({preventScroll:true});
    } else if (active.hasAttribute('data-ed-status')) {
      body.querySelector('[data-ed-status]')?.focus({preventScroll:true});
    }
    scheduleRead(result.busy ? 6000 : 60000);
  }

  async function fetchResult(options) {
    const response = await fetch(panel.dataset.url, {credentials:'same-origin',cache:'no-store',...options});
    if (response.redirected || response.status === 401 || response.status === 403) {
      const error = new Error('Connexion expirée. Recharge la page pour te reconnecter.');
      error.accessLost = true;
      throw error;
    }
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw new Error('Suivi EDOF indisponible. Recharge la page pour réessayer.');
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.message || 'Contrôle EDOF indisponible.');
    return result;
  }

  function preserveLastRead() {
    const banner = body.querySelector('[data-ed-last]');
    if (!banner) return false;
    banner.hidden = false;
    banner.querySelector('[data-ed-reason]').textContent =
      'Connexion à la plateforme interrompue. Nouvelle tentative automatique dans 30 secondes.';
    // Keep filters, history and navigation, but discard all action dialogs.
    templates.clear();
    if (dialog.open) dialog.close();
    for (const control of body.querySelectorAll('[data-ed-check], [data-ed-manage]')) {
      control.disabled = true;
    }
    const connection = body.querySelector('.ed-connection');
    if (connection) {
      connection.classList.remove('is-live');
      connection.textContent = 'Connexion en attente';
    }
    const note = body.querySelector('.cn-manual [role=status]');
    if (note) note.textContent = 'Les modifications sont suspendues jusqu’au prochain contrôle.';
    for (const badge of document.querySelectorAll('[data-ed-card] [data-ed-show]')) {
      if (!badge.hasAttribute('data-ed-disconnected')) {
        badge.setAttribute('data-ed-disconnected', '');
        badge.classList.replace('cn-ok', 'cn-warn');
        if (!badge.textContent.includes(banner.dataset.edLast.slice(0, 10))) {
          badge.textContent += ' · ' + banner.dataset.edLast.slice(0, 10);
        }
      }
    }
    return true;
  }

  async function refresh() {
    if (loading || sending) return;
    clearTimeout(timer);
    loading = true;
    try {
      display(await fetchResult());
      feedback.hidden = true;
    } catch (error) {
      if (!error.accessLost && preserveLastRead()) {
        feedback.hidden = true;
        scheduleRead(30000);
        return;
      }
      if (dialog.open) dialog.close();
      notice(error.message);
      templates.clear();
      body.replaceChildren();
      head.innerHTML = '<button type="button" class="cn-toggle" data-ed-reload>Réessayer</button>';
      for (const card of document.querySelectorAll('[data-ed-card]')) {
        card.innerHTML = '<a class="cn-badge cn-muted" href="#edof">EDOF INDISPONIBLE</a>';
        card.hidden = false;
      }
      scheduleRead(30000);
    } finally {
      loading = false;
    }
  }

  async function send(fields, submit) {
    if (sending) return;
    if (loading) {
      notice('Actualisation en cours. Réessaie dans un instant.');
      return;
    }
    sending = true;
    clearTimeout(timer);
    fields.set('csrf',panel.dataset.csrf);
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = 'Transmission…';
    notice('');
    let result;
    try {
      result = await fetchResult({method:'POST',body:fields});
      if (dialog.open) dialog.close();
    } catch (error) {
      notice(error.message || 'La demande reste à vérifier dans l’historique.');
      scheduleRead(30000);
      if (['create','delete','update','open','close'].includes(fields.get('operation'))) {
        submit.textContent = 'Vérifier avant un nouvel envoi';
        if (dialog.open) dialog.querySelector('.ed-recheck')?.removeAttribute('hidden');
        return;
      }
    } finally {
      sending = false;
      if (submit.textContent === 'Transmission…') {
        submit.disabled = false;
        submit.textContent = original;
      }
    }
    if (result) {
      await refresh();
      if (['policy','exclude','include'].includes(fields.get('operation')) && feedback.hidden) notice(result.message);
      if (['link','unlink'].includes(fields.get('operation'))) {
        const template = templates.get(fields.get('slot'));
        if (template) {
          dialog.replaceChildren(template.content.cloneNode(true));
          dialog.showModal();
        }
      } else if (!submit.hasAttribute('data-ed-slot')) {
        panel.scrollIntoView({block:'nearest'});
      }
    }
  }

  body.addEventListener('change', event => {
    if (event.target.matches('[data-ed-sort]')) order = event.target.value;
    else if (event.target.matches('[data-ed-status]')) statusFilter = event.target.value;
    else return;
    expanded = true;
    applySelection();
    showDetails();
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || sending) return;
    if (button.hasAttribute('data-ed-course')) {
      family = button.dataset.edCourse;
      expanded = true;
      applySelection();
      showDetails();
    }
    if (button.hasAttribute('data-ed-reload')) refresh();
    if (button.hasAttribute('data-ed-toggle')) { expanded = !expanded; showDetails(); }
    if (button.hasAttribute('data-ed-history')) { history = !history; showDetails(); }
    if (button.hasAttribute('data-ed-check')) {
      const fields = new FormData();
      fields.set('operation','check');
      send(fields, button);
    }
    if (button.hasAttribute('data-ed-manage')) {
      const template = templates.get(button.dataset.edManage);
      if (!template) return;
      dialog.replaceChildren(template.content.cloneNode(true));
      dialog.showModal();
      const action = button.dataset.edDirect;
      if (action === 'link') {
        const details = dialog.querySelector('.ed-link');
        if (details) {
          details.open = true;
          details.querySelector('select')?.focus();
        }
      } else if (action) {
        dialog.querySelector(`[data-ed-choose="${action}"]`)?.click();
      }
    }
    if (button.hasAttribute('data-ed-dismiss')) dialog.close();
    if (button.hasAttribute('data-ed-choose') || button.hasAttribute('data-ed-back')) {
      const selected = button.dataset.edChoose;
      dialog.querySelector('[data-ed-choices]').hidden = !!selected;
      for (const option of dialog.querySelectorAll('.ed-link,.ed-recheck')) option.hidden = !!selected;
      for (const form of dialog.querySelectorAll('[data-ed-confirm]')) {
        form.hidden = form.dataset.edConfirm !== selected;
        if (form.hidden) form.reset();
        else form.querySelector('input:not([type=hidden])')?.focus();
      }
      notice('');
    }
    if (button.hasAttribute('data-ed-end')) button.form.elements.end.value = button.dataset.edEnd;
  });
  dialog.addEventListener('submit', event => {
    event.preventDefault();
    send(new FormData(event.target), event.submitter || event.target.querySelector('[type=submit]'));
  });
  dialog.addEventListener('close', () => { if (!dialog.open) dialog.replaceChildren(); });
  dialog.addEventListener('cancel', event => { if (sending) event.preventDefault(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !dialog.open) refresh(); });
  refresh();
})();
