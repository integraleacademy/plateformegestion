const directory = document.querySelector('.directory-list');
const rows = [...directory.querySelectorAll('[data-person]')];
const search = document.querySelector('#search');
const scheduled = document.querySelector('#scheduled');
const dialog = document.querySelector('#revoke');
const normalize = text => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

function filter() {
  const words = normalize(search.value).trim().split(/\s+/);
  let count = 0;
  for (const row of rows) {
    const identity = normalize(row.querySelector('.person div').textContent);
    row.hidden = (scheduled.checked && row.dataset.scheduled === '0') ||
      !words.every(word => identity.includes(word));
    if (!row.hidden) count++;
  }
  document.querySelector('#results').textContent = count + (count > 1 ? ' jurés' : ' juré');
  document.querySelector('#no-results').hidden = count !== 0;
}
search.addEventListener('input', filter);
scheduled.addEventListener('change', filter);
window.addEventListener('pageshow', filter);

async function updateLink(row, action) {
  const body = new URLSearchParams({csrf: directory.dataset.csrf, action, version: row.dataset.version});
  const response = await fetch(row.dataset.url, {method: 'POST', body, redirect: 'error'});
  if (!response.ok) throw new Error('Lien indisponible');
  const data = await response.json();
  row.dataset.version = data.version || '';
  row.querySelector('[data-revoke]').hidden = !data.version;
  if (data.path) return new URL(data.path, location.origin).href;
}

async function change(row, action) {
  const feedback = row.querySelector('.feedback');
  const manual = row.querySelector('.manual');
  const buttons = directory.querySelectorAll('button');
  // Keep the clipboard confirmation and manual fallback on one juror only.
  directory.querySelectorAll('.feedback').forEach(item => item.textContent = '');
  directory.querySelectorAll('.manual').forEach(input => {
    input.hidden = true;
    input.value = '';
  });
  buttons.forEach(button => button.disabled = true);
  feedback.classList.remove('form-error');
  feedback.textContent = 'Un instant…';
  try {
    const pending = updateLink(row, action);
    if (action === 'revoke') {
      await pending;
      feedback.textContent = 'Lien désactivé. Un nouveau lien sera créé à la prochaine copie ou au prochain e-mail.';
      return;
    }
    try {
      if (navigator.clipboard?.write && window.ClipboardItem) {
        // Safari requires starting the write during the original click.
        const text = pending.then(url => new Blob([url], {type: 'text/plain'}));
        await navigator.clipboard.write([new ClipboardItem({'text/plain': text})]);
      } else {
        await navigator.clipboard.writeText(await pending);
      }
      feedback.textContent = 'Lien copié pour ' + row.querySelector('h2').textContent + '.';
    } catch {
      manual.value = await pending;
      manual.hidden = false;
      manual.focus();
      manual.select();
      feedback.textContent = 'Copiez le lien sélectionné ci-dessous.';
    }
  } catch {
    feedback.classList.add('form-error');
    feedback.textContent = 'Action impossible. Rechargez la page et réessayez.';
  } finally {
    buttons.forEach(button => button.disabled = false);
    if (action === 'revoke') row.querySelector('[data-copy]').focus();
  }
}

directory.addEventListener('click', event => {
  const row = event.target.closest('[data-person]');
  if (!row) return;
  if (event.target.closest('[data-copy]')) change(row, 'copy');
  if (event.target.closest('[data-revoke]')) {
    dialog.querySelector('h2 span').textContent = row.querySelector('h2').textContent;
    dialog.returnValue = '';
    dialog.onclose = () => {
      if (dialog.returnValue === 'confirm') change(row, 'revoke');
    };
    dialog.showModal();
  }
  if (event.target.matches('.manual')) event.target.select();
});
