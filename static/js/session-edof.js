(() => {
  'use strict';
  const panel = document.querySelector('#edof');
  if (!panel) return;
  const dialog = document.querySelector('#ed-dialog');
  const head = panel.querySelector('#ed-head');
  const body = panel.querySelector('#ed-content');
  const feedback = panel.querySelector('#ed-feedback');
  let timer, loading = false, sending = false, expanded = location.hash === '#edof', filter = 'all', history = false;
  const planningFamily = new URLSearchParams(location.search).get('formation');
  let family = expanded && planningFamily ? planningFamily : 'all';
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

  function notice(msg, source) {
    const destination = dialog.open ? dialog.querySelector('[role=alert]')
      : source?.closest('.ed-card')?.querySelector('[role=status]') || feedback;
    destination.textContent = msg || '';
    destination.hidden = !msg;
  }

  function showFilters() {
    const detail = body.querySelector('#ed-detail');
    if (!detail) return;
    detail.hidden = !expanded;
    const families = Array.from(body.querySelectorAll('[data-ed-family]'));
    if (!families.some(b => b.dataset.edFamily === family && !b.disabled)) family = 'all';
    if (filter === 'ok' && !head.querySelector('[data-ed-filter="ok"]')) filter = 'all';
    const familyLabel = panel.querySelector('[data-ed-family-label]');
    if (familyLabel) familyLabel.textContent = families.find(b => b.dataset.edFamily === family)?.dataset.edLabel || 'Toutes formations';
    for (const button of families) {
      button.setAttribute('aria-pressed', String(button.dataset.edFamily === family));
    }
    const rows = Array.from(detail.querySelectorAll('[data-ed-tone]'));
    const selected = rows.filter(r => family === 'all' || r.dataset.edCourse === family);
    const ok = selected.filter(r => r.dataset.edTone === 'ok').length;
    const excluded = selected.filter(r => r.dataset.edTone === 'excluded').length;
    if (filter === 'excluded' && !excluded) filter = 'all';
    const gaps = selected.filter(r => r.hasAttribute('data-ed-gap')).length;
    const labels = {
      all:[selected.length,' parcours'],
      ok:[ok,ok === 1 ? ' conforme' : ' conformes'],
      excluded:[excluded,' hors contrôle'],
      todo:[selected.length-ok-excluded, ' à vérifier' + (gaps ? ` dont ${gaps} écart${gaps > 1 ? 's' : ''} de dates` : '')]
    };
    const toggle = head.querySelector('[data-ed-filter="toggle"]');
    if (toggle) {
      toggle.setAttribute('aria-expanded', String(expanded));
      toggle.textContent = expanded ? 'Réduire ↑' : 'Voir le détail ↓';
      for (const button of head.querySelectorAll('.cn-filter,.ed-paused')) {
        const [count, text] = labels[button.dataset.edFilter];
        button.hidden = button.dataset.edFilter === 'excluded' && !count;
        const number = document.createElement('strong');
        number.textContent = count;
        button.replaceChildren(number,text);
        if (expanded && button.dataset.edFilter === filter) button.setAttribute('aria-current','true');
        else button.removeAttribute('aria-current');
      }
    }
    for (const row of rows) {
      const tone = row.dataset.edTone;
      const bucket = ['ok','excluded'].includes(tone) ? tone : 'todo';
      row.hidden = (family !== 'all' && row.dataset.edCourse !== family) ||
        (filter !== 'all' && filter !== bucket);
    }
    detail.querySelector('[data-ed-empty]').hidden = !!detail.querySelector('[data-ed-tone]:not([hidden])');
    body.querySelector('#ed-history').hidden = !history;
    body.querySelector('[data-ed-history]')?.setAttribute('aria-expanded', String(history));
  }

  function display(result) {
    // All markup is rendered and escaped by the same-origin Jinja template.
    body.innerHTML = result.html;
    head.replaceChildren(body.querySelector('[data-ed-head]').content.cloneNode(true));
    templates.clear();
    for (const template of body.querySelectorAll('[data-ed-modal]')) {
      templates.set(template.dataset.edModal, template);
    }
    const cards = new Map(Array.from(body.querySelectorAll('[data-ed-source]'), t => [t.dataset.edSource,t]));
    for (const card of document.querySelectorAll('[data-ed-card]')) {
      const template = cards.get(card.dataset.edCard);
      card.hidden = !template;
      if (template) card.replaceChildren(template.content.cloneNode(true));
    }
    showFilters();
    scheduleRead(result.busy ? 6000 : 60000);
  }

  async function fetchResult(options) {
    const response = await fetch(panel.dataset.url, {credentials:'same-origin',cache:'no-store',...options});
    if (response.redirected) throw new Error('Connexion expirée. Recharge la page pour te reconnecter.');
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw new Error('Suivi EDOF indisponible. Recharge la page pour réessayer.');
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.message || 'Contrôle EDOF indisponible.');
    return result;
  }

  async function refresh() {
    if (loading || sending) return;
    clearTimeout(timer);
    loading = true;
    try {
      display(await fetchResult());
      feedback.hidden = true;
    } catch (error) {
      notice(error.message);
      templates.clear();
      body.replaceChildren();
      head.innerHTML = '<button type="button" class="cn-toggle" data-ed-reload>Réessayer</button>';
      for (const card of document.querySelectorAll('[data-ed-card]')) card.hidden = true;
      scheduleRead(30000);
    } finally {
      loading = false;
    }
  }

  async function send(fields, submit) {
    if (sending) return;
    if (loading) {
      notice('Actualisation en cours. Réessaie dans un instant.', submit);
      return;
    }
    sending = true;
    clearTimeout(timer);
    fields.set('csrf',panel.dataset.csrf);
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = 'Transmission…';
    notice('', submit);
    let result;
    try {
      result = await fetchResult({method:'POST',body:fields});
      if (dialog.open) dialog.close();
    } catch (error) {
      notice(error.message || 'La demande reste à vérifier dans l’historique.', submit);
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

  document.addEventListener('click', event => {
    const source = event.target.closest('[data-ed-show]');
    if (source) {
      family = source.dataset.edShow;
      filter = 'all';
      expanded = true;
      showFilters();
    }
    const button = event.target.closest('button');
    if (!button || sending) return;
    if (button.hasAttribute('data-ed-reload')) refresh();
    if (button.hasAttribute('data-ed-family')) {
      family = button.dataset.edFamily;
      filter = 'all';
      expanded = true;
      showFilters();
    }
    if (button.hasAttribute('data-ed-filter')) {
      const selected = button.dataset.edFilter;
      if (selected === 'toggle') expanded = !expanded;
      else { expanded = true; filter = selected; }
      showFilters();
    }
    if (button.hasAttribute('data-ed-history')) { history = !history; showFilters(); }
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
