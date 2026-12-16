(() => {
  const form = document.getElementById('sd-generate');
  const status = document.getElementById('sd-state');
  if (!form || !status) return;
  const { juror, position, role, sign, checked_plan: manual } = form.elements;
  const configured = !sign.disabled;
  const original = position.defaultValue;
  function refresh() {
    const member = role.value === 'member';
    const match = member && juror.value.trim() === juror.defaultValue && position.value.trim() === original;
    sign.disabled = !configured || !match;
    if (sign.disabled) sign.checked = false;
    status.dataset.ready = sign.checked ? 'yes' : 'no';
    status.textContent = sign.checked ? 'Signatures incluses' : 'À signer sur papier';
    if (manual) manual.required = sign.checked;
    juror.required = !member;
    document.getElementById('sd-engagement-label').textContent =
      (juror.value.trim() || 'Signataire à renseigner') + ' · ' + role.selectedOptions[0].textContent;
    document.getElementById('sd-courrier-label').textContent =
      form.elements.recipient.value.split('\n')[0] + ' · Courrier signé et tamponné par le centre';
  }
  function changePerson() {
    const same = juror.value.trim() === juror.defaultValue && role.value === 'member';
    if (!same && position.value === original) position.value = '';
    if (same && !position.value) position.value = original;
    refresh();
  }
  juror.addEventListener('input', changePerson);
  role.addEventListener('change', changePerson);
  form.addEventListener('input', refresh);
  form.addEventListener('invalid', event => {
    const container = event.target.closest('details');
    if (container) container.open = true;
  }, true);
  window.addEventListener('pageshow', refresh);
})();
