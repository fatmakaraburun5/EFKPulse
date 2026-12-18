/* EFKPulse — çekirdek yardımcılar: ikonlar, biçimlendirme, köprü, bildirim ve modal */
(function () {
  'use strict';

  const ICON_PATHS = {
    overview: '<rect x="3" y="3" width="7" height="7" rx="1.8"/><rect x="14" y="3" width="7" height="7" rx="1.8"/><rect x="3" y="14" width="7" height="7" rx="1.8"/><rect x="14" y="14" width="7" height="7" rx="1.8"/>',
    activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    processes: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    sparkles: '<path d="M12 3l-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3L12 3Z"/><path d="M5 3v4M3 5h4M19 17v4M17 19h4"/>',
    rocket: '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>',
    cpu: '<rect x="4" y="4" width="16" height="16" rx="2.5"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/>',
    hardware: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/><rect x="10" y="10" width="4" height="4" rx="0.6"/>',
    settings: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M2 14h4M10 8h4M18 16h4"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    'check-circle': '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
    'alert-triangle': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>',
    'shield-check': '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
    'shield-alert': '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="M12 8v4M12 16h.01"/>',
    lock: '<rect x="4" y="11" width="16" height="10" rx="2.5"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    power: '<path d="M12 2v10M18.36 6.64a9 9 0 1 1-12.73 0"/>',
    trash: '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>',
    scan: '<path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2M7 12h10"/>',
    download: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
    upload: '<path d="M12 21V9M7 14l5-5 5 5M5 3h14"/>',
    'arrow-down': '<path d="M12 5v14M19 12l-7 7-7-7"/>',
    'arrow-up': '<path d="M12 19V5M5 12l7-7 7 7"/>',
    'hard-drive': '<path d="M22 12H2M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11Z"/><path d="M6 16h.01M10 16h.01"/>',
    memory: '<rect x="3" y="6" width="18" height="12" rx="2.5"/><path d="M7 10v4M11 10v4M15 10v4M19 10v4M7 3v3M17 3v3M7 18v3M17 18v3"/>',
    thermometer: '<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/>',
    battery: '<rect x="2" y="7" width="17" height="10" rx="2.5"/><path d="M22 11v2M6 11v2"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
    wifi: '<path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    external: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
    zap: '<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8Z"/>',
    monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
    layers: '<path d="m12 2 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 17 9 5 9-5"/>',
    image: '<rect x="3" y="3" width="18" height="18" rx="2.5"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
    'file-text': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
    package: '<path d="m7.5 4.27 9 5.15M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5M12 22V12"/>',
    'chevron-right': '<path d="m9 18 6-6-6-6"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    play: '<path d="m6 3 14 9-14 9V3Z"/>',
    gauge: '<path d="M12 14l4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    minus: '<path d="M5 12h14"/>',
    server: '<rect x="2" y="3" width="20" height="8" rx="2"/><rect x="2" y="13" width="20" height="8" rx="2"/><path d="M6 7h.01M6 17h.01"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
    'user': '<path d="M20 21a8 8 0 0 0-16 0"/><circle cx="12" cy="8" r="4"/>',
    chart: '<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>',
    palette: '<circle cx="13.5" cy="6.5" r="1"/><circle cx="17.5" cy="10.5" r="1"/><circle cx="8.5" cy="7.5" r="1"/><circle cx="6.5" cy="12.5" r="1"/><path d="M12 2a10 10 0 0 0 0 20c1.4 0 2.5-1.1 2.5-2.5 0-.7-.3-1.3-.7-1.8-.4-.5-.7-1-.7-1.7 0-1.4 1.1-2.5 2.5-2.5H17a5 5 0 0 0 5-5c0-3.9-4.5-6.5-10-6.5Z"/>',
    recycle: '<path d="M7 19H4.8a1.8 1.8 0 0 1-1.6-2.7L5 13M11 5l1.2-2a1.8 1.8 0 0 1 3.1 0L17 6M18 13l1.8 3.2a1.8 1.8 0 0 1-1.6 2.7H14"/><path d="m9 9-3-3 3-3M6 6h4M15 15l3-3M18 12h-4M18 12l-3 3"/>',
    bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0"/>',
    network: '<rect x="9" y="2" width="6" height="6" rx="1.5"/><rect x="2" y="16" width="6" height="6" rx="1.5"/><rect x="16" y="16" width="6" height="6" rx="1.5"/><path d="M12 8v4M5 16v-2h14v2"/>',
    tabs: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9h18M8 5v4M16 5v4M7 13h4M7 16h7"/>',
    window: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 8h18M6.5 6h.01M9 6h.01"/>',
    benchmark: '<path d="M4 20V5M4 20h16"/><path d="m7 15 3.2-4.2 3 2L17 6"/><circle cx="17" cy="6" r="1.6"/><path d="M7 20v-2M12 20v-3M17 20v-4"/>',
    overlay: '<rect x="3" y="4" width="13" height="9" rx="2.2"/><path d="M6 8h7"/><rect x="13" y="12" width="8" height="8" rx="2"/><path d="M16 16h2"/>',
    sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M2 14h4M10 8h4M18 16h4"/>',
    pin: '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1Z"/>'
  };

  function icon(name, cls = '') {
    const path = ICON_PATHS[name] || ICON_PATHS.info;
    return `<svg class="icon ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  }

  // ------------------------------------------------------------------ biçimlendirme
  const nf0 = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 1 });

  function clamp(v, lo = 0, hi = 100) { return Math.max(lo, Math.min(hi, v)); }
  function num(v, digits = 1) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return digits === 0 ? nf0.format(Number(v)) : nf1.format(Number(v));
  }
  function fmtBytes(bytes, digits = 1) {
    if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) return '—';
    const n = Number(bytes);
    if (n <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
    const value = n / Math.pow(1024, i);
    const d = i === 0 ? 0 : value >= 100 ? 0 : value >= 10 ? Math.min(digits, 1) : digits;
    return `${value.toLocaleString('tr-TR', { maximumFractionDigits: d })} ${units[i]}`;
  }
  function fmtRate(bps) {
    if (bps === null || bps === undefined) return '—';
    const n = Math.max(0, Number(bps));
    if (n < 1024) return `${Math.round(n)} B/sn`;
    return `${fmtBytes(n, 1)}/sn`;
  }
  function fmtNum(n) { return n === null || n === undefined ? '—' : nf0.format(Number(n)); }
  function fmtPercent(v, digits = 0) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return `%${Number(v).toLocaleString('tr-TR', { maximumFractionDigits: digits, minimumFractionDigits: 0 })}`;
  }
  function fmtUptime(seconds) {
    if (seconds === null || seconds === undefined) return '—';
    let s = Math.max(0, Math.floor(Number(seconds)));
    const d = Math.floor(s / 86400); s -= d * 86400;
    const h = Math.floor(s / 3600); s -= h * 3600;
    const m = Math.floor(s / 60);
    if (d > 0) return `${d} gün ${h} sa`;
    if (h > 0) return `${h} sa ${m} dk`;
    if (m > 0) return `${m} dk`;
    return `${s} sn`;
  }
  function fmtClock(seconds) {
    if (seconds === null || seconds === undefined) return '—';
    let s = Math.max(0, Math.floor(Number(seconds)));
    const d = Math.floor(s / 86400); s -= d * 86400;
    const h = Math.floor(s / 3600); s -= h * 3600;
    const m = Math.floor(s / 60); s -= m * 60;
    const hh = String(h).padStart(2, '0'), mm = String(m).padStart(2, '0'), ss = String(s).padStart(2, '0');
    return d > 0 ? `${d}g ${hh}:${mm}:${ss}` : `${hh}:${mm}:${ss}`;
  }
  function fmtDate(value, withTime = false) {
    if (!value) return '—';
    const ms = typeof value === 'number' ? (value > 1e12 ? value : value * 1000) : Date.parse(value);
    if (!Number.isFinite(ms)) return '—';
    const d = new Date(ms);
    const date = d.toLocaleDateString('tr-TR', { day: '2-digit', month: 'short', year: 'numeric' });
    if (!withTime) return date;
    return `${date} ${d.toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' })}`;
  }
  function fmtTime(ms) {
    if (!ms) return '—';
    return new Date(ms).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }
  function relativeTime(ms) {
    if (!ms) return 'Bilinmiyor';
    const diff = Date.now() - Number(ms);
    if (diff < 0) return 'az sonra';
    const s = Math.floor(diff / 1000);
    if (s < 45) return 'az önce';
    const m = Math.floor(s / 60);
    if (m < 60) return `${Math.max(1, m)} dk önce`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} sa önce`;
    const d = Math.floor(h / 24);
    if (d < 30) return `${d} gün önce`;
    const mo = Math.floor(d / 30);
    if (mo < 12) return `${mo} ay önce`;
    return `${Math.floor(d / 365)} yıl önce`;
  }
  function shortCpuName(name) {
    return String(name || 'İşlemci')
      .replace(/\(R\)|\(TM\)|\(tm\)|\(r\)/g, '')
      .replace(/\bCPU\b/g, '')
      .replace(/\s+/g, ' ')
      .trim();
  }
  function shortUser(user) {
    if (!user || user === '—') return '—';
    const parts = String(user).split('\\');
    return parts[parts.length - 1] || user;
  }
  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function hexToRgba(color, alpha) {
    let c = String(color || '').trim();
    if (!c.startsWith('#')) return c;
    if (c.length === 4) c = '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3];
    const int = parseInt(c.slice(1, 7), 16);
    const r = (int >> 16) & 255, g = (int >> 8) & 255, b = int & 255;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  function debounce(fn, wait = 120) {
    let t = null;
    return function (...args) {
      clearTimeout(t);
      t = setTimeout(() => fn.apply(this, args), wait);
    };
  }
  function uid() { return Math.random().toString(36).slice(2, 9); }

  // ------------------------------------------------------------------ köprü (pywebview / HTTP)
  const PARAM_NAMES = {
    kill_process: ['pid', 'expected_name', 'force', 'extra_pids'],
    restart_process: ['pid', 'expected_name'],
    toggle_startup: ['item_id', 'enable'],
    scan_cleaner: ['category_ids', 'min_age_hours'],
    clean_files: ['category_ids', 'min_age_hours'],
    get_hardware_info: ['force'],
    update_settings: ['patch'],
    get_recommendations: ['force'],
    get_maintenance_overview: ['force'],
    send_notification: ['title', 'message', 'kind'],
    get_browser_windows: ['force'],
    close_browser_tab: ['hwnd', 'tab_title', 'tab_index'],
    close_browser_window_tabs: ['hwnd'],
    start_benchmark: [],
    get_benchmark_status: ['job_id'],
    get_overlay_state: [],
    set_overlay_visible: ['visible', 'topmost'],
    set_overlay_topmost: ['topmost'],
    hide_overlay: [],
    get_overlay_snapshot: [],
    get_network_status: [],
    start_speedtest: [],
    get_speedtest_result: [],
    refresh_public_ip_info: []
  };

  const Bridge = {
    mode: null,
    async init() {
      if (location.protocol === 'http:' || location.protocol === 'https:') {
        this.mode = 'web';
        return this.mode;
      }
      const deadline = Date.now() + 7000;
      while (Date.now() < deadline) {
        // pywebview önce boş bir `api` nesnesi enjekte eder; fonksiyonlar finish.js ile
        // sonradan eklenir. İki pencere (ana + overlay) açıldığında bu yarış oluşabildiği
        // için API metodunun gerçekten hazır olmasını bekle.
        const pw = window.pywebview;
        if (pw && pw.api && (typeof pw.api.get_bootstrap === 'function' || typeof pw.api.ping === 'function')) {
          this.mode = 'desktop';
          return this.mode;
        }
        await new Promise((resolve) => setTimeout(resolve, 60));
      }
      throw new Error('Masaüstü köprüsü bulunamadı. EFKPulse\'u baslat.bat dosyasıyla başlatın.');
    },
    async call(method, args = []) {
      if (this.mode === 'desktop') {
        const api = window.pywebview && window.pywebview.api;
        const fn = api && api[method];
        if (typeof fn !== 'function') throw new Error(`API metodu bulunamadı: ${method}`);
        return await fn(...args);
      }
      const names = PARAM_NAMES[method] || [];
      const payload = {};
      names.forEach((name, index) => { payload[name] = args[index] === undefined ? null : args[index]; });
      const res = await fetch(`/api/${method}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) throw new Error(`Sunucu hatası (${res.status})`);
      return await res.json();
    }
  };

  async function apiCall(method, args = []) {
    let res;
    try {
      res = await Bridge.call(method, args);
    } catch (err) {
      const msg = String(err && err.message ? err.message : err).replace(/^Error:\s*/i, '');
      throw new Error(msg || 'Bağlantı hatası');
    }
    if (res && res.ok === false) {
      const err = new Error(res.error || 'İşlem başarısız oldu.');
      err.result = res;
      throw err;
    }
    return res;
  }

  // ------------------------------------------------------------------ tercihler
  const Prefs = {
    get(key, fallback) {
      try {
        const raw = localStorage.getItem(`efkpulse.${key}`);
        return raw === null ? fallback : JSON.parse(raw);
      } catch (e) { return fallback; }
    },
    set(key, value) {
      try { localStorage.setItem(`efkpulse.${key}`, JSON.stringify(value)); } catch (e) { /* depolama kapalı olabilir */ }
    },
    remove(key) {
      try { localStorage.removeItem(`efkpulse.${key}`); } catch (e) { /* yoksay */ }
    }
  };

  // ------------------------------------------------------------------ bildirimler
  const TOAST_ICONS = { success: 'check-circle', error: 'alert-triangle', warning: 'alert-triangle', info: 'info' };
  function toast(message, opts = {}) {
    const options = typeof opts === 'string' ? { type: opts } : opts;
    const type = options.type || 'info';
    const duration = options.duration === undefined ? 4200 : options.duration;
    const root = document.getElementById('toast-root');
    if (!root) return () => {};
    const el = document.createElement('div');
    el.className = `toast toast-${type}`;
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    el.innerHTML = `
      <span class="toast-icon">${icon(TOAST_ICONS[type] || 'info')}</span>
      <div class="toast-body">
        ${options.title ? `<b>${escapeHtml(options.title)}</b>` : ''}
        <span>${escapeHtml(message)}</span>
      </div>
      <button class="toast-close" type="button" aria-label="Bildirimi kapat">${icon('x')}</button>`;
    root.appendChild(el);
    requestAnimationFrame(() => el.classList.add('show'));
    let removed = false;
    const remove = () => {
      if (removed) return;
      removed = true;
      el.classList.remove('show');
      setTimeout(() => el.remove(), 280);
    };
    el.querySelector('.toast-close').addEventListener('click', remove);
    if (duration > 0) setTimeout(remove, duration);
    return remove;
  }

  // ------------------------------------------------------------------ modal
  const Modal = {
    root: null,
    backdrop: null,
    lastFocus: null,
    onClose: null,
    locked: false,
    _keyHandler: null,
    open({ title = '', subtitle = '', iconName = 'info', iconTone = '', body = '', footer = '', size = '', onClose = null, dismissible = true }) {
      const root = document.getElementById('modal-root');
      this.lastFocus = document.activeElement;
      this.onClose = onClose;
      this.locked = false;
      this.dismissible = dismissible;
      const headerIcon = iconName ? `<span class="modal-icon ${iconTone}">${icon(iconName)}</span>` : '';
      root.innerHTML = `
        <div class="modal-backdrop" data-modal-backdrop>
          <div class="modal ${size}" role="dialog" aria-modal="true" aria-labelledby="modal-title">
            <div class="modal-head">
              <div class="modal-head-left">
                ${headerIcon}
                <div>
                  <h3 id="modal-title">${escapeHtml(title)}</h3>
                  ${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}
                </div>
              </div>
              ${dismissible ? `<button class="icon-btn modal-x" type="button" data-modal-close aria-label="Kapat">${icon('x')}</button>` : ''}
            </div>
            <div class="modal-body">${body}</div>
            ${footer ? `<div class="modal-footer">${footer}</div>` : ''}
          </div>
        </div>`;
      this.root = root;
      this.backdrop = root.querySelector('[data-modal-backdrop]');
      root.classList.add('open');
      document.body.classList.add('modal-open');
      root.querySelectorAll('[data-modal-close]').forEach((btn) => {
        btn.addEventListener('click', () => this.close());
      });
      this.backdrop.addEventListener('mousedown', (ev) => {
        if (ev.target === this.backdrop) this.close();
      });
      this._keyHandler = (ev) => {
        if (ev.key === 'Escape') { ev.preventDefault(); this.close(); }
        if (ev.key === 'Tab') this._trapFocus(ev);
      };
      document.addEventListener('keydown', this._keyHandler);
      setTimeout(() => {
        const target = root.querySelector('[autofocus]') || root.querySelector('.modal-footer .btn-primary, .modal-footer .btn-danger, .modal-footer .btn') || root.querySelector('.modal-x');
        if (target) target.focus();
      }, 40);
      return root;
    },
    _trapFocus(ev) {
      if (!this.root) return;
      const focusable = Array.from(this.root.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select, textarea')).filter((el) => el.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
      else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
    },
    lock() { this.locked = true; },
    unlock() { this.locked = false; },
    close(force = false) {
      if (this.locked && !force) return;
      if (!this.root) return;
      document.removeEventListener('keydown', this._keyHandler);
      this.root.classList.remove('open');
      this.root.innerHTML = '';
      document.body.classList.remove('modal-open');
      this.root = null;
      this.backdrop = null;
      this.locked = false;
      if (this.lastFocus && typeof this.lastFocus.focus === 'function') {
        try { this.lastFocus.focus(); } catch (e) { /* yoksay */ }
      }
      const cb = this.onClose; this.onClose = null;
      if (typeof cb === 'function') cb();
    }
  };

  const CATEGORY_ICONS = {
    user_temp: 'zap', windows_temp: 'monitor', browser_cache: 'globe', gpu_shader_cache: 'layers',
    thumbnail_cache: 'image', crash_dumps: 'alert-triangle', windows_logs: 'file-text',
    update_cache: 'download', app_caches: 'package', recycle_bin: 'trash'
  };
  const RISK_LABELS = { low: 'Düşük risk', medium: 'Orta risk', high: 'Yüksek risk' };
  CATEGORY_ICONS.prefetch = 'layers';

  window.EFK = {
    icon, ICON_PATHS, clamp, num, fmtBytes, fmtRate, fmtNum, fmtPercent, fmtUptime, fmtClock, fmtDate, fmtTime,
    relativeTime, shortCpuName, shortUser, escapeHtml, cssVar, hexToRgba, debounce, uid, Bridge, apiCall,
    Prefs, toast, Modal, CATEGORY_ICONS, RISK_LABELS
  };
})();
