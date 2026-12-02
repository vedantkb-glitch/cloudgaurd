(function () {
  'use strict';
  const $ = (selector, root = document) => root.querySelector(selector);
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const state = { appId: null, timer: null, shadow: null, shopLoading: false, lastOverview: null };
  const headers = () => {
    const token = localStorage.getItem('token');
    return token ? { Authorization: 'Bearer ' + token } : {};
  };
  async function api(path) {
    const response = await fetch(path, { headers: headers() });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Request failed (${response.status})`);
    }
    return response.json();
  }
  function selectedAppId() {
    const app = window.CloudGuardState && window.CloudGuardState.data.apps.find((x) => x.builtin_key === 'cloudcart');
    return app ? String(app.id) : null;
  }
  function setStatus(label, connected) {
    const node = $('#ccStatus');
    node.textContent = label;
    node.className = 'cc-status ' + (connected ? 'is-up' : 'is-down');
  }
  function showPanel(panel) {
    document.querySelectorAll('[data-cctab]').forEach((b) => b.classList.toggle('active', b.dataset.cctab === panel));
    document.querySelectorAll('[data-ccpanel]').forEach((p) => { p.hidden = p.dataset.ccpanel !== panel; });
    if (panel === 'shop') mountStorefront().catch(showError);
    if (panel !== 'shop') refresh();
  }
  function showError(error) {
    const node = $('#ccError'); if (!node) return;
    node.hidden = false; node.textContent = error.message || String(error);
  }
  async function refresh() {
    state.appId = state.appId || selectedAppId();
    if (!state.appId) return;
    try {
      const data = await api(`/applications/${encodeURIComponent(state.appId)}/cloudcart/overview`);
      state.lastOverview = data; $('#ccError').hidden = true; setStatus(`${data.service_status} · ${data.telemetry_status.replaceAll('_', ' ')}`, data.service_status === 'connected');
      $('#ccNewTab').href = `/cloudcart/?application_id=${encodeURIComponent(state.appId)}`;
      $('#ccFullDashboard').href = `/dashboard.html?application_id=${encodeURIComponent(state.appId)}&view=live`;
      const cpu = data.runtime.cpu_percent == null ? 'N/A' : `${Number(data.runtime.cpu_percent).toFixed(1)}%`;
      const mem = data.runtime.memory_percent == null ? 'N/A' : `${Number(data.runtime.memory_percent).toFixed(2)}%`;
      const latency = data.runtime.average_latency_ms == null ? 'N/A' : `${Number(data.runtime.average_latency_ms).toFixed(1)} ms`;
      const reqRate = data.runtime.requests_per_min == null ? '0' : Number(data.runtime.requests_per_min).toFixed(1);
      const errorCount = Number(data.runtime.http_4xx || 0) + Number(data.runtime.http_5xx || 0);
      const errorRate = Number(data.runtime.requests_last_minute) ? `${(100 * errorCount / Number(data.runtime.requests_last_minute)).toFixed(2)}%` : '0%';
      const uptime = `${Math.floor((data.runtime.uptime_seconds || 0) / 60)} min`;
      const statusCodes = Object.entries(data.runtime.status_codes || {}).map(([code, count]) => `${code}: ${count}`).join(', ') || 'No requests yet';
      const agent = data.agent || { status: 'not_installed' };
      const hostCpu = agent.cpu == null ? 'N/A' : `${Number(agent.cpu).toFixed(1)}%`;
      const hostMemory = agent.memory == null ? 'N/A' : `${Number(agent.memory).toFixed(1)}%`;
      const hostDisk = agent.disk == null ? 'N/A' : `${Number(agent.disk).toFixed(1)}%`;
      const cards = [
        ['Application status', data.health], ['Service', data.service_status], ['Host agent', agent.status.replaceAll('_', ' ')], ['Agent CPU', hostCpu], ['Agent memory', hostMemory], ['Agent disk', hostDisk], ['Requests / min', reqRate],
        ['Average latency', latency], ['Error rate', errorRate], ['CPU (process)', cpu],
        ['Memory (process)', mem], ['Shopping events', data.total_events], ['Successful orders', data.successful_orders],
        ['Cart conversion', `${data.conversion_rate}%`], ['Uptime', uptime],
        ['Last telemetry', data.last_telemetry ? new Date(data.last_telemetry).toLocaleString() : 'Waiting for activity']
      ];
      $('#ccOverviewCards').innerHTML = cards.map(([name, value]) => `<div class="cc-stat"><span>${esc(name)}</span><b>${esc(value)}</b></div>`).join('');
      $('#ccMetricCards').innerHTML = [
        ['HTTP request count', data.runtime.request_count], ['Request rate', `${reqRate} / min`], ['Average response latency', latency],
        ['HTTP 4xx (rolling minute)', data.runtime.http_4xx], ['HTTP 5xx (rolling minute)', data.runtime.http_5xx],
        ['CloudCart process CPU', cpu], ['CloudCart process memory', mem], ['Agent host CPU', hostCpu], ['Agent host memory', hostMemory], ['Agent host disk', hostDisk], ['Agent network I/O', agent.network_in == null && agent.network_out == null ? 'N/A' : `${Number(agent.network_in || 0).toFixed(1)} in / ${Number(agent.network_out || 0).toFixed(1)} out B/s`], ['HTTP status codes (60 sec)', statusCodes], ['Application uptime', uptime]
      ].map(([name, value]) => `<div class="cc-stat"><span>${esc(name)}</span><b>${esc(value ?? 'N/A')}</b></div>`).join('');
      const counts = Object.entries(data.event_counts || {}).sort((a, b) => b[1] - a[1]);
      $('#ccBreakdown').innerHTML = counts.length ? counts.map(([name, count]) => `<div class="cc-count"><span>${esc(name)}</span><b>${count}</b></div>`).join('') : '<p class="cc-empty">No CloudCart events yet. Use the shopping page to generate real events.</p>';
      const samples = data.metrics || [];
      $('#ccMetricSamples').innerHTML = samples.length ? samples.slice(-12).reverse().map((m) => `<tr><td>${new Date(m.t).toLocaleString()}</td><td>${m.requests_per_min ?? '—'}</td><td>${m.latency_ms == null ? '—' : Number(m.latency_ms).toFixed(2)}</td><td>${m.http_4xx ?? '—'}</td><td>${m.http_5xx ?? '—'}</td><td>${m.cpu_percent == null ? 'N/A' : Number(m.cpu_percent).toFixed(1) + '%'}</td><td>${m.memory_percent == null ? 'N/A' : Number(m.memory_percent).toFixed(2) + '%'}</td><td>${m.agent_cpu == null ? 'N/A' : Number(m.agent_cpu).toFixed(1) + '%'}</td><td>${m.agent_memory == null ? 'N/A' : Number(m.agent_memory).toFixed(1) + '%'}</td><td>${m.agent_disk == null ? 'N/A' : Number(m.agent_disk).toFixed(1) + '%'}</td><td>${esc(JSON.stringify(m.status_codes || {}))}</td></tr>`).join('') : '<tr><td colspan="11" class="cc-empty">No persisted metric samples yet.</td></tr>';
      $('#ccLastTelemetry').textContent = data.last_telemetry ? new Date(data.last_telemetry).toLocaleString() : 'No successful telemetry ingestion yet.';
      await refreshEvents();
      if (document.querySelector('[data-ccpanel="insights"]') && !document.querySelector('[data-ccpanel="insights"]').hidden) await refreshInsights(data);
    } catch (error) { showError(error); setStatus('Unavailable', false); }
  }
  async function refreshEvents() {
    if (!state.appId) return;
    const rows = await api(`/applications/${encodeURIComponent(state.appId)}/cloudcart/events?limit=100`);
    const markup = rows.length ? rows.map((row) => `<tr><td>${esc(row.event)}</td><td>${esc(row.detail || '—')}${row.value == null ? '' : ' · ' + esc(row.value)}<small class="cc-attrs">${esc(JSON.stringify(row.attributes || {}))}</small></td><td>${esc(row.session_id.slice(0, 14))}</td><td>${esc(row.request_id || '—')}</td><td>${esc(row.trace_id || '—')}</td><td>${esc(new Date(row.at).toLocaleString())}</td></tr>`).join('') : '<tr><td colspan="6" class="cc-empty">No events have been persisted for this application.</td></tr>';
    document.querySelectorAll('[data-cc-eventrows]').forEach((node) => { node.innerHTML = markup; });
  }
  async function refreshInsights(data) {
    const target = $('#ccInsights'); if (!target || !state.appId) return;
    try {
      const [anomalies, cep] = await Promise.all([
        api(`/applications/${encodeURIComponent(state.appId)}/anomalies`),
        api(`/applications/${encodeURIComponent(state.appId)}/cep?minutes=60`)
      ]);
      const enough = (data.telemetry_samples || 0) >= 40;
      const anomalyText = anomalies.length ? anomalies.map((a) => `<div class="cc-insight"><b>${esc(a.sev)} · ${esc(a.metric)}</b><p>${esc(a.why)}</p><small>${new Date(a.ts).toLocaleString()}</small></div>`).join('') : `<p>${enough ? 'The trained IsolationForest returned no new anomaly candidates.' : `IsolationForest needs at least 40 persisted CloudCart metric samples before it can score new telemetry. Persisted samples: ${data.telemetry_samples || 0}.`}</p>`;
      target.innerHTML = `<div class="cc-insight"><b>CloudGuard observed-data CEP: ${esc(cep.category)} (${esc(cep.pct)}%)</b><p>${(cep.patterns || []).map(esc).join('<br>')}</p><small>Explainable observed-trend score, not a calibrated failure probability.</small></div>${anomalyText}`;
    } catch (error) { target.textContent = 'AI insights are unavailable: ' + error.message; }
  }
  async function mountStorefront() {
    if (state.shadow || state.shopLoading) return;
    state.shopLoading = true;
    try {
      const host = $('#cloudcartMount');
      const shadow = host.attachShadow({ mode: 'open' }); state.shadow = shadow;
      const fonts = document.createElement('link'); fonts.rel = 'stylesheet'; fonts.href = 'https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@400;500;600;700;800&display=swap'; shadow.appendChild(fonts);
      const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/cloudcart/static/style.css'; shadow.appendChild(css);
      const base = document.createElement('style'); base.textContent = ':host{display:block;min-height:80vh;background:#faf9f6;color:#25251f;font-family:"DM Sans",sans-serif}*{box-sizing:border-box}'; shadow.appendChild(base);
      const response = await fetch('/cloudcart/embed'); if (!response.ok) throw new Error('CloudCart storefront could not be loaded.');
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      const template = document.createElement('template'); template.innerHTML = doc.body.innerHTML;
      template.content.querySelectorAll('script,link[rel="stylesheet"]').forEach((node) => node.remove());
      shadow.appendChild(template.content);
      const tab = $('#ccNewTab');
      shadow.addEventListener('click', (event) => {
        const link = event.target.closest('a[href="/cloudcart/telemetry"]');
        if (link) { event.preventDefault(); showPanel('telemetry'); }
      });
      window.CloudCartRoot = shadow;
      window.CloudCartContext = { applicationId: state.appId, tokenKey: 'token' };
      const script = document.createElement('script'); script.src = '/cloudcart/static/app.js';
      script.onload = () => { state.shopLoading = false; };
      script.onerror = () => { state.shopLoading = false; showError(new Error('CloudCart shopping script failed to load.')); };
      document.body.appendChild(script);
      window.CloudCartShopLoaded = true;
    } catch (error) { state.shopLoading = false; showError(error); }
  }
  function open(panel = 'overview', appId = null) {
    state.appId = appId || selectedAppId();
    if (!state.appId) { showError(new Error('CloudCart is not registered for this account yet. Refresh the dashboard.')); return; }
    const select = $('#appSelect'); if (select) select.value = state.appId;
    if (window.CloudGuardState) window.CloudGuardState.appId = String(state.appId);
    window.CloudCartContext = { applicationId: state.appId, tokenKey: 'token' };
    document.querySelectorAll('.view').forEach((view) => view.classList.toggle('active', view.id === 'view-cloudcart'));
    document.querySelectorAll('#sidebar button').forEach((button) => button.classList.toggle('active', button.dataset.view === 'cloudcart'));
    if (window.history && location.pathname !== '/applications/cloudcart') history.replaceState({}, '', '/applications/cloudcart');
    showPanel(panel); refresh();
    clearInterval(state.timer); state.timer = setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  }
  function bind() {
    const tabs = document.querySelector('#ccTabs');
    if (tabs) tabs.addEventListener('click', (event) => { const button = event.target.closest('[data-cctab]'); if (button) showPanel(button.dataset.cctab); });
    document.querySelector('#ccRefresh')?.addEventListener('click', refresh);
  }
  window.CloudCartUI = { open, showPanel, refresh, bind, deactivate: () => clearInterval(state.timer), activate: () => { if (!state.appId) open(); } };
})();
