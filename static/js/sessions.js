// The dashboard, links from individual cards and form redirects use the same fragments.
function showSessionView() {
  const sync = document.getElementById('synchronisations');
  const list = document.getElementById('session-list');
  const metrics = document.getElementById('selection-sessions');
  const params = new URLSearchParams(location.search);
  const filter = ['cnaps', 'prefecture'].find(key => params.has(key));
  const target = document.getElementById(location.hash.slice(1))
    || document.getElementById(location.hash.startsWith('#edof-') ? 'edof' : filter || '');
  const showSync = sync.contains(target);
  const selected = showSync ? sync : list;
  const revealTarget = (selected.hidden && selected.contains(target)) || (target === metrics && metrics.hidden);
  metrics.hidden = showSync;
  sync.hidden = !showSync;
  list.hidden = showSync;
  for (const link of document.querySelectorAll('.session-tabs a')) {
    if (link.getAttribute('aria-controls') === selected.id) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }
  // The browser could not scroll to the fragment while its view was hidden.
  if (revealTarget || (showSync && !location.hash)) target.scrollIntoView({block:'start'});
}
showSessionView();
window.addEventListener('hashchange', showSessionView);
window.addEventListener('pageshow', event => { if (event.persisted) showSessionView(); });

const creation = document.getElementById('sessionModal');
const form = creation.querySelector('form');
const fields = form.elements;

async function showTraineeCounts(grid) {
  try {
    const response = await fetch(grid.dataset.countsUrl);
    if (!response.ok) return;
    const {counts} = await response.json();
    for (const card of grid.querySelectorAll('[data-session-id]')) {
      const badge = card.querySelector('.session-kpi');
      const count = counts['platform-' + card.dataset.sessionId]
        ?? (badge.dataset.gestionId ? counts['gestion-' + badge.dataset.gestionId] : null);
      if (!Number.isInteger(count)) continue;
      const value = badge.querySelector('.session-kpi__value');
      value.textContent = count;
      value.removeAttribute('aria-label');
      badge.querySelector('.session-kpi__label').textContent = count === 1 ? 'Stagiaire' : 'Stagiaires';
      badge.title = 'Effectif inscrit dans Gestion Stagiaires';
    }
  } catch {
    // The unavailable marker stays visible if the enrolment service is offline.
  }
}

const sessionGrid = document.querySelector('[data-counts-url]');
if (sessionGrid) showTraineeCounts(sessionGrid);

function updateFields() {
  const dirigeant = fields.formation.value === 'DIRIGEANT';
  const afc = fields.formation.value === 'AFC_APS_SSIAP';
  document.getElementById('dirigeantLocationField').hidden = !dirigeant;
  document.getElementById('standardSessionDates').hidden = afc;
  document.getElementById('afcFields').hidden = !afc;
  for (const group of form.querySelectorAll('[data-catalogue-kinds]')) {
    const visible = group.dataset.catalogueKinds.split(' ').includes(fields.formation.value);
    group.hidden = !visible;
    for (const input of group.querySelectorAll('input,select')) input.disabled = !visible;
  }
  fields.dirigeant_location.required = dirigeant;
  fields.dirigeant_location.disabled = !dirigeant;
  fields.contractual_end_date.required = afc;
  fields.contractual_end_date.disabled = !afc;
  fields.interruptions.disabled = !afc;
  for (const field of [fields.date_fin, fields.date_exam]) {
    field.required = !afc;
    field.disabled = afc;
  }
}
fields.formation.addEventListener('change', updateFields);
document.getElementById('openModal').addEventListener('click', () => {
  updateFields();
  creation.showModal();
});

for (const dialog of document.querySelectorAll('dialog')) {
  dialog.querySelectorAll('.dismiss, .cancel').forEach(button => {
    button.addEventListener('click', () => dialog.close());
  });
  dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });
}

const rename = document.getElementById('renameModal');
const renameForm = document.getElementById('renameForm');
const nameInput = renameForm.elements.name;
const error = renameForm.querySelector('[role="alert"]');
let editing;
document.querySelectorAll('[data-rename-url]').forEach(button => {
  button.addEventListener('click', () => {
    editing = button;
    nameInput.value = button.closest('article').querySelector('.session-link').textContent;
    error.hidden = true;
    rename.showModal();
    nameInput.focus();
    nameInput.select();
  });
});
renameForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = editing;
  const submit = renameForm.querySelector('[type="submit"]');
  submit.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch(button.dataset.renameUrl, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:nameInput.value.trim()})
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || data.message || 'Le nom n’a pas pu être enregistré.');
    button.closest('article').querySelector('.session-link').textContent = data.name;
    button.setAttribute('aria-label', 'Renommer la session ' + data.name);
    if (editing === button) rename.close();
  } catch (failure) {
    error.textContent = failure instanceof SyntaxError ? 'La session de connexion a expiré. Rechargez la page.' : failure.message;
    error.hidden = false;
  } finally {
    submit.disabled = false;
  }
});
