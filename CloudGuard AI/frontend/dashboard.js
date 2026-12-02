/* CloudGuard AI dashboard. Vanilla JS, demo data until a backend is connected. */
'use strict';

/* ============ 1. CONFIG: change endpoints here only ============ */
const CONFIG = {
  API_BASE: '',
  ENDPOINTS: {                           // placeholders: adjust to whatever your backend actually exposes
    applications: '/applications',
    telemetry: '/applications/{id}/telemetry?minutes={minutes}',
    anomalies: '/applications/{id}/anomalies',
    alerts: '/alerts',
    cep: '/applications/{id}/cep?minutes={minutes}',
    assistant: '/applications/{id}/assistant',
    adaptiveStatus: '/adaptive/status', adaptiveRules: '/adaptive/rules', adaptiveRecommendations: '/adaptive/recommendations',
    adaptiveHistory: '/adaptive/history?rule_id={id}', adaptiveThresholds: '/adaptive/thresholds?rule_id={id}&minutes={minutes}&app_id={app}',
    adaptiveTrain: '/adaptive/train', adaptiveAnalyze: '/adaptive/analyze', adaptiveRule: '/adaptive/rules/{id}',
    adaptiveApprove: '/adaptive/rules/{id}/approve', adaptiveReject: '/adaptive/rules/{id}/reject', adaptiveToggle: '/adaptive/rules/{id}/toggle'
  },
  TOKEN_KEY: 'token',                    // placeholder: where your existing login stores its token
  POINTS: 60
};

/* ============ 2. Small helpers ============ */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const avg = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0;
const sum = a => a.reduce((x, y) => x + y, 0);
const store = {
  get(k, d) { try { const v = localStorage.getItem('cg_' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('cg_' + k, JSON.stringify(v)); } catch { /* storage unavailable */ } }
};
const pad = n => String(n).padStart(2, '0');
const clock = d => `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
const agoText = ms => ms < 60000 ? `${Math.round(ms / 1000)} s ago` : ms < 3600000 ? `${Math.round(ms / 60000)} min ago` : `${Math.round(ms / 3600000)} h ago`;
const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const INK = () => cssVar('--ink') || '#272323';
const wait = ms => new Promise(r => setTimeout(r, ms));

/* ============ 3. API data layer ============
   Production data always comes from the authenticated backend. Empty arrays are
   rendered as explicit empty states; no simulated applications or telemetry exist. */
function summarize(points) {
  const valid = points.filter(Boolean), last = valid.slice(-Math.max(3, Math.round(valid.length / 10)));
  const values = (rows, key) => rows.filter(p => p[key] !== null && p[key] !== undefined).map(p => Number(p[key])).filter(Number.isFinite);
  const mean = key => { const xs = values(valid, key); return xs.length ? xs.reduce((a,b)=>a+b,0)/xs.length : 0; };
  const lastMean = key => { const xs = values(last, key); return xs.length ? xs.reduce((a,b)=>a+b,0)/xs.length : 0; };
  return { resp: mean('resp'), lat: mean('lat'), cpu: mean('cpu'), mem: mean('mem'), cpuNow:lastMean('cpu'), memNow:lastMean('mem'), e4:valid.reduce((n,p)=>n+(p.e4||0),0), e5:valid.reduce((n,p)=>n+(p.e5||0),0), exc:valid.reduce((n,p)=>n+(p.exc||0),0), req:mean('req'), reqTotal:valid.reduce((n,p)=>n+(p.req||0),0), avail:mean('avail'), availNow:lastMean('avail') };
}
const statusOf = s => s.availNow < 95 || s.resp > 600 ? 'critical' : s.availNow < 99 || s.resp > 400 ? 'degraded' : 'healthy';

/* ============ 4. API layer ============ */
const authHeaders = () => { const t = localStorage.getItem(CONFIG.TOKEN_KEY); return t ? { Authorization: 'Bearer ' + t } : {}; };
async function call(method, key, params = {}, body = null) {
  const path = CONFIG.ENDPOINTS[key].replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(params[k]));
  const res = await fetch(CONFIG.API_BASE + path, { method, headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: body ? JSON.stringify(body) : undefined });
  if (!res.ok) { let message = ''; try { message = (await res.json()).detail || ''; } catch {} throw new Error(`${key}: HTTP ${res.status} ${message}`); }
  return res.status === 204 ? null : res.json();
}
const request = (key, params = {}) => call('GET', key, params);
const fetchApplications = () => request('applications', {});
const fetchTelemetry = (id, minutes) => request('telemetry', { id, minutes });
const fetchAnomalies = id => request('anomalies', { id });
const fetchAlerts = () => request('alerts', {});
const fetchCep = (id, minutes) => request('cep', { id, minutes });

/* ============ 5. State ============ */
const S = {
  view: 'overview', appId: null, win: store.get('defWin', '5m'), customMin: 30, refreshing: false, timer: null, charts: {},
  prefs: { interval: 5, pause: true, highlight: true, notifCrit: true, notifHigh: false, ...store.get('prefs', {}) },
  data: { apps: [], tel: [], anomalies: [], alerts: [], cep: null, adaptive: null }, chat: [], adRule: null
};
const dashboardParams = new URLSearchParams(location.search);
S.appId = dashboardParams.get('application_id') || store.get('defApp', null);
window.CloudGuardState = S;
const minutes = () => S.win === '5m' ? 5 : S.win === '5h' ? 300 : clamp(parseInt(S.customMin, 10) || 1, 1, 1440);
const cepMinutes = () => Math.max(minutes(), 15);
const currentApp = () => S.data.apps.find(a => a.id === S.appId) || S.data.apps[0];
const clearedIds = () => new Set(store.get('clearedAlerts', []));
const visibleAlerts = () => S.data.alerts;

/* ============ 7. Refresh cycle ============ */
async function refresh() {
  if (S.refreshing) return;                      // never overlap refreshes
  S.refreshing = true; setStatus('loading', 'Syncing…'); $('#refreshBtn').disabled = true;
  try {
    const apps = await fetchApplications();
    if (!apps.length) {
      S.appId = null;
      S.data = { apps: [], tel: [], anomalies: [], alerts: await fetchAlerts(), cep: { pct: 0, category: 'Low', minutes: minutes(), factors: [], patterns: ['Add an application to begin collecting real monitoring data.'], action: 'Use Add Application to register an authorized public URL.', simulated: false, points: [] }, adaptive: { status: null, rules: [], recs: [], thr: null, error: null } };
      renderAll();
      $('#lastRefresh').textContent = clock(new Date());
      setStatus('ok', 'Add an application');
      return;
    }
    if (location.pathname === '/applications/cloudcart') {
      const builtIn = apps.find(a => a.builtin_key === 'cloudcart'); if (builtIn) S.appId = String(builtIn.id);
    }
    if (!apps.some(a => String(a.id) === String(S.appId))) S.appId = String(apps[0].id);
    const [tel, anomalies, alerts, cep, adaptive] = await Promise.all([
      fetchTelemetry(S.appId, minutes()), fetchAnomalies(S.appId), fetchAlerts(), fetchCep(S.appId, cepMinutes()), loadAdaptive()
    ]);
    S.data = { apps, tel, anomalies, alerts, cep, adaptive };
    renderAll();
    if (location.pathname === '/applications/cloudcart' && window.CloudCartUI) window.CloudCartUI.open('overview', S.appId);
    if (dashboardParams.get('view') === 'live') showView('live');
    $('#lastRefresh').textContent = clock(new Date());
    setStatus('ok', 'Live Monitoring');
  } catch (err) {
    console.error(err);
    if (!S.data.apps.length) $('#appsBody').innerHTML = `<tr><td colspan="6" class="empty-app-row"><b>CloudGuard could not load applications.</b><span>${esc(err.message)}. Confirm the database is migrated and the API is running, then retry.</span><button class="btn primary" type="button" data-retry-apps>Retry</button></td></tr>`;
    setStatus('error', 'Connection lost. Retrying…');
  } finally { S.refreshing = false; $('#refreshBtn').disabled = false; }
}
function setStatus(kind, text) {
  $('#statusPill').className = 'pill ' + (kind === 'ok' ? '' : kind);
  $('#statusText').textContent = text;
}
function startTimer() {
  clearInterval(S.timer);
  S.timer = setInterval(() => { if (!(S.prefs.pause && document.hidden)) refresh(); }, S.prefs.interval * 1000);
}

/* ============ 8. Rendering ============ */
function renderAll() {
  renderSelect();
  const empty = !S.data.apps.length;
  let panel = $('#noApps');
  if (empty && !panel) {
    panel = document.createElement('div'); panel.id = 'noApps'; panel.className = 'card';
    panel.style.cssText = 'margin:28px;padding:32px;text-align:center';
    panel.innerHTML = '<h2>No applications monitored yet</h2><p>Add an authorized public URL to start real HTTP monitoring. CPU, RAM and disk appear after installing an agent.</p><button class="btn primary" id="emptyAdd" type="button">Add Application</button>';
    $('.content').appendChild(panel);
    $('#emptyAdd').addEventListener('click', () => $('#addDlg').showModal());
  }
  if (!empty && panel) panel.remove();
  $$('.view').forEach(v => v.hidden = empty);
  renderApps();
  if (empty) { $('#view-apps').hidden = false; return; }
  renderOverview(); renderLive(); renderML(); renderCep(); renderAdaptive(); renderAlerts(); renderChatCtx();
}

function renderSelect() {
  const opts = S.data.apps.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('');
  [['#appSelect', S.appId], ['#sDefApp', store.get('defApp', S.appId)]].forEach(([sel, v]) => {
    const el = $(sel); if (el.dataset.n !== String(S.data.apps.length)) { el.innerHTML = opts; el.dataset.n = S.data.apps.length; } el.value = v;
  });
}
const statusLabel = s => ({ healthy: 'Healthy', degraded: 'Degraded', critical: 'Critical' }[s]);
const statusClass = s => ({ healthy: 'good', degraded: 'degraded', critical: 'critical' }[s]);

function renderOverview() {
  const apps = S.data.apps, n = apps.length, active = visibleAlerts().filter(a => a.status !== 'Resolved').length;
  const crit = apps.filter(a => a.status === 'critical').length, deg = apps.filter(a => a.status === 'degraded').length;
  const health = crit ? 'Critical' : deg ? 'Degraded' : 'Healthy';
  const cls = crit ? 'critical' : deg ? 'degraded' : 'good';
  const responses = apps.map(a => a.avgResponse).filter(Number.isFinite);
  $('#overviewStats').innerHTML = [
    ['Monitored applications', n], ['Availability', (() => { const xs = apps.map(a => a.availability).filter(Number.isFinite); return xs.length ? avg(xs).toFixed(2) + '%' : 'N/A'; })()],
    ['Avg response time', responses.length ? Math.round(avg(responses)) + ' ms' : 'N/A'], ['Active alerts', active],
    ['System health', `<span class="${cls}">${health}</span>`]
  ].map(([l, v]) => `<div class="stat"><span>${l}</span><b>${v}</b></div>`).join('');
  $('#healthList').innerHTML = apps.map(a => `
    <div class="health-row ${S.prefs.highlight && a.status !== 'healthy' ? 'degraded-row' : ''}">
      <b>${esc(a.name)}</b><span class="badge ${statusClass(a.status)}">${statusLabel(a.status)}</span>
      <div class="bar"><i class="${a.status === 'healthy' ? '' : a.status}" style="width:${Number.isFinite(a.availability) ? clamp((a.availability - 80) * 5, 4, 100) : 0}%"></i></div>
      <span>${Number.isFinite(a.availability) ? a.availability.toFixed(2) + '%' : 'N/A'}</span></div>`).join('');
}

function renderApps() {
  const apps = S.data.apps || [];
  $('#appsBody').innerHTML = apps.length ? apps.map(a => {
    const builtIn = a.builtin_key === 'cloudcart';
    const telemetryAge = a.lastTelemetryMs == null ? 'No telemetry received' : agoText(a.lastTelemetryMs);
    const agentStatus = String(a.agentStatus || 'not_installed').replaceAll('_', ' ');
    const actions = builtIn
      ? `<button class="btn primary" data-cloudcart-open="${esc(a.id)}" type="button">View Dashboard</button><a class="btn" href="/cloudcart/?application_id=${encodeURIComponent(a.id)}" target="_blank" rel="noopener">View Website</a><button class="btn" data-agent="${esc(a.id)}" type="button">${a.agentStatus === 'connected' ? 'Agent Status' : 'Install Agent'}</button>`
      : `<button class="btn primary" data-open="${esc(a.id)}" type="button">View Dashboard</button><button class="btn" data-agent="${esc(a.id)}" type="button">${a.agentStatus === 'connected' ? 'Agent Status' : 'Install Agent'}</button>`;
    return `<tr><td><b>${esc(a.name)}</b><small>${builtIn ? 'Built-in Demo Application · E-commerce' : esc(a.url)}</small><small>${builtIn ? `Service: ${esc(a.serviceStatus || 'unknown')} · Agent: ${esc(agentStatus)} · Last telemetry: ${esc(telemetryAge)}` : `Host telemetry: ${esc(agentStatus)}`}</small></td>
      <td><span class="badge ${statusClass(a.status)}">${statusLabel(a.status)}</span></td><td>${a.availability == null ? 'N/A' : a.availability.toFixed(2) + '%'}</td><td>${a.avgResponse == null ? 'N/A' : Math.round(a.avgResponse) + ' ms'}</td><td>${esc(telemetryAge)}</td><td class="app-actions">${actions}</td></tr>`;
  }).join('') : `<tr><td colspan="6" class="empty-app-row"><b>No applications are registered yet.</b><span>CloudCart appears automatically after database migrations are applied. Add a public HTTP/HTTPS URL to monitor another application.</span><button class="btn primary" type="button" data-add-empty> Add Application</button><a class="btn" href="/applications/cloudcart">Open CloudCart</a></td></tr>`;
}

const timeLabel = t => { const d = new Date(t); return minutes() <= 10 ? clock(d) : `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const chartFont = { family: "'DM Sans', sans-serif", size: 11 };
const chartNumber = (value, digits = 0) => { if (value === null || value === undefined) return null; const n = Number(value); return Number.isFinite(n) ? Number(n.toFixed(digits)) : null; };
function upsertChart(key, canvasId, type, labels, datasets, opts = {}) {
  const ds = datasets.map(d => ({ tension: .3, pointRadius: 0, borderWidth: 2, ...d }));
  if (S.charts[key]) { const c = S.charts[key]; c.data.labels = labels; c.data.datasets = ds; c.update('none'); return; }
  S.charts[key] = new Chart($(canvasId), {
    type, data: { labels, datasets: ds },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: chartFont } } },
      scales: { x: { ticks: { maxTicksLimit: 6, font: chartFont }, grid: { display: false }, ...(opts.x || {}) }, y: { beginAtZero: true, ticks: { font: chartFont }, grid: { color: cssVar('--rule') }, ...(opts.y || {}) } }
    }
  });
}

function renderLive() {
  const app = currentApp(); if (!app) return; const t = S.data.tel, s = summarize(t), labels = t.map(p => timeLabel(p.t));
  $('#liveSub').textContent = `${app.name}: last ${minutes()} minute${minutes() === 1 ? '' : 's'} of telemetry`;
  const tile = (l, v, sub = '', cls = '') => `<div class="tile ${cls}"><span>${l}</span><b>${v}</b><small>${sub}</small></div>`;
  const hasAgentCpu = t.some(p => p.agent_cpu != null), hasAgentMemory = t.some(p => p.agent_memory != null);
  const cpuRows = hasAgentCpu ? t.filter(p => p.agent_cpu != null) : t.filter(p => p.cpu != null);
  const memRows = hasAgentMemory ? t.filter(p => p.agent_memory != null) : t.filter(p => p.mem != null);
  const cpuKey = hasAgentCpu ? 'agent_cpu' : 'cpu', memKey = hasAgentMemory ? 'agent_memory' : 'mem';
  const cpuAvg = cpuRows.length ? avg(cpuRows.map(p => p[cpuKey])) : null, memAvg = memRows.length ? avg(memRows.map(p => p[memKey])) : null;
  const latestCpu = cpuRows.length ? cpuRows[cpuRows.length - 1][cpuKey] : null;
  const resourceLabel = app.builtin_key === 'cloudcart' && !hasAgentCpu ? 'measured CloudCart process' : hasAgentCpu ? 'CloudGuard agent host telemetry' : 'agent-reported';
  const mod = cpuAvg != null && cpuAvg > 75 ? 'warn' : '';
  const cep = S.data.cep, responseRows=t.filter(p=>p.resp!=null), availabilityRows=t.filter(p=>p.avail!=null);
  $('#liveTiles').innerHTML = [
    tile('HTTP response time', responseRows.length ? Math.round(avg(responseRows.map(p=>p.resp))) + ' ms' : 'N/A', 'measured request latency', responseRows.length && avg(responseRows.map(p=>p.resp)) > 450 ? 'bad' : ''),
    tile('CPU usage', cpuAvg == null ? 'N/A' : cpuAvg.toFixed(1) + '%', cpuAvg == null ? 'Install agent for host metrics' : `${resourceLabel} average`, mod),
    tile('Current CPU usage', latestCpu == null ? 'N/A' : Number(latestCpu).toFixed(1) + '%', latestCpu == null ? 'Waiting for agent telemetry' : `latest ${resourceLabel} sample`),
    tile('Memory consumption', memAvg == null ? 'N/A' : memAvg.toFixed(1) + '%', memAvg == null ? 'Install agent for host metrics' : `${hasAgentMemory ? 'CloudGuard agent host telemetry' : resourceLabel}`),
    tile('HTTP 4xx failed checks', Math.round(s.e4), 'observed telemetry'),
    tile('HTTP 5xx failed checks', Math.round(s.e5), 'observed telemetry', s.e5 > 4 ? 'bad' : s.e5 > 1 ? 'warn' : ''),
    tile('Application exceptions', t.some(p => p.exc != null) ? Math.round(s.exc) : 'N/A', t.some(p => p.exc != null) ? 'agent/application reported' : 'Requires application instrumentation', s.exc > 25 ? 'warn' : ''),
    tile('Incoming requests', t.some(p => p.req != null) ? Math.round(s.reqTotal).toLocaleString() : 'N/A', t.some(p => p.req != null) ? `${Math.round(s.req)} / min average` : 'Requires application instrumentation'),
    tile('Disk usage', t.some(p => p.disk != null) ? Math.round(avg(t.filter(p => p.disk != null).map(p => p.disk))) + '%' : 'N/A', t.some(p => p.disk != null) ? 'CloudGuard agent host telemetry' : 'Install agent for host metrics'),
    tile('Host network I/O', t.some(p => p.network_in != null || p.network_out != null) ? `${Math.round(t.filter(p => p.network_in != null).slice(-1)[0]?.network_in || 0)} in / ${Math.round(t.filter(p => p.network_out != null).slice(-1)[0]?.network_out || 0)} out B/s` : 'N/A', 'agent-reported bytes per second'),
    tile('Availability', availabilityRows.length ? avg(availabilityRows.slice(-Math.max(3,Math.round(availabilityRows.length/10))).map(p=>p.avail)).toFixed(2) + '%' : 'N/A', availabilityRows.length ? 'latest measured samples' : 'Waiting for application telemetry'),
    `<div class="tile wide-tile ${cep.category === 'Low' ? '' : 'warn'}"><span>Unusual behaviour</span><b style="font-size:14px;line-height:1.5;font-weight:600">${esc(cep.patterns[0])}</b></div>`
  ].join('');
  const C = { red: '#C51D26', ink: INK() };
  upsertChart('resp', '#chResp', 'line', labels, [
    { label: 'HTTP response time', data: t.map(p => chartNumber(p.resp)), borderColor: C.red, spanGaps: false }]);
  upsertChart('traffic', '#chTraffic', 'bar', labels, [
    { label: 'Requests / min', data: t.map(p => chartNumber(p.req)), backgroundColor: '#E8A4A8', borderWidth: 0 }]);
  upsertChart('res', '#chRes', 'line', labels, [
    { label: hasAgentCpu ? 'Agent host CPU %' : app.builtin_key === 'cloudcart' ? 'CloudCart process CPU %' : 'Agent CPU %', data: t.map(p => chartNumber(hasAgentCpu ? p.agent_cpu : p.cpu, 1)), borderColor: C.red, spanGaps: false },
    { label: hasAgentMemory ? 'Agent host memory %' : app.builtin_key === 'cloudcart' ? 'CloudCart process memory %' : 'Agent memory %', data: t.map(p => chartNumber(hasAgentMemory ? p.agent_memory : p.mem, 1)), borderColor: C.ink, borderDash: [5, 4], spanGaps: false }], { y: { max: 100 } });
}

const sevClass = s => s.toLowerCase();
function renderML() {
  const list = S.data.anomalies, name = id => (S.data.apps.find(a => a.id === id) || {}).name || id;
  $('#mlStatus').innerHTML = `<div><b>${false ? 'Demonstration data' : 'Detection active'}</b>
    <p>${false ? 'These anomalies are sample records. No machine-learning model is running and no confidence scores are available.' : 'IsolationForest evaluates real per-application check history once enough samples are collected.'}</p></div>`;
  const sevs = ['Critical', 'High', 'Medium', 'Low'];
  $('#sevCounts').innerHTML = sevs.map(v => `<div><span class="sev ${sevClass(v)}">${v}</span><b>${list.filter(a => a.sev === v).length}</b></div>`).join('');
  $('#anomList').innerHTML = list.length ? list.map(a => `<div class="item s-${sevClass(a.sev)}">
    <h3><span class="sev ${sevClass(a.sev)}">${a.sev}</span>${esc(a.metric)} on ${esc(name(a.app))}</h3>
    <p>${esc(a.why)}</p>
    <div class="meta"><span>Detected ${new Date(a.ts).toLocaleString()}</span><span>Metric: ${esc(a.metric)}</span><span>Confidence: not available</span></div></div>`).join('')
    : `<div class="empty"><h3>No anomalies detected</h3><p>Behaviour is within the normal range.</p></div>`;
  const buckets = Array.from({ length: 6 }, () => ({ Critical: 0, High: 0, Medium: 0, Low: 0 }));
  list.forEach(a => { const i = Math.floor(clamp((Date.now() - a.ts) / 14400000, 0, 5.99)); buckets[5 - i][a.sev]++; });
  const col = { Critical: '#C51D26', High: '#C9822B', Medium: '#B8951F', Low: '#5B7C99' };
  upsertChart('anom', '#chAnom', 'bar', ['-24h', '-20h', '-16h', '-12h', '-8h', '-4h'],
    sevs.map(v => ({ label: v, data: buckets.map(b => b[v]), backgroundColor: col[v], borderWidth: 0 })),
    { x: { stacked: true }, y: { stacked: true, ticks: { stepSize: 1 } } });
}

function renderCep() {
  const c = S.data.cep, col = { Low: '#3F7D4E', Moderate: '#B8951F', High: '#C9822B', Critical: '#C51D26' }[c.category];
  $('#gFill').setAttribute('stroke-dasharray', `${c.pct} 100`); $('#gFill').style.stroke = col;
  $('#gNum').textContent = c.pct + '%'; $('#gCat').textContent = c.category + ' risk';
  $('.tag-sim').hidden = !c.simulated;
  $('#cepFacts').innerHTML = [['Application', currentApp().name], ['Risk category', c.category], ['Analysis window', `Last ${c.minutes} min`],
    ['Method', c.simulated ? 'Simulated rule-based score (demo)' : 'Explainable score from observed telemetry']]
    .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('');
  $('#cepFactors').innerHTML = c.factors.slice(0, 5).map(f => `<div class="factor"><div><b>${f.name}</b><small>${f.detail}</small></div>
    <div class="bar"><i style="width:${Math.round(f.score / f.weight * 100)}%;background:${col}"></i></div></div>`).join('');
  $('#cepPatterns').innerHTML = c.patterns.map(p => `<li>${esc(p)}</li>`).join('');
  $('#cepAction').textContent = c.action;
  $('#cepWin').textContent = `last ${c.minutes} min`;
  const t = c.points;
  upsertChart('cep', '#chCep', 'line', t.map(p => timeLabel(p.t)), [
    { label: 'Response time (ms)', data: t.map(p => +p.resp.toFixed(0)), borderColor: '#C51D26', yAxisID: 'y' },
    { label: 'HTTP 5xx / min', data: t.map(p => +p.e5.toFixed(1)), borderColor: INK(), yAxisID: 'y1' }],
    { y: { position: 'left' } });
  const ch = S.charts.cep; if (!ch.options.scales.y1) { ch.options.scales.y1 = { position: 'right', beginAtZero: true, grid: { display: false }, ticks: { font: chartFont } }; ch.update('none'); }
}

function renderAlerts() {
  const sev = $('#fSev').value, st = $('#fStat').value, all = visibleAlerts();
  const active = all.filter(a => a.status !== 'Resolved');
  const rows = all.filter(a => (sev === 'all' || a.sev === sev) && (st === 'all' || a.status === st));
  const name = id => (S.data.apps.find(a => a.id === id) || {}).name || id;
  $('#alertCount').textContent = active.length; $('#alertCount').dataset.n = active.length;
  $('#clearAll').disabled = !active.length;
  $('#alertList').innerHTML = rows.length ? rows.map(a => `<div class="item s-${sevClass(a.sev)}">
    ${a.status !== 'Resolved' ? `<button class="x" data-clear="${esc(a.id)}" type="button" aria-label="Resolve alert: ${esc(a.title)}">×</button>` : ''}
    <h3><span class="sev ${sevClass(a.sev)}">${a.sev}</span>${esc(a.title)}</h3><p>${esc(a.desc)}</p>
    <div class="meta"><span>${esc(name(a.app))}</span><span>Metric: ${esc(a.metric)}</span><span>${agoText(Date.now() - a.ts)}</span><span>Status: ${a.status}</span></div></div>`).join('')
    : `<div class="empty"><h3>${all.length ? 'No alerts match these filters' : 'All clear'}</h3>
       <p>${all.length ? 'Change the severity or status filter to see more.' : 'No active alerts. New alerts will appear here.'}</p>
       ''</div>`;
}

/* ============ 9. Assistant (demo replies; swap sampleReply for a real call) ============ */
const SUGGESTIONS = ['Why is my application slow?', 'What is the current application health?', 'What does the CEP risk percentage mean?', 'What should I investigate first?'];
function sampleReply(q) {
  const app = currentApp(), s = summarize(S.data.tel), c = S.data.cep, t = q.toLowerCase();
  if (/slow|latency|response/.test(t)) return `${app.name} averages ${Math.round(s.resp)} ms response time and ${Math.round(s.lat)} ms latency over the selected window. ${c.patterns[0]}`;
  if (/error|500|400|exception/.test(t)) return `In this window there were about ${Math.round(s.e5)} HTTP 5xx failed checks and ${Math.round(s.e4)} 4xx failed checks. Rising 5xx errors usually point to a server-side fault such as a recent deployment or a failing dependency.`;
  if (/health|status/.test(t)) return `${app.name} is ${statusLabel(app.status).toLowerCase()}, with ${s.availNow.toFixed(2)}% availability and CPU ${S.data.tel.some(p => p.cpu != null) ? 'at ' + s.cpuNow.toFixed(0) + '%' : 'not available (agent not installed)'}.`;
  if (/cep|risk|percent/.test(t)) return `The CEP score is ${c.pct}% (${c.category}). It summarises how many metrics are worsening together. It is a pattern signal, not a confirmed forecast of failure.`;
  if (/alert/.test(t)) return `Open the Alerts page to see each alert's metric and severity. Critical and High alerts for ${app.name} should be reviewed first.`;
  if (/investigate|first|fix|do/.test(t)) return `Start with: ${c.factors[0].name} (${c.factors[0].detail}). Suggested action: ${c.action}`;
  return `I can explain response time, errors, alerts, health and the CEP score for ${app.name}. Try one of the suggested questions.`;
}
async function askAssistant(q) {
  const res = await fetch(`/applications/${encodeURIComponent(S.appId)}/assistant`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({ question: q })
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `Assistant request failed (${res.status})`);
  return { text: data.text, sample: false };
}
function renderChat() {
  $('#chatLog').innerHTML = S.chat.length ? S.chat.map(m => `<div class="msg ${m.role}">${m.sample ? '<small>Sample response</small>' : ''}${esc(m.text)}</div>`).join('')
    : `<div class="msg bot">Hello. I can analyze the real monitoring checks and any agent telemetry collected for ${esc(currentApp() ? currentApp().name : 'your application')}. Ask about availability, response time, errors, CPU or memory.</div>`;
  $('#chatLog').scrollTop = 1e9;
}
function renderChatCtx() { $('#chatCtx').textContent = currentApp() ? 'About ' + currentApp().name : ''; if ($('#chatLog').children.length === 0 || !S.chat.length) renderChat(); }
async function sendChat(q) {
  q = q.trim(); if (!q) return;
  S.chat.push({ role: 'user', text: q }); renderChat(); $('#chatInput').value = '';
  try { const r = await askAssistant(q); S.chat.push({ role: 'bot', ...r }); } catch (e) { S.chat.push({ role: 'bot', text: 'Assistant unavailable: ' + e.message, sample: false }); } renderChat();
}

/* ============ 10. Events ============ */
function showView(v) {
  S.view = v;
  $$('.view').forEach(el => el.classList.toggle('active', el.id === 'view-' + v));
  $$('#sidebar button').forEach(b => b.classList.toggle('active', b.dataset.view === v));
  Object.values(S.charts).forEach(c => c.resize());
  scrollTo({ top: 0 });
  if (v === 'cloudcart') window.CloudCartUI?.open('overview');
  else { window.CloudCartUI?.deactivate(); if (location.pathname === '/applications/cloudcart') history.replaceState({}, '', '/dashboard.html'); }
}
async function changeApp(id) { S.appId = id; destroyChartsData(); const selected = S.data.apps.find(a => String(a.id) === String(id)); if (selected && selected.builtin_key === 'cloudcart') { window.CloudCartUI?.open('overview', id); return; } showView('live'); await refresh(); }
function destroyChartsData() { /* charts are reused; data replaced on next refresh */ }

async function installAgentFor(appId) {
  if (!appId) { alert('Select an application before installing its agent.'); return; }
  try {
    const res = await fetch(`/applications/${encodeURIComponent(appId)}/agent/token`, { method: 'POST', headers: authHeaders() });
    const data = await res.json(); if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    openAgentWizard(appId, data);
  } catch (err) { alert('Could not create agent token: ' + err.message); }
}

function openAgentWizard(appId, data) {
  const app = S.data.apps.find(x => String(x.id) === String(appId));
  $('#agentAppName').textContent = app ? app.name : 'Application';
  $('#agentToken').value = data.agent_token || 'Token already issued — use Rotate to generate a replacement';
  $('#agentToken').disabled = !data.agent_token;
  $('#copyAgentToken').disabled = !data.agent_token;
  const expiry = data.expires_at ? new Date(data.expires_at) : null;
  const expiryText = expiry && !Number.isNaN(expiry.getTime()) ? `Token expires ${expiry.toLocaleString()}.` : 'Token expiry was not supplied by the server.';
  $('#agentExpires').textContent = `${expiryText} It is shown once; store it as a secret.`;
  const token = data.agent_token || '<USE_THE_TOKEN_FROM_THE_ORIGINAL_INSTALL>';
  $('#agentPython').textContent = `python -m pip install -r agents/python/requirements.txt\n$env:CLOUDGUARD_URL="${location.origin}"\n$env:CLOUDGUARD_TOKEN="${token}"\npython agents/python/agent.py`;
  $('#agentNode').textContent = `cd agents/node && npm install && npm start\nCLOUDGUARD_URL=${location.origin} CLOUDGUARD_TOKEN=${token} npm start`;
  $('#agentDocker').textContent = `docker run --rm --env CLOUDGUARD_URL=${location.origin} --env CLOUDGUARD_TOKEN=${token} cloudguard-agent`;
  $('#agentRuntime').value = 'python';
  $('#agentPython').hidden = false; $('#agentNode').hidden = true; $('#agentDocker').hidden = true;
  $('#agentStatus').textContent = data.already_installed ? `Status: ${data.status}. The existing token was preserved; no new token was created.` : 'Pending — start the agent to verify the first heartbeat.';
  $('#agentDlg').showModal();
  $('#downloadAgentPs').disabled = !data.agent_token;
  $('#downloadAgentGui').onclick = () => { const a = document.createElement('a'); a.href = '/agent-assets/python/cloudguard_launcher.pyw'; a.download = 'cloudguard_launcher.pyw'; a.click(); };
  $('#rotateAgent').hidden = !data.already_installed;
  $('#downloadAgentPs').onclick = () => {
    if (!data.agent_token) return;
    const script = `# CloudGuard AI agent installer\n$ErrorActionPreference = "Stop"\n$base = "${location.origin}"\n$dir = Join-Path $env:USERPROFILE "CloudGuardAgent"\nNew-Item -ItemType Directory -Force -Path $dir | Out-Null\nInvoke-WebRequest "$base/agent-assets/python/agent.py" -OutFile (Join-Path $dir "agent.py")\nInvoke-WebRequest "$base/agent-assets/python/requirements.txt" -OutFile (Join-Path $dir "requirements.txt")\npython -m pip install -r (Join-Path $dir "requirements.txt")\n$env:CLOUDGUARD_URL = $base\n$env:CLOUDGUARD_TOKEN = "${data.agent_token}"\n$env:CLOUDGUARD_INTERVAL = "30"\npython (Join-Path $dir "agent.py")\n`;
    const blob = new Blob([script], { type: 'text/plain;charset=utf-8' }); const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = 'cloudguard-agent-install.ps1'; a.click(); URL.revokeObjectURL(url);
  };
  $('#rotateAgent').onclick = async () => {
    if (!confirm('Rotate this token? The currently installed agent will stop authenticating until configured with the new token.')) return;
    const res = await fetch(`/applications/${encodeURIComponent(appId)}/agent/token/rotate`, { method: 'POST', headers: authHeaders() }); const next = await res.json(); if (!res.ok) return alert(next.detail || 'Token rotation failed.'); openAgentWizard(appId, next);
  };
  let connectedHandled = false;
  const finishConnection = () => {
    if (connectedHandled) return;
    connectedHandled = true;
    $('#agentStatus').textContent = 'Connected successfully. Real telemetry is flowing.';
    $('#agentDlg').close();
    S.appId = String(appId);
    showView('apps');
    refresh();
    const toast = $('#agentSuccess'); toast.hidden = false;
    $('#agentSuccessText').textContent = `${app ? app.name : 'Agent'} installed successfully. Live telemetry is available.`;
    clearTimeout(finishConnection.timer); finishConnection.timer = setTimeout(() => { toast.hidden = true; }, 10000);
  };
  $('#agentViewDashboard').onclick = () => { $('#agentSuccess').hidden = true; showView('live'); refresh(); };
  if (data.status === 'connected') setTimeout(finishConnection, 400);
  const poll = setInterval(async () => {
    if (!$('#agentDlg').open) return clearInterval(poll);
    try { const r = await fetch(`/applications/${encodeURIComponent(appId)}/agent/status`, { headers: authHeaders() }); const x = await r.json(); $('#agentStatus').textContent = `Status: ${x.status.replace('_',' ')}`; if (x.status === 'connected') { clearInterval(poll); finishConnection(); } } catch {}
  }, 5000);
}

function bind() {
  $('#agentRuntime').addEventListener('change', e => { ['python','node','docker'].forEach(x => { $('#agent'+x[0].toUpperCase()+x.slice(1)).hidden = x !== e.target.value; }); });
  $('#copyAgentToken').addEventListener('click', async () => { try { await navigator.clipboard.writeText($('#agentToken').value); $('#copyAgentToken').textContent = 'Copied'; setTimeout(() => $('#copyAgentToken').textContent = 'Copy token', 1500); } catch { $('#agentToken').select(); } });
  $$('#sidebar button').forEach(b => b.addEventListener('click', () => showView(b.dataset.view)));
  $('#refreshBtn').addEventListener('click', refresh);
  $('#logoutBtn').addEventListener('click', () => { localStorage.removeItem(CONFIG.TOKEN_KEY); location.replace('/login.html'); });
  $('#appSelect').addEventListener('change', e => changeApp(e.target.value));
  $('#appsBody').addEventListener('click', async e => {
    if (e.target.closest('[data-add-empty]')) { $('#addDlg').showModal(); return; }
    if (e.target.closest('[data-retry-apps]')) { refresh(); return; }
    const cloudcart = e.target.closest('[data-cloudcart-open]');
    if (cloudcart) { S.appId = String(cloudcart.dataset.cloudcartOpen); window.CloudCartUI?.open('overview', S.appId); return; }
    const view = e.target.closest('[data-open]');
    if (view) { S.appId = view.dataset.open; showView('live'); refresh(); return; }
    const agent = e.target.closest('[data-agent]');
    if (agent) await installAgentFor(agent.dataset.agent);
  });
  $('#ccInstallAgent')?.addEventListener('click', () => installAgentFor(S.appId));
  $$('.window-picker [data-win]').forEach(b => b.addEventListener('click', () => {
    S.win = b.dataset.win; $$('.window-picker [data-win]').forEach(x => x.classList.toggle('active', x === b));
    $('#customWrap').hidden = S.win !== 'custom'; refresh();
  }));
  $('#customMin').addEventListener('input', e => { S.customMin = e.target.value; if (parseInt(e.target.value, 10) > 0) refresh(); });
  $('#alertList').addEventListener('click', async e => {
    const x = e.target.closest('[data-clear]');
    if (x) {
      try { await fetch(`/alerts/${encodeURIComponent(x.dataset.clear)}/resolve`, { method: 'POST', headers: authHeaders() }); await refresh(); }
      catch (err) { alert('Could not resolve alert: ' + err.message); }
    }
  });
  $('#clearAll').addEventListener('click', async () => {
    const open = S.data.alerts.filter(a => a.status !== 'Resolved');
    try { await Promise.all(open.map(a => fetch(`/alerts/${encodeURIComponent(a.id)}/resolve`, { method: 'POST', headers: authHeaders() }))); await refresh(); }
    catch (err) { alert('Could not resolve all alerts: ' + err.message); }
  });
  ['#fSev', '#fStat'].forEach(id => $(id).addEventListener('change', renderAlerts));
  $('#addAppBtn').addEventListener('click', () => $('#addDlg').showModal());
  $('#addCancel')?.addEventListener('click', () => { $('#addFormError').hidden = true; $('#addDlg').close(); });
  $('#addForm').addEventListener('submit', async e => {
    e.preventDefault();
    const errorBox = $('#addFormError'); errorBox.hidden = true; errorBox.textContent = '';
    if (e.submitter && e.submitter.value !== 'ok') return;
    const name = $('#addName').value.trim(), url = $('#addUrl').value.trim();
    if (!name || !url) return;
    const submit = e.submitter; submit.disabled = true;
    try {
      const res = await fetch('/applications', { method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify({ name, url, interval_seconds: 60 }) });
      const payload = await res.json();
      if (!res.ok) throw new Error(payload.detail || `HTTP ${res.status}`);
      $('#addForm').reset(); $('#addDlg').close(); S.appId = String(payload.id); await refresh(); showView('live');
    } catch (err) { errorBox.textContent = 'Could not add application: ' + err.message; errorBox.hidden = false; }
    finally { submit.disabled = false; }
  });
  $('#emptyAdd')?.addEventListener('click', () => $('#addDlg').showModal());
  $$('.window-picker [data-win]').forEach(x => x.classList.toggle('active', x.dataset.win === S.win));
  // settings
  const p = S.prefs;
  $('#sInterval').value = p.interval; $('#sPause').checked = p.pause; $('#sHighlight').checked = p.highlight;
  $('#sNotifCrit').checked = p.notifCrit; $('#sNotifHigh').checked = p.notifHigh; $('#sDefWin').value = S.win === 'custom' ? '5m' : S.win;
  const save = () => {
    Object.assign(S.prefs, { interval: +$('#sInterval').value, pause: $('#sPause').checked, highlight: $('#sHighlight').checked, notifCrit: $('#sNotifCrit').checked, notifHigh: $('#sNotifHigh').checked });
    store.set('prefs', S.prefs); startTimer(); renderOverview();
  };
  ['#sInterval', '#sPause', '#sHighlight', '#sNotifCrit', '#sNotifHigh'].forEach(id => $(id).addEventListener('change', save));
  $('#sDefApp').addEventListener('change', e => store.set('defApp', e.target.value));
  $('#sDefWin').addEventListener('change', e => store.set('defWin', e.target.value));
  bindAdaptive();
  window.CloudCartUI?.bind();
  $('#themeBtn').addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  // chat
  $('#chatFab').addEventListener('click', () => { const o = $('#chatPanel'); o.hidden = !o.hidden; if (!o.hidden) $('#chatInput').focus(); });
  $('#chatClose').addEventListener('click', () => { $('#chatPanel').hidden = true; });
  $('#chatClear').addEventListener('click', () => { S.chat = []; renderChat(); });
  $('#chatForm').addEventListener('submit', e => { e.preventDefault(); sendChat($('#chatInput').value); });
  $('#chatChips').innerHTML = SUGGESTIONS.map(q => `<button type="button">${q}</button>`).join('');
  $('#chatChips').addEventListener('click', e => { if (e.target.tagName === 'BUTTON') sendChat(e.target.textContent); });
}

/* ============ Adaptive AI Rules ============ */
// Response shapes this page expects from the backend (change here if your API differs):
// status: {engine, learning, lastTraining, totalRules, autoRules, pending, confidence, lastAdaptation, samples, anomalies, rulesUpdated, newRules, progress}
// rule: {id, name, metric, unit, current, learned, confidence, status, enabled, aiGenerated}
// recommendation: {id, ruleId, metric, unit, from, to, confidence, requiresApproval, observation, why}
// thresholds: {points:[{t, v}], previous, current, recommended}   history entry: {ts, from, to, reason, by}
const fetchAdaptiveStatus = () => request('adaptiveStatus');
const fetchAdaptiveRules = () => request('adaptiveRules');
const fetchAdaptiveRecs = () => request('adaptiveRecommendations');
const fetchAdaptiveThresholds = (id, min) => request('adaptiveThresholds', { id, minutes: min, app: S.appId });

async function loadAdaptive() { // isolated: a failure here must never break the rest of the dashboard
  try {
    const [status, rules, recs] = await Promise.all([fetchAdaptiveStatus(), fetchAdaptiveRules(), fetchAdaptiveRecs()]);
    if (!rules.some(r => r.id === S.adRule)) S.adRule = rules.length ? rules[0].id : null;
    const thr = S.adRule ? await fetchAdaptiveThresholds(S.adRule, minutes()) : null;
    return { status, rules, recs, thr, error: null };
  } catch (e) { console.error(e); return { status: null, rules: [], recs: [], thr: null, error: e.message }; }
}

const dash = v => v == null ? '—' : v;
const fmtTh = (v, u) => v == null ? '—' : v + u;
const fmtWhen = t => t ? new Date(t).toLocaleString() : '—';
const pct = v => v == null ? '—' : v + '%';
function adNotice(text, bad) {
  const n = $('#adNote'); n.textContent = text; n.className = 'notice' + (bad ? ' bad' : ''); n.hidden = false;
  clearTimeout(adNotice.t); adNotice.t = setTimeout(() => { n.hidden = true; }, 7000);
}

function renderAdaptive() {
  const A = S.data.adaptive; if (!A) return;
  const banner = A.error ? `<div><b class="critical">Adaptive engine unreachable</b><p>${esc(A.error)}. The rest of the dashboard is unaffected.</p></div>`
    : false ? `<div><b>Demonstration data</b><p>No adaptive engine or backend is connected, so nothing is being learned. Rules are samples, and values only a trained model can supply (confidence, training time, sample counts) show as "—". Approve, reject, edit, enable and delete act on these sample rules in this page only.</p></div>` : '';
  $('#adBanner').innerHTML = banner; $('#adBanner').hidden = !banner;
  const st = A.status || {}, tile = (l, v, s = '', c = '') => `<div class="tile ${c}"><span>${l}</span><b class="${String(v).length > 9 ? 'txt' : ''}">${v}</b><small>${s}</small></div>`;
  $('#adStatus').innerHTML = [
    tile('AI engine', esc(dash(st.engine))), tile('Learning status', esc(dash(st.learning))), tile('Last training', fmtWhen(st.lastTraining)),
    tile('Total adaptive rules', dash(st.totalRules)), tile('Automatically generated', dash(st.autoRules)),
    tile('Pending approval', dash(st.pending), '', st.pending > 0 ? 'warn' : ''), tile('Model confidence', pct(st.confidence)), tile('Last adaptation', fmtWhen(st.lastAdaptation))].join('');
  $('#adLearn').innerHTML = [
    tile('Telemetry samples analyzed', st.samples == null ? '—' : st.samples.toLocaleString()), tile('Anomalies identified', dash(st.anomalies)),
    tile('Rules updated', dash(st.rulesUpdated)), tile('New rules generated', dash(st.newRules)), tile('Last model training', fmtWhen(st.lastTraining)),
    `<div class="tile"><span>Learning progress</span><b>${pct(st.progress)}</b><div class="bar"><i style="width:${clamp(st.progress || 0, 0, 100)}%"></i></div></div>`].join('');

  const cls = { Active: 'good', 'Pending Approval': 'degraded', Disabled: 'muted' };
  $('#adRules').innerHTML = A.rules.length ? A.rules.map(r => {
    const disp = r.enabled === false ? 'Disabled' : r.status, b = (a, t, c = '') => `<button class="link-btn ${c}" data-ad="${a}" data-id="${esc(r.id)}" type="button">${t}</button>`;
    return `<tr><td><b>${esc(r.name)}</b>${r.aiGenerated ? '<small>AI-generated</small>' : ''}</td><td>${esc(r.metric)}</td>
      <td>${fmtTh(r.current, r.unit)}</td><td>${fmtTh(r.learned, r.unit)}</td><td>${pct(r.confidence)}</td>
      <td><span class="badge ${cls[disp] || ''}">${esc(disp)}</span></td>
      <td class="acts">${b('view', 'View')}${b('edit', 'Edit')}${b('toggle', r.enabled === false ? 'Enable' : 'Disable')}${b('delete', 'Delete', 'danger')}
      ${r.status === 'Pending Approval' ? b('approve', 'Approve', 'ok') + b('reject', 'Reject') : ''}</td></tr>`;
  }).join('') : `<tr><td colspan="7">No adaptive rules returned by the backend yet.</td></tr>`;

  const sel = $('#adRuleSel'), sig = A.rules.map(r => r.id).join();
  if (sel.dataset.sig !== sig) { sel.innerHTML = A.rules.map(r => `<option value="${esc(r.id)}">${esc(r.name)}</option>`).join(''); sel.dataset.sig = sig; }
  if (S.adRule) sel.value = S.adRule;
  const rule = A.rules.find(r => r.id === S.adRule), thr = A.thr;
  $('#adThrSub').textContent = rule ? `${rule.metric}, last ${minutes()} min` : '';
  if (thr && thr.points) {
    const line = (label, v, color, dashArr) => v == null ? null : { label, data: thr.points.map(() => v), borderColor: color, borderDash: dashArr, borderWidth: 1.5 };
    upsertChart('adThr', '#chAdThr', 'line', thr.points.map(p => timeLabel(p.t)), [
      { label: 'Metric history', data: thr.points.map(p => p.v), borderColor: '#C51D26', borderWidth: 2 },
      line('Previous threshold', thr.previous, '#8F8486', [3, 3]), line('Current threshold', thr.current, INK(), []),
      line('AI-recommended', thr.recommended, '#C9822B', [7, 4])].filter(Boolean));
  } else if (S.charts.adThr) { S.charts.adThr.data.datasets = []; S.charts.adThr.update('none'); }

  $('#adRecs').innerHTML = A.recs.length ? A.recs.map(r => `<div class="item s-high"><h3>${esc(r.metric)}: ${r.from}${esc(r.unit)} → ${r.to}${esc(r.unit)}</h3>
    <p><b>What was observed:</b> ${esc(r.observation)}</p><p><b>Why the current rule falls short:</b> ${esc(r.why)}</p>
    <div class="meta"><span>Metric: ${esc(r.metric)}</span><span>Confidence: ${r.confidence == null ? 'not available' : r.confidence + '%'}</span><span>${r.requiresApproval ? 'Requires approval' : 'Applied automatically'}</span></div></div>`).join('')
    : `<div class="empty"><h3>No recommendations</h3><p>Current thresholds match learned behaviour.</p></div>`;
}

async function adAction(act, id) {
  const r = (S.data.adaptive.rules || []).find(x => x.id === id); if (!r) return;
  try {
    if (act === 'view') return showRuleHistory(r);
    if (act === 'edit') { S.adEdit = id; $('#editTitle').textContent = 'Edit ' + r.name; $('#editVal').value = r.current; $('#editReason').value = ''; return $('#editDlg').showModal(); }
    if (act === 'delete') { if (!confirm(`Delete "${r.name}"? This cannot be undone.`)) return; await call('DELETE', 'adaptiveRule', { id }); }
    if (act === 'approve') await call('POST', 'adaptiveApprove', { id });
    if (act === 'reject') await call('POST', 'adaptiveReject', { id });
    if (act === 'toggle') await call('PATCH', 'adaptiveToggle', { id });
    adNotice('Done.'); await refresh();
  } catch (err) { adNotice('Action failed: ' + err.message, true); }
}
async function showRuleHistory(r) {
  const h = await call('GET', 'adaptiveHistory', { id: r.id }, null, () => demoRule(r.id).history);
  $('#histTitle').textContent = r.name + ': history';
  $('#histList').innerHTML = h.length ? h.map(x => `<li><b>${x.from == null ? 'Set to ' + x.to : x.from + ' → ' + x.to}${esc(r.unit)}</b>
    <small>${fmtWhen(x.ts)} · ${esc(x.by || 'system')}</small>${esc(x.reason || '')}</li>`).join('') : '<li>No changes recorded.</li>';
  $('#histDlg').showModal();
}
function bindAdaptive() {
  $('#adRules').addEventListener('click', e => { const b = e.target.closest('[data-ad]'); if (b) adAction(b.dataset.ad, b.dataset.id); });
  $('#adRuleSel').addEventListener('change', e => { S.adRule = e.target.value; refresh(); });
  $('#editForm').addEventListener('submit', async e => {
    if (e.submitter && e.submitter.value !== 'ok') return;
    const id = S.adEdit, threshold = parseFloat($('#editVal').value), reason = $('#editReason').value.trim();
    if (!(threshold > 0) || !reason) return adNotice('Enter a positive threshold and a reason.', true);
    try { // body field names are an assumption: match them to your PUT /adaptive/rules/{id} schema
      await call('PUT', 'adaptiveRule', { id }, { threshold, reason }, () => { const d = demoRule(id); demoLog(d, threshold, reason); d.current = threshold; });
      adNotice('Rule updated.'); await refresh();
    } catch (err) { adNotice('Update failed: ' + err.message, true); }
  });
  const job = (btn, key, label) => $(btn).addEventListener('click', async () => {
    try {
      await call('POST', key, {}, null, () => { throw new Error(`${label} needs the backend and your historical telemetry. It is not available in demo mode.`); });
      adNotice(label + ' requested.'); await refresh();
    } catch (err) { adNotice(err.message, true); }
  });
  job('#adTrain', 'adaptiveTrain', 'Training'); job('#adAnalyze', 'adaptiveAnalyze', 'Analysis');
}

/* ============ Theme (light / dark) ============ */
function chartTheme() {
  Chart.defaults.color = cssVar('--grey'); Chart.defaults.borderColor = cssVar('--rule');
  Object.values(S.charts).forEach(c => Object.values(c.options.scales).forEach(sc => { if (sc.grid && sc.grid.display !== false) sc.grid.color = cssVar('--rule'); }));
}
function applyTheme(t) {
  document.documentElement.dataset.theme = t; store.set('theme', t);
  $('#themeLbl').textContent = t === 'dark' ? 'Light mode' : 'Dark mode'; $('#themeBtn').setAttribute('aria-pressed', String(t === 'dark'));
  chartTheme();
  if (S.data.cep) renderAll();   // redraw charts with theme-aware line colours
  Object.values(S.charts).forEach(c => c.update('none'));
}

/* ============ 11. Init ============ */
const ICONS = {
  overview: '<svg viewBox="0 0 32 32"><rect x="3" y="4" width="26" height="17" rx="2"/><path d="M3 8.5h26M6 6.3h.1M9 6.3h.1"/><path d="M8 18v-4M12 18v-7M16 18v-5M20 18v-8"/><path d="M12 27h8M16 21v6"/><path d="M24.5 11.5l2.2.9v2.2c0 1.6-1 2.7-2.200 3.200-1.200-.5-2.200-1.600-2.200-3.200v-2.200z"/></svg>',
  cloudcart: '<svg viewBox="0 0 32 32"><path d="M5 11h22l-2 16H7z"/><path d="M11 12V8a5 5 0 0 1 10 0v4"/><path d="M11 18h10"/></svg>',
  apps: '<svg viewBox="0 0 32 32"><rect x="4" y="4" width="10" height="10" rx="1.500"/><rect x="18" y="4" width="10" height="10" rx="1.500"/><rect x="4" y="18" width="10" height="10" rx="1.500"/><path d="M18 23h10M23 18v10"/></svg>',
  live: '<svg viewBox="0 0 32 32"><circle cx="16" cy="16" r="12"/><path d="M6 17h5l3-7 4 12 3-5h5"/></svg>',
  ml: '<svg viewBox="0 0 32 32"><circle cx="7" cy="9" r="3"/><circle cx="7" cy="23" r="3"/><circle cx="16" cy="16" r="3"/><circle cx="25" cy="9" r="3"/><circle cx="25" cy="23" r="3"/><path d="M10 10l3.500 4M10 22l3.500-4M19 14l3.500-3.500M19 18l3.500 3.500"/></svg>',
  cep: '<svg viewBox="0 0 32 32"><path d="M4 8h8l4 8 4-8h8"/><path d="M4 24h8l4-8"/><path d="M20 16l4 8h4"/><circle cx="28" cy="8" r="1.500"/><circle cx="28" cy="24" r="1.500"/></svg>',
  alerts: '<svg viewBox="0 0 32 32"><path d="M8 22V14a8 8 0 0 1 16 0v8l2 3H6z"/><path d="M13 28h6"/></svg>',
  adaptive: '<svg viewBox="0 0 32 32"><path d="M5 21a11 11 0 0 1 22 0"/><path d="M16 21l5-8"/><circle cx="16" cy="21" r="2"/><path d="M5 27h22M9 9L6 12M23 9l3 3M16 5v3"/></svg>',
  settings: '<svg viewBox="0 0 32 32"><path d="M5 9h22M5 16h22M5 23h22"/><circle cx="11" cy="9" r="2.500" fill="#C51D26"/><circle cx="21" cy="16" r="2.500" fill="#C51D26"/><circle cx="13" cy="23" r="2.500" fill="#C51D26"/></svg>'
};

document.addEventListener('DOMContentLoaded', () => {
  if (!localStorage.getItem(CONFIG.TOKEN_KEY)) { location.replace('/login.html'); return; }
  $$('[data-icon]').forEach(el => { el.innerHTML = ICONS[el.dataset.icon]; });
  $('#demoBanner').hidden = !false;
  Chart.defaults.font.family = "'DM Sans', sans-serif";
  bind(); applyTheme(store.get('theme', 'light')); startTimer(); refresh();
});
