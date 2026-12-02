(function () {
  'use strict';
  const ROOT = window.CloudCartRoot || document;
  const $ = (selector) => ROOT.querySelector(selector);
  const money = (n) => '$' + Number(n).toFixed(2);
  const API = '/cloudcart/api';
  const api = (path) => API + path;
  const context = () => {
    if (window.CloudCartContext) return window.CloudCartContext;
    const params = new URLSearchParams(window.location.search);
    const applicationId = params.get('application_id');
    return applicationId ? { applicationId, tokenKey: 'token' } : {};
  };
  const token = () => localStorage.getItem(context().tokenKey || 'token');
  let products = [], category = 'All';
  let cart = JSON.parse(sessionStorage.getItem('cc_cart') || '{}');
  let sessionId = sessionStorage.getItem('cc_session') || ('sess_' + Math.random().toString(36).slice(2, 11));
  let searchTimer;
  sessionStorage.setItem('cc_session', sessionId);

  const queueKey = () => `cg_cloudcart_pending_${context().applicationId || 'unknown'}`;
  const eventUrl = () => `/applications/${encodeURIComponent(context().applicationId)}/cloudcart/events`;
  function queuedEvents() {
    const key = queueKey(); const queue = JSON.parse(localStorage.getItem(key) || '[]');
    if (key !== 'cg_cloudcart_pending_unknown') {
      const old = JSON.parse(localStorage.getItem('cg_cloudcart_pending_unknown') || '[]');
      for (const item of old) if (!queue.some((queued) => queued.event_id === item.event_id)) queue.push(item);
      if (old.length) { localStorage.setItem(key, JSON.stringify(queue.slice(-500))); localStorage.removeItem('cg_cloudcart_pending_unknown'); }
    }
    return queue;
  }
  function enqueueEvent(payload) {
    try { const queue = queuedEvents();
      if (!queue.some((item) => item.event_id === payload.event_id)) { if (queue.length >= 500) queue.shift(); queue.push(payload); localStorage.setItem(queueKey(), JSON.stringify(queue)); }
    } catch (error) { console.warn('CloudGuard retry queue is unavailable', error); }
  }
  async function deliverEvent(payload, retryable) {
    if (!context().applicationId || !token()) { if (retryable) enqueueEvent(payload); return false; }
    try {
      const response = await fetch(eventUrl(), { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token() }, body: JSON.stringify(payload) });
      if (response.ok) return true;
      if (retryable && (response.status === 401 || response.status === 408 || response.status === 429 || response.status >= 500)) enqueueEvent(payload);
      else console.warn('CloudGuard event ingestion rejected', response.status);
      return false;
    } catch (error) { if (retryable) enqueueEvent(payload); console.warn('CloudGuard event ingestion unavailable; queued for retry', error); return false; }
  }
  let queueFlushing = false;
  async function flushEventQueue() {
    if (queueFlushing || !context().applicationId || !token()) return;
    queueFlushing = true;
    try {
      const queue = queuedEvents();
      while (queue.length) {
        const first = queue[0];
        const delivered = await deliverEvent(first, false);
        if (!delivered) break;
        queue.shift(); localStorage.setItem(queueKey(), JSON.stringify(queue));
      }
    } catch (error) { console.warn('CloudGuard retry queue could not be read', error); }
    finally { queueFlushing = false; }
  }
  function sendCloudGuardEvent(event, detail, value, session) {
    const eventId = crypto.randomUUID ? crypto.randomUUID() : ('cc_' + Date.now() + '_' + Math.random().toString(36).slice(2));
    const requestId = 'req_' + (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2));
    const traceId = sessionStorage.getItem('cc_trace') || (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2));
    sessionStorage.setItem('cc_trace', traceId);
    const safeDetail = ['product.search', 'payment.attempted', 'checkout.validation_failed'].includes(event) ? null : detail;
    const payload = { event_id: eventId, event, detail: safeDetail, value, session_id: session, request_id: requestId, trace_id: traceId, attributes: { source: 'cloudcart-storefront' } };
    deliverEvent(payload, true).then(() => flushEventQueue());
  }
  window.addEventListener('online', flushEventQueue);
  setInterval(flushEventQueue, 5000);
  async function track(event, detail = '', value = null) {
    try {
      await fetch(api('/events'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ event, detail, value, session_id: sessionId })
      });
    } catch (e) { console.warn('Local telemetry event could not be recorded', e); }
    sendCloudGuardEvent(event, detail, value, sessionId);
  }
  function toast(message) {
    const node = $('#toast'); if (!node) return;
    node.textContent = message; node.classList.add('show'); setTimeout(() => node.classList.remove('show'), 2200);
  }
  async function loadProducts() {
    const q = $('#search').value.trim();
    const response = await fetch(api('/products?q=' + encodeURIComponent(q) + '&category=' + encodeURIComponent(category)));
    const data = await response.json(); products = data.products; renderProducts();
    await track(q ? 'product.search' : 'catalog.loaded', q ? 'Search activity' : 'All products', data.count);
  }
  function renderProducts() {
    const node = $('#products');
    if (!products.length) { node.innerHTML = '<div class="empty-products">No finds match that search. Try another word.</div>'; return; }
    node.innerHTML = products.map((p, i) => `<article class="product-card" style="--delay:${i * 55}ms"><button class="product-art ${p.color}" data-view="${p.id}"><span class="product-tag">${p.tag}</span><span class="product-emoji">${p.emoji}</span><span class="quick-view">QUICK VIEW ↗</span></button><div class="product-info"><div><h3>${p.name}</h3><span>${p.category} · ★ ${p.rating} (${p.reviews})</span></div><strong>${money(p.price)}</strong></div><button class="add-btn" data-add="${p.id}">Add to bag <span>+</span></button></article>`).join('');
  }
  const productsAll = [];
  function persist() { sessionStorage.setItem('cc_cart', JSON.stringify(cart)); updateCart(); }
  function updateCart() {
    const rows = Object.entries(cart).map(([id, qty]) => ({ p: productsAll.find((p) => p.id === id), qty })).filter((x) => x.p);
    const count = rows.reduce((n, x) => n + x.qty, 0), total = rows.reduce((n, x) => n + x.p.price * x.qty, 0);
    $('#cartCount').textContent = count; $('#drawerCount').textContent = '(' + count + ')';
    $('#subtotal').textContent = money(total); const checkoutTotal = $('#checkoutTotal'); if (checkoutTotal) checkoutTotal.textContent = money(total);
    $('#cartItems').innerHTML = rows.length ? rows.map(({ p, qty }) => `<div class="cart-line"><div class="cart-thumb ${p.color}">${p.emoji}</div><div class="cart-desc"><b>${p.name}</b><small>${money(p.price)}</small><div class="qty"><button data-qty="${p.id}" data-delta="-1">−</button><span>${qty}</span><button data-qty="${p.id}" data-delta="1">+</button></div></div><button class="remove" data-remove="${p.id}">×</button></div>`).join('') : '<div class="cart-empty"><span>🛍️</span><b>Your bag is taking a breather.</b><small>Add something lovely to get started.</small></div>';
    $('#checkoutBtn').disabled = !count;
  }
  function openCart() { $('#overlay').classList.add('show'); $('#drawer').classList.add('open'); track('cart.viewed', 'Shopping bag opened'); }
  function closeCart() { $('#overlay').classList.remove('show'); $('#drawer').classList.remove('open'); }
  function add(id) { cart[id] = (cart[id] || 0) + 1; persist(); const p = productsAll.find((x) => x.id === id); track('cart.add', p.name, cart[id]); toast(p.name + ' added to your bag'); }
  function openCheckout() { if (!Object.keys(cart).length) return; closeCart(); $('#checkoutModal').classList.add('show'); track('checkout.started', 'Checkout opened'); }
  async function placeOrder() {
    const name = $('#customerName').value.trim(), email = $('#customerEmail').value.trim(), city = $('#customerCity').value.trim();
    if (name.length < 2 || !email.includes('@') || city.length < 2) { toast('Please complete all checkout details'); track('checkout.validation_failed', 'Missing or invalid customer details'); return; }
    const btn = $('#placeOrder'); btn.disabled = true; btn.textContent = 'Processing demo order…';
    track('payment.attempted', 'Simulated payment — no charge');
    try {
      const response = await fetch(api('/checkout'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: sessionId, items: Object.entries(cart).map(([id, qty]) => ({ id, qty })), name, email, city }) });
      const data = await response.json(); if (!response.ok) throw Error(data.detail || 'Checkout failed');
      $('#checkoutForm').hidden = true; $('#orderSuccess').hidden = false;
      $('#orderSuccess').innerHTML = `<div class="success-mark">✓</div><h3>That’s a wrap, ${name.split(' ')[0]}.</h3><p>Your demo order is confirmed. No payment was taken.</p><div class="order-number">${data.order.order_id}</div><p class="order-total">Order total <strong>${money(data.order.total)}</strong></p><button class="primary-btn full" id="doneBtn">Back to shopping ↗</button>`;
      $('#doneBtn').onclick = () => {
        if (window.CloudCartRoot) { $('#checkoutModal').classList.remove('show'); $('#checkoutForm').hidden = false; $('#orderSuccess').hidden = true; loadProducts(); }
        else location.href = '/cloudcart/?application_id=' + encodeURIComponent(context().applicationId || '');
      };
      cart = {}; persist(); track('checkout.completed', data.order.order_id, data.order.total); track('order.completed', data.order.order_id, data.order.total);
    } catch (e) { toast(e.message); track('checkout.failed', e.message); }
    finally { btn.disabled = false; btn.innerHTML = 'Pay securely · <span id="checkoutTotal">' + money(Object.entries(cart).reduce((sum, [id, qty]) => sum + (productsAll.find((p) => p.id === id)?.price || 0) * qty, 0)) + '</span>'; }
  }
  $('#products').addEventListener('click', (event) => {
    const addBtn = event.target.closest('[data-add]'), viewBtn = event.target.closest('[data-view]');
    if (addBtn) add(addBtn.dataset.add);
    if (viewBtn) { const p = productsAll.find((x) => x.id === viewBtn.dataset.view); track('product.viewed', p.name, p.price); toast(p.name + ' · ' + p.description); }
  });
  $('#filters').addEventListener('click', (event) => {
    const button = event.target.closest('[data-cat]'); if (!button) return;
    category = button.dataset.cat; ROOT.querySelectorAll('.filter').forEach((x) => x.classList.toggle('active', x === button)); loadProducts(); track('catalog.filtered', category);
  });
  $('#search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadProducts, 250); });
  $('#searchFocus').onclick = () => { $('#search').focus(); ROOT.querySelector('#shop').scrollIntoView({ behavior: 'smooth' }); };
  $('#cartOpen').onclick = openCart; $('#cartClose').onclick = closeCart; $('#overlay').onclick = closeCart;
  $('#checkoutBtn').onclick = openCheckout; $('#checkoutClose').onclick = () => $('#checkoutModal').classList.remove('show'); $('#placeOrder').onclick = placeOrder;
  $('#cartItems').addEventListener('click', (event) => {
    const quantity = event.target.closest('[data-qty]'), remove = event.target.closest('[data-remove]');
    if (quantity) { const id = quantity.dataset.qty; cart[id] = (cart[id] || 0) + Number(quantity.dataset.delta); if (cart[id] <= 0) delete cart[id]; persist(); track('cart.quantity_changed', id, cart[id] || 0); }
    if (remove) { delete cart[remove.dataset.remove]; persist(); track('cart.item_removed', remove.dataset.remove); }
  });
  (async () => {
    await fetch(api('/health')).then((r) => r.json());
    await track('session.started', 'Shopping session opened');
    const data = await fetch(api('/products')).then((r) => r.json());
    productsAll.push(...data.products); products = data.products; renderProducts(); updateCart(); await track('catalog.loaded', 'Initial catalogue', products.length);
  })();
})();
