(() => {
  const pageSelect = document.querySelector('#scope-page');
  if (!pageSelect) return;
  document.querySelector('#apply-page').hidden = true;
  pageSelect.addEventListener('change', () => pageSelect.form.requestSubmit());

  const visitorPanel = document.querySelector('[data-visitor-url]');
  if (visitorPanel) {
    const activeCount = document.getElementById('live-count');
    const uniqueCount = document.getElementById('unique-count');
    const coverage = document.getElementById('visitor-coverage');
    const status = document.getElementById('live-status');
    const format = new Intl.NumberFormat('fr-FR');
    let loading = false;
    let lastUpdate = status.textContent.trim();
    function showCount(element, value) {
      const next = value === null ? '—' : format.format(value);
      if (next !== element.textContent) element.textContent = next;
    }
    async function refreshVisitors() {
      if (document.hidden || loading) return;
      loading = true;
      try {
        const response = await fetch(visitorPanel.dataset.visitorUrl, { cache: 'no-store', signal: AbortSignal.timeout(10000) });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (data.day !== visitorPanel.dataset.reportDay) { location.reload(); return; }
        showCount(activeCount, data.active);
        showCount(uniqueCount, data.unique);
        coverage.textContent = data.coverage;
        coverage.hidden = !data.coverage;
        lastUpdate = 'Relevé à ' + data.updated;
        status.textContent = lastUpdate;
        status.classList.remove('stale');
      } catch {
        showCount(activeCount, null);
        status.textContent = 'Direct indisponible · ' + lastUpdate;
        status.classList.add('stale');
      } finally { loading = false; }
    }
    window.setInterval(refreshVisitors, 15000);
    document.addEventListener('visibilitychange', refreshVisitors);
  }

  document.querySelectorAll('button[data-table]').forEach(button => {
    const table = document.getElementById(button.dataset.table);
    const original = button.textContent;
    function limitRows() {
      const expanded = button.getAttribute('aria-expanded') === 'true';
      Array.from(table.tBodies[0].rows).forEach((row, i) => { row.hidden = !expanded && i >= 8; });
      button.textContent = expanded ? 'Réduire la liste' : original;
    }
    button.hidden = false;
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', table.id);
    button.addEventListener('click', () => {
      button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
      limitRows();
    });
    table.addEventListener('audience-sorted', limitRows);
    limitRows();
  });

  document.querySelectorAll('#page-table button[data-sort]').forEach(button => {
    button.addEventListener('click', () => {
      const table = button.closest('table');
      const header = button.closest('th');
      const direction = header.getAttribute('aria-sort') === 'descending' ? 1 : -1;
      const key = button.dataset.sort;
      table.querySelectorAll('[aria-sort]').forEach(th => th.removeAttribute('aria-sort'));
      header.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
      const body = table.tBodies[0];
      const rows = Array.from(body.rows).sort((a, b) => {
        if (a.dataset[key] === '' || b.dataset[key] === '') return Number(a.dataset[key] === '') - Number(b.dataset[key] === '');
        return direction * (Number(a.dataset[key]) - Number(b.dataset[key]))
          || a.cells[0].textContent.localeCompare(b.cells[0].textContent, 'fr');
      });
      body.append(...rows);
      table.dispatchEvent(new Event('audience-sorted'));
    });
  });

  const el = document.getElementById('audience-plot');
  const controls = document.querySelector('.chart-options');
  if (!el) { if (controls) controls.hidden = true; return; }
  const series = JSON.parse(document.getElementById('audience-series').textContent);
  const number = new Intl.NumberFormat('fr-FR');
  const readout = document.querySelector('#plot-readout');
  const names = { views: 'Pages vues', clicks: 'Clics', leads: 'Demandes confirmées' };
  const colors = { views: '#116d69', clicks: '#425eaa', leads: '#997023' };
  let metric = 'views';
  let active = series.reduce((last, row, i) => row.covered ? i : last, 0);
  let nearest = () => {};
  const ns = 'http://www.w3.org/2000/svg';
  function svgNode(parent, name, attrs = {}, text = '') {
    const element = document.createElementNS(ns, name);
    for (const [k,v] of Object.entries(attrs)) element.setAttribute(k, String(v));
    if (text) element.textContent = text;
    parent.append(element);
    return element;
  }
  function draw() {
    const w = Math.max(220, el.clientWidth), h = 202;
    const left = 39, right = 12, top = 14, bottom = 28, base = h - bottom;
    const plotWidth = w - left - right;
    const max = Math.max(1, ...series.filter(p => p.covered).map(p => p[metric]));
    const mag = 10 ** Math.floor(Math.log10(Math.max(1, max / 4)));
    const step = ([1, 2, 5, 10].find(v => v * mag >= max / 4) || 10) * mag;
    const ticks = Math.ceil(max / step);
    const x = i => left + plotWidth * i / Math.max(1, series.length - 1);
    const y = n => base - (base - top) * n / (ticks * step);
    el.replaceChildren();
    const svg = svgNode(el, 'svg', { viewBox: '0 0 ' + w + ' ' + h, 'aria-hidden': 'true' });
    const text = { fill:'#556774', 'font-size':11 };
    for (let i=0; i<=ticks; i++) {
      const pos = y(i * step);
      svgNode(svg, 'line', { x1:left, x2:w-right, y1:pos, y2:pos, stroke:'#dce4e5', 'stroke-dasharray':i ? '3 4' : 'none' });
      svgNode(svg,'text',{ ...text, x:left-7, y:pos+4, 'text-anchor':'end' }, number.format(i * step));
    }
    const labelCount = Math.min(series.length, w < 350 ? 3 : w < 550 ? 4 : 6);
    for (let i=0; i<labelCount; i++) {
      const j = Math.round(i*(series.length-1) / Math.max(1,labelCount-1));
      svgNode(svg,'text',{ ...text, x:x(j), y:h-6, 'text-anchor':i===0 ? 'start' : i===labelCount-1 ? 'end' : 'middle' },series[j].label);
    }
    const points = series.map((p,i) => ({...p,i,x:x(i),y:y(p[metric])})).filter(p => p.covered);
    if (points.length) {
      const line = points.map((p,i) => (i?'L':'M') + p.x + ',' + p.y).join(' ');
      const color = colors[metric];
      svgNode(svg,'path',{d:line+' L'+points.at(-1).x+','+base+' L'+points[0].x+','+base+' Z',fill:color,'fill-opacity':'.09'});
      svgNode(svg,'path',{d:line,fill:'none',stroke:color,'stroke-width':2.7,'stroke-linecap':'round','stroke-linejoin':'round'});
      if (points.length <= 31) points.forEach(p => svgNode(svg,'circle',{cx:p.x,cy:p.y,r:2.6,fill:'white',stroke:color,'stroke-width':1.5}));
    }
    const guide = svgNode(svg, 'line', {x1:x(active),x2:x(active),y1:top,y2:base,stroke:'#819c9d','stroke-dasharray':'3 4'});
    const dot = svgNode(svg, 'circle', {r:4.5,stroke:'#fff','stroke-width':2,fill:colors[metric]});
    function highlight(i) {
      active = Math.max(0, Math.min(series.length-1,i));
      const p=series[active];
      guide.setAttribute('x1',x(active)); guide.setAttribute('x2',x(active));
      dot.setAttribute('cx',x(active)); dot.setAttribute('cy',y(p[metric])); dot.style.display = p.covered ? '' : 'none';
      readout.textContent = p.label+' · '+names[metric]+' · '+(p.covered ? number.format(p[metric]) : 'hors mesure');
    }
    nearest = (event) => {
      const relative = event.clientX - el.getBoundingClientRect().left;
      highlight(Math.round((relative-left)/plotWidth*(series.length-1)));
    };
    el.onkeydown = event => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      highlight(event.key === 'Home' ? 0 : event.key==='End' ? series.length-1 : active + (event.key === 'ArrowLeft' ? -1 : 1));
    };
    el.setAttribute('aria-label', names[metric] + ' sur la période. Utilisez les flèches pour parcourir les données.');
    highlight(active);
  }
  el.tabIndex = 0;
  el.addEventListener('pointermove', event => nearest(event));
  el.addEventListener('pointerdown', event => nearest(event));
  for (const button of controls.querySelectorAll('.chart-tab')) {
    button.addEventListener('click', () => {
      metric = button.dataset.metric;
      for (const item of controls.querySelectorAll('.chart-tab')) item.setAttribute('aria-pressed',String(item===button));
      draw();
    });
  }
  draw();
  if ('ResizeObserver' in window) new ResizeObserver(draw).observe(el);
})();
