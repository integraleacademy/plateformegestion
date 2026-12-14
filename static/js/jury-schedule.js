const planning = document.getElementById('planning');
const printButton = document.getElementById('print');
printButton.addEventListener('click', () => window.print());

if (planning.hasAttribute('data-shared')) {
  const invalid = 'Ce lien est incomplet ou désactivé. Demandez votre lien personnel à Intégrale Academy.';
  const dialog = document.getElementById('reply-dialog');
  const confirmButton = document.getElementById('confirm');
  const cancelButton = document.getElementById('cancel');
  let requestId = 0;
  let choice = null;
  let saving = false;

  function message(text) {
    const info = document.createElement('p');
    info.className = 'info';
    info.textContent = text;
    planning.replaceChildren(info);
    printButton.hidden = true;
  }

  function notice(text, warning) {
    const info = document.createElement('p');
    info.className = warning ? 'reply-notice warning' : 'reply-notice';
    info.setAttribute('role', 'status');
    info.textContent = text;
    info.tabIndex = -1;
    planning.querySelector('.welcome').after(info);
    info.focus();
    info.scrollIntoView({block: 'nearest'});
  }

  function cancel() {
    choice = null;
    dialog.close();
  }

  async function load(reply = null, warning = '') {
    const id = ++requestId;
    const token = location.hash.slice(1);
    if (!/^[\w-]{43}$/.test(token)) return message(invalid);
    if (reply && reply.token !== token) return load();
    const options = {
      method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error',
      headers: {'X-Jury-Planning': token}
    };
    if (reply) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify({exam: reply.exam, answer: reply.answer, confirmed: true});
    }
    planning.setAttribute('aria-busy', 'true');
    try {
      const result = await fetch(reply ? planning.dataset.replyUrl : location.pathname, options);
      const html = await result.text();
      if (id !== requestId || token !== location.hash.slice(1)) return;
      if (reply) dialog.close();
      if (result.status === 404) return message(invalid);
      if (reply && result.status === 409) {
        return load(null, 'Votre planning ou votre réponse a changé. Vérifiez les informations à jour avant de répondre.');
      }
      if (!result.ok) throw new Error();
      planning.innerHTML = html;
      printButton.hidden = false;
      if (warning) notice(warning, true);
      if (reply) {
        if (reply.answer === 'absent') {
          const declined = planning.querySelector('.declined');
          if (declined) declined.open = true;
        }
        const label = reply.answer === 'present' ? 'Présence confirmée' : 'Absence signalée';
        notice(label + ' pour l’examen ' + reply.label + ' du ' + reply.date.toLocaleLowerCase('fr-FR') + '.', false);
      }
    } catch {
      if (id !== requestId) return;
      message(reply ? 'Impossible de vérifier l’enregistrement de votre réponse. Rechargez la page pour consulter votre statut.'
        : 'Votre planning est momentanément indisponible. Rechargez la page dans quelques instants.');
    } finally {
      if (id === requestId) planning.removeAttribute('aria-busy');
    }
  }

  planning.addEventListener('click', event => {
    const button = event.target.closest('button[data-answer]');
    if (!button || saving || dialog.open || planning.hasAttribute('aria-busy')) return;
    const card = button.closest('li');
    const date = card.querySelector('time').textContent.trim().replace(/\s+/g, ' ');
    const label = card.querySelector('h3').textContent;
    const answer = button.dataset.answer;
    choice = {token: location.hash.slice(1), exam: button.closest('[data-exam]').dataset.exam, answer, date, label};
    document.getElementById('reply-title').textContent = answer === 'present' ? 'Confirmer ma présence ?' : 'Confirmer mon absence ?';
    document.getElementById('reply-exam').textContent = label;
    document.getElementById('reply-date').textContent = [date, ...Array.from(card.querySelectorAll('.exam p span'), el => el.textContent)].join(' · ');
    confirmButton.dataset.answer = answer;
    dialog.showModal();
  });
  cancelButton.addEventListener('click', cancel);
  dialog.addEventListener('cancel', event => {
    if (saving) event.preventDefault();
    else choice = null;
  });
  confirmButton.addEventListener('click', async () => {
    if (!choice || saving) return;
    const reply = choice;
    choice = null;
    saving = true;
    cancelButton.disabled = confirmButton.disabled = true;
    confirmButton.textContent = 'Enregistrement…';
    await load(reply);
    saving = false;
    cancelButton.disabled = confirmButton.disabled = false;
    confirmButton.textContent = 'Confirmer';
    if (dialog.open) dialog.close();
  });

  window.addEventListener('hashchange', () => {
    cancel();
    message('Chargement du planning…');
    load();
  });
  function refresh() {
    if (!saving && !dialog.open) load();
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  window.addEventListener('pageshow', event => { if (event.persisted) refresh(); });
  load();
}
