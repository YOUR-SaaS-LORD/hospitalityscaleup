/* Browser-side pairing and LAN order bridge for Sellence. */
(() => {
  'use strict';
  const context = window.HS_LOCAL_HUB_CONTEXT || {};
  const tenant = String(context.tenant_id || '').toUpperCase();
  const role = context.role === 'department' ? 'department' : 'customer';
  const department = String(context.department || '').trim().toLowerCase();
  if (!tenant) return;

  const key = 'hs-local-hub:' + tenant + ':' + role + (role === 'department' ? ':' + department : '');
  const readConfig = () => {
    try { return JSON.parse(localStorage.getItem(key) || '{}'); }
    catch (_) { return {}; }
  };
  const saveConfig = value => localStorage.setItem(key, JSON.stringify(value));
  const normalizedBase = value => String(value || '').trim().replace(/\/+$/, '');
  const authFetch = async (path, options = {}) => {
    const config = readConfig();
    if (!config.url || !config.token) throw new Error('Local Hub has not been paired on this device.');
    const response = await fetch(config.url + path, {
      ...options,
      headers: {
        ...(options.headers || {}),
        Authorization: 'Bearer ' + config.token,
        'X-HS-Client-Role': role,
        ...(role === 'department' ? {'X-HS-Department': department} : {}),
        ...(options.body ? {'Content-Type': 'application/json'} : {})
      },
      cache: 'no-store'
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data || data.success !== true) {
      throw new Error((data && data.error) || ('Local Hub request failed (' + response.status + ').'));
    }
    return data;
  };

  function showNotice(message, error = false) {
    let el = document.getElementById('hs-local-hub-notice');
    if (!el) {
      el = document.createElement('div');
      el.id = 'hs-local-hub-notice';
      el.setAttribute('role', 'status');
      el.setAttribute('aria-live', 'polite');
      el.style.cssText = 'position:fixed;left:12px;right:12px;bottom:12px;z-index:100000;padding:12px 15px;border-radius:10px;background:#123b35;color:white;box-shadow:0 5px 22px #0003;font:600 14px/1.4 Arial,sans-serif';
      document.body.appendChild(el);
    }
    el.style.background = error ? '#9b2c2c' : '#123b35';
    el.textContent = message;
    window.clearTimeout(el._hideTimer);
    el._hideTimer = window.setTimeout(() => el.remove(), 9000);
  }

  function consumePairingLink() {
    const params = new URLSearchParams(window.location.search);
    const secretParams = new URLSearchParams(String(window.location.hash || '').replace(/^#/, ''));
    const linkTenant = String(params.get('hs_hub_tenant') || '').toUpperCase();
    const linkRole = String(params.get('hs_hub_role') || '');
    const linkDepartment = String(params.get('hs_hub_department') || '').trim().toLowerCase();
    const linkUrl = normalizedBase(secretParams.get('hs_hub_url') || '');
    const linkToken = String(secretParams.get('hs_hub_token') || '').trim();
    if (!linkTenant && !linkToken) return;
    ['hs_hub_tenant','hs_hub_role','hs_hub_department'].forEach(name => params.delete(name));
    const cleanQuery = params.toString();
    history.replaceState({}, document.title, window.location.pathname + (cleanQuery ? '?' + cleanQuery : ''));
    if (linkTenant !== tenant || !/^https:\/\/hospitality-hub\.local$/i.test(linkUrl) || !linkToken || !['customer','department'].includes(linkRole)) {
      showNotice('This Local Hub pairing link is invalid or belongs to another business.', true);
      return;
    }
    const pendingKey = 'hs-local-hub-pending:' + tenant;
    const pending = {role:linkRole,department:linkDepartment,url:linkUrl,token:linkToken};
    if (linkRole === 'department' && !linkDepartment) {
      showNotice('This department pairing link is incomplete.', true);
      return;
    }
    if (role === linkRole && (role !== 'department' || department === linkDepartment)) {
      saveConfig({url:linkUrl,token:linkToken});
      localStorage.removeItem(pendingKey);
      showNotice('Local Hub details saved. Checking the business hub…');
      fetch(linkUrl + '/health', {cache:'no-store'}).then(r => r.json()).then(health => {
        if (!health.success || String(health.tenant_id || '').toUpperCase() !== tenant) throw new Error('The Local Hub is not reachable or belongs to another business.');
        return authFetch('/api/v1/pairing/test');
      }).then(() => showNotice('This device is securely paired with the business Local Hub.'))
        .catch(error => showNotice(error.message || 'Pairing saved, but the Local Hub could not be reached yet.', true));
    } else {
      localStorage.setItem(pendingKey, JSON.stringify(pending));
      showNotice('Pairing link saved. Sign in to the matching ' + (linkRole === 'department' ? linkDepartment + ' department' : 'customer') + ' account on this device to finish pairing.');
    }
  }

  function applyPendingPairing() {
    const pendingKey = 'hs-local-hub-pending:' + tenant;
    let pending;
    try { pending = JSON.parse(localStorage.getItem(pendingKey) || 'null'); } catch (_) { pending = null; }
    if (!pending || pending.role !== role || (role === 'department' && pending.department !== department)) return;
    saveConfig({url:pending.url,token:pending.token});
    localStorage.removeItem(pendingKey);
    showNotice('Saved Local Hub pairing for this device. Checking connection…');
    fetch(pending.url + '/health', {cache:'no-store'}).then(r => r.json()).then(health => {
      if (!health.success || String(health.tenant_id || '').toUpperCase() !== tenant) throw new Error('The Local Hub is not reachable or belongs to another business.');
      return authFetch('/api/v1/pairing/test');
    }).then(() => showNotice('This device is securely paired with the business Local Hub.'))
      .catch(error => showNotice(error.message || 'Pairing saved, but the Local Hub could not be reached yet.', true));
  }

  async function submitForm(form) {
    const config = readConfig();
    if (!config.url || !config.token) return false;
    const body = new FormData(form);
    const orderId = body.get('_offline_event_id') || (crypto.randomUUID ? crypto.randomUUID() : (Date.now() + '-' + Math.random().toString(16).slice(2)));
    body.set('tenant_id', tenant);
    body.set('_offline_event_id', orderId);
    const cart = JSON.parse(String(body.get('cart_data') || '[]'));
    const preview = {
      customer_name: String(body.get('customer_name') || ''),
      contacts: String(body.get('contacts') || ''),
      order_type: String(body.get('order_type') || ''),
      zone: String(body.get('zone') || ''),
      delivery_point: String(body.get('delivery_point') || ''),
      timestamp: new Date().toISOString(),
      items: Array.isArray(cart) ? cart.map(item => ({
        name: String(item.name || ''),
        department: String(item.department || 'general').trim().toLowerCase(),
        qty: Number(item.qty || 1),
        price: Number(item.price || 0)
      })).filter(item => item.name && item.qty > 0) : []
    };
    if (!preview.items.length) throw new Error('The cart is empty.');
    const entries = Array.from(body.entries()).map(([k,v]) => [k, String(v)]);
    const data = await authFetch('/api/v1/orders', {
      method:'POST',
      body:JSON.stringify({tenant_id:tenant,order_id:orderId,entries,preview,identity_token:context.identity_token || ''})
    });
    return data;
  }
  window.HospitalityLocalHub = {submitForm, isPaired:() => !!(readConfig().url && readConfig().token)};

  function safeText(value) { return String(value == null ? '' : value); }
  function buildDepartmentPanel() {
    if (role !== 'department' || document.getElementById('hs-local-hub-orders')) return;
    const panel = document.createElement('section');
    panel.id = 'hs-local-hub-orders';
    panel.style.cssText = 'margin:16px 0;padding:16px;border:2px solid #087f70;border-radius:12px;background:#f0faf7;color:#173b35';
    const title = document.createElement('h2'); title.textContent = 'Local Hub Orders';
    const note = document.createElement('p'); note.textContent = 'Orders received over the business LAN. Cloud synchronization status is shown on each order.';
    note.style.cssText = 'font-size:13px;color:#52635e';
    const list = document.createElement('div'); list.id = 'hs-local-hub-order-list';
    panel.append(title,note,list);
    const anchor = document.querySelector('.department-title') || document.querySelector('.top-bar') || document.body.firstChild;
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(panel, anchor.nextSibling);
    else document.body.prepend(panel);
  }

  function renderDepartmentOrders(orders) {
    buildDepartmentPanel();
    const list = document.getElementById('hs-local-hub-order-list');
    if (!list) return;
    list.replaceChildren();
    if (!orders.length) {
      const empty = document.createElement('p'); empty.textContent = 'No Local Hub orders are currently queued.'; list.appendChild(empty); return;
    }
    orders.forEach(entry => {
      const order = entry.order || {};
      if (entry.synced && entry.cloud_order_id && Array.from(document.querySelectorAll('.order-card')).some(card => (card.innerText || '').includes(entry.cloud_order_id))) return;
      const card = document.createElement('article');
      card.dataset.orderId = entry.order_id;
      card.style.cssText = 'margin:10px 0;padding:12px;border:1px solid #c8ded7;border-radius:9px;background:white';
      const heading = document.createElement('strong'); heading.textContent = 'Order ' + entry.order_id;
      const state = document.createElement('span'); state.textContent = ' · ' + entry.status + (entry.synced ? ' · Cloud synced' : ' · Waiting for cloud');
      if (entry.sync_error) { const syncError=document.createElement('p'); syncError.textContent='Cloud sync needs attention: ' + entry.sync_error; syncError.style.cssText='color:#9b2c2c;font-size:12px;font-weight:600'; card.appendChild(syncError); }
      const customer = document.createElement('p'); customer.textContent = 'Customer: ' + safeText(order.customer_name) + ' · Contact: ' + safeText(order.contacts);
      const location = document.createElement('p'); location.textContent = order.order_type === 'delivery' ? 'Delivery: ' + safeText(order.delivery_point) : 'Zone: ' + safeText(order.zone);
      const items = document.createElement('ul');
      (order.items || []).forEach(item => { const li=document.createElement('li'); li.textContent=safeText(item.qty) + ' × ' + safeText(item.name); items.appendChild(li); });
      const controls = document.createElement('div'); controls.style.cssText = 'display:flex;gap:8px;flex-wrap:wrap';
      ['Preparing','Ready','Served'].forEach(status => {
        const action = document.createElement('button'); action.type='button'; action.textContent=status; action.style.cssText='padding:8px 12px;border:0;border-radius:7px;background:#087f70;color:white;font-weight:700';
        action.disabled = entry.status === status || entry.status === 'Served' || entry.status === 'Cancelled';
        action.addEventListener('click', async () => {
          try {
            await authFetch('/api/v1/orders/' + encodeURIComponent(entry.order_id) + '/status', {method:'PATCH',body:JSON.stringify({department,status})});
            showNotice('Local Hub order status updated.');
            loadDepartmentOrders();
          } catch(error) { showNotice(error.message,true); }
        });
        controls.appendChild(action);
      });
      card.append(heading,state,customer,location,items,controls);
      list.appendChild(card);
    });
  }

  let pollBusy = false;
  async function loadDepartmentOrders() {
    if (role !== 'department' || pollBusy || !readConfig().url) return;
    pollBusy = true;
    try {
      const data = await authFetch('/api/v1/orders?department=' + encodeURIComponent(department) + '&limit=100');
      renderDepartmentOrders(data.orders || []);
    } catch (_) {
      // The ordinary cloud dashboard remains usable; pairing can be fixed from the Local Hub button.
    } finally { pollBusy = false; }
  }

  let autoConnectBusy = false;
  let autoConnectTimer = null;
  let autoConnectFailures = 0;
  let hubWasConnected = false;
  let lastConnectionNotice = "";
  function scheduleHubRetry(delay) {
    window.clearTimeout(autoConnectTimer);
    autoConnectTimer = window.setTimeout(autoConnectLocalHub, delay);
  }
  async function timedFetch(url, options = {}, timeoutMs = 7000) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try { return await fetch(url, {...options, signal:controller.signal}); }
    finally { window.clearTimeout(timer); }
  }
  async function autoConnectLocalHub() {
    if (autoConnectBusy || !navigator.onLine || document.hidden) return;
    autoConnectBusy = true;
    let connected = false;
    try {
      const response = await timedFetch("/api/" + encodeURIComponent(tenant) + "/local-hub/device-config", {
        credentials: "same-origin", cache: "no-store", headers: {"Accept": "application/json"}
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data || data.success !== true) {
        if (response.status === 403 && data && /not enabled/i.test(data.error || "")) {
          autoConnectFailures = 0;
          hubWasConnected = false;
          return;
        }
        throw new Error((data && data.error) || "Could not obtain this business Local Hub connection.");
      }
      const hubUrl = normalizedBase(data.hub_url);
      if (String(data.tenant_id || "").toUpperCase() !== tenant ||
          !/^https:\/\/sellence-hub\.local$/i.test(hubUrl) ||
          !data.token || data.role !== role ||
          (role === "department" && String(data.department || "").trim().toLowerCase() !== department)) {
        throw new Error("The Local Hub returned a mismatched business or department identity.");
      }
      saveConfig({url:hubUrl, token:String(data.token)});
      const healthResponse = await timedFetch(hubUrl + "/health", {cache:"no-store", mode:"cors"});
      if (!healthResponse.ok) throw new Error("The Local Hub health check returned HTTP " + healthResponse.status + ".");
      const health = await healthResponse.json();
      if (!health.success || String(health.tenant_id || "").toUpperCase() !== tenant) {
        throw new Error("The discovered Local Hub does not match this business.");
      }
      await authFetch("/api/v1/pairing/test");
      connected = true;
      autoConnectFailures = 0;
      if (!hubWasConnected) showNotice("Connected to this business Local Hub automatically.");
      hubWasConnected = true;
      if (role === "department") loadDepartmentOrders();
    } catch (error) {
      autoConnectFailures = Math.min(autoConnectFailures + 1, 8);
      const message = error && error.name === "AbortError" ? "Local Hub discovery timed out." :
        (error.message || "Local Hub connection is temporarily unavailable.");
      if (hubWasConnected || (lastConnectionNotice !== message && autoConnectFailures === 1)) {
        showNotice(message + " The app will retry automatically.", true);
        lastConnectionNotice = message;
      }
      hubWasConnected = false;
    } finally {
      autoConnectBusy = false;
      if (!connected && navigator.onLine) {
        const delay = Math.min(5000 * Math.pow(2, Math.max(0, autoConnectFailures - 1)), 120000);
        scheduleHubRetry(delay);
      } else if (connected) {
        scheduleHubRetry(60000);
      }
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    autoConnectLocalHub();
    window.addEventListener('online', () => { autoConnectFailures = 0; scheduleHubRetry(500); });
    window.addEventListener('offline', () => window.clearTimeout(autoConnectTimer));
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) { autoConnectFailures = 0; scheduleHubRetry(500); }
    });
    if (role === 'department') {
      buildDepartmentPanel();
      loadDepartmentOrders();
      window.setInterval(loadDepartmentOrders, 5000);
    }
  });
})();
