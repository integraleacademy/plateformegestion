(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const all = (root, selector) => Array.from(root.querySelectorAll(selector));
  const toast = message => {
    const box = byId('toast');
    box.textContent = message;
    box.hidden = false;
    window.setTimeout(() => { box.hidden = true; }, 3500);
  };

  all(document, '[data-toggle]').forEach(button => button.addEventListener('click', () => {
    const target = byId(button.dataset.toggle);
    target.hidden = !target.hidden;
    button.setAttribute('aria-expanded', String(!target.hidden));
    if (!target.hidden) target.querySelector('input:not([type=hidden]),select')?.focus();
  }));

  document.addEventListener('submit', event => {
    const message = event.submitter?.dataset.confirm || event.target.dataset.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
    if (event.target.id === 'invitation' && !event.defaultPrevented) {
      event.target.querySelector('button').disabled = true;
    }
  });
  const sessionChoice = byId('session-choice');
  if (sessionChoice) {
    const toggleDates = () => {
      byId('manual-dates').hidden = !!sessionChoice.value;
      all(byId('manual-dates'), 'input').forEach(input => {
        input.disabled = !!sessionChoice.value;
        input.required = !sessionChoice.value;
      });
    };
    sessionChoice.addEventListener('change', toggleDates);
    toggleDates();
  }
  byId('space-choice')?.addEventListener('change', event => window.location.assign(event.target.value));
  byId('copy')?.addEventListener('click', async () => {
    const link = byId('public-link');
    try {
      await navigator.clipboard.writeText(link.value);
      toast('Lien de dépôt copié');
    } catch {
      link.focus();
      link.select();
      toast('Lien sélectionné. Utilisez la commande Copier.');
    }
  });

  if (byId('filter-name')) {
    const rows = all(document, '.claim-row');
    const key = text => text.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f\s.-]/g, '');
    const filter = () => {
      const query = key(byId('filter-name').value);
      const status = byId('filter-status').value;
      rows.forEach(row => {
        row.hidden = !key(row.textContent).includes(query) || (!!status && row.dataset.state !== status);
      });
      byId('no-results').hidden = rows.some(row => !row.hidden);
    };
    byId('filter-name').addEventListener('input', filter);
    byId('filter-status').addEventListener('change', filter);
  }

  const form = byId('claim');
  if (!form) return;
  const list = byId('trips');
  const period = byId('period');
  const trips = () => all(list, '.trip');
  // Keep the files on the trip itself so adding another photo, editing an amount
  // or removing a preceding trip never drops or mixes up supporting documents.
  const receipts = new WeakMap();
  function bindReceipts(card) {
    const box = card.querySelector('[data-receipts]');
    const limit = Number(box.dataset.limit);
    const chosen = [];
    receipts.set(card, chosen);
    const error = box.querySelector('.proof-error');
    const picker = box.querySelector('[data-picker=files]');
    const files = box.querySelector('.proof-list');
    const render = () => {
      files.replaceChildren();
      box.querySelector('[data-count]').textContent = chosen.length + ' / ' + limit;
      box.querySelector('.actions').hidden = chosen.length >= limit;
      chosen.forEach((file, i) => {
        const row = document.createElement('li');
        const filename = document.createElement('span');
        filename.textContent = (i+1) + '. ' + file.name;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'quiet';
        remove.textContent = 'Retirer';
        remove.setAttribute('aria-label', 'Retirer le justificatif ' + (i+1) + ' · ' + file.name);
        remove.addEventListener('click', () => {
          chosen.splice(i,1);
          error.hidden = true;
          render();
          picker.focus();
        });
        row.append(filename,remove);
        files.append(row);
      });
      calculate();
    };
    for (const input of all(box, '[data-picker]')) {
      input.addEventListener('change', () => {
        const added = Array.from(input.files);
        input.value = '';
        error.hidden = true;
        if (chosen.length + added.length > limit) {
          error.textContent = 'Sélectionnez au maximum ' + (limit - chosen.length) + ' pièce(s) supplémentaire(s).';
          error.hidden = false;
          return;
        }
        chosen.push(...added);
        render();
      });
    }
  }
  const formatMoney = new Intl.NumberFormat('fr-FR', {style:'currency',currency:'EUR'});
  const euros = n => formatMoney.format(n / 100);
  const km = n => (n / 10).toLocaleString('fr-FR') + ' km';
  const compact = str => str.replace(/\s+/g,'').replace(',','.');
  function number(input, precision) {
    const value = compact(input.value);
    const valid = precision === 1 ? /^\d{1,7}([.]\d)?$/ : /^\d{1,3}([.]\d{1,2})?$/;
    input.setCustomValidity(!value || valid.test(value) ? '' : (precision === 1
      ? 'Indiquez le kilométrage avec une décimale au maximum.' : 'Montant attendu entre 0 et 999,99 €.'));
    if (!valid.test(value)) return 0;
    const [left, right = ''] = value.split('.');
    return Number(left + right.padEnd(precision,'0'));
  }

  function calculate() {
    const items = trips();
    const option = period?.selectedOptions[0];
    const rate = Number(period ? option?.dataset.rate || 0 : form.dataset.rate);
    if (period) {
      byId('claim-fields').hidden = !rate;
      byId('rate').textContent = (rate/100).toFixed(2).replace('.', ',');
    }
    let distance = 0, allowance = 0, toll = 0, parking = 0;
    items.forEach((card, i) => {
      card.querySelector('[data-number]').textContent = i + 1;
      card.querySelector('.remove').hidden = items.length === 1;
      const field = name => card.querySelector('[data-field="' + name + '"]');
      if (period && rate) {
        field('day').min = option.dataset.start;
        field('day').max = option.dataset.end;
      }
      const first = number(field('departing'),1);
      const last = number(field('returning'),1);
      const diff = last - first;
      if (field('returning').value && field('departing').value && (diff <= 0 || diff > 20000)) {
        field('returning').setCustomValidity('Vérifiez les deux compteurs. Distance attendue entre 0,1 et 2 000 km.');
      }
      const length = diff > 0 && diff <= 20000 && field('departing').value.trim() ? diff : 0;
      const reimbursement = Math.floor((length * rate + 5) / 10);
      const t = number(field('toll'),2);
      const p = number(field('parking'),2);
      const tickets = card.querySelector('[data-receipts]');
      const missing = t+p > 0 && !receipts.get(card).length;
      tickets.querySelector('[data-needed]').hidden = !missing;
      const picker = tickets.querySelector('[data-picker=files]');
      picker.setAttribute('aria-required', String(missing));
      picker.setCustomValidity(missing ? 'Joignez un justificatif pour les frais de ce trajet.' : '');
      card.querySelector('[data-length]').textContent = km(length);
      card.querySelector('[data-subtotal]').textContent = euros(reimbursement + t + p);
      distance += length;
      allowance += reimbursement;
      toll += t;
      parking += p;
    });
    byId('distance').textContent = km(distance);
    byId('allowance').textContent = euros(allowance);
    byId('toll').textContent = euros(toll);
    byId('parking').textContent = euros(parking);
    byId('total').textContent = euros(allowance + toll + parking);
    byId('add').hidden = items.length >= Number(form.dataset.max);
    const rib = form.elements.rib;
    rib.disabled = byId('on-file').checked;
    byId('rib-label').hidden = rib.disabled;
    rib.required = !rib.disabled;
  }
  function addTrip() {
    const block = byId('trip-template').content.cloneNode(true);
    list.append(block);
    const card = list.lastElementChild;
    bindReceipts(card);
    card.querySelector('.remove').addEventListener('click', () => {
      if ((receipts.get(card).length || all(card,'input').some(input => input.value)) && !window.confirm('Retirer ce trajet et ses justificatifs ?')) return;
      card.remove();
      calculate();
    });
    calculate();
    if (trips().length > 1) card.querySelector('input').focus();
  }
  byId('add').addEventListener('click',addTrip);
  form.addEventListener('input',calculate);
  form.addEventListener('change',calculate);
  addTrip();

  // Downsize phone images on device before uploading. Keep original PDFs.
  async function prepare(file) {
    if (!file.type.startsWith('image/') || (file.size < 850000 && !/heic|heif/i.test(file.type))) return file;
    if (file.size > 32*1024*1024) throw Error('Cette photo est trop volumineuse. Sélectionnez une image plus petite.');
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const scale = Math.min(1, 2000 / Math.max(img.naturalWidth,img.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(img.naturalWidth * scale);
      canvas.height = Math.round(img.naturalHeight * scale);
      const context = canvas.getContext('2d');
      context.fillStyle = '#fff';
      context.fillRect(0,0,canvas.width,canvas.height);
      context.drawImage(img, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.88));
      return blob || file;
    } catch {
      return file;
    } finally { URL.revokeObjectURL(url); }
  }
  let busy = false;
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    calculate();
    if (!form.reportValidity()) return;
    busy = true;
    const error = byId('error');
    const progress = byId('progress');
    const send = byId('submit-claim');
    error.hidden = true;
    progress.hidden = false;
    progress.textContent = 'Préparation des justificatifs…';
    send.disabled = true;
    const data = new FormData(form);
    const uploads = [];
    data.delete('rib');
    if (!form.elements.rib.disabled) uploads.push(['rib',form.elements.rib.files[0]]);
    const rows = trips().map((card,i) => {
      const row = {};
      all(card,'[data-field]').forEach(input => {
        row[input.dataset.field] = input.inputMode === 'decimal' ? compact(input.value) : input.value.trim();
      });
      for (const f of receipts.get(card)) uploads.push(['receipt_' + (i+1),f]);
      return row;
    });
    data.set('trips',JSON.stringify(rows));
    form.inert = true;
    try {
      let size = 0;
      for (const [field,upload] of uploads) {
        const part = await prepare(upload);
        size += part.size;
        if (part.size > 8*1024*1024) throw Error('Une pièce dépasse 8 Mo. Réduisez-la puis réessayez.');
        if (size > 32*1024*1024 - 65536) throw Error('Plus de 32 Mo de pièces. Déposez les trajets séparément.');
        data.append(field,part,'piece' + (part.type==='application/pdf' ? '.pdf' : '.jpg'));
      }
      progress.textContent = 'Envoi de la fiche…';
      const response = await fetch(form.action,{method:'POST',body:data,headers:{'X-Fees-CSRF':data.get('csrf')}});
      const ref = response.headers.get('X-Reference');
      if (!response.ok || !ref || !response.headers.get('Content-Type')?.startsWith('application/pdf')) {
        const failure = await response.json().catch(() => ({}));
        throw Error(failure.error || 'Impossible de confirmer le dépôt. Vérifiez avec le formateur avant de recommencer.');
      }
      const pdf = await response.blob();
      const link = byId('receipt');
      link.href = URL.createObjectURL(pdf);
      link.download = 'Frais-A3P-' + ref + '.pdf';
      byId('receipt-number').textContent = 'Référence ' + ref + ' · ' + response.headers.get('X-Amount') + ' € à vérifier';
      form.reset();
      list.replaceChildren();
      byId('entry').hidden = true;
      byId('success').hidden = false;
      byId('success').focus();
      window.scrollTo(0,0);
    } catch (e) {
      error.textContent = e instanceof TypeError ? 'Connexion interrompue. Vérifiez le dépôt auprès du formateur avant de réessayer.' : e.message;
      error.hidden = false;
      form.inert = false;
      error.focus();
    } finally {
      progress.hidden = true;
      busy = false;
      send.disabled = false;
    }
  });
})();
