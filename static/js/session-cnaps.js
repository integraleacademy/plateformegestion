(() => {
  // Watch only the local queue while work is pending. No portal calls.
  let timer;
  function bind() {
    clearTimeout(timer);
    const block = document.querySelector('.cn-manual');
    if (!block) return;
    const form = block.querySelector('form');
    const button = form.querySelector('button');
    form.addEventListener('submit', event => {
      if (button.disabled) {
        event.preventDefault();
        return;
      }
      button.disabled = true;
      block.querySelector('[role=status]').textContent = 'Transmission de la demande…';
    });
    if (!block.dataset.progress) return;
    block.querySelector('.cn-ref')?.addEventListener('click', event => {
      event.preventDefault();
      refreshPanel();
    });
    const check = async () => {
      if (!block.isConnected) return;
      if (!document.hidden) {
        try {
          const result = await fetch(block.dataset.progress, {cache:'no-store', redirect:'error'});
          if (result.ok) {
            const state = await result.json();
            if (state.phase !== block.dataset.phase || state.retryable) {
              await refreshPanel();
              return;
            }
          }
        } catch { /* Leave the manual refresh link available. */ }
      }
      timer = setTimeout(check, 15000);
    };
    timer = setTimeout(check, 5000);
  }

  async function refreshPanel() {
    try {
      const response = await fetch(location.href, {cache:'no-store', redirect:'error'});
      if (!response.ok) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const panel = page.getElementById('cnaps');
      if (!panel) throw new Error();
      // Keep other edits, the selected filters and open dialogs untouched.
      document.getElementById('cnaps').replaceWith(panel);
      for (const card of document.querySelectorAll('article[data-session-id]')) {
        const updated = page.querySelector('article[data-session-id="' + CSS.escape(card.dataset.sessionId) + '"] .cn-card');
        if (updated) card.querySelector('.cn-card')?.replaceWith(updated);
      }
      bind();
    } catch {
      const info = document.getElementById('cn-run-info');
      if (info) info.textContent = 'Actualisation interrompue. Rechargez la page pour vérifier le résultat.';
    }
  }
  window.addEventListener('pageshow', event => { if (event.persisted) refreshPanel(); });
  bind();
})();
