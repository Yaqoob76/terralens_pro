'use strict';
/* TerraLens Pro v3.2 front end */

const NOW = new Date().getFullYear();
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const md = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fmt = n => (typeof n === 'number' ? n.toLocaleString(undefined, { maximumFractionDigits: 2 }) : n);

let toastT;
function toast(msg) {
  const t = $('#toast');
  if (!t) return;
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastT);
  toastT = setTimeout(() => t.classList.remove('show'), 3600);
}

/* ---------------------------------------------------------------- theme ---- */
function getTheme() { return document.documentElement.getAttribute('data-theme') || 'light'; }
function setTheme(t) {
  document.documentElement.setAttribute('data-theme', t);
  try { localStorage.setItem('terralens-theme', t); } catch (e) {}
  const btn = $('#theme-toggle');
  if (btn) btn.setAttribute('aria-label', t === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');
}
function initTheme() {
  const btn = $('#theme-toggle');
  if (btn) btn.addEventListener('click', () => setTheme(getTheme() === 'dark' ? 'light' : 'dark'));
  setTheme(getTheme());
}

/* ------------------------------------------------------------------ data ----- */
const I = {
  timelapse: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  change: '<path d="M12 3 3 8l9 5 9-5-9-5z"/><path d="m3 13 9 5 9-5"/>',
  hazard: '<path d="m3 20 6-11 4 7 3-4 5 8z"/><path d="M9 9l1.5-2.5"/>',
  air: '<path d="M3 8h11a3 3 0 1 0-3-3"/><path d="M3 12h15a3 3 0 1 1-3 3"/><path d="M3 16h8"/>',
  places: '<path d="M12 21s7-6.2 7-11a7 7 0 1 0-14 0c0 4.8 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>',
  validate: '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
};
const CAT_COLORS = { Education: '#f4b400', Health: '#e53935', Worship: '#1e9e6a', Commerce: '#fb8c00', Tourism: '#8e44ad', Government: '#3949ab' };

const TOOLS = {
  timelapse: {
    title: 'Satellite Timelapse', run: 'Generate timelapse', tags: ['1984 - today', 'MP4 + GIF'],
    blurb: 'An animation of true-colour images, with the best satellite chosen automatically for every year.',
    controls: ['place', 'period', 'season', 'timelapse', 'advanced'], defaults: { step: 2 },
  },
  change: {
    title: 'Change Detection', run: 'Run analysis', tags: ['Vegetation (NDVI)', 'Water', 'Urban + population'],
    blurb: 'Compare two years: vegetation, water level and urban growth, with observation-confidence overlays.',
    controls: ['place', 'period', 'season', 'modules', 'advanced'], defaults: {},
  },
  hazard: {
    title: 'Glacier, River & Dam Hazard', run: 'Analyse hazard', tags: ['Glacier melt', 'Flood risk', 'Elevation based'],
    blurb: 'Is a glacier melting? If a river or reservoir rises, which areas, people and schools are most exposed?',
    controls: ['place', 'period', 'target', 'season', 'advanced'], defaults: {},
  },
  air: {
    title: 'Air Quality', run: 'Compare air quality', tags: ['US AQI', 'PM2.5', 'Satellite NO2'],
    blurb: 'Find the air quality of your city today and compare it with a past year, with satellite pollution maps.',
    controls: ['place', 'airperiod'], defaults: { radius: 15, y1: Math.max(2022, NOW - 3) },
  },
  places: {
    title: 'Places (OpenStreetMap)', run: 'Compare places', tags: ['Schools', 'Hospitals', 'What is new'],
    blurb: 'Pick categories (education, health, tourism ...) and see which places were added over time.',
    controls: ['place', 'period', 'cats', 'advanced'], defaults: { y1: 2015 },
  },
  validate: {
    title: 'Scientific Validation', run: 'Run validation', tags: ['Confusion matrix', '95% Wilson CI', 'Reference data'],
    blurb: 'Compare maps against independent reference datasets with accuracy, 95% confidence bounds, F1, MAE and RMSE.',
    controls: ['place', 'valwhat', 'advanced'], defaults: { analysis: 'water', y2: 2020, radius: 5 },
  },
};

const VALS = {
  water: { t: 'Water detection', help: 'Compared with JRC Global Surface Water (1984-2021).', year: [1984, 2021], season: true },
  lakes: { t: 'Glacial lakes', help: 'Water above a minimum elevation, compared with JRC Global Surface Water (1984-2021).', year: [1984, 2021], season: true, elev: true },
  ndvi: { t: 'Vegetation (NDVI)', help: 'NDVI vegetation compared with ESA WorldCover 2021 and MODIS NDVI. Fixed year 2021; use Summer.', year: null, season: true },
  urban: { t: 'Built-up land', help: 'GHSL built-up land compared with ESA WorldCover 2020. Fixed year 2020.', year: null },
  glacier: { t: 'Glacier mapping', help: 'Late-summer ice map compared with the GLIMS glacier inventory.', year: [1984, NOW] },
  flood: { t: 'Flood exposure screening', help: 'Exposure zones compared with recorded floods (Global Flood Database, 2000-2018).', year: null, rise: true },
  air: { t: 'Air quality (CAMS)', help: 'Model PM2.5 compared with the nearest ground monitor (requires OPENAQ_API_KEY).', year: [2022, NOW] },
};

const SUBS = {
  timelapse: 'Watch a place change year by year.',
  change: 'Choose one or more analyses, then compare two years.',
  hazard: 'Elevation-based risk for glaciers, rivers and dams.',
  air: 'Air quality index and pollution maps for your city.',
  places: 'Places mapped in OpenStreetMap, by category, between two years.',
  validate: 'Measure how well the maps agree with independent reference data.',
};

const PRESETS = [
  { name: 'Tarbela Dam', tool: 'change', lat: 34.0886, lon: 72.6989, radius: 6, modules: ['water', 'ndvi'] },
  { name: 'Attabad Lake', tool: 'hazard', lat: 36.3165, lon: 74.86, radius: 8, target: 'dam', y1: 2009, rise: 10 },
  { name: 'Baltoro Glacier', tool: 'hazard', lat: 35.74, lon: 76.45, radius: 15, target: 'glacier', y1: 2000, rise: 5 },
  { name: 'Rawal Lake', tool: 'change', lat: 33.716, lon: 73.128, radius: 5, modules: ['water', 'urban'] },
  { name: 'Lahore air', tool: 'air', lat: 31.5497, lon: 74.3436, radius: 15 },
  { name: 'Karachi growth', tool: 'change', lat: 24.86, lon: 67.01, radius: 15, modules: ['urban', 'ndvi'] },
  { name: 'Validate Tarbela water', tool: 'validate', lat: 34.0886, lon: 72.6989, radius: 6, analysis: 'water', y2: 2020 },
];

const BASE = {
  lat: 34.0886, lon: 72.6989, radius: 5, y1: 2000, y2: NOW, season: 'Full Year', source: 'Auto',
  modules: ['ndvi'], trend: false, target: 'dam', rise: 5, step: 2, fps: 1, cats: ['Education', 'Health'],
  polygon: null,
};

let state = { ...BASE }, toolId = null, busy = false, cur = null, pending = null, charts = [];
let curJob = null;
let pendingWatchCheck = null;
const valJobs = [];

/* ------------------------------------------------------------------ home ---- */
function buildHome() {
  $('#toolgrid').innerHTML = Object.entries(TOOLS).map(([id, t]) => `
    <a class="tool-card" href="#/tool/${id}">
      <div class="ico"><svg viewBox="0 0 24 24">${I[id]}</svg></div>
      <h3>${esc(t.title)}</h3><p>${esc(t.blurb)}</p>
      <div class="tags">${t.tags.map(esc).join(' &middot; ')}</div>
      <span class="open">Open tool &rarr;</span>
    </a>`).join('');
  $('#examples').innerHTML = PRESETS.map((p, i) => `<button class="chip-ex" data-preset="${i}">${esc(p.name)}</button>`).join('');
}

document.addEventListener('click', e => {
  const ex = e.target.closest('[data-preset]');
  if (ex) { pending = PRESETS[+ex.dataset.preset]; location.hash = '#/tool/' + pending.tool; return; }
  const go = e.target.closest('[data-go]');
  if (go) { e.preventDefault(); goHome(go.dataset.go); }
});

async function goHome(id) {
  if (location.hash !== '#/' && location.hash !== '') location.hash = '#/';
  await sleep(90);
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' });
}

/* ---------------------------------------------------------------- router ---- */
function route() {
  const hash = location.hash || '#/';
  if (hash === '#/workspace' || hash.startsWith('#/workspace')) {
    $('#home').hidden = true;
    $('#workspace').hidden = true;
    $('#dashboard').hidden = false;
    WS.renderDashboard();
    window.scrollTo({ top: 0 });
    return;
  }
  $('#dashboard').hidden = true;
  const m = hash.match(/^#\/tool\/(\w+)/) || hash.match(/^#\/(timelapse|change|hazard|air|places|validate)/);
  if (m && TOOLS[m[1]]) { enter(m[1]); return; }
  $('#home').hidden = false;
  $('#workspace').hidden = true;
  toolId = null;
  window.scrollTo({ top: 0 });
}
window.addEventListener('hashchange', route);

function enter(id) {
  const preset = pending;
  pending = null;
  toolId = id;
  state = { ...BASE, ...TOOLS[id].defaults, ...(preset || {}) };
  delete state.name;
  delete state.tool;
  $('#dashboard').hidden = true;
  $('#home').hidden = true;
  $('#workspace').hidden = false;
  $('#ws-title').textContent = TOOLS[id].title;
  $('#ws-sub').textContent = SUBS[id];
  V.init();
  V.reset();
  if (state.polygon) GIS.renderPolygonOnMap(state.polygon);
  else GIS.clearDrawnOnly();
  V.setAOI();
  V.fit();
  cur = null;
  curJob = null;
  Panels.destroy();
  $('#btn-print').hidden = true;
  $('#exp').hidden = true;
  $('#btn-save-ws').hidden = true;
  $('#btn-watch').hidden = true;
  closeExp();
  $('#results').innerHTML = `<div class="empty"><b>Ready when you are</b>Choose a place on the map, draw a polygon, or upload GeoJSON/shapefile — then press <b style="display:inline">${esc(TOOLS[id].run)}</b>.</div>`;
  renderPanel();
  window.scrollTo({ top: 0 });
}

/* ----------------------------------------------------------------- panel ---- */
const yearOpts = (from, sel) => { let o = ''; for (let y = NOW; y >= from; y--) o += `<option value="${y}"${y === sel ? ' selected' : ''}>${y}</option>`; return o; };
const firstYear = () => (state.source === 'S2' ? 2017 : 1984);
const seasonSel = withBoth => `<label class="f">Season</label><select data-k="season">${[['Full Year', 'Full year'], ['Summer', 'Summer'], ['Winter', 'Winter']]
  .concat(withBoth ? [['Both', 'Both: Summer and Winter shown separately']] : []).map(([v, l]) => `<option value="${v}"${v === state.season ? ' selected' : ''}>${l}</option>`).join('')}</select>
  <p class="help">Summer = Jun-Sep, Winter = Dec-Mar.</p>`;

const C = {
  place: () => `<h4>Place</h4>
    <div class="sugg"><label class="f" for="q">Search a place</label>
      <input type="text" id="q" placeholder="e.g. Attabad Lake, Pakistan" autocomplete="off"><ul id="sug" hidden></ul></div>
    <div class="row2"><div><label class="f">Latitude</label><input type="number" step="0.0001" data-k="lat" value="${state.lat.toFixed(4)}"></div>
    <div><label class="f">Longitude</label><input type="number" step="0.0001" data-k="lon" value="${state.lon.toFixed(4)}"></div></div>
    <label class="f">Study radius <span class="val" id="rv">${state.radius} km</span></label>
    <input type="range" min="1" max="25" step="1" data-k="radius" value="${state.radius}">
    <p class="help">Or click the map, draw a polygon, or upload a GeoJSON/shapefile.</p>`,
  period: () => `<h4>Period</h4><div class="row2">
    <div><label class="f">From</label><select data-k="y1">${yearOpts(firstYear(), state.y1)}</select></div>
    <div><label class="f">To</label><select data-k="y2">${yearOpts(firstYear(), state.y2)}</select></div></div>`,
  valwhat: () => {
    const v = VALS[state.analysis] || VALS.water;
    const yr = v.year ? `<label class="f">Year</label><select data-k="y2">${(() => { let o = ''; for (let y = v.year[1]; y >= v.year[0]; y--) o += `<option value="${y}"${y === state.y2 ? ' selected' : ''}>${y}</option>`; return o; })()}</select>` : '';
    return `<h4>What to validate</h4>
      <select data-k="analysis">${Object.entries(VALS).map(([k, x]) => `<option value="${k}"${k === state.analysis ? ' selected' : ''}>${x.t}</option>`).join('')}</select>
      <p class="help">${esc(v.help)}</p>${yr}
      ${v.season ? seasonSel(false) : ''}
      ${v.rise ? `<label class="f">Water rise tested <span class="val" id="hv">+${state.rise} m</span></label><input type="range" min="1" max="30" step="1" data-k="rise" value="${state.rise}">` : ''}
      ${v.elev ? `<label class="f">Minimum lake elevation (m)</label><input type="number" min="0" max="8000" step="100" data-k="elev_min" value="${state.elev_min ?? 3500}">` : ''}`;
  },
  airperiod: () => `<h4>Compare</h4><div class="row2">
    <div><label class="f">Past year</label><select data-k="y1">${yearOpts(2018, state.y1)}</select></div>
    <div><label class="f">With</label><select data-k="y2">${yearOpts(2018, state.y2)}</select></div></div>
    <p class="help">Air-quality index starts in Aug 2022. Satellite NO2 maps cover 2018 onward.</p>`,
  season: () => (toolId === 'hazard' && state.target === 'glacier'
    ? '<p class="help">Glacier maps automatically use late-summer images (Aug-Oct) to avoid seasonal snow.</p>'
    : seasonSel(true)),
  timelapse: () => `<h4>Animation</h4>
    <label class="f">Speed <span class="val" id="fv">${state.fps} fps</span></label><input type="range" min="0.5" max="3" step="0.5" data-k="fps" value="${state.fps}">
    <label class="f">Year step <span class="val" id="sv">every ${state.step} yr</span></label><input type="range" min="1" max="5" step="1" data-k="step" value="${state.step}">`,
  modules: () => `<h4>Analyses</h4>
    <div class="chips">${[['ndvi', 'Vegetation (NDVI)'], ['water', 'Water'], ['urban', 'Urban + population']]
      .map(([k, l]) => `<button class="chip${state.modules.includes(k) ? ' on' : ''}" data-toggle="modules:${k}">${l}</button>`).join('')}</div>
    ${state.modules.some(m => m !== 'urban') ? `<label class="check"><input type="checkbox" data-k="trend" ${state.trend ? 'checked' : ''}><span>Add yearly trend charts (slower)</span></label>` : ''}`,
  target: () => `<h4>What are you studying?</h4>
    <div class="seg">${[['glacier', 'Glacier'], ['river', 'River'], ['dam', 'Dam / lake']]
      .map(([k, l]) => `<button class="${state.target === k ? 'on' : ''}" data-set="target:${k}">${l}</button>`).join('')}</div>
    <label class="f">${state.target === 'glacier' ? 'Downstream water rise' : 'Water-level rise'} to test <span class="val" id="hv">+${state.rise} m</span></label>
    <input type="range" min="1" max="30" step="1" data-k="rise" value="${state.rise}">
    <label class="check"><input type="checkbox" data-k="trend" ${state.trend ? 'checked' : ''}><span>${state.target === 'glacier' ? 'Add yearly glacier trend charts (slower)' : 'Add yearly water trend charts (slower)'}</span></label>`,
  cats: () => `<h4>Place categories</h4>
    <div class="chips">${Object.keys(CAT_COLORS).map(k => `<button class="chip${state.cats.includes(k) ? ' on' : ''}" data-toggle="cats:${k}"><i class="dot" style="background:${CAT_COLORS[k]}"></i>${k}</button>`).join('')}</div>`,
  advanced: () => `<details class="adv"><summary>Advanced</summary>
    <label class="f">Satellite data</label><select data-k="source">
    ${[['Auto', 'Auto: best satellite for each year'], ['Landsat', 'Landsat only (consistent, 1984 - today)'], ['S2', 'Sentinel-2 only (2017 - today)']]
      .map(([k, l]) => `<option value="${k}"${state.source === k ? ' selected' : ''}>${l}</option>`).join('')}</select></details>`,
};

function renderPanel() {
  const T = TOOLS[toolId];
  $('#panel').innerHTML = T.controls.map(k => C[k]()).join('') + `<button class="btn primary" id="btn-run">${esc(T.run)}</button>`;
  $('#btn-run').onclick = run;
}

const panel = $('#panel');
panel.addEventListener('input', e => {
  const t = e.target, k = t.dataset.k;
  if (!k) return;
  let v = t.type === 'checkbox' ? t.checked : t.value;
  if (['lat', 'lon', 'radius', 'rise', 'step', 'fps', 'elev_min'].includes(k)) { v = parseFloat(v); if (!Number.isFinite(v)) return; }
  if (['y1', 'y2'].includes(k)) v = parseInt(v, 10);
  state[k] = v;
  if (['lat', 'lon', 'radius'].includes(k)) { state.polygon = null; GIS.clearDrawnOnly(); V.setAOI(); }
  if (k === 'radius') $('#rv').textContent = v + ' km';
  if (k === 'rise') $('#hv').textContent = '+' + v + ' m';
  if (k === 'fps') $('#fv').textContent = v + ' fps';
  if (k === 'step') $('#sv').textContent = 'every ' + v + ' yr';
  if (k === 'analysis') {
    const x = VALS[v];
    if (x.year) state.y2 = Math.min(Math.max(state.y2, x.year[0]), x.year[1] === NOW ? NOW : x.year[1]);
    if (v === 'air' && state.y2 < 2022) state.y2 = NOW - 1;
    if (v === 'water' || v === 'lakes') state.season = 'Full Year';
    if (v === 'ndvi') state.season = 'Summer';
    renderPanel();
  }
  if (k === 'source') { state.y1 = Math.max(state.y1, firstYear()); state.y2 = Math.max(state.y2, firstYear()); renderPanel(); }
});
panel.addEventListener('click', e => {
  const tg = e.target.closest('[data-toggle]'), st = e.target.closest('[data-set]');
  if (tg) {
    const [list, val] = tg.dataset.toggle.split(':'), a = state[list], i = a.indexOf(val);
    i < 0 ? a.push(val) : a.splice(i, 1); renderPanel();
  } else if (st) {
    const [k, v] = st.dataset.set.split(':'); state[k] = v;
    if (k === 'target') { state.radius = v === 'glacier' ? Math.max(state.radius, 10) : Math.min(state.radius, 8); state.rise = v === 'glacier' ? 5 : state.rise; V.setAOI(); }
    renderPanel();
  }
});

let sugT;
panel.addEventListener('input', e => {
  if (e.target.id !== 'q') return;
  clearTimeout(sugT);
  const q = e.target.value.trim();
  if (q.length < 3) { $('#sug').hidden = true; return; }
  sugT = setTimeout(() => suggest(q, false), 380);
});
panel.addEventListener('keydown', e => { if (e.target.id === 'q' && e.key === 'Enter') { e.preventDefault(); clearTimeout(sugT); suggest(e.target.value.trim(), true); } });
async function suggest(q, pickFirst) {
  try {
    const r = await fetch('/api/geocode?q=' + encodeURIComponent(q)), j = await r.json();
    if (!r.ok) throw new Error(j.error);
    if (!j.length) { toast('Place not found.'); $('#sug').hidden = true; return; }
    if (pickFirst) { setLoc(j[0].lat, j[0].lon, true); $('#sug').hidden = true; return; }
    const ul = $('#sug'); ul.innerHTML = j.map((p, i) => `<li data-i="${i}">${esc(p.name)}</li>`).join(''); ul.hidden = false;
    ul.onclick = ev => { const li = ev.target.closest('li'); if (li) { const p = j[+li.dataset.i]; setLoc(p.lat, p.lon, true); ul.hidden = true; $('#q').value = p.name.split(',')[0]; } };
  } catch (err) { toast(err.message || 'Place search failed'); }
}
function setLoc(lat, lon, fly) {
  state.lat = +lat.toFixed(5);
  state.lon = +lon.toFixed(5);
  state.polygon = null;
  GIS.clearDrawnOnly();
  const a = $('[data-k=lat]'), b = $('[data-k=lon]');
  if (a) a.value = state.lat.toFixed(4);
  if (b) b.value = state.lon.toFixed(4);
  V.setAOI();
  if (fly) V.fit();
}

/* ------------------------------------------------------------------- run ---- */
const progressCard = (msg, p) => `<div class="progress-card"><b>Working on it...</b><div class="pbar"><i id="pfill" style="width:${Math.round(p * 100)}%"></i></div><div class="pmsg" id="pmsg">${esc(msg)}</div></div>`;
function setBusy(b) { busy = b; const r = $('#btn-run'); if (r) { r.disabled = b; r.textContent = b ? 'Working...' : TOOLS[toolId].run; } }

async function run() {
  if (busy) return;
  if (toolId !== 'timelapse' && toolId !== 'validate' && state.y1 === state.y2) { toast('Choose two different years to compare.'); return; }
  if (toolId === 'change' && !state.modules.length) { toast('Select at least one analysis.'); return; }
  if (toolId === 'places' && !state.cats.length) { toast('Select at least one place category.'); return; }
  setBusy(true);
  $('#results').innerHTML = progressCard('Starting...', 0.02);
  $('#results').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  try {
    const r = await fetch('/api/run/' + toolId, {
      method: 'POST',
      headers: WS.headers(),
      credentials: 'same-origin',
      body: JSON.stringify(state),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || 'The request was rejected.');
    for (;;) {
      await sleep(900);
      const s = await (await fetch('/api/job/' + j.job, { credentials: 'same-origin' })).json();
      const f = $('#pfill'); if (f) { f.style.width = Math.round(s.progress * 100) + '%'; $('#pmsg').textContent = s.message || ''; }
      if (s.status === 'done') {
        curJob = j.job;
        if (toolId === 'validate') valJobs.push({ job: j.job, lat: state.lat, lon: state.lon });
        renderResult(s.result);
        break;
      }
      if (s.status === 'error') throw Object.assign(new Error(s.error), { kind: s.kind });
    }
  } catch (e) {
    const nodata = e.kind === 'nodata';
    $('#results').innerHTML = `<div class="errcard"><b>${nodata ? 'No satellite imagery found' : 'Something went wrong'}</b>${esc(e.message)}</div>`;
  } finally { setBusy(false); }
}

/* --------------------------------------------------------------- results ---- */
function renderResult(res) {
  cur = res;
  const sens = res.meta?.sensors ? Object.entries(res.meta.sensors).map(([y, s]) => `${y}: ${esc(s)}`).join(' &middot; ') : '';
  const notes = (res.notes || []).map(n => `<div class="notes">${esc(n)}</div>`).join('');
  const area = res.meta?.study_area_km2 ? `${fmt(res.meta.study_area_km2)} km&sup2; ${res.meta?.aoi_stats ? 'custom polygon' : 'study area'}` : '';
  const yrs = res.years[0] === res.years[1] ? `${res.years[1]}` : `${res.years[0]} &rarr; ${res.years[1]}`;
  $('#results').innerHTML = `<div class="rhead"><strong>${esc(TOOLS[toolId].title)}</strong><span>&middot;</span><span>${yrs}</span>${area ? `<span>&middot;</span><span>${area}</span>` : ''}${sens ? `<span>&middot;</span><span>${sens}</span>` : ''}</div>
    ${res.sections.length > 1 ? `<div class="tabs">${res.sections.map((s, i) => `<button data-tab="${i}">${esc(s.title)}</button>`).join('')}</div>` : ''}
    <div id="secbody"></div>${notes}`;
  $$('.tabs button').forEach(b => b.onclick = () => showSection(+b.dataset.tab));
  showSection(0);
  $('#btn-print').hidden = false;
  $('#btn-save-ws').hidden = false;
  $('#btn-watch').hidden = false;
  buildExport(res);
  WS.onAnalysisComplete(toolId, state, curJob, res);
  $('#results').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
$('#btn-print').onclick = () => window.print();

function showSection(i) {
  const s = cur.sections[i];
  $$('.tabs button').forEach((b, k) => b.classList.toggle('on', k === i));
  charts.forEach(c => c.destroy()); charts = [];
  let h = '';
  if (s.media) h += `<div class="media">${s.media.video ? `<video src="${s.media.video}" controls autoplay loop muted playsinline></video>` : `<img src="${s.media.gif}" alt="Timelapse">`}</div>
    <div class="dl">${s.media.video ? `<a class="btn primary sm" href="${s.media.video}" download>Download MP4</a>` : ''}<a class="btn ghost sm" href="${s.media.gif}" download>Download GIF</a></div>`;
  if (s.kpis.length) h += `<div class="kpis">${s.kpis.map(k => `<div class="kpi ${k.tone || ''}"><div class="kl">${esc(k.label)}</div><div class="kv">${esc(k.value)}</div>${k.sub ? `<div class="ks">${esc(k.sub)}</div>` : ''}</div>`).join('')}</div>`;
  if (s.findings.length) h += `<div class="findings"><h4>Key findings</h4>${s.findings.map(f => `<p>${md(f)}</p>`).join('')}</div>`;
  if (s.panels && s.panels.length) h += '<div id="panelhost"></div>';
  if (s.charts.length) h += `<div class="charts">${s.charts.map((c, k) => `<div class="chartcard"><h5>${esc(c.title)}</h5><div class="chartbox"><canvas id="ch${k}"></canvas></div></div>`).join('')}</div>`;
  h += (s.tables || []).map(t => `<div class="tablecard"><h5>${esc(t.title)}</h5><table><thead><tr>${t.columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${t.rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`).join('');
  h += (s.notes || []).map(n => `<div class="notes">${esc(n)}</div>`).join('');
  $('#secbody').innerHTML = h;
  s.charts.forEach((c, k) => drawChart($('#ch' + k), c));
  Panels.render(s);
}

function chartThemeColors() {
  const dark = getTheme() === 'dark';
  return { text: dark ? '#94a3b8' : '#475569', grid: dark ? '#1e293b' : '#e2e8f0' };
}
if (window.Chart) {
  Chart.defaults.font.family = "'DM Sans', system-ui, sans-serif";
  Chart.defaults.color = chartThemeColors().text;
}
function drawChart(canvas, c) {
  const isLine = c.type === 'line', hor = !!c.horizontal, stk = !!c.stacked;
  const ct = chartThemeColors();
  const datasets = c.datasets.map(d => isLine
    ? { label: d.label, data: d.data, borderColor: d.color, backgroundColor: d.color, borderWidth: 2.5, tension: .3, pointRadius: 3, spanGaps: true }
    : { label: d.label, data: d.data, backgroundColor: d.color, borderRadius: 4, borderSkipped: false, maxBarThickness: 44 });
  const val = { beginAtZero: true, stacked: stk, title: { display: !!c.unit, text: c.unit }, grid: { color: ct.grid }, ticks: { color: ct.text } };
  const cat = { stacked: stk, grid: { display: false }, ticks: { color: ct.text } };
  charts.push(new Chart(canvas, {
    type: c.type, data: { labels: c.labels, datasets },
    options: {
      indexAxis: hor ? 'y' : 'x', responsive: true, maintainAspectRatio: false,
      interaction: { mode: isLine ? 'index' : 'nearest', intersect: false },
      plugins: { legend: { display: datasets.length > 1, position: 'bottom', labels: { color: ct.text } },
        tooltip: { callbacks: { label: x => ` ${x.dataset.label}: ${fmt(x.parsed[hor ? 'x' : 'y'])} ${c.unit || ''}` } } },
      scales: hor ? { x: val, y: cat } : { x: cat, y: val },
    },
  }));
}

/* ---------------------------------------------------------------- export --- */
const EXPORT_LAYERS = {
  ndvi: ['NDVI of the end year', 'change'], ndvi_change: ['NDVI change (end minus start)', 'change'], water_change: ['Water change classes', 'change|hazard'],
  built_up: ['Built-up surface (GHSL, 100 m)', 'change'], ice_change: ['Ice change classes', 'hazard'], flood_zones: ['Flood exposure zones', 'hazard'],
  rgb: ['True-colour image of the end year', 'change|hazard|timelapse'],
};
const RASTER_TO_VECTOR = { ndvi_change: 'ndvi_change', water_change: 'water_change', ice_change: 'ice_change', flood_zones: 'flood_zones', built_up: 'built_up_new' };

function exportLayers() {
  return Object.entries(EXPORT_LAYERS).filter(([k, [, tools]]) => {
    if (!tools.split('|').includes(toolId)) return false;
    if (toolId === 'change') return { ndvi: state.modules.includes('ndvi'), ndvi_change: state.modules.includes('ndvi'), water_change: state.modules.includes('water'), built_up: state.modules.includes('urban'), rgb: true }[k];
    if (toolId === 'hazard') return k === 'water_change' ? state.target !== 'glacier' : k === 'ice_change' ? state.target === 'glacier' : true;
    return true;
  });
}
function closeExp() { const m = $('#exp-menu'); if (m) { m.hidden = true; $('#btn-export')?.setAttribute('aria-expanded', 'false'); } }
function buildExport(res) {
  if (!curJob) { $('#exp').hidden = true; return; }
  const near = valJobs.filter(v => toolId !== 'validate' && Math.abs(v.lat - state.lat) < 0.02 && Math.abs(v.lon - state.lon) < 0.02);
  const hasMaps = res.sections.some(s => s.panels && s.panels.length);
  const layers = exportLayers();
  const seasonDef = state.season === 'Both' ? 'Full Year' : state.season;
  $('#exp-menu').innerHTML = `
    <div class="exp-h">Reports and tables</div>
    <button class="exp-i" data-exp="pdf"><b>PDF report</b><small>Maps, tables, charts, methodology${near.length ? ` + ${near.length} validation` : ''}</small></button>
    <button class="exp-i" data-exp="csv"><b>CSV statistics</b><small>All numbers, opens in Excel</small></button>
    ${hasMaps ? '<button class="exp-i" data-exp="png"><b>PNG maps (ZIP)</b><small>Every map with legend and title</small></button>' : ''}
    <button class="exp-i" data-exp="geojson"><b>GeoJSON</b><small>Study area and markers</small></button>
    ${toolId === 'places' ? '<button class="exp-i" data-exp="places"><b>Places CSV</b><small>Name, category, status, coordinates</small></button>' : ''}
    ${layers.length ? `<div class="exp-h">GIS layers (Earth Engine)</div>
      <label class="f">Layer</label><select id="exp-layer">${layers.map(([k, [t]]) => `<option value="${k}">${esc(t)}</option>`).join('')}</select>
      <label class="f">Season</label><select id="exp-season">${['Full Year', 'Summer', 'Winter'].map(x => `<option${x === seasonDef ? ' selected' : ''}>${x}</option>`).join('')}</select>
      <div class="exp-row"><button class="btn ghost sm" data-ee="raster">GeoTIFF</button><button class="btn ghost sm" data-ee="vectors" id="exp-vec">Class polygons</button></div>` : ''}
    <div class="exp-status" id="exp-status" role="status"></div>`;
  $('#exp').hidden = false;
  const sel = $('#exp-layer');
  if (sel) { const sync = () => { $('#exp-vec').disabled = !RASTER_TO_VECTOR[sel.value]; }; sel.onchange = sync; sync(); }
}

async function downloadFile(url, label) {
  const st = $('#exp-status'); if (st) st.textContent = `Preparing ${label}...`;
  try {
    const r = await fetch(url, { credentials: 'same-origin', headers: WS.headers() });
    if (!r.ok) { let m = 'Export failed.'; try { m = (await r.json()).error || m; } catch (e) {} throw new Error(m); }
    const name = ((r.headers.get('Content-Disposition') || '').match(/filename="?([^";]+)"?/) || [])[1] || 'terralens-export';
    const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = name;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    if (st) st.textContent = `${label} downloaded.`;
  } catch (e) { if (st) st.textContent = ''; toast(e.message); }
}

async function eeExport(kind) {
  const st = $('#exp-status'), layer = $('#exp-layer').value;
  const body = { lat: state.lat, lon: state.lon, radius: state.radius, polygon: state.polygon, y1: state.y1, y2: state.y2,
    season: $('#exp-season').value, source: state.source, rise: state.rise, layer: kind === 'vectors' ? RASTER_TO_VECTOR[layer] : layer };
  st.textContent = 'Starting...';
  try {
    const r = await fetch('/api/export/' + kind, { method: 'POST', headers: WS.headers(), credentials: 'same-origin', body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || 'The export was rejected.');
    for (;;) {
      await sleep(1200);
      const s = await (await fetch('/api/job/' + j.job, { credentials: 'same-origin' })).json();
      st.textContent = s.message || 'Working...';
      if (s.status === 'done') { window.location.href = s.result.file.url; st.textContent = 'Download started.'; return; }
      if (s.status === 'error') throw new Error(s.error);
    }
  } catch (e) { st.textContent = ''; toast(e.message); }
}
$('#btn-export').onclick = e => { e.stopPropagation(); const m = $('#exp-menu'); m.hidden = !m.hidden; e.currentTarget.setAttribute('aria-expanded', String(!m.hidden)); };
$('#exp-menu').addEventListener('click', e => {
  e.stopPropagation();
  const x = e.target.closest('[data-exp]'), ee = e.target.closest('[data-ee]');
  if (x && curJob) {
    const k = x.dataset.exp;
    const inc = valJobs.filter(v => toolId !== 'validate' && Math.abs(v.lat - state.lat) < 0.02 && Math.abs(v.lon - state.lon) < 0.02).map(v => v.job).join(',');
    const url = `/api/export/${k}/${curJob}` + (k === 'png' ? '?all=1' : (k === 'pdf' || k === 'csv') && inc ? '?include=' + inc : '');
    downloadFile(url, { pdf: 'PDF report', csv: 'CSV', png: 'PNG maps', geojson: 'GeoJSON', places: 'Places CSV' }[k]);
  } else if (ee) eeExport(ee.dataset.ee);
});
document.addEventListener('click', closeExp);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeExp(); });

/* ---------------------------------------------------------------- map + GIS ------ */
function boundsOf(lat, lon, r) {
  const d = r * 1000 / 6378137, dlat = d * 180 / Math.PI;
  const dlon = Math.asin(Math.min(1, Math.sin(d) / Math.cos(lat * Math.PI / 180))) * 180 / Math.PI;
  return [[lat - dlat, lon - dlon], [lat + dlat, lon + dlon]];
}
const OSM = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';

const GIS = {
  drawn: null,
  customAOI: null,
  initDraw(map) {
    if (!window.L || !L.Control.Draw) return;
    const drawnItems = new L.FeatureGroup();
    map.addLayer(drawnItems);
    this.drawn = drawnItems;
    const drawControl = new L.Control.Draw({
      draw: { polygon: { allowIntersection: false, showArea: true }, rectangle: true, polyline: false, circle: false, circlemarker: false, marker: false },
      edit: { featureGroup: drawnItems },
    });
    map.addControl(drawControl);
    map.on(L.Draw.Event.CREATED, e => {
      drawnItems.clearLayers();
      drawnItems.addLayer(e.layer);
      this.applyCustomAOI(e.layer.toGeoJSON());
      toast('Custom polygon AOI active. Earth Engine will clip directly to this geometry.');
    });
    map.on(L.Draw.Event.EDITED, () => {
      const layers = drawnItems.getLayers();
      if (layers.length) this.applyCustomAOI(layers[0].toGeoJSON());
    });
    map.on(L.Draw.Event.DELETED, () => this.clearCustomAOI());
  },
  clearDrawnOnly() {
    if (this.drawn) this.drawn.clearLayers();
    this.customAOI = null;
    const clr = $('#btn-clear-aoi'); if (clr) clr.hidden = true;
    const info = $('#aoi-info'); if (info) { info.hidden = true; info.innerHTML = ''; }
  },
  clearCustomAOI() {
    state.polygon = null;
    this.clearDrawnOnly();
    V.setAOI();
    toast('Custom AOI cleared. Using radius study area.');
  },
  renderPolygonOnMap(gj) {
    if (!this.drawn || !gj) return;
    this.drawn.clearLayers();
    L.geoJSON(gj).eachLayer(l => this.drawn.addLayer(l));
    this.applyCustomAOI(gj, true);
  },
  applyCustomAOI(geojson, silent) {
    this.customAOI = geojson;
    let rings = [];
    const walk = g => {
      if (!g) return;
      if (g.type === 'FeatureCollection') (g.features || []).forEach(walk);
      else if (g.type === 'Feature') walk(g.geometry);
      else if (g.type === 'Polygon' && g.coordinates?.[0]) rings.push(g.coordinates[0]);
      else if (g.type === 'MultiPolygon') (g.coordinates || []).forEach(p => p[0] && rings.push(p[0]));
    };
    walk(geojson);
    if (!rings.length) { toast('No valid polygon geometry found.'); return; }
    let coords = rings.flat();
    let lat = 0, lon = 0;
    coords.forEach(c => { lon += c[0]; lat += c[1]; });
    lat /= coords.length; lon /= coords.length;
    const R = 6371;
    let maxd = 0, areaKm2 = 0, perimKm = 0;
    coords.forEach(c => {
      const dlat = (c[1] - lat) * Math.PI / 180, dlon = (c[0] - lon) * Math.PI / 180;
      const a = Math.sin(dlat / 2) ** 2 + Math.cos(lat * Math.PI / 180) * Math.cos(c[1] * Math.PI / 180) * Math.sin(dlon / 2) ** 2;
      maxd = Math.max(maxd, 2 * R * Math.asin(Math.sqrt(a)));
    });
    const kx = 111.32 * Math.cos(lat * Math.PI / 180), ky = 110.57;
    rings.forEach(ring => {
      let a = 0;
      for (let i = 0; i < ring.length - 1; i++) {
        const [x1, y1] = [ring[i][0] * kx, ring[i][1] * ky];
        const [x2, y2] = [ring[i + 1][0] * kx, ring[i + 1][1] * ky];
        a += x1 * y2 - x2 * y1;
        perimKm += Math.hypot(x2 - x1, y2 - y1);
      }
      areaKm2 += Math.abs(a) * 0.5;
    });
    state.lat = +lat.toFixed(5);
    state.lon = +lon.toFixed(5);
    state.radius = Math.max(1, Math.min(25, Math.ceil(maxd * 1.05)));
    state.polygon = geojson;
    const latEl = $('[data-k="lat"]'), lonEl = $('[data-k="lon"]'), radEl = $('[data-k="radius"]');
    if (latEl) latEl.value = state.lat.toFixed(4);
    if (lonEl) lonEl.value = state.lon.toFixed(4);
    if (radEl) { radEl.value = state.radius; const rv = $('#rv'); if (rv) rv.textContent = state.radius + ' km'; }
    const clr = $('#btn-clear-aoi'); if (clr) clr.hidden = false;
    const info = $('#aoi-info');
    if (info) {
      info.hidden = false;
      info.innerHTML = `<span>Custom AOI: <b>${areaKm2.toFixed(2)} km&sup2;</b></span><span>Perimeter: <b>${perimKm.toFixed(2)} km</b></span><span>Vertices: <b>${coords.length}</b></span>`;
    }
    if (!silent) V.setAOI();
  },
  async handleUpload(file) {
    if (!file) return;
    const name = file.name.toLowerCase();
    try {
      let gj;
      if (name.endsWith('.geojson') || name.endsWith('.json')) gj = JSON.parse(await file.text());
      else if (name.endsWith('.zip') || name.endsWith('.shp')) {
        if (!window.shp) { toast('Shapefile library not loaded'); return; }
        gj = await shp(await file.arrayBuffer());
      } else { toast('Use .geojson, .json, or .zip shapefile'); return; }
      this.renderPolygonOnMap(gj);
      V.fit();
      toast('Custom polygon AOI loaded.');
    } catch (e) { toast('Could not read file: ' + e.message); }
  },
};

const V = {
  map: null, aoi: null,
  init() {
    if (this.map) { setTimeout(() => this.map.invalidateSize(), 60); return; }
    const map = this.map = L.map('map', { zoomControl: true, minZoom: 2, worldCopyJump: true }).setView([30, 70], 5);
    const street = L.tileLayer(OSM, { maxZoom: 19, attribution: '&copy; OpenStreetMap' }).addTo(map);
    const sat = L.tileLayer(ESRI, { maxZoom: 19, attribution: 'Imagery &copy; Esri' });
    const topo = L.tileLayer('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', { maxZoom: 17, attribution: '&copy; OpenTopoMap' });
    const dark = L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', { maxZoom: 19, attribution: '&copy; CARTO' });
    L.control.layers({ 'Street map': street, 'Satellite': sat, 'Terrain': topo, 'Dark': dark }, null, { position: 'topright' }).addTo(map);
    map.on('click', e => {
      if (GIS.drawn && GIS.drawn.getLayers().length) return;
      setLoc(e.latlng.lat, e.latlng.lng, false);
      if (cur) toast('Study area moved. Press the run button to analyse the new area.');
    });
    $('#btn-collapse').onclick = () => {
      const w = $('.mapwrap'); w.hidden = !w.hidden;
      $('#btn-collapse').textContent = w.hidden ? 'Show map' : 'Hide map';
      if (!w.hidden) setTimeout(() => map.invalidateSize(), 50);
    };
    window.addEventListener('resize', () => map.invalidateSize());
    setTimeout(() => map.invalidateSize(), 80);
    try { GIS.initDraw(map); } catch (e) {}
  },
  reset() { $('.mapwrap').hidden = false; $('#btn-collapse').textContent = 'Hide map'; },
  setAOI() {
    if (!this.map) return;
    if (state.polygon && GIS.drawn && GIS.drawn.getLayers().length) {
      if (this.aoi) { this.map.removeLayer(this.aoi); this.aoi = null; }
      return;
    }
    const b = boundsOf(state.lat, state.lon, state.radius);
    if (this.aoi) this.aoi.setBounds(b);
    else this.aoi = L.rectangle(b, { color: '#0f9d8a', weight: 2.5, dashArray: '7 6', fillColor: '#0f9d8a', fillOpacity: .06, interactive: false }).addTo(this.map);
  },
  fit() {
    if (!this.map) return;
    this.map.invalidateSize();
    if (state.polygon && GIS.drawn && GIS.drawn.getLayers().length) {
      this.map.fitBounds(GIS.drawn.getBounds().pad(.25));
    } else if (this.aoi) {
      this.map.fitBounds(this.aoi.getBounds().pad(.4));
    }
  },
};

function legendInner(id) {
  const g = cur?.legends?.[id]; if (!g) return '';
  const body = g.type === 'gradient'
    ? `<div class="grad-bar" style="background:linear-gradient(90deg,${g.colors.join(',')})"></div><div class="ends"><span>${esc(g.left)}</span><span>${esc(g.right)}</span></div>`
    : g.items.map(i => `<div class="it"><span class="sw" style="background:${i.color}"></span>${esc(i.label)}</div>`).join('');
  return `<b>${esc(g.title)}</b>${body}`;
}
const panelHTML = (p, i) => `<div class="mp"><div class="mp-h"><div><b>${esc(p.title)}</b>${p.sub ? `<small>${esc(p.sub)}</small>` : ''}</div>
  <button class="mp-zoom" data-big="${i}">Enlarge</button></div><div class="mp-map" id="pm${i}"></div>${p.legend ? `<div class="mp-leg">${legendInner(p.legend)}</div>` : ''}</div>`;

const Panels = {
  maps: [], bg: 'sat', op: .8, sync: true, lock: false, sec: null, big: null, filt: { cats: new Set(), st: new Set() },
  destroy() { this.maps.forEach(m => m.map.remove()); this.maps = []; this.closeBig(); },
  render(sec) {
    this.destroy(); this.sec = sec; this.bg = sec.bg || 'sat';
    const host = $('#panelhost'); if (!host) return;
    const cats = [...new Set(sec.panels.flatMap(p => p.markers.map(m => m.cat)).filter(Boolean))];
    this.filt = { cats: new Set(cats), st: new Set(['new', 'existing', 'removed']) };
    const hasOv = sec.panels.some(p => p.overlay);
    host.innerHTML = `<div class="ptools">
      <div class="seg sm"><button data-bg="sat" class="${this.bg === 'sat' ? 'on' : ''}">Satellite</button><button data-bg="street" class="${this.bg === 'street' ? 'on' : ''}">Street map</button></div>
      ${hasOv ? `<label class="op">Colour overlay <input type="range" min="0.2" max="1" step="0.05" value="${this.op}" id="p-op"></label>` : ''}
      <label class="check sm"><input type="checkbox" id="p-sync" ${this.sync ? 'checked' : ''}><span>Sync zoom and pan</span></label>
      ${sec.filters ? `<div class="pfilter" id="pfilter"></div>` : ''}</div>
      <div class="pgrid">${sec.panels.map(panelHTML).join('')}</div>`;
    sec.panels.forEach((p, i) => this.maps.push(this.build($('#pm' + i), p)));
    this.filters();
    host.onclick = e => {
      const bg = e.target.closest('[data-bg]'), big = e.target.closest('[data-big]'), c = e.target.closest('[data-pcat]'), s = e.target.closest('[data-pst]');
      if (bg) { this.bg = bg.dataset.bg; $$('[data-bg]', host).forEach(b => b.classList.toggle('on', b === bg)); this.maps.forEach(o => this.setBg(o)); }
      if (big) this.openBig(+big.dataset.big);
      if (c) { const v = c.dataset.pcat; this.filt.cats.has(v) ? this.filt.cats.delete(v) : this.filt.cats.add(v); this.refreshMarkers(); }
      if (s) { const v = s.dataset.pst; this.filt.st.has(v) ? this.filt.st.delete(v) : this.filt.st.add(v); this.refreshMarkers(); }
    };
    const op = $('#p-op'); if (op) op.oninput = () => { this.op = +op.value; this.maps.forEach(o => o.ov && o.ov.setOpacity(this.op)); };
    $('#p-sync').onchange = e => { this.sync = e.target.checked; };
  },
  build(el, p) {
    const b = cur.area.bounds;
    const map = L.map(el, { zoomControl: true, attributionControl: false, minZoom: 2, scrollWheelZoom: false, zoomSnap: .25 });
    const o = { map, p, bg: null, ov: null, mk: L.layerGroup().addTo(map), big: false };
    map.fitBounds(b, { animate: false });
    this.setBg(o);
    if (p.overlay) o.ov = L.imageOverlay(p.overlay, b, { opacity: this.op, interactive: false }).addTo(map);
    L.rectangle(b, { color: '#ffffff', weight: 1.5, fill: false, dashArray: '4 4', interactive: false }).addTo(map);
    this.drawMarkers(o);
    map.on('click', () => map.scrollWheelZoom.enable());
    map.on('mouseout', () => map.scrollWheelZoom.disable());
    map.on('move', () => {
      if (!this.sync || this.lock || o.big) return;
      this.lock = true; const c = map.getCenter(), z = map.getZoom();
      this.maps.forEach(m => { if (m !== o) m.map.setView(c, z, { animate: false }); });
      this.lock = false;
    });
    return o;
  },
  setBg(o) {
    if (o.bg) o.map.removeLayer(o.bg);
    const b = cur.area.bounds;
    o.bg = this.bg === 'sat' && o.p.base ? L.imageOverlay(o.p.base, b, { interactive: false })
      : L.tileLayer(this.bg === 'sat' ? ESRI : OSM, { maxZoom: 19 });
    o.bg.addTo(o.map); o.bg.bringToBack();
  },
  drawMarkers(o) {
    o.mk.clearLayers();
    for (const m of o.p.markers) {
      if (m.cat && !this.filt.cats.has(m.cat)) continue;
      if (m.status && !this.filt.st.has(m.status)) continue;
      const st = { radius: o.big ? 8 : 6, color: '#fff', weight: 2, fillColor: m.color, fillOpacity: .95 };
      if (m.status === 'new') Object.assign(st, { radius: o.big ? 10 : 8, color: '#16a34a', weight: 3 });
      if (m.status === 'removed') Object.assign(st, { fillOpacity: .25, color: '#5b6b7b', dashArray: '3 3' });
      const note = m.status ? `<br><small>${{ new: 'New since the start year', existing: 'Mapped in both years', removed: 'No longer mapped' }[m.status]}</small>` : '';
      L.circleMarker([m.lat, m.lon], st).bindPopup(`<b>${esc(m.label)}</b>${note}`).addTo(o.mk);
    }
  },
  filters() {
    const box = $('#pfilter'); if (!box) return;
    const cats = [...new Set(this.sec.panels.flatMap(p => p.markers.map(m => m.cat)).filter(Boolean))];
    box.innerHTML = cats.map(c => `<button class="chip${this.filt.cats.has(c) ? ' on' : ''}" data-pcat="${c}"><i class="dot" style="background:${CAT_COLORS[c]}"></i>${c}</button>`).join('')
      + [['new', 'New'], ['existing', 'Existing'], ['removed', 'Removed']].map(([k, t]) => `<button class="chip${this.filt.st.has(k) ? ' on' : ''}" data-pst="${k}">${t}</button>`).join('');
  },
  refreshMarkers() { this.maps.forEach(o => this.drawMarkers(o)); if (this.big) this.drawMarkers(this.big); this.filters(); },
  openBig(i) {
    const p = this.sec.panels[i];
    $('#modal').hidden = false; $('#modal-title').textContent = p.title; $('#modal-leg').innerHTML = p.legend ? legendInner(p.legend) : '';
    this.closeBigMap();
    const o = this.big = this.build($('#modal-map'), p); o.big = true;
    setTimeout(() => { o.map.invalidateSize(); o.map.fitBounds(cur.area.bounds, { animate: false }); this.drawMarkers(o); }, 60);
  },
  closeBigMap() { if (this.big) { this.big.map.remove(); this.big = null; } },
  closeBig() { this.closeBigMap(); const m = $('#modal'); if (m) m.hidden = true; },
};
$('#modal-close').onclick = () => Panels.closeBig();
$('#modal').addEventListener('click', e => { if (e.target.id === 'modal') Panels.closeBig(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') Panels.closeBig(); });

/* ================================================================
   PROFESSIONAL LAYER (v3.2) — Auth, Workspace, Alerts & Watchlist
   ================================================================ */
const WS = {
  user: 'demo',
  authUser: null,
  authMode: 'accounts',
  headers() {
    const h = { 'Content-Type': 'application/json' };
    if (!this.authUser && this.user) h['X-TerraLens-User'] = this.user;
    return h;
  },
  async refreshAuthStatus() {
    try {
      this.user = localStorage.getItem('terralens-user') || 'demo';
    } catch (e) {}
    try {
      const s = await (await fetch('/api/auth/status', { credentials: 'same-origin' })).json();
      this.authMode = s.mode || 'accounts';
      this.authUser = s.authenticated ? s.user : null;
      if (this.authUser) this.user = this.authUser.username;
      const btn = $('#btn-user');
      if (btn) btn.textContent = this.authUser ? (this.authUser.display_name || this.authUser.username) : (this.authMode === 'required' ? 'Sign in' : (this.user === 'demo' ? 'Guest' : this.user));
    } catch (e) {}
  },
  setDemoUser(name) {
    this.user = (name || 'demo').trim().slice(0, 40) || 'demo';
    try { localStorage.setItem('terralens-user', this.user); } catch (e) {}
    this.refreshAuthStatus();
    if (location.hash === '#/workspace') this.renderDashboard();
  },
  async fetch(path, opts = {}) {
    const r = await fetch(path, { credentials: 'same-origin', ...opts, headers: { ...this.headers(), ...(opts.headers || {}) } });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || 'Request failed');
    return data;
  },
  async onAnalysisComplete(tool, params, jobId, result) {
    const summary = {
      kpis: (result.sections || []).flatMap(s => s.kpis || []).slice(0, 6),
      findings: (result.sections || []).flatMap(s => s.findings || []).slice(0, 3),
    };
    try {
      await this.fetch('/api/history', {
        method: 'POST',
        body: JSON.stringify({ tool, params: { ...params }, status: 'done', job_id: jobId, summary }),
      });
    } catch (e) {}
    if (pendingWatchCheck) {
      const wid = pendingWatchCheck;
      pendingWatchCheck = null;
      try {
        const out = await this.fetch(`/api/watchlist/${wid}/check`, {
          method: 'POST',
          body: JSON.stringify({ job_id: jobId }),
        });
        if (out.alerts && out.alerts.length) {
          toast(`${out.alerts.length} monitoring alert(s) triggered! Check My Workspace.`);
        } else {
          toast('Monitoring check recorded; metrics within thresholds.');
        }
        this.refreshAlertBadge();
      } catch (e) {}
    }
  },
  async refreshAlertBadge() {
    try {
      const d = await this.fetch('/api/workspace');
      const badge = $('#nav-alert-count');
      if (badge) {
        badge.textContent = d.unread_alerts || 0;
        badge.hidden = !(d.unread_alerts > 0);
      }
    } catch (e) {}
  },
  async renderDashboard() {
    await this.refreshAuthStatus();
    const hostP = $('#dash-projects'), hostH = $('#dash-history'), hostW = $('#dash-watch'), hostA = $('#dash-alerts');
    if (!hostP) return;
    try {
      const [data, usage] = await Promise.all([
        this.fetch('/api/workspace'),
        this.fetch('/api/usage').catch(() => null),
      ]);
      const idLine = $('#dash-identity-line');
      if (idLine) {
        idLine.textContent = this.authUser
          ? `Signed in as ${this.authUser.display_name || this.authUser.username} (@${this.authUser.username}).`
          : `Local workspace: "${data.user}" (${this.authMode === 'required' ? 'Sign in required' : 'Exhibition demo mode'}).`;
      }
      const badge = $('#nav-alert-count');
      if (badge) { badge.textContent = data.unread_alerts || 0; badge.hidden = !(data.unread_alerts > 0); }

      if (usage && usage.rate_limits) {
        $('#dash-usage').hidden = false;
        $('#u-quota').textContent = `${usage.rate_limits.daily_ee_used} / ${usage.rate_limits.daily_ee_quota}`;
        $('#u-rpm').textContent = `${usage.rate_limits.rate_limit_rpm}/min`;
        $('#u-jobs').textContent = `${usage.jobs?.total ?? 0} (${usage.jobs?.backend || 'sqlite'})`;
        $('#u-cache').textContent = `${Math.round((usage.cache?.hit_rate || 0) * 100)}%`;
      }

      const alerts = data.alerts || [];
      $('#dash-alert-summary').textContent = data.unread_alerts ? `${data.unread_alerts} unread` : '';
      hostA.innerHTML = alerts.length
        ? alerts.map(a => `<div class="dash-item alert-item ${a.read ? '' : 'unread'}">
            <div><span class="alert-sev ${esc(a.severity)}">${esc(a.severity)}</span> <b>${esc(a.title)}</b>
            <small>${esc(a.watch_name)} &middot; ${new Date(a.at * 1000).toLocaleString()}</small>
            <div class="muted">${esc(a.detail)}</div></div>
            ${!a.read ? `<button class="btn ghost sm" data-read-alert="${esc(a.id)}">Mark read</button>` : '<small>Read</small>'}
          </div>`).join('')
        : '<div class="empty-sm">No threshold alerts triggered yet.</div>';

      hostP.innerHTML = data.projects.length
        ? data.projects.map(p => `<div class="dash-item">
            <div><b>${esc(p.title)}</b><small>${esc(p.tool)} &middot; ${new Date(p.saved_at * 1000).toLocaleString()}</small>
            ${p.notes ? `<div class="proj-notes">${esc(p.notes)}</div>` : ''}
            <div class="muted">${(p.params?.lat || 0).toFixed(3)}, ${(p.params?.lon || 0).toFixed(3)} &middot; ${p.params?.polygon ? 'Custom polygon' : `${p.params?.radius || 5} km`}</div></div>
            <div class="dash-actions">
              <button class="btn ghost sm" data-load-proj="${esc(p.id)}" data-tool="${esc(p.tool)}" data-params='${esc(JSON.stringify(p.params))}'>Open</button>
              <button class="btn ghost sm" data-edit-notes="${esc(p.id)}" data-title="${esc(p.title)}" data-notes="${esc(p.notes || '')}">Notes</button>
              ${p.job_id ? `<a class="btn ghost sm" href="/api/export/pdf/${esc(p.job_id)}" target="_blank">PDF</a>` : ''}
              <button class="btn ghost sm danger" data-del-proj="${esc(p.id)}">Delete</button>
            </div></div>`).join('')
        : '<div class="empty-sm">No saved projects yet. Run an analysis and click <b>Save to workspace</b>.</div>';

      hostH.innerHTML = data.history.length
        ? data.history.map(h => `<div class="dash-item">
            <div><b>${esc(h.tool)}</b><small>${new Date(h.at * 1000).toLocaleString()} &middot; ${esc(h.status)}</small>
            <div class="muted">${h.params ? `${(+h.params.lat || 0).toFixed(3)}, ${(+h.params.lon || 0).toFixed(3)} &middot; ${h.params.polygon ? 'Polygon AOI' : `r=${h.params.radius || '?'} km`}` : ''}</div></div>
            <div class="dash-actions">
              ${h.job_id ? `<a class="btn ghost sm" href="/api/export/csv/${esc(h.job_id)}" target="_blank">CSV</a>` : ''}
              <button class="btn ghost sm" data-load-hist data-tool="${esc(h.tool)}" data-params='${esc(JSON.stringify(h.params || {}))}'>Re-run</button>
            </div></div>`).join('')
        : '<div class="empty-sm">History appears automatically after running analyses.</div>';

      hostW.innerHTML = data.watchlist.length
        ? data.watchlist.map(w => {
            const r = w.rules || {};
            return `<div class="dash-item">
              <div><b>${esc(w.name)}</b><small>${w.lat.toFixed(4)}, ${w.lon.toFixed(4)} &middot; ${w.polygon ? 'Custom polygon' : `${w.radius} km`} &middot; Cadence: ${esc(w.cadence || 'weekly')}</small>
              <div class="muted">Rules: NDVI drop &ge; ${r.ndvi_drop_pct ?? 10}% &middot; Water +/-${r.water_change_pct ?? 15}% &middot; AQI &ge; ${r.aqi_threshold ?? 150}</div>
              <div class="muted">Last check: ${w.last_check ? new Date(w.last_check * 1000).toLocaleString() : 'never'}</div></div>
              <div class="dash-actions">
                <button class="btn primary sm" data-check-watch="${esc(w.id)}" data-lat="${w.lat}" data-lon="${w.lon}" data-radius="${w.radius}" data-poly='${esc(JSON.stringify(w.polygon || null))}'>Check now</button>
                <button class="btn ghost sm danger" data-del-watch="${esc(w.id)}">Remove</button>
              </div></div>`;
          }).join('')
        : '<div class="empty-sm">No watched locations yet.</div>';
    } catch (e) {
      hostP.innerHTML = `<div class="empty-sm">${esc(e.message)} (Open <b>Account &amp; Sign In</b> above.)</div>`;
    }
  },
};

/* Auth & Modals wiring */
function openAuthModal(tab) {
  const m = $('#user-modal');
  m.hidden = false;
  const curBox = $('#auth-current');
  if (WS.authUser) {
    curBox.hidden = false;
    $('#auth-current-name').textContent = `${WS.authUser.display_name || WS.authUser.username} (@${WS.authUser.username})`;
  } else {
    curBox.hidden = true;
  }
  const targetTab = tab || 'login';
  $$('[data-auth-tab]').forEach(b => b.classList.toggle('on', b.dataset.authTab === targetTab));
  $('#form-login').hidden = targetTab !== 'login';
  $('#form-register').hidden = targetTab !== 'register';
  $('#form-demo').hidden = targetTab !== 'demo';
  $('#user-name').value = WS.user === 'demo' ? '' : WS.user;
}

function initProUI() {
  WS.refreshAuthStatus().then(() => WS.refreshAlertBadge());

  $('#btn-user')?.addEventListener('click', () => openAuthModal('login'));
  $('#btn-ws-account')?.addEventListener('click', () => openAuthModal('login'));
  $('#user-modal-close')?.addEventListener('click', () => { $('#user-modal').hidden = true; });
  $('#user-modal')?.addEventListener('click', e => { if (e.target.id === 'user-modal') e.target.hidden = true; });

  $$('[data-auth-tab]').forEach(b => b.addEventListener('click', () => openAuthModal(b.dataset.authTab)));

  $('#form-login')?.addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('#auth-err'); err.hidden = true;
    try {
      await WS.fetch('/api/auth/login', { method: 'POST', body: JSON.stringify({ username: $('#login-user').value, password: $('#login-pass').value }) });
      await WS.refreshAuthStatus();
      $('#user-modal').hidden = true;
      toast('Signed in');
      if (location.hash === '#/workspace') WS.renderDashboard();
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  });

  $('#form-register')?.addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('#reg-err'); err.hidden = true;
    try {
      await WS.fetch('/api/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          username: $('#reg-user').value,
          display_name: $('#reg-display').value,
          email: $('#reg-email').value,
          password: $('#reg-pass').value,
        }),
      });
      await WS.refreshAuthStatus();
      $('#user-modal').hidden = true;
      toast('Account created and signed in');
      if (location.hash === '#/workspace') WS.renderDashboard();
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  });

  $('#btn-logout')?.addEventListener('click', async () => {
    await WS.fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
    WS.authUser = null;
    await WS.refreshAuthStatus();
    $('#user-modal').hidden = true;
    toast('Signed out');
    if (location.hash === '#/workspace') WS.renderDashboard();
  });

  $('#user-save')?.addEventListener('click', () => {
    WS.setDemoUser($('#user-name').value);
    $('#user-modal').hidden = true;
    toast('Switched local workspace');
  });

  /* Save project modal */
  $('#btn-save-ws')?.addEventListener('click', () => {
    if (!cur || !toolId) { toast('Run an analysis first'); return; }
    $('#proj-title-in').value = `${TOOLS[toolId].title} — ${state.lat.toFixed(2)}, ${state.lon.toFixed(2)}`;
    $('#proj-notes-in').value = '';
    $('#save-modal').hidden = false;
  });
  $('#save-modal-close')?.addEventListener('click', () => { $('#save-modal').hidden = true; });
  $('#form-save-project')?.addEventListener('submit', async e => {
    e.preventDefault();
    const summary = {
      kpis: (cur.sections || []).flatMap(s => s.kpis || []).slice(0, 8),
      findings: (cur.sections || []).flatMap(s => s.findings || []).slice(0, 4),
    };
    try {
      await WS.fetch('/api/projects', {
        method: 'POST',
        body: JSON.stringify({
          title: $('#proj-title-in').value,
          notes: $('#proj-notes-in').value,
          tool: toolId,
          params: { ...state },
          summary,
          job_id: curJob,
        }),
      });
      $('#save-modal').hidden = true;
      toast('Saved to workspace');
    } catch (ex) { toast('Save failed: ' + ex.message); }
  });

  /* Watch modal */
  const openWatchModal = () => {
    $('#watch-name-in').value = `${state.lat.toFixed(3)}, ${state.lon.toFixed(3)}`;
    $('#watch-modal').hidden = false;
  };
  $('#btn-watch')?.addEventListener('click', openWatchModal);
  $('#btn-add-watch-here')?.addEventListener('click', openWatchModal);
  $('#watch-modal-close')?.addEventListener('click', () => { $('#watch-modal').hidden = true; });
  $('#form-watch')?.addEventListener('submit', async e => {
    e.preventDefault();
    try {
      await WS.fetch('/api/watchlist', {
        method: 'POST',
        body: JSON.stringify({
          name: $('#watch-name-in').value,
          lat: state.lat, lon: state.lon, radius: state.radius, polygon: state.polygon,
          cadence: $('#watch-cadence').value,
          tools: [toolId || 'change'],
          rules: {
            ndvi_drop_pct: +$('#watch-ndvi-lim').value,
            water_change_pct: +$('#watch-water-lim').value,
            glacier_loss_pct: 5,
            aqi_threshold: +$('#watch-aqi-lim').value,
          },
        }),
      });
      $('#watch-modal').hidden = true;
      toast('Location added to monitoring');
      if (location.hash === '#/workspace') WS.renderDashboard();
    } catch (ex) { toast(ex.message); }
  });

  $('#btn-draw')?.addEventListener('click', () => toast('Use the polygon or rectangle tools in the top-left of the map.'));
  $('#btn-upload-aoi')?.addEventListener('click', () => $('#aoi-file')?.click());
  $('#btn-clear-aoi')?.addEventListener('click', () => GIS.clearCustomAOI());
  $('#aoi-file')?.addEventListener('change', e => { const f = e.target.files?.[0]; if (f) GIS.handleUpload(f); e.target.value = ''; });
  $('#btn-refresh-ws')?.addEventListener('click', () => WS.renderDashboard());
  $('#btn-mark-alerts')?.addEventListener('click', async () => {
    await WS.fetch('/api/alerts/read', { method: 'POST', body: '{}' }).catch(() => {});
    WS.renderDashboard();
  });

  document.body.addEventListener('click', async e => {
    const readA = e.target.closest('[data-read-alert]');
    if (readA) {
      await WS.fetch('/api/alerts/read', { method: 'POST', body: JSON.stringify({ id: readA.dataset.readAlert }) }).catch(() => {});
      WS.renderDashboard();
      return;
    }
    const delP = e.target.closest('[data-del-proj]');
    if (delP) {
      await WS.fetch('/api/projects/' + delP.dataset.delProj, { method: 'DELETE' }).catch(err => toast(err.message));
      WS.renderDashboard();
      return;
    }
    const editN = e.target.closest('[data-edit-notes]');
    if (editN) {
      const next = prompt('Edit project notes', editN.dataset.notes || '');
      if (next === null) return;
      await WS.fetch('/api/projects/' + editN.dataset.editNotes, { method: 'PATCH', body: JSON.stringify({ notes: next }) }).catch(err => toast(err.message));
      WS.renderDashboard();
      return;
    }
    const loadP = e.target.closest('[data-load-proj], [data-load-hist]');
    if (loadP) {
      try {
        pending = JSON.parse(loadP.dataset.params || '{}');
        location.hash = '#/tool/' + (loadP.dataset.tool || 'change');
      } catch (err) { toast('Could not open item'); }
      return;
    }
    const delW = e.target.closest('[data-del-watch]');
    if (delW) {
      await WS.fetch('/api/watchlist/' + delW.dataset.delWatch, { method: 'DELETE' }).catch(err => toast(err.message));
      WS.renderDashboard();
      return;
    }
    const chk = e.target.closest('[data-check-watch]');
    if (chk) {
      pendingWatchCheck = chk.dataset.checkWatch;
      const poly = JSON.parse(chk.dataset.poly || 'null');
      pending = { lat: +chk.dataset.lat, lon: +chk.dataset.lon, radius: +chk.dataset.radius, polygon: poly };
      location.hash = '#/tool/change';
      toast('Run Change Detection to complete this monitoring check.');
    }
  });
}

/* ---------------------------------------------------------------- start ---- */
initTheme();
buildHome();
initProUI();
route();
