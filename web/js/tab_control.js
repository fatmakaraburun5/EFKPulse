/* EFKPulse — Tarayıcı & Sekme Kontrolü / Kontrol Merkezi
   Açık tarayıcı pencereleri ve sekmeleri, çalışan uygulamalar ve hızlı toplu işlemler. */
(function () {
  'use strict';

  const EFK = window.EFK;
  const {
    icon, escapeHtml, apiCall, toast, Modal, Prefs,
    fmtBytes, fmtNum, fmtTime, fmtDate, num, clamp
  } = EFK;
  const State = EFK.State;

  const VIEWS = ['browsers', 'apps', 'bulk'];
  const SAFETY_VALUES = ['all', 'safe', 'caution', 'protected'];
  const initialView = Prefs.get('tabsView', 'browsers');

  const T = {
    built: false,
    view: VIEWS.includes(initialView) ? initialView : 'browsers',
    data: null,
    loading: false,
    error: null,
    lastLoaded: 0,
    prefetched: false,
    closingTabs: new Set(),
    closingWindows: new Set(),
    bulkBusy: null,
    lastAction: null,
    appsLoading: false,
    appsError: null,
    lastProcessesAt: 0,
    timersStarted: false,
    apps: { search: '', safety: 'all' }
  };

  // =========================================================================== küçük yardımcılar
  function setHtmlIfChanged(el, html) {
    if (!el) return;
    if (el.dataset.sig === html) return;
    el.dataset.sig = html;
    el.innerHTML = html;
  }

  function setTextIfChanged(id, value) {
    const el = document.getElementById(id);
    if (!el) return;
    const text = String(value);
    if (el.textContent !== text) el.textContent = text;
  }

  function numOrNull(value) {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  function isAnyBusy() {
    return !!(T.closingTabs.size || T.closingWindows.size || T.bulkBusy);
  }

  function isModalOpen() {
    const root = document.getElementById('modal-root');
    return !!(root && root.classList.contains('open'));
  }

  function lastActiveLabel(ms) {
    if (!ms) return 'Bilinmiyor';
    const diff = Math.max(0, Date.now() - Number(ms));
    const mins = Math.floor(diff / 60000);
    if (mins < 1) return 'Şu an aktif';
    if (mins === 1) return '1 dk önce';
    if (mins < 60) return `${mins} dk önce`;
    const hours = Math.floor(mins / 60);
    if (hours < 24) return `${hours} sa önce`;
    return `${Math.floor(hours / 24)} gün önce`;
  }

  function safetyBadgeHtml(g) {
    const safety = g && g.safety;
    if (safety === 'safe') return `<span class="badge badge-safe">${icon('shield-check')} ${escapeHtml(g.safetyLabel || 'Güvenli')}</span>`;
    if (safety === 'caution') return `<span class="badge badge-caution">${icon('shield-alert')} ${escapeHtml(g.safetyLabel || 'Dikkatli')}</span>`;
    return `<span class="badge badge-protected">${icon('lock')} ${escapeHtml(g.safetyLabel || 'Korumalı')}</span>`;
  }

  function appAvatarHtml(g) {
    const app = window.EFK && window.EFK.app;
    if (app && typeof app.procAvatarHtml === 'function') {
      try {
        const icons = (State.processes && State.processes.icons) || State.icons || {};
        return app.procAvatarHtml({ name: g.name, iconKey: g.iconKey, icon: g.iconKey ? icons[g.iconKey] : null });
      } catch (e) { /* yedek aşağıda */ }
    }
    const base = String((g && (g.name || g.processName)) || '?').replace(/\.[^.]+$/, '').trim();
    return `<span class="proc-avatar">${escapeHtml((base[0] || '?').toUpperCase())}</span>`;
  }

  function browserIconHtml(browser, windows) {
    const icons = (State.processes && State.processes.icons) || State.icons || {};
    const keys = [];
    if (browser && browser.iconKey) keys.push(browser.iconKey);
    (windows || []).forEach((w) => { if (w && w.iconKey) keys.push(w.iconKey); });
    let uri = null;
    for (const key of keys) {
      const raw = String(key || '');
      if (!raw) continue;
      if (icons[raw]) { uri = icons[raw]; break; }
      const lower = raw.toLowerCase();
      if (icons[lower]) { uri = icons[lower]; break; }
    }
    if (uri) return `<img src="${uri}" alt="" draggable="false">`;
    return icon('globe');
  }

  // =========================================================================== iskelet
  function ensureBuilt() {
    const page = document.getElementById('page-tabs');
    if (!page) return;
    if (page.dataset.built === '1') { T.built = true; return; }
    T.built = true;
    page.innerHTML = `
      <div class="tc-top">
        <div class="tc-top-main">
          <span class="tc-eyebrow">${icon('tabs')} Kontrol Merkezi</span>
          <h2>Tarayıcı &amp; Sekme <span>Kontrolü</span></h2>
          <p>Açık tarayıcı pencerelerini, sekme başlıklarını ve çalışan uygulamaları tek yerden izle. Tek sekmeyi doğrudan kapat; bir penceredeki tüm sekmeleri kapatmadan önce tespit edilen adları tek tek gör.</p>
        </div>
        <div class="tc-top-actions">
          <button class="btn btn-primary btn-sm" id="tc-refresh" type="button" data-action="refresh-browsers">${icon('refresh')} Şimdi Tara</button>
        </div>
      </div>

      <div class="tc-subnav segmented" role="tablist" aria-label="Kontrol merkezi görünümleri">
        <button class="seg-btn ${T.view === 'browsers' ? 'active' : ''}" type="button" role="tab" data-tc-view="browsers" aria-selected="${T.view === 'browsers'}">${icon('tabs')} Tarayıcı &amp; Sekme Kontrolü <span class="count" id="tc-count-browsers">0</span></button>
        <button class="seg-btn ${T.view === 'apps' ? 'active' : ''}" type="button" role="tab" data-tc-view="apps" aria-selected="${T.view === 'apps'}">${icon('processes')} Çalışan Uygulama Kontrolü <span class="count" id="tc-count-apps">0</span></button>
        <button class="seg-btn ${T.view === 'bulk' ? 'active' : ''}" type="button" role="tab" data-tc-view="bulk" aria-selected="${T.view === 'bulk'}">${icon('zap')} Hızlı Toplu İşlemler &amp; Uyarılar <span class="count" id="tc-count-alerts">0</span></button>
      </div>

      <div class="tc-view ${T.view === 'browsers' ? 'active' : ''}" id="tc-view-browsers" data-tc-panel="browsers" role="tabpanel"></div>

      <div class="tc-view ${T.view === 'apps' ? 'active' : ''}" id="tc-view-apps" data-tc-panel="apps" role="tabpanel">
        <div class="card tc-apps-card">
          <div class="tc-apps-toolbar">
            <div class="search-box">${icon('search')}<input id="tc-app-search" type="search" placeholder="Uygulama, süreç veya PID ara…" value="${escapeHtml(T.apps.search)}" autocomplete="off" spellcheck="false" aria-label="Uygulama ara"></div>
            <div class="segmented" id="tc-app-filter" role="group" aria-label="Kapatma güvenliği filtresi">
              <button class="seg-btn active" type="button" data-tc-safety="all">Tümü <span class="count" id="tc-app-cnt-all">0</span></button>
              <button class="seg-btn" type="button" data-tc-safety="safe">Güvenli <span class="count" id="tc-app-cnt-safe">0</span></button>
              <button class="seg-btn" type="button" data-tc-safety="caution">Dikkatli <span class="count" id="tc-app-cnt-caution">0</span></button>
              <button class="seg-btn" type="button" data-tc-safety="protected">Korumalı <span class="count" id="tc-app-cnt-protected">0</span></button>
            </div>
            <button class="btn btn-ghost btn-sm" type="button" data-action="refresh-apps">${icon('refresh')} Yenile</button>
          </div>
          <div class="tc-apps-scroll">
            <table class="data-table tc-apps-table">
              <thead>
                <tr>
                  <th>Uygulama</th>
                  <th>CPU</th>
                  <th>RAM</th>
                  <th>Son Aktiflik</th>
                  <th>Güvenlik</th>
                  <th class="align-right">İşlem</th>
                </tr>
              </thead>
              <tbody id="tc-apps-tbody">
                <tr class="empty-row"><td colspan="6"><span class="spinner"></span> Çalışan uygulamalar yükleniyor…</td></tr>
              </tbody>
            </table>
          </div>
          <div class="tc-apps-footer">
            <span id="tc-apps-footer-info">Yükleniyor…</span>
            <span>Yeniden başlatma yalnızca güvenli uygulamalarda çalışır · Kaydedilmemiş veriler kaybolabilir</span>
          </div>
        </div>
        <div class="tc-notice" style="margin-top: 12px">
          ${icon('info')}
          <div><b>Güvenli kontrol:</b> “Görevi Sonlandır” tıkladığında önce uygulama ailesi ve süreç sayısı gösterilir, onaydan sonra tüm süreçler ve alt süreçler kapatılır. “Yeniden Başlat” yalnızca güvenli kullanıcı uygulamalarında kullanılabilir; sistem bileşenleri korumalıdır.</div>
        </div>
      </div>

      <div class="tc-view ${T.view === 'bulk' ? 'active' : ''}" id="tc-view-bulk" data-tc-panel="bulk" role="tabpanel"></div>`;
    page.dataset.built = '1';
    bindPageEvents(page);
  }

  function bindPageEvents(page) {
    page.addEventListener('click', (ev) => {
      const viewBtn = ev.target.closest('[data-tc-view]');
      if (viewBtn && page.contains(viewBtn)) { switchView(viewBtn.dataset.tcView); return; }

      const safetyBtn = ev.target.closest('[data-tc-safety]');
      if (safetyBtn && page.contains(safetyBtn)) {
        if (SAFETY_VALUES.includes(safetyBtn.dataset.tcSafety)) {
          T.apps.safety = safetyBtn.dataset.tcSafety;
          renderApps();
        }
        return;
      }

      const actionEl = ev.target.closest('[data-action]');
      if (!actionEl || !page.contains(actionEl)) return;
      if (actionEl.disabled) return;
      const action = actionEl.dataset.action;

      if (action === 'refresh-browsers') { uiRefresh(true); return; }
      if (action === 'refresh-apps') { refreshProcesses({ manual: true }); return; }
      if (action === 'close-tab') {
        handleCloseTab(Number(actionEl.dataset.hwnd), Number(actionEl.dataset.tabIndex), actionEl.dataset.tabTitle || '');
        return;
      }
      if (action === 'close-window-tabs') { openWindowTabsModal(Number(actionEl.dataset.hwnd)); return; }
      if (action === 'app-kill') { openAppKillModal(actionEl.dataset.key, false); return; }
      if (action === 'app-restart') { openAppRestartModal(actionEl.dataset.key); return; }
      if (action === 'bulk-close-all') { openBulkConfirm(getClosableWindows(), 'all'); return; }
      if (action === 'bulk-close-single') {
        openBulkConfirm(getClosableWindows().filter((w) => (w.tabs || []).length === 1), 'single');
        return;
      }
      if (action === 'go-cleaner') {
        if (window.EFK.app && typeof window.EFK.app.navigate === 'function') window.EFK.app.navigate('cleaner');
        return;
      }
    });

    page.addEventListener('input', (ev) => {
      if (ev.target && ev.target.id === 'tc-app-search') {
        T.apps.search = ev.target.value.trim().toLowerCase();
        renderApps();
      }
    });
  }

  // =========================================================================== görünüm değiştirme
  function applyView(view) {
    const page = document.getElementById('page-tabs');
    if (!page) return;
    page.querySelectorAll('.tc-subnav [data-tc-view]').forEach((btn) => {
      const active = btn.dataset.tcView === view;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    page.querySelectorAll('[data-tc-panel]').forEach((panel) => {
      const active = panel.dataset.tcPanel === view;
      panel.classList.toggle('active', active);
      panel.hidden = !active;
    });
  }

  function switchView(view) {
    if (!VIEWS.includes(view)) return;
    T.view = view;
    Prefs.set('tabsView', view);
    applyView(view);
    if (view === 'browsers') renderBrowsers();
    else if (view === 'apps') renderApps();
    else if (view === 'bulk') renderBulk();
    updateSubnavCounts();
    if (view === 'apps') {
      if (!T.appsLoading && (!State.processes || Date.now() - T.lastProcessesAt > 2500)) refreshProcesses({ silent: true });
    } else if (view === 'bulk') {
      if (!T.appsLoading && Date.now() - T.lastProcessesAt > 4000) refreshProcesses({ silent: true });
    }
  }

  // =========================================================================== veri normalizasyonu
  function normalizeBrowserData(res) {
    const base = (res && typeof res === 'object') ? res : {};
    const rawWindows = Array.isArray(base.windows) ? base.windows : [];
    const windows = rawWindows.filter((w) => w && typeof w === 'object').map((w) => {
      const rawTabs = Array.isArray(w.tabs) ? w.tabs : [];
      const tabs = rawTabs.filter((t) => t && typeof t === 'object').map((t, ti) => ({
        index: numOrNull(t.index) !== null ? Number(t.index) : ti,
        title: String(t.title || 'Adsız sekme'),
        selected: !!t.selected
      }));
      return {
        ...w,
        hwnd: Number(w.hwnd) || 0,
        tabs,
        tabCount: numOrNull(w.tabCount) !== null ? Number(w.tabCount) : tabs.length,
        accessible: w.accessible !== false && !w.error,
        isMinimized: !!w.isMinimized
      };
    });
    const browsers = Array.isArray(base.browsers) ? base.browsers.filter((b) => b && b.id) : [];
    const totalWindows = numOrNull(base.totalWindows) !== null ? Number(base.totalWindows) : windows.length;
    const totalTabs = numOrNull(base.totalTabs) !== null
      ? Number(base.totalTabs)
      : windows.reduce((sum, w) => sum + (Number(w.tabCount) || 0), 0);
    return {
      ...base,
      ok: base.ok !== false,
      windows,
      browsers,
      totalWindows,
      totalTabs,
      uiaAvailable: base.uiaAvailable !== false,
      error: base.error || null,
      generatedAt: numOrNull(base.generatedAt) || Date.now()
    };
  }

  function getWindowByHwnd(hwnd) {
    const list = (T.data && T.data.windows) || [];
    return list.find((w) => Number(w.hwnd) === Number(hwnd)) || null;
  }

  function getClosableWindows() {
    const list = (T.data && T.data.windows) || [];
    return list.filter((w) => w.accessible !== false && nOrZero(w.tabCount) > 0 && Array.isArray(w.tabs) && w.tabs.length > 0);
  }

  function nOrZero(v) {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
  }

  // =========================================================================== üst rozetler
  function updateTabBadge() {
    const badge = document.getElementById('nav-badge-tabs');
    if (!badge) return;
    const data = T.data;
    const totalTabs = data ? Number(data.totalTabs) || 0 : 0;
    const totalWindows = data ? Number(data.totalWindows) || 0 : 0;
    if (!data || data.ok === false || totalTabs <= 0) {
      badge.hidden = true;
      badge.textContent = '';
      return;
    }
    badge.hidden = false;
    badge.textContent = fmtNum(totalTabs);
    badge.title = `${fmtNum(totalWindows)} pencere · ${fmtNum(totalTabs)} sekme`;
  }

  function updateRefreshButton() {
    const btn = document.getElementById('tc-refresh');
    if (!btn) return;
    btn.disabled = !!T.loading;
    const html = T.loading ? '<span class="spinner"></span> Taranıyor…' : `${icon('refresh')} Şimdi Tara`;
    if (btn.dataset.sig !== html) {
      btn.dataset.sig = html;
      btn.innerHTML = html;
    }
  }

  function updateSubnavCounts() {
    const totalWindows = T.data ? (Number(T.data.totalWindows) || (T.data.windows || []).length) : 0;
    const groupCount = ((State.processes && State.processes.groups) || []).length;
    const alertCount = buildAllAlerts().length;
    setTextIfChanged('tc-count-browsers', totalWindows);
    setTextIfChanged('tc-count-apps', groupCount);
    setTextIfChanged('tc-count-alerts', alertCount);
  }

  // =========================================================================== TARAYICI & SEKME GÖRÜNÜMÜ
  function resultNoticeHtml() {
    const a = T.lastAction;
    if (!a) return '';
    const cls = a.ok ? 'good' : 'warn';
    const ico = a.ok ? 'check-circle' : 'alert-triangle';
    const title = a.title || (a.kind === 'tab' ? (a.ok ? 'Sekme kapatıldı' : 'Sekme kapatılamadı') : (a.ok ? 'Penceredeki sekmeler kapatıldı' : 'Sekmeler kapatılamadı'));
    return `<div class="tc-notice ${cls}" role="status">${icon(ico)}<div><b>${escapeHtml(title)}</b> — ${escapeHtml(a.message || '')}</div></div>`;
  }

  function renderBrowsers() {
    const view = document.getElementById('tc-view-browsers');
    if (!view) return;
    const data = T.data;
    const anyBusy = isAnyBusy();

    if (T.loading && !data) {
      setHtmlIfChanged(view, `<div class="tc-empty"><span class="spinner"></span><b>Tarayıcı pencereleri taranıyor…</b><p>UI Automation ile sekme başlıkları okunuyor; bu işlem birkaç saniye sürebilir.</p></div>`);
      return;
    }
    if (!data) {
      const msg = T.error || 'Tarayıcı pencereleri okunamadı.';
      setHtmlIfChanged(view, `<div class="tc-empty"><span class="empty-icon">${icon('alert-triangle')}</span><b>Tarayıcı pencereleri taranamadı</b><p>${escapeHtml(msg)}</p><button class="btn btn-primary btn-sm" type="button" data-action="refresh-browsers">${icon('refresh')} Tekrar Dene</button></div>`);
      return;
    }

    const windows = data.windows || [];
    const accessibleCount = windows.filter((w) => w.accessible).length;
    const browserIds = new Set(windows.map((w) => w.browser).filter(Boolean));
    const browserCount = (data.browsers || []).length || browserIds.size;
    const lastScan = T.lastLoaded || data.generatedAt || Date.now();

    const stats = `
      <div class="tc-browser-summary">
        <div class="tc-stat"><span class="tc-stat-ico">${icon('window')}</span><span class="tc-stat-text"><b>${fmtNum(data.totalWindows || windows.length)}</b><span>Açık tarayıcı penceresi</span></span></div>
        <div class="tc-stat"><span class="tc-stat-ico">${icon('tabs')}</span><span class="tc-stat-text"><b>${fmtNum(data.totalTabs || 0)}</b><span>Okunabilen açık sekme</span></span></div>
        <div class="tc-stat"><span class="tc-stat-ico">${icon('shield-check')}</span><span class="tc-stat-text"><b>${fmtNum(accessibleCount)}<small style="font-size:13px;color:var(--text-muted)">/${fmtNum(windows.length)}</small></b><span>UI Automation erişimli pencere</span></span></div>
        <div class="tc-stat"><span class="tc-stat-ico">${icon('clock')}</span><span class="tc-stat-text"><b>${escapeHtml(fmtTime(lastScan))}</b><span>${fmtNum(browserCount)} tarayıcı · canlı tarama</span></span></div>
      </div>`;

    const uiaNotice = data.uiaAvailable === false
      ? `<div class="tc-notice warn">${icon('alert-triangle')}<div><b>UI Automation kullanılamıyor.</b> ${escapeHtml(data.error || 'Sekme başlıkları okunamıyor; yalnızca pencere başlıkları listelenebiliyor. "uiautomation" paketinin kurulu olduğundan emin olun.')}</div></div>`
      : '';
    const staleNotice = T.error
      ? `<div class="tc-notice warn">${icon('alert-triangle')}<div><b>Son tarama tamamlanamadı.</b> ${escapeHtml(T.error)} Önceki liste gösteriliyor.</div></div>`
      : '';

    let groupsHtml = '';
    if (windows.length) {
      const order = (data.browsers || []).map((b) => b.id);
      const map = new Map();
      windows.forEach((w) => {
        const id = String(w.browser || 'browser');
        if (!map.has(id)) {
          map.set(id, { id, name: w.browserName || id, iconKey: w.iconKey || '', windows: [] });
        }
        const g = map.get(id);
        if (w.browserName) g.name = w.browserName;
        if (!g.iconKey && w.iconKey) g.iconKey = w.iconKey;
        g.windows.push(w);
      });
      const groups = Array.from(map.values()).sort((a, b) => {
        const ia = order.indexOf(a.id);
        const ib = order.indexOf(b.id);
        const sa = ia < 0 ? 999 : ia;
        const sb = ib < 0 ? 999 : ib;
        return sa - sb || String(a.name).localeCompare(String(b.name), 'tr');
      });
      groupsHtml = groups.map((g) => {
        const wlist = g.windows.slice().sort((a, b) => (Number(a.windowNumber) || 0) - (Number(b.windowNumber) || 0) || Number(a.hwnd) - Number(b.hwnd));
        const tabSum = wlist.reduce((sum, w) => sum + nOrZero(w.tabCount), 0);
        const inaccessible = wlist.filter((w) => !w.accessible).length;
        return `<section class="tc-browser-group" data-browser="${escapeHtml(g.id)}">
          <div class="tc-browser-head">
            <span class="tc-browser-ico">${browserIconHtml(g, wlist)}</span>
            <div>
              <h3>${escapeHtml(g.name)}</h3>
              <small>${wlist.length} pencere · ${tabSum} sekme${inaccessible ? ` · ${inaccessible} pencereye erişilemiyor` : ''}</small>
            </div>
            <span class="badge ${inaccessible === wlist.length && wlist.length ? 'badge-warn' : 'badge-accent'}">${icon('tabs')} ${tabSum} sekme</span>
          </div>
          <div class="tc-browser-body">${wlist.map((w) => renderWindowCard(w, anyBusy)).join('')}</div>
        </section>`;
      }).join('');
    }

    const emptyHtml = !windows.length
      ? `<div class="tc-empty"><span class="empty-icon">${icon('window')}</span><b>Açık tarayıcı penceresi bulunamadı</b><p>Brave, Google Chrome, Microsoft Edge, Mozilla Firefox, Opera, Vivaldi veya Yandex Browser açtığında pencereleri ve sekmeleri burada listelenir. Sekmeleri okuyabilmek için tarayıcı penceresinin erişilebilir olması gerekir.</p><button class="btn btn-primary btn-sm" type="button" data-action="refresh-browsers">${icon('refresh')} Şimdi Tara</button></div>`
      : '';

    setHtmlIfChanged(view, `${stats}${uiaNotice}${staleNotice}${resultNoticeHtml()}<div class="tc-browser-list">${groupsHtml}</div>${emptyHtml}`);
  }

  function renderWindowCard(w, anyBusy) {
    const hwnd = Number(w.hwnd) || 0;
    const tabs = Array.isArray(w.tabs) ? w.tabs : [];
    const tabCount = nOrZero(w.tabCount);
    const accessible = w.accessible !== false && !w.error;
    const closingWindow = T.closingWindows.has(hwnd);
    const displayTitle = w.displayTitle || `${w.browserName || 'Tarayıcı'} — Pencere #${w.windowNumber || 1}`;
    const windowTitle = w.title || 'Pencere başlığı yok';
    const closeDisabled = closingWindow || !accessible || !tabs.length || anyBusy;
    const closeBtnHtml = closingWindow
      ? '<span class="spinner"></span> Kapatılıyor…'
      : `${icon('x')} Bu Penceredeki Tüm Sekmeleri Kapat`;
    const tabsHtml = tabs.length
      ? `<div class="tc-tab-list">${tabs.map((t, idx) => renderTabRow(w, t, idx, anyBusy)).join('')}</div>`
      : `<div class="tc-tab-empty">${w.error ? 'Bu pencerenin sekme listesi alınamadı.' : (accessible ? 'Bu pencerede sekme bulunamadı.' : 'Sekme bilgisi için UI Automation erişimi gerekiyor.')}</div>`;

    return `<article class="tc-window-card" data-hwnd="${hwnd}">
      <div class="tc-window-head">
        <div class="tc-window-title">
          <span class="tc-window-num">${icon('window')}</span>
          <div>
            <h4>${escapeHtml(displayTitle)} (${tabCount} sekme)</h4>
            <p>${escapeHtml(windowTitle)}</p>
          </div>
        </div>
        <div class="tc-window-actions">
          <button class="btn ${closingWindow ? '' : 'btn-danger'} btn-sm" type="button" data-action="close-window-tabs" data-hwnd="${hwnd}" ${closeDisabled ? 'disabled' : ''} title="${escapeHtml(accessible ? 'Bu penceredeki tüm sekmeleri kapat' : 'Bu pencerenin sekmelerine erişilemiyor')}">${closeBtnHtml}</button>
        </div>
      </div>
      <div class="tc-window-meta">
        <span class="badge badge-muted">${icon('window')} PID ${escapeHtml(w.pid || '—')}</span>
        <span class="badge badge-accent">${icon('tabs')} ${tabCount} sekme</span>
        ${w.isMinimized ? `<span class="badge badge-warn">${icon('minus')} Simge durumunda</span>` : ''}
        ${accessible
          ? `<span class="badge badge-good">${icon('shield-check')} Erişilebilir</span>`
          : `<span class="badge badge-bad">${icon('lock')} Erişim kısıtlı</span>`}
      </div>
      ${w.error ? `<div class="tc-window-error ${accessible ? 'warn' : 'bad'}">${icon('alert-triangle')}<div><strong>Sekmeler okunamadı.</strong> ${escapeHtml(w.error)}</div></div>` : ''}
      ${tabsHtml}
    </article>`;
  }

  function renderTabRow(w, tab, idx, anyBusy) {
    const hwnd = Number(w.hwnd) || 0;
    const tabIndex = numOrNull(tab.index) !== null ? Number(tab.index) : idx;
    const key = `${hwnd}:${tabIndex}`;
    const closing = T.closingTabs.has(key);
    const selected = !!tab.selected;
    const title = String(tab.title || 'Adsız sekme');
    const disabled = closing || anyBusy;
    return `<div class="tc-tab-row ${selected ? 'active' : ''}" data-tab-index="${tabIndex}">
      <span class="tc-tab-index">${idx + 1}</span>
      <span class="tc-tab-fav">${icon('globe')}</span>
      <span class="tc-tab-title" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
      ${selected ? '<span class="tc-tab-badge">Aktif</span>' : ''}
      <button class="btn btn-sm btn-ghost tc-tab-close-btn" type="button" data-action="close-tab" data-hwnd="${hwnd}" data-tab-index="${tabIndex}" data-tab-title="${escapeHtml(title)}" ${disabled ? 'disabled' : ''} title="Yalnızca bu sekmeyi kapat">
        ${closing ? '<span class="spinner"></span> Kapatılıyor…' : `${icon('x')} Sekmeyi Kapat`}
      </button>
    </div>`;
  }

  async function refreshBrowser(force = false, opts = {}) {
    const silent = !!(opts && opts.silent);
    if (T.loading) return T.data;
    T.loading = true;
    if (!silent && State.page === 'tabs') {
      updateRefreshButton();
      if (!T.data) renderActiveView();
    } else {
      updateRefreshButton();
    }
    try {
      const res = await apiCall('get_browser_windows', [!!force]);
      T.data = normalizeBrowserData(res);
      T.error = null;
      T.lastLoaded = Date.now();
      updateTabBadge();
      return T.data;
    } catch (err) {
      const payload = err && err.result && typeof err.result === 'object' ? err.result : null;
      if (payload && Array.isArray(payload.windows)) {
        T.data = normalizeBrowserData(payload);
        updateTabBadge();
      }
      T.error = (err && err.message) || 'Tarayıcı pencereleri taranamadı.';
      return T.data;
    } finally {
      T.loading = false;
      updateRefreshButton();
      if (State.page === 'tabs') renderActiveView();
      else updateSubnavCounts();
    }
  }

  async function refresh(force = true) {
    await refreshBrowser(!!force, { silent: false });
    if (T.error) throw new Error(T.error);
    return T.data;
  }

  async function uiRefresh(force = true) {
    await refreshBrowser(!!force, { silent: false });
    if (T.error) {
      toast(T.error, { type: 'error', title: 'Tarayıcı taraması başarısız', duration: 5200 });
      return null;
    }
    if (State.page === 'tabs') toast('Pencere ve sekme listesi güncellendi.', { type: 'info', duration: 1800 });
    return T.data;
  }

  async function prefetch() {
    if (T.prefetched) return;
    T.prefetched = true;
    await refreshBrowser(false, { silent: true });
  }

  // =========================================================================== tek sekme kapatma
  async function handleCloseTab(hwnd, tabIndex, title) {
    const key = `${Number(hwnd)}:${Number(tabIndex)}`;
    if (T.closingTabs.has(key) || isAnyBusy()) return;
    T.closingTabs.add(key);
    if (State.page === 'tabs') renderActiveView();
    try {
      const res = await apiCall('close_browser_tab', [
        Number(hwnd),
        title || null,
        Number.isFinite(Number(tabIndex)) ? Number(tabIndex) : null
      ]);
      const remaining = numOrNull(res.remainingCount);
      const closedTitle = res.closedTitle || title || 'Sekme';
      const windowClosed = !!res.windowClosed;
      let message = res.message;
      if (!message) {
        message = windowClosed
          ? `'${closedTitle}' sekmesi kapatıldı; pencere kapandı.`
          : `'${closedTitle}' sekmesi kapatıldı.${remaining !== null ? ` Pencerede ${remaining} sekme kaldı.` : ''}`;
      }
      T.lastAction = {
        kind: 'tab', ok: true, title: windowClosed ? 'Sekme kapatıldı; pencere kapandı' : 'Sekme kapatıldı',
        message, hwnd: Number(hwnd), closedTitle, remainingCount: remaining, windowClosed, at: Date.now()
      };
      toast(message, { type: 'success', title: 'Sekme kapatıldı', duration: 4400 });
    } catch (err) {
      const r = (err && err.result && typeof err.result === 'object') ? err.result : {};
      const code = r.code || 'error';
      const message = r.error || (err && err.message) || 'Sekme kapatılamadı.';
      let title = 'Sekme kapatılamadı';
      let type = 'error';
      if (code === 'single_tab') { title = 'Tek sekme kuralı'; type = 'warning'; }
      else if (code === 'not_accessible' || code === 'not_supported') { title = 'Sekmeye erişilemiyor'; type = 'warning'; }
      else if (code === 'not_found' || code === 'not_found_window' || r.stale) { title = 'Sekme artık açık değil'; type = 'warning'; }
      else if (code === 'activation_failed') { title = 'Pencere öne getirilemedi'; type = 'warning'; }
      T.lastAction = {
        kind: 'tab', ok: false, code, title, message, hwnd: Number(hwnd), closedTitle: title,
        remainingCount: numOrNull(r.remainingCount), windowClosed: !!r.windowClosed, at: Date.now()
      };
      toast(message, { type, title, duration: code === 'single_tab' ? 6400 : 5600 });
    } finally {
      T.closingTabs.delete(key);
      await refreshBrowser(true, { silent: true });
    }
  }

  // =========================================================================== pencere bazlı toplu kapatma
  function tabConfirmRowsHtml(tabs) {
    return `<div class="tc-tab-list">${tabs.map((t, i) => `<div class="tc-tab-row ${t.selected ? 'active' : ''}"><span class="tc-tab-index">${i + 1}</span><span class="tc-tab-fav">${icon('globe')}</span><span class="tc-tab-title">${escapeHtml(t.title)}</span></div>`).join('')}</div>`;
  }

  function openWindowTabsModal(hwnd) {
    if (isAnyBusy()) { toast('Başka bir kapatma işlemi sürüyor; tamamlanmasını bekle.', { type: 'info', duration: 3200 }); return; }
    const w = getWindowByHwnd(hwnd);
    if (!w) {
      toast('Tarayıcı penceresi bulunamadı; kapanmış olabilir. Liste yenileniyor.', { type: 'warning', title: 'Pencere bulunamadı', duration: 4200 });
      refreshBrowser(true, { silent: true });
      return;
    }
    const tabs = Array.isArray(w.tabs) ? w.tabs.slice() : [];
    if (w.accessible === false || !tabs.length) {
      toast(w.error || 'Bu pencerenin sekmelerine erişilemiyor; pencereyi elle öne getirip tekrar dene.', { type: 'warning', title: 'Sekmelere erişilemiyor', duration: 5400 });
      return;
    }
    const displayTitle = w.displayTitle || `${w.browserName || 'Tarayıcı'} — Pencere #${w.windowNumber || 1}`;
    const names = tabs.map((t) => `“${t.title}”`).join(', ');
    const body = `
      <div class="modal-warning danger">${icon('alert-triangle')}<span>Bu pencerede <strong>${tabs.length} sekme</strong> bulunuyor: ${escapeHtml(names)}. Bunların hepsi kapatılsın mı? Tıkladığın zaman sana sorulmaksızın kapatılacak.</span></div>
      <p><strong>${escapeHtml(displayTitle)}</strong> penceresinde tespit edilen sekmeler:</p>
      ${tabConfirmRowsHtml(tabs)}
      <p class="hint" style="margin-top: 10px">Sekmeler sırayla öne getirilip Ctrl+W ile kapatılır. Son sekme kapatıldığında pencere de kapanır. Kaydedilmemiş form verileri kaybolabilir.</p>`;
    const root = Modal.open({
      title: 'Bu penceredeki tüm sekmeler kapatılsın mı?',
      subtitle: `${displayTitle} · ${tabs.length} sekme`,
      iconName: 'alert-triangle', iconTone: 'danger', size: 'wide',
      body,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-danger" type="button" id="tc-window-close-confirm">${icon('power')} Tüm Sekmeleri Kapat</button>`
    });
    const confirmBtn = root.querySelector('#tc-window-close-confirm');
    if (!confirmBtn) return;
    confirmBtn.addEventListener('click', () => performWindowTabsClose(Number(w.hwnd), root, confirmBtn, displayTitle));
  }

  async function performWindowTabsClose(hwnd, root, btn, windowName) {
    T.closingWindows.add(hwnd);
    Modal.lock();
    if (root) root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
    if (btn && btn.isConnected) btn.innerHTML = '<span class="spinner"></span> Sekmeler kapatılıyor…';
    if (State.page === 'tabs') renderActiveView();
    let result = null;
    let error = null;
    try {
      result = await apiCall('close_browser_window_tabs', [hwnd]);
    } catch (err) {
      error = err;
      result = (err && err.result && typeof err.result === 'object') ? err.result : {};
    } finally {
      T.closingWindows.delete(hwnd);
      Modal.unlock();
      Modal.close(true);
    }
    const payload = result || {};
    const closedCount = Math.max(0, Number(payload.closedCount) || 0);
    const remainingCount = numOrNull(payload.remainingCount);
    const windowClosed = !!payload.windowClosed;
    const ok = !error && payload.ok !== false && (payload.ok === true || windowClosed || remainingCount === 0);
    let message = payload.message || (error && error.message) || '';
    if (!message) {
      if (ok) message = windowClosed
        ? `${windowName} penceresindeki sekmelerin tamamı kapatıldı (pencere kapandı).`
        : `${windowName} penceresindeki sekmeler kapatıldı.`;
      else message = `${windowName} penceresindeki sekmeler kapatılamadı${payload.error ? ': ' + payload.error : '.'}`;
    }
    if (ok) {
      T.lastAction = {
        kind: 'window', ok: true, title: 'Penceredeki sekmeler kapatıldı', message,
        windowName, closedCount, remainingCount: remainingCount !== null ? remainingCount : 0, windowClosed, at: Date.now()
      };
      toast(message, { type: 'success', title: 'Penceredeki sekmeler kapatıldı', duration: 5200 });
    } else if (closedCount > 0) {
      T.lastAction = {
        kind: 'window', ok: false, partial: true, title: 'Sekmeler kısmen kapatıldı', message,
        windowName, closedCount, remainingCount, windowClosed, at: Date.now()
      };
      toast(message, { type: 'warning', title: 'Sekmeler kısmen kapatıldı', duration: 6400 });
    } else {
      T.lastAction = {
        kind: 'window', ok: false, partial: false, title: 'Sekmeler kapatılamadı', message,
        windowName, closedCount, remainingCount, windowClosed, at: Date.now()
      };
      toast(message, { type: 'error', title: 'Sekmeler kapatılamadı', duration: 6400 });
    }
    await refreshBrowser(true, { silent: true });
    setTimeout(() => {
      refreshProcesses({ silent: true });
      try { if (window.EFK.app && typeof window.EFK.app.pollSnapshot === 'function') window.EFK.app.pollSnapshot(false); } catch (e) { /* yoksay */ }
    }, 450);
  }

  // =========================================================================== hızlı toplu işlemler
  function openBulkConfirm(windows, mode) {
    if (isAnyBusy()) { toast('Başka bir kapatma işlemi sürüyor; tamamlanmasını bekle.', { type: 'info', duration: 3200 }); return; }
    const list = (windows || []).filter((w) => w && w.accessible !== false && Array.isArray(w.tabs) && w.tabs.length > 0);
    if (!list.length) {
      toast(mode === 'single' ? 'Tek sekmeli açık tarayıcı penceresi bulunmuyor.' : 'Kapatılacak erişilebilir sekme bulunamadı.', { type: 'info', duration: 3400 });
      return;
    }
    const totalTabs = list.reduce((sum, w) => sum + w.tabs.length, 0);
    const warningText = mode === 'single'
      ? `Tek sekmeli ${list.length} pencerede toplam ${totalTabs} sekme bulunuyor. Bunların hepsi kapatılsın mı? Tıkladığın zaman sana sorulmaksızın kapatılacak ve bu pencereler kapanacak.`
      : `${list.length} pencerede toplam ${totalTabs} sekme bulunuyor. Bunların hepsi kapatılsın mı? Tıkladığın zaman sana sorulmaksızın kapatılacak.`;
    const groupsHtml = list.map((w) => {
      const displayTitle = w.displayTitle || `${w.browserName || 'Tarayıcı'} — Pencere #${w.windowNumber || 1}`;
      return `<div class="tc-window-card" style="padding: 12px 13px">
        <div class="tc-window-title" style="margin-bottom: 8px">
          <span class="tc-window-num">${icon('window')}</span>
          <div><h4>${escapeHtml(displayTitle)} (${w.tabs.length} sekme)</h4><p>${escapeHtml(w.title || '')}</p></div>
        </div>
        ${tabConfirmRowsHtml(w.tabs)}
      </div>`;
    }).join('');
    const body = `
      <div class="modal-warning danger">${icon('alert-triangle')}<span>${escapeHtml(warningText)}</span></div>
      <div style="display: flex; flex-direction: column; gap: 10px; max-height: 44vh; overflow: auto; margin-top: 10px; padding-right: 2px">${groupsHtml}</div>
      <p class="hint" style="margin-top: 10px">Pencereler sırayla işlenir; her sekme öne getirilip Ctrl+W ile kapatılır. İşlem sırasında kaydedilmemiş veriler kaybolabilir. Bir pencerede sorun çıkarsa diğerleri kapatılmaya devam eder ve sonuç kısmi olarak raporlanır.</p>`;
    const root = Modal.open({
      title: mode === 'single' ? 'Tek sekmeli pencereler kapatılsın mı?' : 'Tüm tarayıcı sekmeleri kapatılsın mı?',
      subtitle: mode === 'single' ? `${list.length} pencere · ${totalTabs} sekme` : `${list.length} pencere · ${totalTabs} sekme`,
      iconName: 'alert-triangle', iconTone: 'danger', size: 'wide',
      body,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-danger" type="button" id="tc-bulk-confirm">${icon('power')} ${mode === 'single' ? `${list.length} Pencereyi Kapat` : `Tüm Sekmeleri Kapat (${totalTabs})`}</button>`
    });
    const confirmBtn = root.querySelector('#tc-bulk-confirm');
    if (!confirmBtn) return;
    confirmBtn.addEventListener('click', () => performBulkClose(list, mode, root, confirmBtn));
  }

  async function performBulkClose(windows, mode, root, btn) {
    const list = windows.map((w) => ({
      hwnd: Number(w.hwnd),
      displayTitle: w.displayTitle || `${w.browserName || 'Tarayıcı'} — Pencere #${w.windowNumber || 1}`,
      tabs: (w.tabs || []).slice(),
      title: w.title || ''
    }));
    if (!list.length) { Modal.close(true); return; }
    const totalDetected = list.reduce((sum, w) => sum + w.tabs.length, 0);
    let closedTotal = 0;
    let remainingTotal = 0;
    let closedWindows = 0;
    const failed = [];
    T.bulkBusy = mode;
    Modal.lock();
    if (root) root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
    if (State.page === 'tabs') renderActiveView();
    try {
      for (let i = 0; i < list.length; i++) {
        const w = list[i];
        if (btn && btn.isConnected) btn.innerHTML = `<span class="spinner"></span> ${i + 1}/${list.length} pencere kapatılıyor…`;
        const detected = w.tabs.length;
        try {
          const res = await apiCall('close_browser_window_tabs', [w.hwnd]);
          const cc = Math.max(0, Number(res.closedCount) || 0);
          const rc = numOrNull(res.remainingCount);
          closedTotal += cc;
          remainingTotal += rc !== null ? Math.max(0, rc) : Math.max(0, detected - cc);
          if (res.windowClosed) closedWindows++;
          if (res.ok === false) failed.push({ name: w.displayTitle, error: res.error || res.message || 'Bilinmeyen hata' });
        } catch (err) {
          const r = (err && err.result && typeof err.result === 'object') ? err.result : {};
          const cc = Math.max(0, Number(r.closedCount) || 0);
          const rc = numOrNull(r.remainingCount);
          closedTotal += cc;
          remainingTotal += rc !== null ? Math.max(0, rc) : Math.max(0, detected - cc);
          if (r.windowClosed) closedWindows++;
          failed.push({ name: w.displayTitle, error: r.error || (err && err.message) || 'Bilinmeyen hata' });
        }
      }
    } finally {
      T.bulkBusy = null;
      Modal.unlock();
      Modal.close(true);
    }
    closedTotal = Math.min(closedTotal, totalDetected);
    remainingTotal = Math.max(0, Math.min(remainingTotal, totalDetected));
    const ok = failed.length === 0 && remainingTotal === 0;
    let message;
    if (ok) {
      message = `${list.length} penceredeki ${totalDetected} sekmenin tamamı kapatıldı${closedWindows ? ` (${closedWindows} pencere kapandı)` : ''}.`;
    } else {
      const firstErr = failed.length
        ? ` Sorun: ${failed.slice(0, 2).map((f) => `${f.name} — ${f.error}`).join(' | ')}${failed.length > 2 ? ` (+${failed.length - 2} pencere daha)` : ''}`
        : '';
      message = `${totalDetected} sekmenden ${closedTotal} tanesi kapatıldı; ${remainingTotal} sekme kaldı.${firstErr}`;
    }
    const title = ok
      ? (mode === 'single' ? 'Tek sekmeli pencereler kapatıldı' : 'Tüm sekmeler kapatıldı')
      : (closedTotal > 0 ? 'Sekmeler kısmen kapatıldı' : 'Sekmeler kapatılamadı');
    T.lastAction = { kind: 'bulk', ok, partial: closedTotal > 0 && !ok, title, message, at: Date.now() };
    toast(message, { type: ok ? 'success' : (closedTotal > 0 ? 'warning' : 'error'), title, duration: ok ? 5600 : 7200 });
    await refreshBrowser(true, { silent: true });
    setTimeout(() => {
      refreshProcesses({ silent: true });
      try { if (window.EFK.app && typeof window.EFK.app.pollSnapshot === 'function') window.EFK.app.pollSnapshot(false); } catch (e) { /* yoksay */ }
    }, 450);
  }

  // =========================================================================== ÇALIŞAN UYGULAMA KONTROLÜ
  function findGroupByKey(key) {
    const groups = (State.processes && State.processes.groups) || [];
    return groups.find((g) => g.key === key) || null;
  }

  async function refreshProcesses(opts = {}) {
    const silent = !!(opts && opts.silent);
    const manual = !!(opts && opts.manual);
    if (T.appsLoading) return State.processes;
    T.appsLoading = true;
    try {
      const res = await apiCall('get_processes');
      State.processes = res;
      State.icons = res.icons || {};
      T.appsError = null;
      T.lastProcessesAt = Date.now();
      if (window.EFK.app && typeof window.EFK.app.updateNavBadges === 'function') {
        try { window.EFK.app.updateNavBadges(); } catch (e) { /* yoksay */ }
      }
    } catch (err) {
      T.appsError = (err && err.message) || 'Uygulama listesi alınamadı.';
      if (!silent || manual) toast(T.appsError, { type: 'error', title: 'Uygulama listesi alınamadı', duration: 4600 });
    } finally {
      T.appsLoading = false;
      if (State.page === 'tabs') renderActiveView();
      else updateSubnavCounts();
    }
    return State.processes;
  }

  function filteredAppGroups() {
    const data = State.processes;
    const groups = (data && Array.isArray(data.groups)) ? data.groups : [];
    const search = T.apps.search;
    const safety = T.apps.safety;
    const list = groups.filter((g) => {
      if (safety !== 'all' && g.safety !== safety) return false;
      if (!search) return true;
      const hay = `${g.name || ''} ${g.processName || ''} ${g.category || ''} ${(g.pids || []).join(' ')} ${g.path || ''}`;
      return hay.toLowerCase().includes(search);
    });
    list.sort((a, b) => (Number(b.memoryBytes) || 0) - (Number(a.memoryBytes) || 0) || String(a.name || '').localeCompare(String(b.name || ''), 'tr'));
    return { groups, list };
  }

  function renderApps() {
    const tbody = document.getElementById('tc-apps-tbody');
    if (!tbody) return;
    const data = State.processes;
    const { groups, list } = filteredAppGroups();
    const counts = {
      all: groups.length,
      safe: groups.filter((g) => g.safety === 'safe').length,
      caution: groups.filter((g) => g.safety === 'caution').length,
      protected: groups.filter((g) => g.safety === 'protected').length
    };
    setTextIfChanged('tc-app-cnt-all', fmtNum(counts.all));
    setTextIfChanged('tc-app-cnt-safe', fmtNum(counts.safe));
    setTextIfChanged('tc-app-cnt-caution', fmtNum(counts.caution));
    setTextIfChanged('tc-app-cnt-protected', fmtNum(counts.protected));
    const page = document.getElementById('page-tabs');
    if (page) {
      page.querySelectorAll('#tc-app-filter [data-tc-safety]').forEach((btn) => {
        const active = btn.dataset.tcSafety === T.apps.safety;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    }
    const searchInput = document.getElementById('tc-app-search');
    if (searchInput && document.activeElement !== searchInput && searchInput.value.trim().toLowerCase() !== T.apps.search) {
      searchInput.value = T.apps.search;
    }

    const shown = list.slice(0, 300);
    let tbodyHtml;
    if (!data) {
      tbodyHtml = `<tr class="empty-row"><td colspan="6"><span class="spinner"></span> Çalışan uygulamalar yükleniyor…</td></tr>`;
    } else if (T.appsError && !groups.length) {
      tbodyHtml = `<tr class="empty-row"><td colspan="6">Uygulama listesi alınamadı: ${escapeHtml(T.appsError)}<br><button class="btn btn-ghost btn-sm" type="button" data-action="refresh-apps" style="margin-top:8px">${icon('refresh')} Tekrar Dene</button></td></tr>`;
    } else if (!shown.length) {
      tbodyHtml = `<tr class="empty-row"><td colspan="6">${T.apps.search ? 'Aramanızla eşleşen uygulama bulunamadı.' : 'Bu güvenlik filtresinde gösterilecek uygulama yok.'}</td></tr>`;
    } else {
      tbodyHtml = shown.map((g) => {
        const protectedProc = g.safety === 'protected';
        const caution = g.safety === 'caution';
        const cpuW = clamp(Number(g.cpu) || 0, 0, 100);
        const lastTitle = g.lastActiveAt ? `${lastActiveLabel(g.lastActiveAt)} · ${fmtDate(g.lastActiveAt, true)} (tahmini)` : 'Son kullanım bilgisi yok';
        let actions;
        if (protectedProc) {
          actions = `<button class="row-action" type="button" disabled title="${escapeHtml(g.reason || 'Korumalı uygulama')}">${icon('lock')} Korumalı</button>`;
        } else {
          const restartDisabled = caution || !g.leaderPid || !g.processName;
          actions = `<div style="display:flex;align-items:center;justify-content:flex-end;gap:6px;flex-wrap:wrap">
            <button class="row-action ${caution ? 'caution' : ''}" type="button" data-action="app-kill" data-key="${escapeHtml(g.key)}" title="Görevi Sonlandır">${icon('power')} Görevi Sonlandır</button>
            <button class="row-action" type="button" data-action="app-restart" data-key="${escapeHtml(g.key)}" ${restartDisabled ? 'disabled' : ''} title="${caution ? 'Yeniden başlatma yalnızca güvenli kullanıcı uygulamalarında çalışır' : 'Yeniden Başlat'}">${icon('refresh')} Yeniden Başlat</button>
          </div>`;
        }
        return `<tr class="proc-row" data-tc-app-key="${escapeHtml(g.key)}">
          <td>
            <div class="proc-name-cell">
              ${appAvatarHtml(g)}
              <span class="proc-name-text"><b title="${escapeHtml(g.name)}">${escapeHtml(g.name)}</b><small>${g.isBrowser ? 'Tarayıcı' : 'Uygulama'} · ${escapeHtml(g.processName || '')}</small></span>
            </div>
            <div class="tc-app-meta"><span>${icon('processes')} <b>${g.instanceCount || 0}</b> süreç</span><span>PID <b>${escapeHtml(g.leaderPid || '—')}</b></span></div>
          </td>
          <td><div class="metric-cell"><span class="metric-bar"><span style="width: ${Math.max(2, cpuW)}%"></span></span><b>%${num(g.cpu, 1)}</b></div></td>
          <td><div class="metric-cell mem"><b>${fmtBytes(g.memoryBytes || 0)}</b><small>%${num(g.memoryPercent, 1)}</small></div></td>
          <td><div class="last-used-cell" title="${escapeHtml(lastTitle)}"><b>${escapeHtml(lastActiveLabel(g.lastActiveAt))}</b><small>${g.lastActiveAt ? fmtTime(g.lastActiveAt) : '—'}</small></div></td>
          <td>${safetyBadgeHtml(g)}</td>
          <td class="align-right">${actions}</td>
        </tr>`;
      }).join('');
    }
    setHtmlIfChanged(tbody, tbodyHtml);

    const footerInfo = document.getElementById('tc-apps-footer-info');
    if (footerInfo) {
      const updated = data && data.updatedAt ? fmtTime(data.updatedAt) : '—';
      const sig = `${shown.length}|${list.length}|${groups.length}|${updated}|${T.apps.search}|${T.apps.safety}`;
      if (footerInfo.dataset.sig !== sig) {
        footerInfo.dataset.sig = sig;
        footerInfo.innerHTML = data
          ? `<b>${fmtNum(shown.length)}</b> / <b>${fmtNum(list.length)}</b> uygulama gösteriliyor${T.apps.search ? ` · Arama: “${escapeHtml(T.apps.search)}”` : ''}${list.length > shown.length ? ` · İlk ${fmtNum(shown.length)} tanesi` : ''} · Son güncelleme <b>${updated}</b>`
          : 'Yükleniyor…';
      }
    }
  }

  // =========================================================================== uygulama sonlandırma / yeniden başlatma
  function openAppKillModal(key, force = false) {
    const g = findGroupByKey(key);
    if (!g) {
      toast('Uygulama artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' });
      refreshProcesses({ silent: true });
      return;
    }
    if (g.safety === 'protected') {
      toast('Bu uygulama korumalı; görevi sonlandırılamaz.', { type: 'info', title: 'Korumalı uygulama' });
      return;
    }
    const caution = g.safety === 'caution' || force;
    const root = Modal.open({
      title: caution ? 'Sistem uygulamasını sonlandır?' : 'Görevi sonlandır?',
      subtitle: `${g.name} · ${g.instanceCount} süreç · ${fmtBytes(g.memoryBytes)} RAM`,
      iconName: caution ? 'alert-triangle' : 'power', iconTone: 'danger',
      body: `<p><strong>${escapeHtml(g.name)}</strong> uygulamasına ait <strong>${g.instanceCount} süreç</strong> ve alt süreçleri sonlandırılacak. Yaklaşık <strong>${fmtBytes(g.memoryBytes)}</strong> RAM boşalması beklenir.</p>
        ${caution
          ? `<div class="modal-warning danger">${icon('alert-triangle')}<span>Bu uygulama sistem bileşeni olabilir veya grubunda sistem süreçleri bulunuyor. Kapatılması kararsızlığa yol açabilir; yalnızca eminsen devam et.</span></div>`
          : `<div class="modal-warning">${icon('info')}<span>Kaydedilmemiş veriler kaybolabilir. Önce nazik kapatma, gerekirse güvenli zorlama ile sonuç doğrulanır.</span></div>`}`,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-danger" type="button" id="tc-app-kill-confirm">${icon('power')} ${caution ? 'Yine de Sonlandır' : 'Görevi Sonlandır'}</button>`
    });
    const confirmBtn = root.querySelector('#tc-app-kill-confirm');
    if (!confirmBtn) return;
    confirmBtn.addEventListener('click', async () => {
      Modal.lock();
      root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
      confirmBtn.innerHTML = '<span class="spinner"></span> Sonlandırılıyor…';
      try {
        const res = await apiCall('kill_process', [g.leaderPid, g.processName, caution, g.pids || []]);
        Modal.unlock();
        Modal.close(true);
        toast(res.message || `'${g.name}' sonlandırıldı.`, { type: 'success', title: 'Görev sonlandırıldı', duration: 5200 });
        setTimeout(async () => {
          await refreshProcesses({ silent: true });
          if (g.isBrowser) await refreshBrowser(true, { silent: true });
          try { if (window.EFK.app && typeof window.EFK.app.pollSnapshot === 'function') window.EFK.app.pollSnapshot(false); } catch (e) { /* yoksay */ }
        }, 380);
      } catch (err) {
        Modal.unlock();
        const payload = (err && err.result && typeof err.result === 'object') ? err.result : {};
        if (payload.requiresForce && !caution) {
          Modal.close(true);
          setTimeout(() => openAppKillModal(key, true), 80);
          return;
        }
        if (confirmBtn.isConnected) {
          root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = false; });
          confirmBtn.innerHTML = `${icon('power')} ${caution ? 'Yine de Sonlandır' : 'Tekrar Dene'}`;
        }
        const requiresAdmin = payload.requiresAdmin || /yönetici/i.test(String((err && err.message) || ''));
        toast((err && err.message) || 'Görev sonlandırılamadı.', {
          type: requiresAdmin ? 'warning' : 'error',
          title: requiresAdmin ? 'Yetki gerekli' : 'Görev sonlandırılamadı',
          duration: 6000
        });
      }
    });
  }

  function openAppRestartModal(key) {
    const g = findGroupByKey(key);
    if (!g) {
      toast('Uygulama artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' });
      refreshProcesses({ silent: true });
      return;
    }
    if (g.safety === 'protected') {
      toast('Bu uygulama korumalı; yeniden başlatılamaz.', { type: 'info', title: 'Korumalı uygulama' });
      return;
    }
    if (g.safety !== 'safe') {
      toast('Yeniden başlatma yalnızca güvenli kullanıcı uygulamalarında kullanılabilir.', { type: 'warning', title: 'Yeniden başlatma kullanılamıyor' });
      return;
    }
    const root = Modal.open({
      title: 'Uygulamayı yeniden başlat?',
      subtitle: `${g.name} · ${g.instanceCount} süreç · ${fmtBytes(g.memoryBytes)} RAM`,
      iconName: 'refresh', iconTone: 'good',
      body: `<p><strong>${escapeHtml(g.name)}</strong> kapatılıp komut satırıyla yeniden başlatılacak. Yeni süreç için yeni bir PID atanır.</p>
        <div class="modal-warning">${icon('info')}<span>Kaydedilmemiş veriler kaybolabilir. Uygulama kapatıldıktan sonra aynı komut satırıyla yeniden başlatılır; bazı uygulamalar yönetici izni isteyebilir.</span></div>`,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-primary" type="button" id="tc-app-restart-confirm">${icon('refresh')} Yeniden Başlat</button>`
    });
    const confirmBtn = root.querySelector('#tc-app-restart-confirm');
    if (!confirmBtn) return;
    confirmBtn.addEventListener('click', async () => {
      Modal.lock();
      root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
      confirmBtn.innerHTML = '<span class="spinner"></span> Yeniden başlatılıyor…';
      try {
        const res = await apiCall('restart_process', [g.leaderPid, g.processName]);
        Modal.unlock();
        Modal.close(true);
        toast(res.message || `'${g.name}' yeniden başlatıldı.`, { type: 'success', title: 'Uygulama yeniden başlatıldı', duration: 5200 });
        setTimeout(async () => {
          await refreshProcesses({ silent: true });
          if (g.isBrowser) await refreshBrowser(true, { silent: true });
        }, 850);
      } catch (err) {
        Modal.unlock();
        const payload = (err && err.result && typeof err.result === 'object') ? err.result : {};
        if (confirmBtn.isConnected) {
          root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = false; });
          confirmBtn.innerHTML = `${icon('refresh')} Tekrar Dene`;
        }
        const requiresAdmin = payload.requiresAdmin || /yönetici/i.test(String((err && err.message) || ''));
        toast((err && err.message) || 'Uygulama yeniden başlatılamadı.', {
          type: requiresAdmin ? 'warning' : 'error',
          title: requiresAdmin ? 'Yetki gerekli' : 'Yeniden başlatma başarısız',
          duration: 5600
        });
      }
    });
  }

  // =========================================================================== TOPLU İŞLEMLER & UYARILAR GÖRÜNÜMÜ
  function buildAllAlerts() {
    const alerts = [];
    (State.alerts || []).forEach((a) => {
      alerts.push({
        severity: a.severity === 'high' ? 'high' : 'medium',
        icon: a.icon || 'alert-triangle',
        title: a.title || 'Eşik uyarısı',
        message: a.message || '',
        meta: a.limit !== undefined && a.limit !== null ? `EŞİK ${num(a.limit, 0)}` : 'EŞİK'
      });
    });
    const data = T.data;
    if (data && data.uiaAvailable === false) {
      alerts.unshift({
        severity: 'high', icon: 'alert-triangle', title: 'UI Automation kullanılamıyor',
        message: data.error || 'Sekme başlıkları okunamıyor; yalnızca pencere başlıkları listelenebiliyor.',
        meta: 'ERİŞİM'
      });
    }
    if (!data && T.error) {
      alerts.push({ severity: 'high', icon: 'alert-triangle', title: 'Tarayıcı taraması başarısız', message: T.error, meta: 'HATA' });
    } else if (data && T.error) {
      alerts.push({ severity: 'medium', icon: 'alert-triangle', title: 'Son tarayıcı taraması başarısız', message: `${T.error} Önceki liste kullanılıyor.`, meta: 'HATA' });
    }
    if (data) {
      const windows = data.windows || [];
      const inaccessible = windows.filter((w) => !w.accessible);
      if (inaccessible.length) {
        const names = inaccessible.slice(0, 4).map((w) => w.displayTitle || `Pencere #${w.windowNumber || 1}`).join(', ');
        alerts.push({
          severity: 'medium', icon: 'shield-alert',
          title: `${inaccessible.length} pencerenin sekmeleri okunamadı`,
          message: `${names}${inaccessible.length > 4 ? ` (+${inaccessible.length - 4})` : ''} — ${inaccessible[0].error || 'Erişim kısıtlı olabilir; pencereyi öne getirip yeniden taramayı dene.'}`,
          meta: 'ERİŞİM'
        });
      }
      const totalTabs = Number(data.totalTabs) || 0;
      if (totalTabs >= 20) {
        alerts.push({
          severity: totalTabs >= 40 ? 'high' : 'medium', icon: 'tabs',
          title: `${fmtNum(totalTabs)} açık sekme`,
          message: 'Çok sayıda açık sekme tarayıcı belleğini ve işlemci yükünü artırır. Kullanmadığın pencerelerdeki sekmeleri toplu kapatabilirsin.',
          meta: 'ÖNERİ'
        });
      }
    }
    const groups = (State.processes && State.processes.groups) || [];
    groups.filter((g) => g.isBrowser && Number(g.memoryBytes) >= 800 * 1024 * 1024)
      .sort((a, b) => (Number(b.memoryBytes) || 0) - (Number(a.memoryBytes) || 0))
      .slice(0, 3)
      .forEach((g) => {
        alerts.push({
          severity: Number(g.memoryBytes) >= 2 * 1024 * 1024 * 1024 ? 'high' : 'medium',
          icon: 'memory',
          title: `${g.name} ${fmtBytes(g.memoryBytes)} RAM kullanıyor`,
          message: `${g.instanceCount} süreç · CPU %${num(g.cpu, 1)}. Gereksiz sekmeleri veya sekmeli pencereleri kapatmak belleği azaltır.`,
          meta: 'BELLEK'
        });
      });
    return alerts;
  }

  function renderBulk() {
    const view = document.getElementById('tc-view-bulk');
    if (!view) return;
    const data = T.data;
    const windows = data ? (data.windows || []) : [];
    const closable = getClosableWindows();
    const singleTabWindows = closable.filter((w) => (w.tabs || []).length === 1);
    const totalTabs = closable.reduce((sum, w) => sum + (w.tabs || []).length, 0);
    const alerts = buildAllAlerts();
    const anyBusy = isAnyBusy();
    const browsingLoading = T.loading && !data;

    const windowListHtml = windows.length
      ? windows.map((w) => {
          const hwnd = Number(w.hwnd) || 0;
          const tabs = Array.isArray(w.tabs) ? w.tabs : [];
          const accessible = w.accessible !== false && !w.error && tabs.length > 0;
          const displayTitle = w.displayTitle || `${w.browserName || 'Tarayıcı'} — Pencere #${w.windowNumber || 1}`;
          const closing = T.closingWindows.has(hwnd);
          const disabled = !accessible || anyBusy;
          return `<button class="tc-bulk-window-btn" type="button" data-action="close-window-tabs" data-hwnd="${hwnd}" ${disabled ? 'disabled' : ''} title="${escapeHtml(accessible ? 'Tüm sekmeleri kapatmadan önce listeyi gör' : (w.error || 'Bu pencerenin sekmelerine erişilemiyor'))}">
            <div><b>${escapeHtml(displayTitle)} (${nOrZero(w.tabCount)} sekme)</b><small>${escapeHtml(accessible ? (w.title || 'Pencere başlığı yok') : (w.error || 'Sekmelere erişilemiyor'))}</small></div>
            <span class="badge ${accessible ? 'badge-accent' : 'badge-warn'}">${accessible ? `${tabs.length} sekme` : 'Erişilemiyor'}</span>
            ${icon(closing ? 'refresh' : 'x')}
          </button>`;
        }).join('')
      : `<div class="tc-empty"><span class="empty-icon">${icon('window')}</span><b>${browsingLoading ? 'Pencereler taranıyor…' : 'Açık tarayıcı penceresi yok'}</b><p>${browsingLoading ? 'Tarayıcı pencereleri ve sekmeleri okunuyor.' : 'Bir tarayıcı penceresi açtığında toplu kapatma seçenekleri burada listelenir.'}</p></div>`;

    const alertsHtml = alerts.length
      ? `<div class="tc-alert-list">${alerts.map((a) => `<div class="tc-alert-item ${a.severity === 'high' ? 'high' : 'medium'}">
          <span class="tc-alert-ico">${icon(a.icon || 'alert-triangle')}</span>
          <div class="tc-alert-text"><b>${escapeHtml(a.title)}</b><span>${escapeHtml(a.message)}</span></div>
          <span class="tc-alert-meta">${escapeHtml(a.meta || (a.severity === 'high' ? 'YÜKSEK' : 'ORTA'))}</span>
        </div>`).join('')}</div>`
      : `<div class="tc-empty"><span class="empty-icon">${icon('shield-check')}</span><b>Şu an aktif uyarı yok</b><p>Eşik değerleri, tarayıcı erişimi ve bellek kullanımı normal aralıkta görünüyor.</p></div>`;

    const allDisabled = !closable.length || anyBusy;
    const singleDisabled = !singleTabWindows.length || anyBusy;
    const html = `
      ${resultNoticeHtml()}
      <div class="tc-bulk-grid">
        <section class="tc-bulk-card span-7">
          <div class="tc-bulk-card-head">
            <span>${icon('window')}</span>
            <div>
              <h3>Pencere Bazlı Toplu Kapatma</h3>
              <p>Bir pencere seç; tespit edilen tüm sekme adlarını tek tek gösteren uyarıyı onayladıktan sonra sekmeler sırayla kapatılır. Son sekme kapanınca pencere de kapanır.</p>
            </div>
          </div>
          ${windowListHtml}
        </section>

        <section class="tc-bulk-card span-5">
          <div class="tc-bulk-card-head">
            <span>${icon('zap')}</span>
            <div>
              <h3>Hızlı Toplu İşlemler</h3>
              <p>Tek tıkla tarama, güvenli toplu kapatma ve temizlik sayfasına geçiş. Yıkıcı işlemler her zaman sekme listeli onay uyarısı gösterir.</p>
            </div>
          </div>
          <div class="tc-bulk-actions">
            <button class="tc-bulk-action danger" type="button" data-action="bulk-close-all" ${allDisabled ? 'disabled' : ''}>
              <span>${icon('power')}</span>
              <div><b>Tüm Tarayıcı Sekmelerini Kapat</b><small>${closable.length ? `${closable.length} pencerede ${totalTabs} sekme · önce tam liste onayı` : 'Erişilebilir sekme yok'}</small></div>
            </button>
            <button class="tc-bulk-action ${singleTabWindows.length ? 'danger' : ''}" type="button" data-action="bulk-close-single" ${singleDisabled ? 'disabled' : ''}>
              <span>${icon('window')}</span>
              <div><b>Tek Sekmeli Pencereleri Kapat</b><small>${singleTabWindows.length ? `${singleTabWindows.length} pencere · yalnızca 1 sekmesi olanlar` : 'Tek sekmeli pencere yok'}</small></div>
            </button>
            <button class="tc-bulk-action" type="button" data-action="refresh-browsers" ${T.loading ? 'disabled' : ''}>
              <span>${icon('refresh')}</span>
              <div><b>Tarayıcıları Yeniden Tara</b><small>${T.loading ? 'Taranıyor…' : 'Pencere ve sekme listesini anında güncelle'}</small></div>
            </button>
            <button class="tc-bulk-action" type="button" data-action="go-cleaner">
              <span>${icon('sparkles')}</span>
              <div><b>Akıllı Temizliğe Git</b><small>Tarayıcı önbelleğini güvenli kurallarla temizle</small></div>
            </button>
          </div>
        </section>

        <section class="tc-bulk-card span-12">
          <div class="tc-bulk-card-head">
            <span>${icon('alert-triangle')}</span>
            <div>
              <h3>Uyarılar &amp; Öneriler</h3>
              <p>Eşik uyarıları, tarayıcı erişim durumu ve bellek önerileri tek listede. Yüksek öncelikli uyarılar kırmızı, orta öncelikliler sarı tonla işaretlenir.</p>
            </div>
          </div>
          ${alertsHtml}
        </section>
      </div>`;
    setHtmlIfChanged(view, html);
  }

  // =========================================================================== aktif görünüm / açılış / zamanlayıcılar
  function renderActiveView() {
    if (!T.built) return;
    updateRefreshButton();
    updateSubnavCounts();
    if (T.view === 'browsers') renderBrowsers();
    else if (T.view === 'apps') renderApps();
    else if (T.view === 'bulk') renderBulk();
  }

  function open() {
    ensureBuilt();
    applyView(T.view);
    updateRefreshButton();
    updateSubnavCounts();
    if (!T.data && !T.loading) {
      renderActiveView();
      refreshBrowser(false, { silent: false });
    } else if (T.data) {
      renderActiveView();
      if (!T.loading && Date.now() - T.lastLoaded > 1200) refreshBrowser(false, { silent: true });
    } else {
      renderActiveView();
    }
    if (!T.appsLoading && (!State.processes || Date.now() - T.lastProcessesAt > 2800)) {
      refreshProcesses({ silent: true });
    }
    startTimersOnce();
  }

  function startTimersOnce() {
    if (T.timersStarted) return;
    T.timersStarted = true;

    setInterval(() => {
      if (document.hidden || !State.ready || State.page !== 'tabs') return;
      if (isModalOpen()) return;
      if (T.view === 'apps') {
        if (!T.appsLoading && !isAnyBusy()) refreshProcesses({ silent: true });
      } else if (T.view === 'bulk') {
        if (!T.appsLoading && !isAnyBusy() && Date.now() - T.lastProcessesAt > 5000) refreshProcesses({ silent: true });
        else renderBulk();
      }
    }, 3500);

    setInterval(() => {
      if (document.hidden || !State.ready || State.page !== 'tabs' || T.view !== 'browsers') return;
      if (isModalOpen() || T.loading || isAnyBusy()) return;
      refreshBrowser(false, { silent: true });
    }, 8000);
  }

  // =========================================================================== dışa açılan yüz
  const tabControl = {
    open,
    refresh,
    prefetch,
    switchView,
    getState: () => T
  };
  EFK.tabControl = tabControl;
})();
