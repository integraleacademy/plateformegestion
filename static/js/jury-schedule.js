const planning = document.getElementById('planning');
const printButton = document.getElementById('print');
printButton.addEventListener('click', () => window.print());

if (planning.hasAttribute('data-shared')) {
  const invalid = 'Ce lien est incomplet ou désactivé. Demandez votre lien personnel à Intégrale Academy.';
  let requestId = 0;
  function message(text) {
    const info = document.createElement('p');
    info.className = 'info';
    info.textContent = text;
    planning.replaceChildren(info);
    printButton.hidden = true;
  }
  async function load() {
    const id = ++requestId;
    const token = location.hash.slice(1);
    if (!/^[\w-]{43}$/.test(token)) return message(invalid);
    try {
      const response = await fetch(location.pathname, {
        method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error',
        headers: {'X-Jury-Planning': token}
      });
      const html = await response.text();
      if (id !== requestId) return;
      if (response.status === 404) return message(invalid);
      if (!response.ok) throw new Error();
      planning.innerHTML = html;
      printButton.hidden = false;
    } catch {
      if (id === requestId) message('Votre planning est momentanément indisponible. Rechargez la page dans quelques instants.');
    }
  }
  window.addEventListener('hashchange', () => {
    message('Chargement du planning…');
    load();
  });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) load();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) load(); });
  load();
}
