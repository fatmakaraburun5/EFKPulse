/* EFKPulse — uygulama mantığı, sayfalar ve etkileşimler */
(function () {
  'use strict';

  const {
    icon, clamp, num, fmtBytes, fmtRate, fmtNum, fmtUptime, fmtDate, fmtTime,
    relativeTime, shortCpuName, shortUser, escapeHtml, apiCall, toast, Modal, Prefs, CATEGORY_ICONS, RISK_LABELS
  } = window.EFK;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const pad = (v) => String(v).padStart(2, '0');
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const COLORS = ['#c86a83', '#e58fa4', '#d9a26b', '#b07856', '#7a9a7f', '#8a86b3', '#cf9188', '#9b8876', '#6d9880', '#b56886'];
  const CATEGORY_COLORS = {
    user_temp: '#d9a26b', windows_temp: '#b58a7a', browser_cache: '#c86a83', gpu_shader_cache: '#8a86b3',
    thumbnail_cache: '#7a9a7f', crash_dumps: '#c25b6b', windows_logs: '#b56886', update_cache: '#cf9760',
    prefetch: '#b07856', app_caches: '#9485a8', recycle_bin: '#7fae9a'
  };
  const DEFAULT_CLEAN = new Set(['user_temp', 'windows_temp', 'prefetch', 'browser_cache', 'gpu_shader_cache', 'thumbnail_cache', 'crash_dumps', 'app_caches']);
  const VALID_THEMES = ['blush', 'nude', 'sage', 'slate'];
  const LIGHT_THEMES = ['blush', 'nude', 'sage'];
  const PALETTE_META = {
    blush: { name: 'Pudra / Blush', desc: 'Pudra pembe, krem ve sıcak gri', mode: 'light', bg: '#fbf3f3', accent: '#c86a83', accent2: '#e9a1b4' },
    nude: { name: 'Sıcak Bej / Nude', desc: 'Sıcak bej, kum ve yumuşak kahve', mode: 'light', bg: '#f7f1e7', accent: '#b07856', accent2: '#d7a27d' },
    sage: { name: 'Yumuşak Adaçayı', desc: 'Pastel adaçayı yeşili ve krem', mode: 'light', bg: '#f2f5ef', accent: '#6d9880', accent2: '#9fc0aa' },
    slate: { name: 'Koyu Arduvaz / Gece', desc: 'Koyu arduvaz zemin, pastel vurgular', mode: 'dark', bg: '#11141c', accent: '#e09aa9', accent2: '#a5c9b3' }
  };
  const DEFAULT_THRESHOLDS = { cpuTemp: 85, gpuTemp: 85, diskTemp: 60, ram: 85, diskFullness: 90, diskBusy: 85, cpuLoad: 90 };
  function normalizeTheme(value) {
    if (VALID_THEMES.includes(value)) return value;
    if (value === 'dark') return 'slate';
    return 'blush';
  }
  const PAGE_META = {
    overview: { title: 'Genel Bakış', subtitle: 'Sistem nabzı, sıcaklıklar, akıllı öneriler ve hızlı bakım tek ekranda.' },
    performance: { title: 'Performans', subtitle: 'İşlemci, bellek, disk, ağ ve GPU yükünü sıcaklıklarla birlikte incele.' },
    processes: { title: 'Süreçler', subtitle: 'Uygulamaları gruplayarak izle; son kullanımına göre güvenle sonlandır.' },
    tabs: { title: 'Tarayıcı & Sekme Kontrolü', subtitle: 'Açık tarayıcı sekmelerini ve uygulamaları gör; tek tek veya toplu güvenle kapat.' },
    benchmark: { title: 'Total Benchmark', subtitle: 'CPU, RAM, disk, ağ ve ping performansını tek tıkla ölç; skorunu önceki testlerle karşılaştır.' },
    'ag-speedtest': { title: 'Ağ / Speedtest', subtitle: 'İndirme, yükleme ve ping ölçümü ile anlık ağ durumu.' },
    cleaner: { title: 'Akıllı Temizlik', subtitle: 'Önbellek, geçici dosyalar, Geri Dönüşüm Kutusu ve DNS’i güvenle temizle.' },
    startup: { title: 'Başlangıç', subtitle: 'Windows açılışını hızlandırmak için otomatik başlayan uygulamaları düzenle.' },
    hardware: { title: 'Donanım', subtitle: 'İşlemci, bellek, depolama, ekran kartı, sensörler ve ağ bileşenleri.' },
    settings: { title: 'Ayarlar & Hakkında', subtitle: 'Pastel temalar, uyarı eşikleri, bildirimler ve EFKPulse marka bilgileri.' }
  };

  const State = {
    ready: false,
    app: null,
    branding: null,
    admin: false,
    paths: {},
    categories: [],
    frozen: false,
    settings: null,
    thresholds: { ...DEFAULT_THRESHOLDS },
    notificationsEnabled: true,
    testHistory: [],
    maintenance: null,
    maintenanceBusy: false,
    recommendations: [],
    recommendationsLoading: false,
    recBusy: new Set(),
    fullTestBusy: false,
    quickCleanBusy: false,
    alerts: [],
    alertSignature: '',
    lastNotifiedKey: '',
    lastNotifiedAt: 0,
    icons: {},
    scan: null,
    cleanerSelected: new Set(DEFAULT_CLEAN),
    cleanerBusy: null,
    lastCleanResult: null,
    lastCleanDismissed: false,
    snapshot: null,
    processes: null,
    loadingProcesses: false,
    hardware: null,
    hardwareBusy: false,
    hardwareError: null,
    startup: null,
    startupLoading: false,
    startupError: null,
    startupFilter: 'all',
    toggleBusy: new Set(),
    page: 'overview',
    theme: normalizeTheme(Prefs.get('theme', 'blush')),
    lastLightTheme: LIGHT_THEMES.includes(Prefs.get('lastLightTheme', 'blush')) ? Prefs.get('lastLightTheme', 'blush') : 'blush',
    pollMs: [1000, 2000, 3000].includes(Number(Prefs.get('pollMs', 2000))) ? Number(Prefs.get('pollMs', 2000)) : 2000,
    polling: false,
    online: true,
    offlineNotified: false,
    lastSnapshotAt: 0,
    timers: {},
    processView: { viewMode: 'groups', search: '', safety: 'all', sortKey: 'memoryBytes', sortDir: 'desc', limit: 150 },
    overlay: { supported: false, visible: false, topmost: true, busy: false }
  };

  // =========================================================================== küçük yardımcılar
  function setText(id, value) {
    const el = document.getElementById(id);
    if (el && el.textContent !== String(value)) el.textContent = String(value);
  }

  function setHtmlIfChanged(el, html) {
    if (!el) return;
    if (el.dataset.sig === html) return;
    el.dataset.sig = html;
    el.innerHTML = html;
  }

  function hydrateIcons(root = document) {
    $$('[data-icon]', root).forEach((el) => { el.innerHTML = icon(el.dataset.icon); });
  }

  function initialOf(name) {
    const base = String(name || '?').replace(/\.[^.]+$/, '').trim();
    return (base[0] || '?').toUpperCase();
  }

  function avatarColor(name) {
    let hash = 0;
    for (const ch of String(name || '')) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    return COLORS[hash % COLORS.length];
  }

  function safetyInfo(safety) {
    if (safety === 'safe') return { cls: 'badge-safe', ic: 'shield-check', label: 'Güvenli' };
    if (safety === 'caution') return { cls: 'badge-caution', ic: 'shield-alert', label: 'Dikkatli' };
    return { cls: 'badge-protected', ic: 'lock', label: 'Korumalı' };
  }

  function safetyBadge(p) {
    const info = safetyInfo(p.safety);
    return `<span class="badge ${info.cls}">${icon(info.ic)} ${escapeHtml(p.safetyLabel || info.label)}</span>`;
  }

  function lastActiveSub(ms) {
    if (!ms) return '—';
    if (Date.now() - ms < 86400000) return fmtTime(ms);
    return fmtDate(ms, true);
  }

  function setButtonBusy(btn, busy, busyHtml) {
    if (!btn) return;
    if (busy) {
      if (!btn.dataset.originalHtml) btn.dataset.originalHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = busyHtml || '<span class="spinner"></span> Lütfen bekleyin…';
    } else {
      btn.disabled = false;
      if (btn.dataset.originalHtml) { btn.innerHTML = btn.dataset.originalHtml; delete btn.dataset.originalHtml; }
    }
  }

  // =========================================================================== tema / marka / saat
  function applyTheme(theme, options = {}) {
    const value = normalizeTheme(theme);
    const persist = options === true || (options && options.persist === true);
    State.theme = value;
    if (LIGHT_THEMES.includes(value)) State.lastLightTheme = value;
    document.documentElement.setAttribute('data-theme', value);
    const meta = PALETTE_META[value] || PALETTE_META.blush;
    Prefs.set('theme', value);
    Prefs.set('lastLightTheme', State.lastLightTheme);
    const themeColor = document.querySelector('meta[name="theme-color"]');
    if (themeColor) themeColor.setAttribute('content', meta.bg);
    const isDark = value === 'slate';
    const themeIcon = document.getElementById('theme-icon');
    if (themeIcon) {
      const nextIcon = isDark ? 'sun' : 'moon';
      themeIcon.dataset.icon = nextIcon;
      themeIcon.innerHTML = icon(nextIcon);
    }
    const themeBtn = document.getElementById('theme-btn');
    if (themeBtn) themeBtn.title = isDark ? `Gündüz moduna geç (${PALETTE_META[State.lastLightTheme].name})` : 'Gece moduna geç (Koyu Arduvaz)';
    const paletteBtn = document.getElementById('palette-btn');
    if (paletteBtn) {
      const sw = paletteBtn.querySelector('.palette-swatch');
      if (sw) sw.style.background = `linear-gradient(135deg, ${meta.accent}, ${meta.accent2})`;
      paletteBtn.title = `Tema: ${meta.name}`;
    }
    const menu = document.getElementById('palette-menu');
    if (menu) {
      $$('[data-theme-option]', menu).forEach((btn) => btn.classList.toggle('active', btn.dataset.themeOption === value));
    }
    if (persist) saveSettings({ theme: value, last_light_theme: State.lastLightTheme });
    requestAnimationFrame(() => redrawActiveCharts());
  }

  function toggleDayNight() {
    if (State.theme === 'slate') {
      const target = LIGHT_THEMES.includes(State.lastLightTheme) ? State.lastLightTheme : 'blush';
      applyTheme(target, { persist: true });
      toast(`Gündüz modu: ${PALETTE_META[target].name}`, { type: 'info', duration: 1900 });
    } else {
      State.lastLightTheme = State.theme;
      applyTheme('slate', { persist: true });
      toast('Gece modu: Koyu Arduvaz Pastel', { type: 'info', duration: 1900 });
    }
    if (State.page === 'settings') renderSettingsPage();
  }

  function selectTheme(theme) {
    const value = normalizeTheme(theme);
    applyTheme(value, { persist: true });
    const menu = document.getElementById('palette-menu');
    if (menu) menu.classList.remove('show');
    if (State.page === 'settings') renderSettingsPage();
    toast(`Tema: ${PALETTE_META[value].name}`, { type: 'info', duration: 1800 });
  }

  function renderPaletteMenu() {
    const menu = document.getElementById('palette-menu');
    if (!menu) return;
    menu.innerHTML = `
      <div class="palette-menu-head"><span>Pastel Tema Seç</span><small>Tek tıkla geç</small></div>
      ${VALID_THEMES.map((id) => {
        const m = PALETTE_META[id];
        return `<button class="palette-option ${State.theme === id ? 'active' : ''}" type="button" data-theme-option="${id}">
          <span class="palette-dot" style="background: linear-gradient(135deg, ${m.accent}, ${m.accent2})"></span>
          <span class="palette-option-text"><b>${m.name}</b><small>${m.desc}</small></span>
          <span class="palette-mode-tag">${m.mode === 'dark' ? 'Gece' : 'Gündüz'}</span>
          <span class="palette-check">${icon('check')}</span>
        </button>`;
      }).join('')}`;
    $$('[data-theme-option]', menu).forEach((btn) => btn.addEventListener('click', () => selectTheme(btn.dataset.themeOption)));
  }

  function applySettings(settings) {
    if (!settings) return;
    State.settings = settings;
    State.thresholds = { ...DEFAULT_THRESHOLDS, ...(settings.thresholds || {}) };
    State.notificationsEnabled = settings.notifications_enabled !== false;
    State.testHistory = Array.isArray(settings.test_history) ? settings.test_history : [];
    State.lastLightTheme = LIGHT_THEMES.includes(settings.last_light_theme) ? settings.last_light_theme : (State.lastLightTheme || 'blush');
    const theme = normalizeTheme(settings.theme);
    applyTheme(theme, { persist: false });
  }

  async function saveSettings(patch) {
    if (State.settings) {
      const next = JSON.parse(JSON.stringify(State.settings));
      Object.keys(patch || {}).forEach((key) => {
        if (key === 'thresholds' || key === 'window') next[key] = Object.assign({}, next[key] || {}, patch[key] || {});
        else next[key] = patch[key];
      });
      State.settings = next;
    }
    try {
      const res = await apiCall('update_settings', [patch]);
      if (res && res.settings) {
        State.settings = res.settings;
        State.thresholds = { ...DEFAULT_THRESHOLDS, ...(res.settings.thresholds || {}) };
        State.notificationsEnabled = res.settings.notifications_enabled !== false;
        State.testHistory = Array.isArray(res.settings.test_history) ? res.settings.test_history : State.testHistory;
      }
      return res;
    } catch (err) {
      toast(err.message || 'Ayarlar kaydedilemedi.', { type: 'error', duration: 3200 });
      return null;
    }
  }

  function sensorKind(label) {
    const low = String(label || '').toLowerCase();
    if (/(cpu|package|core|tctl|tdie|k10temp|ryzen|intel)/.test(low)) return 'cpu';
    if (/(gpu|radeon|nvidia|geforce|graphics)/.test(low)) return 'gpu';
    if (/(disk|nvme|ssd|hdd|drive|storage)/.test(low)) return 'disk';
    return 'other';
  }

  function sensorDisplay(t) {
    const raw = String((t && (t.label || t.name)) || 'Sıcaklık Sensörü').trim();
    const src = String((t && t.source) || 'Sensör').trim() || 'Sensör';
    const kind = String((t && t.kind) || '').toLowerCase();
    const estimated = !!(t && (t.estimated || /tahmini|estimated/i.test(raw + ' ' + src)));
    if (t && t.name) {
      return {
        name: String(t.name),
        detail: String(t.detail || (estimated ? 'Gerçek sensör okunamadı; sistem yükünden hesaplanan tahmini değer' : '')),
        source: src, raw, estimated
      };
    }
    // Backend alanı yoksa (örn. disk kaydı veya eski önbellek) etiketi anlamlı Türkçe ada çevir.
    let name = `Sistem Sensörü · ${raw}`;
    let detail = 'Sistem / anakart sıcaklık sensörü';
    const compact = raw.toLowerCase().replace(/[\s._\\/-]+/g, '');
    const isZone = /^(?:tztz|tzthm|thm|tz|thrm|tmp)\d+$/.test(compact) || /thermal zone|termal bölge|acpi zone/i.test(raw);
    if (estimated) {
      name = 'İşlemci (CPU) · Tahmini Yük Isısı';
      detail = 'Gerçek sensör okunamadı; sistem yükünden hesaplanan tahmini değer';
    } else if (isZone) {
      name = 'İşlemci (CPU) Termal Bölgesi';
      detail = 'Anakart üzerindeki ACPI termal bölgesi · işlemci/sistem çevresi';
    } else if (kind === 'gpu' || /gpu|radeon|nvidia|geforce|graphics|ekran kartı/i.test(raw)) {
      let base = raw.replace(/\s*\((?:gpu|ekran kartı)\)\s*$/i, '').trim();
      if (/^(gpu|gpu core|gpu hot ?spot|gpu memory|gpu vram|core|hot ?spot|radeon|nvidia|geforce|graphics|video)$/i.test(base)) base = '';
      const part = /hot ?spot/i.test(raw) ? 'Sıcak Nokta' : /memory|vram/i.test(raw) ? 'Bellek (VRAM)' : /core/i.test(raw) ? 'Çekirdek' : '';
      name = ['Ekran Kartı (GPU)', base, part].filter(Boolean).join(' · ');
      detail = part === 'Çekirdek' ? 'Ekran kartı çekirdek sıcaklığı' : part === 'Sıcak Nokta' ? 'Ekran kartı sıcak nokta sıcaklığı' : part === 'Bellek (VRAM)' ? 'Ekran kartı bellek sıcaklığı' : 'Ekran kartı sıcaklığı';
    } else if (kind === 'disk' || /disk|nvme|ssd|hdd|drive|storage|depolama/i.test(raw)) {
      let model = raw.replace(/\s*\((?:disk|depolama|ssd|hdd|storage)\)\s*$/i, '').trim();
      if (/^(disk|nvme|ssd|hdd|drive|storage|hard disk|depolama)$/i.test(model)) model = '';
      name = model ? `Depolama Diski · ${model}` : 'Depolama Diski (SSD/HDD)';
      detail = 'SSD/HDD depolama diski sıcaklığı';
    } else if (/\b(ram|memory|dimm|bellek)\b/i.test(raw)) {
      name = /^(memory|ram|bellek)$/i.test(raw) ? 'Bellek (RAM)' : `Bellek (RAM) · ${raw}`;
      detail = 'Bellek (RAM) sıcaklığı';
    } else if (/motherboard|mainboard|anakart|chipset|pch/i.test(raw) || /^(system|sistem)$/i.test(raw)) {
      name = /^(system|sistem)$/i.test(raw) ? 'Anakart / Sistem' : (/anakart/i.test(raw) ? raw : `Anakart · ${raw}`);
      detail = 'Anakart üzerindeki sıcaklık sensörü';
    } else if (kind === 'cpu' || /cpu|processor|package|core|tctl|tdie|k10temp|ryzen|intel|işlemci/i.test(raw)) {
      const pkg = raw.match(/package(?:\s*id)?\s*#?\s*(\d+)/i);
      const core = raw.match(/\bcore\s*#?\s*(\d+)/i);
      if (/package/i.test(raw)) {
        name = `İşlemci (CPU) · ${pkg ? 'Paket ' + pkg[1] : 'Paket'}`;
        detail = 'İşlemci paket (CPU Package) sıcaklığı';
      } else if (/tctl|tdie/i.test(raw)) {
        name = 'İşlemci (CPU) · Tctl/Tdie';
        detail = 'AMD işlemci çekirdek sıcaklığı (Tctl/Tdie)';
      } else if (core) {
        name = `İşlemci (CPU) · Çekirdek ${core[1]}`;
        detail = 'İşlemci çekirdeği sıcaklığı';
      } else if (/^(cpu|processor|işlemci|cpu temperature|işlemci sıcaklığı)$/i.test(raw)) {
        name = 'İşlemci (CPU)';
        detail = 'İşlemci sıcaklığı';
      } else if (/işlemci/i.test(raw)) {
        name = raw;
        detail = 'İşlemci sıcaklığı';
      } else {
        name = `İşlemci (CPU) · ${raw}`;
        detail = 'İşlemci sıcaklığı';
      }
    }
    return { name, detail, source: src, raw, estimated };
  }

  function renderSensorTiles(sensors) {
    return `<div class="sensor-grid">${(sensors || []).map((t) => {
      const d = sensorDisplay(t);
      const temp = Number(t.value) || 0;
      const width = clamp(((temp - 25) / 75) * 100, 3, 100);
      const tip = [d.raw, d.source].filter(Boolean).join(' · ');
      return `<div class="sensor-tile">
        <div class="sensor-label" title="${escapeHtml(tip)}">${escapeHtml(d.name)}${d.estimated ? ' <span class="tag tag-medium">Tahmini</span>' : ''}</div>
        ${d.detail ? `<div class="sensor-detail">${escapeHtml(d.detail)}</div>` : ''}
        <div class="sensor-value"><b>${num(temp, 0)} °C</b><small>${escapeHtml(d.source)}</small></div>
        <div class="sensor-bar"><span style="width: ${width}%"></span></div>
      </div>`;
    }).join('')}</div>`;
  }

  function lastUseLabel(ms) {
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

  function formatSignedBytes(delta) {
    if (!delta) return '0 B';
    const sign = delta > 0 ? '+' : '-';
    return `${sign}${fmtBytes(Math.abs(delta), 2)}`;
  }

  function applyBranding() {
    const branding = State.branding;
    if (!branding) return;
    const uri = branding.dataUri;
    const brandLogo = document.getElementById('brand-logo');
    const cornerLogo = document.getElementById('corner-logo');
    if (brandLogo) brandLogo.src = uri;
    if (cornerLogo) cornerLogo.src = uri;
    const bootMark = document.getElementById('boot-mark');
    if (bootMark) bootMark.innerHTML = `<img src="${uri}" alt="EFKSoft">`;
    let fav = document.querySelector('link[rel="icon"]');
    if (!fav) { fav = document.createElement('link'); fav.rel = 'icon'; document.head.appendChild(fav); }
    fav.href = uri;
  }

  function tickClock() {
    const now = new Date();
    setText('clock-time', `${pad(now.getHours())}:${pad(now.getMinutes())}`);
    const dateText = now.toLocaleDateString('tr-TR', { day: 'numeric', month: 'short', weekday: 'short' }).replace(/\s+/g, ' ');
    setText('clock-date', dateText);
  }

  function applyAdminState() {
    const chip = document.getElementById('admin-chip');
    const text = document.getElementById('admin-chip-text');
    if (chip) chip.classList.toggle('warn', !State.admin);
    if (text) text.textContent = State.admin ? 'Yönetici modu' : 'Standart mod';
    const sideVersion = $('.sidebar-version');
    if (sideVersion && State.app) sideVersion.innerHTML = `${escapeHtml(State.app.name)} <span>v${escapeHtml(State.app.version)}</span>`;
  }

  // =========================================================================== overlay widget (arka plan / oyun modu)
  function updateOverlayButton() {
    const btn = document.getElementById('overlay-toggle-btn');
    if (!btn) return;
    if (!State.overlay) State.overlay = { supported: false, visible: false, topmost: true, busy: false };
    const active = !!State.overlay.visible;
    const supported = !!State.overlay.supported;
    const top = State.overlay.topmost !== false;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    btn.disabled = !!State.overlay.busy;
    btn.title = !supported
      ? 'Arka plan / oyun modu overlay widget\'ı (masaüstü modunda kullanılabilir)'
      : `${active ? 'Overlay widget\'ını kapat' : 'Arka plan / oyun modu overlay widget\'ını aç'} · Her zaman üstte: ${top ? 'Açık' : 'Kapalı'}`;
    const html = `<span data-icon="overlay"></span>${active ? '<span class="overlay-live-dot" aria-hidden="true"></span>' : ''}`;
    if (btn.dataset.sig !== html) {
      btn.dataset.sig = html;
      btn.innerHTML = html;
      hydrateIcons(btn);
    }
  }

  async function refreshOverlayState() {
    try {
      const res = await apiCall('get_overlay_state', []);
      const prev = State.overlay || {};
      State.overlay = {
        supported: !!res.supported,
        visible: !!res.visible,
        topmost: res.topmost !== false,
        opacity: Number(res.opacity) || 80,
        busy: false
      };
      if (State.settings) {
        State.settings.overlay_enabled = State.overlay.visible;
        State.settings.overlay_topmost = State.overlay.topmost;
      }
      updateOverlayButton();
      if (State.page === 'settings' && (prev.visible !== State.overlay.visible || prev.topmost !== State.overlay.topmost || prev.supported !== State.overlay.supported)) {
        renderSettingsPage();
      }
    } catch (err) {
      if (!State.overlay) State.overlay = { supported: false, visible: false, topmost: true, busy: false };
      updateOverlayButton();
    }
    return State.overlay;
  }

  async function setOverlayOptions(patch, silent = false) {
    if (!State.overlay) State.overlay = { supported: false, visible: false, topmost: true, busy: false };
    if (State.overlay.busy) return null;
    State.overlay.busy = true;
    updateOverlayButton();
    try {
      const hasVisible = Object.prototype.hasOwnProperty.call(patch, 'visible');
      const hasTopmost = Object.prototype.hasOwnProperty.call(patch, 'topmost');
      let res;
      if (hasVisible) res = await apiCall('set_overlay_visible', [!!patch.visible, hasTopmost ? !!patch.topmost : null]);
      else res = await apiCall('set_overlay_topmost', [!!patch.topmost]);
      if (res && res.supported === false) {
        State.overlay.supported = false;
        if (!silent) toast(res.message || res.error || 'Overlay widget\'ı yalnızca masaüstü uygulamasında kullanılabilir.', { type: 'info', title: 'Overlay Widget', duration: 3600 });
      } else if (res) {
        State.overlay.supported = res.supported !== false;
        State.overlay.visible = !!res.visible;
        State.overlay.topmost = res.topmost !== false;
        if (State.settings) {
          State.settings.overlay_enabled = State.overlay.visible;
          State.settings.overlay_topmost = State.overlay.topmost;
        }
        if (!silent) {
          const msg = res.message || (State.overlay.visible ? 'Overlay widget açıldı; sol üst köşede her zaman üstte kalır.' : 'Overlay widget kapatıldı.');
          toast(msg, { type: 'success', title: 'Overlay Widget', duration: 2800 });
        }
      }
    } catch (err) {
      if (!silent) toast(err.message || 'Overlay durumu değiştirilemedi.', { type: 'error', title: 'Overlay Widget', duration: 4400 });
    } finally {
      State.overlay.busy = false;
      updateOverlayButton();
      if (State.page === 'settings') renderSettingsPage();
    }
    return State.overlay;
  }

  async function toggleOverlayFromTopbar() {
    if (!State.overlay) State.overlay = { supported: false, visible: false, topmost: true, busy: false };
    if (State.overlay.busy) return;
    if (!State.overlay.supported) await refreshOverlayState();
    if (!State.overlay.supported) {
      toast('Arka plan / oyun modu overlay widget\'ı yalnızca masaüstü uygulamasında kullanılabilir. Tarayıcı yedek modunda ayrı pencere açılamaz.', { type: 'info', title: 'Overlay masaüstü modunda', duration: 4200 });
      return;
    }
    await setOverlayOptions({ visible: !State.overlay.visible });
  }

  // =========================================================================== üst düzey yenileme
  function updateLiveStatus() {
    const pill = document.getElementById('live-pill');
    const text = document.getElementById('live-text');
    const side = document.getElementById('side-live');
    if (pill) pill.classList.toggle('offline', !State.online);
    if (text) text.textContent = State.online ? 'Canlı' : 'Bağlantı kesildi';
    if (side) side.classList.toggle('offline', !State.online);
  }

  function updateSidebarLive(snap) {
    if (!snap) return;
    const health = snap.health || {};
    const score = Math.round(Number(health.score) || 0);
    setText('side-health', score);
    const bar = document.getElementById('side-health-bar');
    if (bar) bar.style.width = `${clamp(score, 0, 100)}%`;
    setText('side-uptime', fmtUptime(snap.uptime));
  }

  function updateNavBadges() {
    const procBadge = document.getElementById('nav-badge-processes');
    if (procBadge) {
      if (State.processes && State.processes.summary) {
        procBadge.textContent = fmtNum(State.processes.summary.total);
        procBadge.hidden = false;
      } else {
        procBadge.hidden = true;
      }
    }
    const startupBadge = document.getElementById('nav-badge-startup');
    if (startupBadge) {
      if (State.startup && State.startup.counts) {
        startupBadge.textContent = fmtNum(State.startup.counts.enabled);
        startupBadge.hidden = false;
        startupBadge.title = `${State.startup.counts.enabled} etkin başlangıç öğesi`;
      } else {
        startupBadge.hidden = true;
      }
    }
    const cleanBadge = document.getElementById('nav-badge-cleaner');
    if (cleanBadge) {
      if (State.scan && State.scan.total_bytes > 0 && State.scan.total_files > 0) {
        cleanBadge.textContent = fmtBytes(State.scan.total_bytes, 0);
        cleanBadge.hidden = false;
        cleanBadge.title = 'Temizlenebilir alan';
      } else {
        cleanBadge.hidden = true;
      }
    }
  }

  async function pollSnapshot(initial = false) {
    if (State.polling) return;
    State.polling = true;
    try {
      const snap = await apiCall('get_snapshot');
      State.snapshot = snap;
      State.online = true;
      State.offlineNotified = false;
      State.lastSnapshotAt = Date.now();
      updateLiveStatus();
      updateSidebarLive(snap);
      try {
        const alerts = evaluateAlerts(snap);
        handleAlerts(alerts, snap, State.ready && !initial);
      } catch (alertErr) { console.warn('Uyarı değerlendirmesi:', alertErr); }
      if (State.page === 'overview') updateOverview();
      if (State.page === 'performance') updatePerformance();
      if (State.page === 'hardware' && State.hardware) { /* sensörler donanım sekmesinde statik kalır */ }
    } catch (err) {
      State.online = false;
      updateLiveStatus();
      if (!initial && !State.offlineNotified) {
        State.offlineNotified = true;
        toast('İzleme verileri alınamıyor. Bağlantı yeniden kurulmaya çalışılıyor.', { type: 'warning', title: 'Veri akışı kesildi' });
      }
      if (initial) console.warn('İlk anlık görüntü alınamadı:', err.message);
    } finally {
      State.polling = false;
    }
  }

  function restartSnapshotTimer() {
    if (State.timers.snapshot) clearInterval(State.timers.snapshot);
    State.timers.snapshot = setInterval(() => pollSnapshot(false), State.pollMs);
  }

  function scheduleTimers() {
    restartSnapshotTimer();
    if (State.timers.processes) clearInterval(State.timers.processes);
    State.timers.processes = setInterval(() => {
      if (State.page === 'processes' || State.page === 'overview') loadProcesses(true, false);
    }, 3000);
    if (State.timers.clock) clearInterval(State.timers.clock);
    State.timers.clock = setInterval(tickClock, 1000);
    if (State.timers.branding) clearInterval(State.timers.branding);
    State.timers.branding = setInterval(checkBrandingUpdate, 9000);
    if (State.timers.overlay) clearInterval(State.timers.overlay);
    State.timers.overlay = setInterval(() => {
      if (!State.ready || !State.overlay || State.overlay.busy) return;
      refreshOverlayState();
    }, 2500);
    setTimeout(() => { if (State.ready && State.overlay && !State.overlay.busy) refreshOverlayState(); }, 900);
  }

  async function manualRefresh() {
    if (!State.ready) return;
    const btn = document.getElementById('refresh-btn');
    if (btn && btn.classList.contains('spinning')) return;
    if (btn) btn.classList.add('spinning');
    try {
      await pollSnapshot(false);
      if (State.page === 'processes') await loadProcesses(true, true);
      else if (State.page === 'startup') await loadStartup(true);
      else if (State.page === 'hardware') await loadHardware(true);
      else if (State.page === 'overview') { await loadProcesses(true, false); await loadMaintenance(false); await loadRecommendations(true, false); }
      else if (State.page === 'tabs') { if (window.EFK.tabControl) await window.EFK.tabControl.refresh(true); }
      else if (State.page === 'benchmark') { if (window.EFK.benchmarkPage) await window.EFK.benchmarkPage.refresh(true); }
      else if (State.page === 'ag-speedtest') { if (window.EFK.speedtestPage) await window.EFK.speedtestPage.refresh(true); }
      else if (State.page === 'settings') renderSettingsPage();
      toast('Veriler yenilendi.', { type: 'info', duration: 1700 });
    } catch (err) {
      toast(err.message || 'Yenileme başarısız.', { type: 'error' });
    } finally {
      if (btn) btn.classList.remove('spinning');
    }
  }

  // =========================================================================== GENEL BAKIŞ
  function kpiShell(key, label, iconName, color) {
    return `
      <article class="kpi-card" style="--kc: ${color}">
        <div class="kpi-top">
          <span class="kpi-icon">${icon(iconName)}</span>
          <div class="kpi-title"><span>${label}</span><small id="kpi-${key}-sub">—</small></div>
        </div>
        <div class="kpi-value-row">
          <div class="kpi-value"><span id="kpi-${key}-val">—</span><em id="kpi-${key}-unit">%</em></div>
          <div class="kpi-ring">
            <svg viewBox="0 0 48 48" aria-hidden="true"><circle class="ring-track" cx="24" cy="24" r="19"></circle><circle class="ring-fill" id="ring-${key}" cx="24" cy="24" r="19"></circle></svg>
          </div>
        </div>
        <div class="kpi-spark"><canvas id="spark-${key}"></canvas></div>
        <div class="kpi-foot"><span id="kpi-${key}-foot">—</span><b id="kpi-${key}-extra">—</b></div>
      </article>`;
  }

  function buildOverviewShell() {
    const page = document.getElementById('page-overview');
    if (!page || document.getElementById('kpi-grid')) return;
    page.innerHTML = `
      <div class="kpi-grid" id="kpi-grid">
        ${kpiShell('cpu', 'İşlemci', 'cpu', 'var(--c-lavender)')}
        ${kpiShell('mem', 'Bellek', 'memory', 'var(--c-pink)')}
        ${kpiShell('gpu', 'Ekran Kartı', 'gauge', 'var(--c-mint)')}
        ${kpiShell('disk', 'Disk Alanı', 'hard-drive', 'var(--c-amber)')}
      </div>
      <div class="alert-banner" id="overview-alerts" hidden></div>
      <div class="overview-main">
        <article class="card chart-card">
          <div class="card-head">
            <div>
              <h3 class="card-title">${icon('activity')} Sistem Nabzı</h3>
              <p class="card-sub">Son 90 saniye · saniyelik canlı örnekler</p>
            </div>
            <div class="chart-legend">
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-lavender)"></span>İşlemci <b id="legend-cpu">—</b></span>
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-pink)"></span>Bellek <b id="legend-mem">—</b></span>
            </div>
          </div>
          <div class="pulse-chart-box"><canvas id="chart-pulse"></canvas></div>
        </article>
        <article class="card health-card" id="health-card">
          <div class="card-head">
            <div>
              <h3 class="card-title">${icon('shield-check')} Sağlık Puanı</h3>
              <p class="card-sub">Anlık yük, bellek, disk ve sıcaklık değerlendirmesi</p>
            </div>
            <button class="card-link" type="button" data-nav="performance">Ayrıntılar ${icon('chevron-right')}</button>
          </div>
          <div class="health-top">
            <div class="health-ring" id="health-ring" style="--sc: var(--good)">
              <svg viewBox="0 0 124 124" aria-hidden="true"><circle class="ring-track" cx="62" cy="62" r="50"></circle><circle class="ring-fill" id="health-ring-fill" cx="62" cy="62" r="50"></circle></svg>
              <div class="health-center"><b id="health-score">—</b><small>/ 100</small></div>
            </div>
            <div class="health-label">
              <span>Genel Durum</span>
              <strong id="health-label">—</strong>
              <span class="badge badge-good" id="health-badge">—</span>
              <p id="health-note">—</p>
            </div>
          </div>
          <div class="health-factors" id="health-factors"></div>
        </article>
      </div>
      <div class="overview-care">
        <article class="card hotspot-card" id="hotspot-card">
          <div class="card-head">
            <div>
              <h3 class="card-title">${icon('zap')} En Çok Zorlanan &amp; Isınan Bileşen</h3>
              <p class="card-sub">Çekirdek, GPU ve disk yükü ile sıcaklık sensörlerinin bileşik analizi</p>
            </div>
            <span class="badge badge-accent" id="hotspot-reason-badge">—</span>
          </div>
          <div id="hotspot-body"><div class="empty-state small"><span class="spinner"></span><p>Donanım yükü analiz ediliyor…</p></div></div>
        </article>
        <article class="card quick-maint-card" id="quick-maint-card">
          <div class="card-head">
            <div>
              <h3 class="card-title">${icon('sparkles')} Hızlı Bakım</h3>
              <p class="card-sub">Tek tıkla güvenli önbellek temizliği, geri dönüşüm, DNS ve tam test</p>
            </div>
          </div>
          <button class="quick-clean-btn" id="quick-clean-btn" type="button">
            <span class="qc-main">${icon('trash')}<span><b>Önbellekte Tutulan Verileri Temizle</b><small id="quick-clean-hint">Tahmini temizlenebilir alan hesaplanıyor…</small></span></span>
            <span class="count-chip" id="quick-clean-size">—</span>
          </button>
          <div class="quick-maint-grid">
            <div class="qm-item">
              <span class="qm-ico">${icon('recycle')}</span>
              <div class="qm-text"><b>Geri Dönüşüm Kutusu</b><small id="quick-recycle-text">—</small></div>
              <button class="btn btn-sm" type="button" id="quick-recycle-btn">Boşalt</button>
            </div>
            <div class="qm-item">
              <span class="qm-ico">${icon('globe')}</span>
              <div class="qm-text"><b>DNS Önbelleği</b><small>Eski DNS kayıtlarını temizle</small></div>
              <button class="btn btn-sm" type="button" id="quick-dns-btn">Yenile</button>
            </div>
          </div>
          <button class="btn btn-primary quick-test-btn" id="run-full-test-btn" type="button">${icon('refresh')} Her Şeyi Yeniden Test Et</button>
        </article>
      </div>
      <div class="overview-bottom">
        <article class="card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('globe')} Ağ Trafiği</h3><p class="card-sub">Anlık indirme ve gönderme hızı</p></div>
          </div>
          <div class="net-stats">
            <div class="net-stat">
              <span class="net-ico" style="--nc: var(--c-mint)">${icon('arrow-down')}</span>
              <div><b id="ov-down">—</b><small>İndirme</small></div>
            </div>
            <div class="net-stat">
              <span class="net-ico" style="--nc: var(--c-lavender)">${icon('arrow-up')}</span>
              <div><b id="ov-up">—</b><small>Gönderme</small></div>
            </div>
          </div>
          <div class="net-mini-chart"><canvas id="chart-net-mini"></canvas></div>
          <div class="mini-meta" id="ov-net-meta"></div>
        </article>
        <article class="card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('hard-drive')} Disk Birimleri</h3><p class="card-sub">Doluluk, boş alan ve sıcaklık durumu</p></div>
          </div>
          <div class="vol-list" id="overview-volumes"></div>
        </article>
        <article class="card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('processes')} Öne Çıkan Süreçler</h3><p class="card-sub">Anlık CPU kullanımına göre ilk 5 uygulama</p></div>
            <button class="card-link" type="button" data-nav="processes">Tümünü Gör ${icon('chevron-right')}</button>
          </div>
          <div class="top-proc-list" id="overview-top-procs"></div>
        </article>
      </div>
      <div class="overview-lower">
        <article class="card rec-card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('zap')} Önerilen İşlemler</h3><p class="card-sub">Anlık duruma göre akıllı öneriler · tek tıkla uygula</p></div>
            <button class="card-link" type="button" id="rec-refresh-btn">${icon('refresh')} Yenile</button>
          </div>
          <div class="rec-list" id="recommendations-list"></div>
        </article>
        <div class="overview-stack">
          <article class="card quick-cmd-card">
            <div class="card-head">
              <div><h3 class="card-title">${icon('zap')} Hızlı Komut Paneli</h3><p class="card-sub">Günlük bakım işleri için tek tık</p></div>
            </div>
            <div class="quick-cmd-grid">
              <button class="quick-cmd" type="button" data-quick-cmd="dns"><span class="qc-ico">${icon('globe')}</span><span><b>DNS Yenile</b><small>ipconfig /flushdns</small></span></button>
              <button class="quick-cmd" type="button" data-quick-cmd="renew"><span class="qc-ico">${icon('network')}</span><span><b>Ağ Adaptörünü Yenile</b><small>ipconfig /renew</small></span></button>
              <button class="quick-cmd" type="button" data-quick-cmd="logs"><span class="qc-ico">${icon('folder')}</span><span><b>Log Klasörünü Aç</b><small>Günlük ve test kayıtları</small></span></button>
            </div>
            <div class="quick-restart">
              <label for="restart-app-select">Uygulamayı Hızlı Yeniden Başlat</label>
              <div class="quick-restart-row">
                <select id="restart-app-select" aria-label="Yeniden başlatılacak uygulama"></select>
                <button class="btn btn-sm btn-primary" type="button" id="restart-app-btn">${icon('refresh')} Yeniden Başlat</button>
              </div>
            </div>
          </article>
          <article class="card history-card">
            <div class="card-head">
              <div><h3 class="card-title">${icon('clock')} Test Geçmişi</h3><p class="card-sub">Son 10 test ve temizlik kaydı · önce / sonra</p></div>
            </div>
            <div class="history-list" id="history-list"></div>
          </article>
        </div>
      </div>`;

    const procs = document.getElementById('overview-top-procs');
    if (procs) {
      procs.addEventListener('click', (ev) => {
        const item = ev.target.closest('.top-proc');
        if (item && item.dataset.key) openGroupModal(item.dataset.key);
      });
    }
    const alertBox = document.getElementById('overview-alerts');
    if (alertBox) alertBox.addEventListener('click', (ev) => { if (ev.target.closest('[data-action="open-alerts"]')) openAlertsModal(); });
    const testBtn = document.getElementById('run-full-test-btn');
    if (testBtn) testBtn.addEventListener('click', runFullTest);
    const quickClean = document.getElementById('quick-clean-btn');
    if (quickClean) quickClean.addEventListener('click', quickCleanAll);
    const quickRecycle = document.getElementById('quick-recycle-btn');
    if (quickRecycle) quickRecycle.addEventListener('click', quickEmptyRecycle);
    const quickDns = document.getElementById('quick-dns-btn');
    if (quickDns) quickDns.addEventListener('click', () => quickFlushDns(quickDns));
    const recList = document.getElementById('recommendations-list');
    if (recList) recList.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-rec]');
      if (btn) executeRecommendation(btn.dataset.rec, btn);
    });
    const recRefresh = document.getElementById('rec-refresh-btn');
    if (recRefresh) recRefresh.addEventListener('click', () => loadRecommendations(true, true));
    const cmdGrid = page.querySelector('.quick-cmd-grid');
    if (cmdGrid) cmdGrid.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-quick-cmd]');
      if (btn) handleQuickCommand(btn.dataset.quickCmd, btn);
    });
    const restartBtn = document.getElementById('restart-app-btn');
    if (restartBtn) restartBtn.addEventListener('click', quickRestartApp);
  }

  function updateKpiCard(key, opts) {
    setText(`kpi-${key}-sub`, opts.sub);
    const valEl = document.getElementById(`kpi-${key}-val`);
    if (valEl) valEl.textContent = String(opts.value);
    const unitEl = document.getElementById(`kpi-${key}-unit`);
    if (unitEl) { unitEl.textContent = opts.unit; unitEl.style.display = opts.unit ? '' : 'none'; }
    window.EFK.setRing(document.getElementById(`ring-${key}`), opts.ring);
    setText(`kpi-${key}-foot`, opts.foot);
    setText(`kpi-${key}-extra`, opts.extra);
    if (opts.spark && opts.color) window.EFK.drawSparkline(document.getElementById(`spark-${key}`), opts.spark, opts.color, opts.sparkOpts || {});
  }

  function updateHealthCard(snap) {
    const health = snap.health || { score: 100, label: '—', factors: [] };
    const score = clamp(Number(health.score) || 0, 0, 100);
    const color = score >= 85 ? 'var(--good)' : score >= 70 ? 'var(--accent)' : score >= 50 ? 'var(--warn)' : 'var(--bad)';
    const ring = document.getElementById('health-ring');
    if (ring) ring.style.setProperty('--sc', color);
    window.EFK.setRing(document.getElementById('health-ring-fill'), score);
    setText('health-score', Math.round(score));
    setText('health-label', health.label || '—');
    const badge = document.getElementById('health-badge');
    if (badge) {
      const map = score >= 85 ? ['badge-good', 'shield-check', 'Sistem formda']
        : score >= 70 ? ['badge-accent', 'gauge', 'Dengeli']
        : score >= 50 ? ['badge-warn', 'shield-alert', 'Dikkat']
        : ['badge-bad', 'shield-alert', 'Kritik'];
      badge.className = `badge ${map[0]}`;
      badge.innerHTML = `${icon(map[1])} ${map[2]}`;
    }
    const thermal = snap.thermal || [];
    const factors = health.factors || [];
    let note = `${factors.length} kriter değerlendirildi · Sıcaklık sensörü bulunamadı.`;
    if (thermal.length) {
      const hottest = Math.max(...thermal.map((t) => Number(t.value) || 0));
      const estimated = thermal.every((t) => t && (t.estimated || /tahmini/i.test(String(t.label || '')) || /tahmin/i.test(String(t.source || ''))));
      note = estimated
        ? `Gerçek sensör okunamadı · Tahmini Yük Isısı ${num(hottest, 0)} °C · ${factors.length} kriter değerlendirildi.`
        : `En sıcak sensör ${num(hottest, 0)} °C · ${factors.length} kriter değerlendirildi.`;
    }
    setText('health-note', note);
    const colors = { good: 'var(--good)', warn: 'var(--warn)', bad: 'var(--bad)', info: 'var(--info)' };
    const html = factors.map((f) => `
      <div class="factor">
        <span class="factor-dot" style="--fc: ${colors[f.status] || colors.info}"></span>
        <div class="factor-body"><b>${escapeHtml(f.label)}</b><span title="${escapeHtml(f.detail)}">${escapeHtml(f.detail)}</span></div>
      </div>`).join('');
    setHtmlIfChanged(document.getElementById('health-factors'), html);
  }

  function drawOverviewCharts(snap) {
    if (!snap || State.page !== 'overview') return;
    const hist = snap.history || [];
    const cpuH = hist.map((h) => Number(h.cpu) || 0);
    const memH = hist.map((h) => Number(h.mem) || 0);
    const gpuH = hist.map((h) => Number(h.gpu) || 0);
    const diskH = hist.map((h) => (Number(h.diskR) || 0) + (Number(h.diskW) || 0));
    const downH = hist.map((h) => Number(h.netDown) || 0);
    const upH = hist.map((h) => Number(h.netUp) || 0);
    window.EFK.drawSparkline(document.getElementById('spark-cpu'), cpuH, 'var(--c-lavender)', { max: 100 });
    window.EFK.drawSparkline(document.getElementById('spark-mem'), memH, 'var(--c-pink)', { max: 100 });
    window.EFK.drawSparkline(document.getElementById('spark-gpu'), gpuH, 'var(--c-mint)', { max: 100 });
    window.EFK.drawSparkline(document.getElementById('spark-disk'), diskH, 'var(--c-amber)');
    window.EFK.drawLineChart(document.getElementById('chart-pulse'), [
      { values: cpuH, color: 'var(--c-lavender)', fill: true },
      { values: memH, color: 'var(--c-pink)', fill: false, width: 2.2 }
    ], { min: 0, max: 100, yTicks: 4 });
    window.EFK.drawLineChart(document.getElementById('chart-net-mini'), [
      { values: downH, color: 'var(--c-mint)', fill: true, width: 2 },
      { values: upH, color: 'var(--c-lavender)', fill: false, width: 1.8 }
    ], { yFormat: (v) => fmtBytes(v, 0), xLabels: false, yTicks: 2, pad: { left: 54, right: 8, top: 6, bottom: 6 } });
  }

  function redrawOverviewCharts() {
    if (!State.snapshot) return;
    drawOverviewCharts(State.snapshot);
  }

  function procAvatarHtml(p, cls = '') {
    const uri = (p && p.icon) || (p && p.iconKey && State.processes && State.processes.icons ? State.processes.icons[p.iconKey] : null);
    if (uri) return `<span class="proc-avatar has-icon ${cls}"><img src="${uri}" alt="" draggable="false"></span>`;
    const name = (p && (p.name || p.processName)) || '?';
    return `<span class="proc-avatar ${cls}" style="--av: ${avatarColor(name)}">${escapeHtml(initialOf(name))}</span>`;
  }

  function getSensorSummary(snap) {
    const thermal = (snap && snap.thermal) || [];
    const result = { all: thermal, cpu: [], gpu: [], disk: [], other: [] };
    thermal.forEach((t) => {
      const kind = (t && (t.kind === 'cpu' || t.kind === 'gpu' || t.kind === 'disk')) ? t.kind : sensorKind((t && (t.name || t.label)) || '');
      const val = Number(t.value);
      if (Number.isFinite(val)) result[kind].push({ ...t, value: val });
    });
    result.max = thermal.length ? Math.max(...thermal.map((t) => Number(t.value) || 0)) : null;
    return result;
  }

  function updateHotspot(snap) {
    const body = document.getElementById('hotspot-body');
    const badge = document.getElementById('hotspot-reason-badge');
    if (!body) return;
    const h = snap && snap.hotspot;
    if (!h) {
      if (badge) badge.hidden = true;
      setHtmlIfChanged(body, `<div class="empty-state small"><span class="empty-icon">${icon('gauge')}</span><b>Donanım analizi bekleniyor</b><p>İlk örneklem toplandığında en çok zorlanan bileşen burada gösterilir.</p></div>`);
      return;
    }
    if (badge) {
      badge.hidden = false;
      const hot = (h.temperature != null && h.temperature >= 75) || h.loadPercent >= 75;
      badge.className = `badge ${hot ? 'badge-warn' : 'badge-accent'}`;
      badge.textContent = h.reason || 'Anlık analiz';
    }
    const loadCls = h.loadPercent >= 85 ? 'bad' : h.loadPercent >= 65 ? 'warn' : '';
    const tempText = h.temperature != null ? `${num(h.temperature, 0)} °C` : 'Sensör yok';
    const tempPct = h.temperature != null ? clamp(((Number(h.temperature) - 25) / 75) * 100, 3, 100) : 0;
    const tempCls = h.temperature == null ? '' : h.temperature >= 85 ? 'bad' : h.temperature >= 70 ? 'warn' : '';
    const cands = h.candidates || [];
    const html = `
      <div class="hotspot-main">
        <span class="hotspot-icon">${icon(h.icon || 'zap')}</span>
        <div class="hotspot-info">
          <div class="hotspot-title-row"><h4>${escapeHtml(h.title || '—')}</h4><span class="tag">${escapeHtml(h.subtitle || 'Bileşen')}</span></div>
          <p>${escapeHtml(h.detail || '')}</p>
        </div>
        <div class="hotspot-pills">
          <span class="hotspot-pill load"><small>Yük</small><b>%${num(h.loadPercent, 0)}</b></span>
          <span class="hotspot-pill temp ${h.temperature != null ? '' : 'muted'}"><small>Sıcaklık</small><b>${tempText}</b></span>
        </div>
      </div>
      <div class="hotspot-meters">
        <div class="hotspot-meter">
          <div class="hm-head"><span>${icon('activity')} Anlık yük</span><b>%${num(h.loadPercent, 1)}</b></div>
          <div class="bar-track"><span class="bar-fill ${loadCls}" style="width: ${clamp(h.loadPercent || 0, 0, 100)}%"></span></div>
        </div>
        <div class="hotspot-meter">
          <div class="hm-head"><span>${icon('thermometer')} Sıcaklık ${h.temperature == null ? '<em>sürücü desteği yok</em>' : ''}</span><b>${tempText}</b></div>
          <div class="bar-track"><span class="bar-fill ${tempCls}" style="width: ${tempPct}%"></span></div>
        </div>
      </div>
      <div class="hotspot-cands">
        ${cands.map((c) => `<div class="hotspot-cand ${c.type === h.type ? 'active' : ''}">
          <span>${escapeHtml(c.title)}</span>
          <b>%${num(c.loadPercent, 0)}${c.temperature != null ? ` · ${num(c.temperature, 0)}°C` : ''}</b>
        </div>`).join('')}
      </div>`;
    setHtmlIfChanged(body, html);
  }

  function updateQuickMaintenanceUI() {
    const m = State.maintenance;
    const cleanBtn = document.getElementById('quick-clean-btn');
    if (cleanBtn) {
      const busy = State.quickCleanBusy;
      const bytes = m ? (m.cleanableBytes || 0) : 0;
      const ids = m ? (m.cleanableIds || []) : [];
      const hint = busy ? 'Güvenli kurallarla temizleniyor; kilitli dosyalar atlanır' : m ? (m.cleanableFiles ? `${fmtNum(m.cleanableFiles)} dosya güvenli yaş eşiğiyle temizlenebilir` : 'Temizlenecek önbellek/geçici dosya görünmüyor') : (State.maintenanceBusy ? 'Tahmini alan hesaplanıyor…' : 'Tahmini alan için tarama bekleniyor');
      cleanBtn.disabled = busy || State.maintenanceBusy || !ids.length;
      cleanBtn.innerHTML = `<span class="qc-main">${busy ? '<span class="spinner"></span>' : icon('trash')}<span><b>${busy ? 'Temizleniyor…' : 'Önbellekte Tutulan Verileri Temizle'}</b><small>${escapeHtml(hint)}</small></span></span><span class="count-chip">${m ? fmtBytes(bytes) : '—'}</span>`;
    }
    const recycleText = document.getElementById('quick-recycle-text');
    const recycleBtn = document.getElementById('quick-recycle-btn');
    if (recycleText) {
      const rb = (m && m.recycleBin) || null;
      recycleText.textContent = rb ? (rb.bytes > 0 ? `${fmtBytes(rb.bytes)} · ${fmtNum(rb.items)} öğe` : 'Geri Dönüşüm Kutusu boş') : (State.maintenanceBusy ? 'Hesaplanıyor…' : '—');
      if (recycleBtn) recycleBtn.disabled = State.quickCleanBusy || !rb || !(rb.bytes > 0);
    }
    const testBtn = document.getElementById('run-full-test-btn');
    if (testBtn) {
      testBtn.disabled = State.fullTestBusy || State.quickCleanBusy;
      testBtn.innerHTML = State.fullTestBusy ? '<span class="spinner"></span> Tüm sistem test ediliyor…' : `${icon('refresh')} Her Şeyi Yeniden Test Et`;
    }
  }

  function updateOverview() {
    const snap = State.snapshot;
    if (!snap) return;
    if (!document.getElementById('kpi-grid')) buildOverviewShell();
    const cpu = snap.cpu || {}, mem = snap.memory || {}, io = snap.diskIo || {}, net = snap.network || {}, gpu = snap.gpu || {};
    const hist = snap.history || [];
    const disks = snap.disks || [];
    const sensors = getSensorSummary(snap);
    const cpuTemp = sensors.cpu.length ? Math.max(...sensors.cpu.map((t) => t.value)) : null;
    const gpuTemp = sensors.gpu.length ? Math.max(...sensors.gpu.map((t) => t.value)) : null;
    const diskTemp = sensors.disk.length ? Math.max(...sensors.disk.map((t) => t.value)) : null;
    const busiest = disks.slice().sort((a, b) => (b.percent || 0) - (a.percent || 0))[0];
    const cpuH = hist.map((h) => Number(h.cpu) || 0);
    const memH = hist.map((h) => Number(h.mem) || 0);
    const gpuH = hist.map((h) => Number(h.gpu) || 0);
    const diskH = hist.map((h) => (Number(h.diskR) || 0) + (Number(h.diskW) || 0));

    setText('legend-cpu', `%${num(cpu.percent, 1)}`);
    setText('legend-mem', `%${num(mem.percent, 1)}`);

    updateKpiCard('cpu', {
      value: num(cpu.percent, 1), unit: '%', ring: cpu.percent, sub: shortCpuName(cpu.name),
      foot: `${cpu.threads || '—'} iş parçacığı · ${cpuTemp != null ? num(cpuTemp, 0) + ' °C' : 'sıcaklık sensörü yok'}`,
      extra: `${cpu.cores || '—'}C / ${cpu.threads || '—'}T`, spark: cpuH, color: 'var(--c-lavender)', sparkOpts: { max: 100 }
    });
    updateKpiCard('mem', {
      value: num(mem.percent, 1), unit: '%', ring: mem.percent, sub: `${fmtBytes(mem.used)} / ${fmtBytes(mem.total)}`,
      foot: `Boşta ${fmtBytes(mem.available)}`, extra: `Takas %${num(mem.swapPercent, 0)}`,
      spark: memH, color: 'var(--c-pink)', sparkOpts: { max: 100 }
    });
    const hasGpu = gpu.usage !== null && gpu.usage !== undefined;
    let vramFoot = 'Sayaç verisi yok';
    if (gpu.memoryUsed != null && gpu.memoryTotal) vramFoot = `VRAM ${fmtBytes(gpu.memoryUsed)} / ${fmtBytes(gpu.memoryTotal)}`;
    else if (gpu.memoryUsed != null) vramFoot = `VRAM ${fmtBytes(gpu.memoryUsed)}`;
    if (gpuTemp != null) vramFoot = `${num(gpuTemp, 0)} °C · ${vramFoot}`;
    updateKpiCard('gpu', {
      value: hasGpu ? num(gpu.usage, 1) : '—', unit: hasGpu ? '%' : '', ring: hasGpu ? gpu.usage : 0, sub: gpu.name || 'Ekran Kartı',
      foot: vramFoot, extra: hasGpu ? 'Canlı' : 'PDH yok', spark: gpuH, color: 'var(--c-mint)', sparkOpts: { max: 100 }
    });
    const diskFoot = diskTemp != null ? `${num(diskTemp, 0)} °C · ${fmtRate(io.readBps)} okuma` : `Okuma ${fmtRate(io.readBps)} · Yazma ${fmtRate(io.writeBps)}`;
    updateKpiCard('disk', {
      value: busiest ? num(busiest.percent, 1) : '0', unit: '%', ring: busiest ? busiest.percent : 0,
      sub: busiest ? `${busiest.device} · ${busiest.label || 'Birim'}` : 'Birim bulunamadı',
      foot: busiest ? diskFoot : 'Birim bulunamadı', extra: `${disks.length} birim`,
      spark: diskH, color: 'var(--c-amber)'
    });

    updateHealthCard(snap);
    updateHotspot(snap);
    updateQuickMaintenanceUI();

    // Ağ kartı
    setText('ov-down', fmtRate(net.downBps));
    setText('ov-up', fmtRate(net.upBps));
    const netMeta = document.getElementById('ov-net-meta');
    if (netMeta) {
      netMeta.innerHTML = `<span>Gelen <b>${fmtBytes(net.recv)}</b></span><span>Giden <b>${fmtBytes(net.sent)}</b></span><span>Bağlantı <b>${fmtNum(net.established || 0)}</b></span>`;
    }

    // Disk birimleri
    const volBox = document.getElementById('overview-volumes');
    if (volBox) {
      const vColors = ['var(--c-lavender)', 'var(--c-pink)', 'var(--c-mint)', 'var(--c-amber)'];
      const html = disks.length ? disks.map((d, i) => `
        <div class="vol-item" style="--vc: ${vColors[i % vColors.length]}">
          <div class="vol-head">
            <span class="vol-name">${icon('hard-drive')} ${escapeHtml(d.device)} <small>${escapeHtml(d.label || d.fstype || '')}</small></span>
            <span class="vol-pct">%${num(d.percent, 0)}</span>
          </div>
          <div class="vol-bar"><span style="width: ${clamp(d.percent || 0, 0, 100)}%"></span></div>
          <div class="vol-meta"><span>${fmtBytes(d.used)} kullanılan / ${fmtBytes(d.total)}</span><span>${fmtBytes(d.free)} boş</span></div>
        </div>`).join('') : `<div class="empty-state small"><b>Disk birimi bulunamadı</b></div>`;
      setHtmlIfChanged(volBox, html);
    }

    drawOverviewCharts(snap);
    updateOverviewTopProcesses();
  }

  function updateOverviewTopProcesses() {
    const box = document.getElementById('overview-top-procs');
    if (!box) return;
    const data = State.processes;
    if (!data || !data.groups) {
      setHtmlIfChanged(box, `<div class="empty-state small"><span class="spinner"></span><p>Süreçler yükleniyor…</p></div>`);
      return;
    }
    const top = (data.groups || []).slice().sort((a, b) => (b.cpu - a.cpu) || (b.memoryBytes - a.memoryBytes)).slice(0, 5);
    if (!top.length) {
      setHtmlIfChanged(box, `<div class="empty-state small"><b>Süreç verisi yok</b></div>`);
      return;
    }
    const html = top.map((g, i) => {
      const cpuW = clamp(g.cpu || 0, 0, 100);
      const memW = clamp((g.memoryPercent || 0) * 3, 4, 100);
      const iconUri = g.iconKey && data.icons ? data.icons[g.iconKey] : null;
      return `
        <button class="top-proc" type="button" data-key="${escapeHtml(g.key)}" title="Ayrıntılar ve işlem için tıkla">
          <span class="top-rank">${i + 1}</span>
          ${procAvatarHtml({ name: g.name, icon: iconUri }, 'sm')}
          <span class="top-proc-main">
            <span class="top-proc-name">${escapeHtml(g.name)}</span>
            <span class="top-proc-sub">${g.instanceCount > 1 ? `${g.instanceCount} süreç · ` : ''}${escapeHtml(lastUseLabel(g.lastActiveAt))}</span>
          </span>
          <span class="top-proc-bars"><span class="mini-bar"><span style="width: ${Math.max(3, cpuW)}%"></span></span><span class="mini-bar mem"><span style="width: ${memW}%"></span></span></span>
          <span class="top-proc-vals"><b>%${num(g.cpu, 1)}</b><small>${fmtBytes(g.memoryBytes)}</small></span>
        </button>`;
    }).join('');
    setHtmlIfChanged(box, html);
  }

  // =========================================================================== PERFORMANS
  function buildPerformanceShell() {
    const page = document.getElementById('page-performance');
    if (!page || document.getElementById('chart-perf-cpu')) return;
    page.innerHTML = `
      <div class="perf-grid">
        <article class="card span-8">
          <div class="card-head">
            <div><h3 class="card-title">${icon('cpu')} İşlemci Yükü</h3><p class="card-sub" id="perf-cpu-sub">—</p></div>
            <div class="chart-legend"><span class="legend-item"><span class="legend-dot" style="--lc: var(--c-lavender)"></span>CPU <b id="perf-cpu-legend">—</b></span></div>
          </div>
          <div class="perf-cpu-top">
            <div class="big-metric"><span id="perf-cpu-val">—</span><em>%</em></div>
            <div class="perf-temp-box" id="perf-temp-box" data-level="none">
              <span class="perf-temp-label">İşlemci Sıcaklığı</span>
              <div class="big-metric perf-temp-big"><span id="perf-temp-val">—</span><em>°C</em></div>
              <small id="perf-temp-src">Sensör okunuyor</small>
            </div>
            <div class="perf-meta" id="perf-cpu-meta"></div>
          </div>
          <div class="chart-box"><canvas id="chart-perf-cpu"></canvas></div>
          <div class="core-grid" id="core-grid"></div>
        </article>
        <article class="card span-4">
          <div class="card-head"><div><h3 class="card-title">${icon('memory')} Bellek</h3><p class="card-sub">Fiziksel RAM ve sanal bellek kullanımı</p></div></div>
          <div class="mem-donut-wrap">
            <div class="mem-donut">
              <svg viewBox="0 0 160 160" aria-hidden="true"><circle class="ring-track" cx="80" cy="80" r="65"></circle><circle class="ring-fill" id="perf-mem-ring" cx="80" cy="80" r="65"></circle></svg>
              <div class="donut-center"><b id="perf-mem-val">—</b><span>% dolu</span></div>
            </div>
          </div>
          <div class="stat-rows" id="perf-mem-rows"></div>
        </article>
        <article class="card span-6">
          <div class="card-head">
            <div><h3 class="card-title">${icon('hard-drive')} Disk G/Ç</h3><p class="card-sub">Okuma ve yazma hızı (tüm fiziksel diskler)</p></div>
            <div class="chart-legend">
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-mint)"></span>Okuma <b id="perf-disk-r">—</b></span>
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-amber)"></span>Yazma <b id="perf-disk-w">—</b></span>
            </div>
          </div>
          <div class="chart-box tall"><canvas id="chart-perf-disk"></canvas></div>
        </article>
        <article class="card span-6">
          <div class="card-head">
            <div><h3 class="card-title">${icon('activity')} Ağ Trafiği</h3><p class="card-sub">Anlık bant genişliği kullanımı</p></div>
            <div class="chart-legend">
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-mint)"></span>İndirme <b id="perf-net-d">—</b></span>
              <span class="legend-item"><span class="legend-dot" style="--lc: var(--c-lavender)"></span>Gönderme <b id="perf-net-u">—</b></span>
            </div>
          </div>
          <div class="chart-box tall"><canvas id="chart-perf-net"></canvas></div>
        </article>
        <article class="card span-4">
          <div class="card-head"><div><h3 class="card-title">${icon('gauge')} Ekran Kartı</h3><p class="card-sub">Windows PDH GPU performans sayaçları</p></div></div>
          <div class="perf-gpu-name" id="perf-gpu-name">—</div>
          <div class="big-metric sm"><span id="perf-gpu-val">—</span><em id="perf-gpu-unit">%</em></div>
          <div class="vram-bar"><span id="perf-gpu-bar" style="width: 0%"></span></div>
          <div class="perf-gpu-foot"><span id="perf-gpu-vram">—</span><span id="perf-gpu-engine">—</span></div>
          <div class="chart-box short" style="margin-top: 8px"><canvas id="chart-perf-gpu"></canvas></div>
        </article>
        <article class="card span-8">
          <div class="card-head"><div><h3 class="card-title">${icon('thermometer')} Sıcaklık Sensörleri</h3><p class="card-sub">Bileşenlere göre anlık sıcaklıklar · işlemci, ekran kartı, depolama ve sistem</p></div></div>
          <div id="perf-thermal"></div>
        </article>
      </div>`;
  }

  function drawPerformanceCharts(snap) {
    if (!snap || State.page !== 'performance') return;
    const hist = snap.history || [];
    window.EFK.drawLineChart(document.getElementById('chart-perf-cpu'), [
      { values: hist.map((h) => Number(h.cpu) || 0), color: 'var(--c-lavender)', fill: true }
    ], { min: 0, max: 100, yTicks: 4 });
    window.EFK.drawLineChart(document.getElementById('chart-perf-disk'), [
      { values: hist.map((h) => Number(h.diskR) || 0), color: 'var(--c-mint)', fill: true, width: 2.2 },
      { values: hist.map((h) => Number(h.diskW) || 0), color: 'var(--c-amber)', fill: false, width: 2.1 }
    ], { yFormat: (v) => fmtBytes(v, 0), pad: { left: 60, right: 14, top: 12, bottom: 24 }, yTicks: 4 });
    window.EFK.drawLineChart(document.getElementById('chart-perf-net'), [
      { values: hist.map((h) => Number(h.netDown) || 0), color: 'var(--c-mint)', fill: true, width: 2.2 },
      { values: hist.map((h) => Number(h.netUp) || 0), color: 'var(--c-lavender)', fill: false, width: 2.1 }
    ], { yFormat: (v) => fmtBytes(v, 0), pad: { left: 60, right: 14, top: 12, bottom: 24 }, yTicks: 4 });
    window.EFK.drawLineChart(document.getElementById('chart-perf-gpu'), [
      { values: hist.map((h) => Number(h.gpu) || 0), color: 'var(--c-mint)', fill: true, width: 2.1 }
    ], { min: 0, max: 100, yTicks: 2, xLabels: false, pad: { left: 34, right: 10, top: 8, bottom: 8 }, yFormat: (v) => `${Math.round(v)}%` });
  }

  function redrawPerformanceCharts() {
    if (State.snapshot) drawPerformanceCharts(State.snapshot);
  }

  function redrawActiveCharts() {
    if (State.page === 'overview') redrawOverviewCharts();
    else if (State.page === 'performance') redrawPerformanceCharts();
  }

  function updatePerformance() {
    const snap = State.snapshot;
    if (!snap) return;
    if (!document.getElementById('chart-perf-cpu')) buildPerformanceShell();
    const cpu = snap.cpu || {}, mem = snap.memory || {}, io = snap.diskIo || {}, net = snap.network || {}, gpu = snap.gpu || {};
    const hist = snap.history || [];

    setText('perf-cpu-val', num(cpu.percent, 1));
    setText('perf-cpu-legend', `%${num(cpu.percent, 1)}`);
    setText('perf-cpu-sub', `${shortCpuName(cpu.name)} · ${cpu.threads || '—'} mantıksal işlemci`);
    const cpuTempInfo = pickCpuTemp(snap.thermal);
    setText('perf-temp-val', cpuTempInfo ? String(Math.round(cpuTempInfo.value)) : '—');
    setText('perf-temp-src', cpuTempInfo ? `${cpuTempInfo.source}${cpuTempInfo.estimated ? ' · tahmini değer' : ' · sensör'}` : 'Sensör okunuyor');
    const tempBox = document.getElementById('perf-temp-box');
    if (tempBox) {
      tempBox.title = cpuTempInfo ? `${cpuTempInfo.name} · ${cpuTempInfo.source}` : '';
      tempBox.setAttribute('data-level', !cpuTempInfo ? 'none' : cpuTempInfo.value >= 85 ? 'crit' : cpuTempInfo.value >= 70 ? 'warn' : 'ok');
    }
    const meta = document.getElementById('perf-cpu-meta');
    if (meta) {
      meta.innerHTML = `
        <span class="meta-pill">${icon('zap')} Anlık <b>${cpu.freqMhz ? fmtNum(cpu.freqMhz) + ' MHz' : '—'}</b></span>
        <span class="meta-pill">${icon('cpu')} <b>${cpu.cores || '—'}C / ${cpu.threads || '—'}T</b></span>
        <span class="meta-pill">${icon('processes')} Süreç <b>${fmtNum(snap.processCount || 0)}</b></span>
        <span class="meta-pill">${icon('clock')} Çalışma <b>${fmtUptime(snap.uptime)}</b></span>`;
    }
    const cores = cpu.perCore || [];
    setHtmlIfChanged(document.getElementById('core-grid'), cores.map((v, i) => `
      <div class="core-item">
        <div class="core-top"><span title="Çekirdek ${i + 1}">Ç${i + 1}</span><b>%${num(v, 0)}</b></div>
        <div class="core-bar"><span style="width: ${clamp(v, 0, 100)}%"></span></div>
      </div>`).join(''));

    window.EFK.setRing(document.getElementById('perf-mem-ring'), mem.percent || 0);
    setText('perf-mem-val', num(mem.percent, 0));
    setHtmlIfChanged(document.getElementById('perf-mem-rows'), `
      <div class="stat-row"><span>Kullanılan</span><b>${fmtBytes(mem.used)} / ${fmtBytes(mem.total)}</b></div>
      <div class="stat-row"><span>Kullanılabilir</span><b>${fmtBytes(mem.available)}</b></div>
      <div class="stat-row"><span>Takas (Sanal Bellek)</span><b>${fmtBytes(mem.swapUsed)} / ${fmtBytes(mem.swapTotal)}</b></div>
      <div class="stat-row"><span>Takas Doluluğu</span><b>%${num(mem.swapPercent, 1)}</b></div>`);

    setText('perf-disk-r', fmtRate(io.readBps));
    setText('perf-disk-w', fmtRate(io.writeBps));
    setText('perf-net-d', fmtRate(net.downBps));
    setText('perf-net-u', fmtRate(net.upBps));

    const hasGpu = gpu.usage !== null && gpu.usage !== undefined;
    setText('perf-gpu-name', gpu.name || 'Ekran Kartı');
    setText('perf-gpu-val', hasGpu ? num(gpu.usage, 1) : '—');
    const gpuUnit = document.getElementById('perf-gpu-unit');
    if (gpuUnit) gpuUnit.style.display = hasGpu ? '' : 'none';
    const vramRatio = gpu.memoryUsed != null && gpu.memoryTotal ? clamp((gpu.memoryUsed / gpu.memoryTotal) * 100, 0, 100) : 0;
    const gpuBar = document.getElementById('perf-gpu-bar');
    if (gpuBar) gpuBar.style.width = `${vramRatio}%`;
    setText('perf-gpu-vram', gpu.memoryUsed != null ? (gpu.memoryTotal ? `${fmtBytes(gpu.memoryUsed)} / ${fmtBytes(gpu.memoryTotal)} VRAM` : `${fmtBytes(gpu.memoryUsed)} VRAM`) : 'VRAM bilgisi yok');
    setText('perf-gpu-engine', hasGpu ? (gpu.engine || 'GPU motoru') : 'PDH sayacı kullanılamıyor');

    const sensors = snap.thermal || [];
    const thermalBox = document.getElementById('perf-thermal');
    if (thermalBox) {
      const html = sensors.length
        ? renderSensorTiles(sensors)
        : `<div class="empty-state">
            <span class="empty-icon">${icon('thermometer')}</span>
            <b>Windows bu sistemde sıcaklık sensörü sunmuyor</b>
            <p>Sıcaklık verileri anakart ve GPU sürücüsüne bağlıdır. Destekleniyorsa ACPI termal bölgeleri ve depolama güvenilirlik sayaçları otomatik olarak okunur; sürücü veri sağlamıyorsa bu alan boş kalır.</p>
            <div class="sensor-tags"><span class="tag">${icon('cpu')} ACPI WMI</span><span class="tag">${icon('hard-drive')} NVMe Güvenilirlik</span><span class="tag">${icon('info')} Sürücü bağımlı</span></div>
          </div>`;
      setHtmlIfChanged(thermalBox, html);
    }
    drawPerformanceCharts(snap);
  }

  // =========================================================================== SÜREÇLER
  function ensureProcessesShell() {
    const page = document.getElementById('page-processes');
    if (!page || page.dataset.built === '1') return;
    page.innerHTML = `
      <div class="page-toolbar card">
        <div class="search-box">${icon('search')}<input id="proc-search" type="search" placeholder="Uygulama, süreç, PID veya kullanıcı ara…" autocomplete="off" spellcheck="false" aria-label="Süreç ara"></div>
        <div class="segmented" id="proc-view-mode" role="group" aria-label="Görünüm">
          <button class="seg-btn active" type="button" data-view="groups">${icon('processes')} Uygulamalar</button>
          <button class="seg-btn" type="button" data-view="flat">Tüm Süreçler</button>
        </div>
        <div class="segmented" id="proc-filter" role="group" aria-label="Güvenlik filtresi">
          <button class="seg-btn active" type="button" data-safety="all">Tümü <span class="count" id="cnt-all">0</span></button>
          <button class="seg-btn" type="button" data-safety="safe">Güvenli <span class="count" id="cnt-safe">0</span></button>
          <button class="seg-btn" type="button" data-safety="caution">Dikkatli <span class="count" id="cnt-caution">0</span></button>
          <button class="seg-btn" type="button" data-safety="protected">Korumalı <span class="count" id="cnt-protected">0</span></button>
        </div>
        <button class="btn btn-ghost btn-sm" id="proc-refresh" type="button">${icon('refresh')} Yenile</button>
      </div>
      <div class="summary-row" id="proc-summary-row"></div>
      <div class="card table-card">
        <div class="table-scroll" id="proc-table-scroll">
          <table class="data-table process-table">
            <thead id="proc-thead"></thead>
            <tbody id="proc-tbody"><tr><td colspan="8"><div class="page-loading" style="min-height: 200px"><span class="spinner lg"></span>Süreçler yükleniyor…</div></td></tr></tbody>
          </table>
        </div>
        <div class="table-footer"><span id="proc-footer-info">Yükleniyor…</span><span id="proc-footer-actions"></span></div>
      </div>
      <div class="browser-cache-panel" id="proc-browser-caches"></div>`;
    page.dataset.built = '1';

    document.getElementById('proc-search').addEventListener('input', window.EFK.debounce((ev) => {
      State.processView.search = ev.target.value.trim().toLowerCase();
      State.processView.limit = State.processView.viewMode === 'flat' ? 150 : 200;
      renderProcessesTable();
    }, 140));
    document.getElementById('proc-view-mode').addEventListener('click', (ev) => {
      const btn = ev.target.closest('.seg-btn');
      if (!btn || State.processView.viewMode === btn.dataset.view) return;
      State.processView.viewMode = btn.dataset.view;
      if (btn.dataset.view === 'groups') { State.processView.sortKey = 'memoryBytes'; State.processView.sortDir = 'desc'; State.processView.limit = 200; }
      else { State.processView.sortKey = 'cpu'; State.processView.sortDir = 'desc'; State.processView.limit = 150; }
      const sc = document.getElementById('proc-table-scroll'); if (sc) sc.scrollTop = 0;
      renderProcessesTable();
    });
    document.getElementById('proc-filter').addEventListener('click', (ev) => {
      const btn = ev.target.closest('.seg-btn');
      if (!btn) return;
      State.processView.safety = btn.dataset.safety;
      State.processView.limit = State.processView.viewMode === 'flat' ? 150 : 200;
      renderProcessesTable();
    });
    document.getElementById('proc-refresh').addEventListener('click', () => loadProcesses(false, true));
    document.getElementById('proc-thead').addEventListener('click', (ev) => {
      const th = ev.target.closest('th[data-sort]');
      if (!th) return;
      const key = th.dataset.sort;
      const view = State.processView;
      if (view.sortKey === key) view.sortDir = view.sortDir === 'desc' ? 'asc' : 'desc';
      else { view.sortKey = key; view.sortDir = (key === 'name') ? 'asc' : 'desc'; }
      renderProcessesTable();
    });
    document.getElementById('proc-tbody').addEventListener('click', (ev) => {
      const groupKill = ev.target.closest('button[data-action="kill-group"]');
      if (groupKill) { ev.stopPropagation(); openGroupKillModal(groupKill.dataset.key); return; }
      const killBtn = ev.target.closest('button[data-action="kill"]');
      if (killBtn) { ev.stopPropagation(); openKillModal(Number(killBtn.dataset.pid)); return; }
      const groupRow = ev.target.closest('tr.proc-row.group-row');
      if (groupRow) { openGroupModal(groupRow.dataset.key); return; }
      const row = ev.target.closest('tr.proc-row');
      if (row && row.dataset.pid) openProcessDetail(Number(row.dataset.pid));
    });
    document.getElementById('proc-tbody').addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter' && ev.key !== ' ') return;
      if (ev.target.closest('button')) return;
      const groupRow = ev.target.closest('tr.proc-row.group-row');
      if (groupRow) { ev.preventDefault(); openGroupModal(groupRow.dataset.key); return; }
      const row = ev.target.closest('tr.proc-row');
      if (row && row.dataset.pid) { ev.preventDefault(); openProcessDetail(Number(row.dataset.pid)); }
    });
    document.getElementById('proc-footer-actions').addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-more]');
      if (!btn) return;
      if (btn.dataset.more === 'all') State.processView.limit = 99999;
      else State.processView.limit += (State.processView.viewMode === 'flat' ? 150 : 200);
      renderProcessesTable();
    });
  }

  function findProcess(pid) {
    if (!State.processes || !State.processes.processes) return null;
    return State.processes.processes.find((p) => p.pid === pid) || null;
  }

  function findGroup(key) {
    if (!State.processes || !State.processes.groups) return null;
    return State.processes.groups.find((g) => g.key === key) || null;
  }

  function filteredProcessEntries() {
    const data = State.processes;
    const view = State.processView;
    const mode = view.viewMode;
    if (!data || !data.processes) return [];
    const source = mode === 'groups' ? (data.groups || []) : (data.processes || []);
    const search = view.search;
    const list = source.filter((item) => {
      if (view.safety !== 'all' && item.safety !== view.safety) return false;
      if (!search) return true;
      const hay = mode === 'groups'
        ? `${item.name} ${item.processName} ${item.category || ''} ${(item.pids || []).join(' ')}`
        : `${item.name} ${item.pid} ${item.user || ''} ${item.category || ''}`;
      return hay.toLowerCase().includes(search);
    });
    const dir = view.sortDir === 'asc' ? 1 : -1;
    const key = view.sortKey;
    list.sort((a, b) => {
      if (key === 'name') return a.name.localeCompare(b.name, 'tr') * dir || (a.memoryBytes - b.memoryBytes);
      if (key === 'pid') {
        if (mode === 'groups') return ((a.instanceCount || 0) - (b.instanceCount || 0)) * dir;
        return (a.pid - b.pid) * dir;
      }
      const av = Number(a[key] || 0), bv = Number(b[key] || 0);
      return (av - bv) * dir || (b.memoryBytes - a.memoryBytes) || String(a.name).localeCompare(String(b.name), 'tr');
    });
    return list;
  }

  function updateProcessBrowserCaches() {
    const box = document.getElementById('proc-browser-caches');
    if (!box) return;
    const browsers = (State.maintenance && State.maintenance.browserCaches) || [];
    if (!browsers.length) { setHtmlIfChanged(box, ''); return; }
    const html = `<div class="browser-cache-head"><div><h3>${icon('globe')} Tarayıcı Önbellek Boyutları</h3><span>Yalnızca <b>Cache</b> ve <b>Code Cache</b> klasörleri sayılır; çerezler ve oturum verileri dahil değildir.</span></div><button class="card-link" type="button" data-nav="cleaner">Akıllı Temizliğe Git ${icon('chevron-right')}</button></div>
      <div class="browser-cache-grid">${browsers.map((b) => `<div class="browser-cache-item"><div class="bc-top"><b>${escapeHtml(b.name)}</b><span>${fmtBytes(b.totalBytes)}</span></div><div class="bc-rows"><span>Cache <b>${fmtBytes(b.cacheBytes)}</b></span><span>Code Cache <b>${fmtBytes(b.codeCacheBytes)}</b></span></div><div class="bc-meta">${b.profiles || 1} profil · ${escapeHtml(b.path || '')}</div></div>`).join('')}</div>`;
    setHtmlIfChanged(box, html);
  }

  function renderProcessesTable() {
    if (!document.getElementById('proc-tbody')) return;
    const data = State.processes;
    const view = State.processView;
    const mode = view.viewMode;
    $$('#proc-view-mode .seg-btn').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === mode));
    $$('#proc-filter .seg-btn').forEach((btn) => btn.classList.toggle('active', btn.dataset.safety === view.safety));
    updateProcessBrowserCaches();

    const thead = document.getElementById('proc-thead');
    if (thead) {
      if (mode === 'groups') {
        thead.innerHTML = `<tr>
          <th class="sortable" data-sort="name">Uygulama<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="pid">Süreç<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="cpu">CPU<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="memoryBytes">Bellek<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="lastActiveAt">Son Kullanım<span class="sort-ind"></span></th>
          <th class="col-safety">Güvenlik</th>
          <th class="align-right">İşlem</th>
        </tr>`;
      } else {
        thead.innerHTML = `<tr>
          <th class="sortable" data-sort="name">Süreç<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="pid">PID<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="cpu">CPU<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="memoryBytes">Bellek<span class="sort-ind"></span></th>
          <th class="sortable" data-sort="lastActiveAt">Son Kullanım<span class="sort-ind"></span></th>
          <th class="col-user">Kullanıcı</th>
          <th class="col-safety">Güvenlik</th>
          <th class="align-right">İşlem</th>
        </tr>`;
      }
    }
    $$('.process-table thead th[data-sort]').forEach((th) => {
      const active = th.dataset.sort === view.sortKey;
      th.classList.toggle('sorted', active);
      const ind = th.querySelector('.sort-ind');
      if (ind) ind.textContent = active ? (view.sortDir === 'asc' ? '▲' : '▼') : '';
    });

    const tbody = document.getElementById('proc-tbody');
    const footerInfo = document.getElementById('proc-footer-info');
    const footerActions = document.getElementById('proc-footer-actions');
    if (!data) { setText('proc-footer-info', 'Süreçler yükleniyor…'); return; }
    const summary = data.summary || {};
    const groups = data.groups || [];
    const icons = data.icons || {};
    State.icons = icons;

    let counts;
    if (mode === 'groups') {
      counts = {
        all: groups.length,
        safe: groups.filter((g) => g.safety === 'safe').length,
        caution: groups.filter((g) => g.safety === 'caution').length,
        protected: groups.filter((g) => g.safety === 'protected').length
      };
    } else {
      counts = { all: summary.total || 0, safe: summary.safe || 0, caution: summary.caution || 0, protected: summary.protected || 0 };
    }
    setText('cnt-all', fmtNum(counts.all)); setText('cnt-safe', fmtNum(counts.safe)); setText('cnt-caution', fmtNum(counts.caution)); setText('cnt-protected', fmtNum(counts.protected));

    const summaryRow = document.getElementById('proc-summary-row');
    if (summaryRow) {
      summaryRow.innerHTML = mode === 'groups'
        ? `<span class="summary-pill">${icon('processes')} Uygulama grubu <b>${fmtNum(groups.length)}</b></span>
           <span class="summary-pill">${icon('cpu')} Toplam süreç <b>${fmtNum(summary.total || 0)}</b></span>
           <span class="summary-pill">${icon('cpu')} Toplam CPU <b>%${num(summary.totalCpu || 0, 0)}</b></span>
           <span class="summary-pill">${icon('memory')} Çalışma Belleği <b>${fmtBytes(summary.totalMemory || 0)}</b></span>
           <span class="summary-pill">${icon('clock')} Güncelleme <b>${data.updatedAt ? fmtTime(data.updatedAt) : '—'}</b></span>`
        : `<span class="summary-pill">${icon('processes')} Toplam <b>${fmtNum(summary.total || 0)}</b> süreç</span>
           <span class="summary-pill">${icon('cpu')} Toplam CPU <b>%${num(summary.totalCpu || 0, 0)}</b></span>
           <span class="summary-pill">${icon('memory')} Çalışma Belleği <b>${fmtBytes(summary.totalMemory || 0)}</b></span>
           <span class="summary-pill">${icon('lock')} Korumalı <b>${fmtNum(summary.protected || 0)}</b></span>
           <span class="summary-pill">${icon('clock')} Güncelleme <b>${data.updatedAt ? fmtTime(data.updatedAt) : '—'}</b></span>`;
    }

    const filtered = filteredProcessEntries();
    const shown = filtered.slice(0, view.limit);
    const colCount = mode === 'groups' ? 7 : 8;
    if (!shown.length) {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="${colCount}">${view.search ? 'Aramanızla eşleşen süreç bulunamadı.' : 'Bu filtrede gösterilecek süreç yok.'}</td></tr>`;
    } else if (mode === 'groups') {
      tbody.innerHTML = shown.map((g) => {
        const protectedProc = g.safety === 'protected';
        const cpuW = clamp(g.cpu || 0, 0, 100);
        const iconUri = g.iconKey ? icons[g.iconKey] : null;
        const lastExact = g.lastActiveAt ? `${lastUseLabel(g.lastActiveAt)} · ${fmtDate(g.lastActiveAt, true)} (tahmini)` : 'Son kullanım bilgisi yok';
        return `<tr class="proc-row group-row" tabindex="0" data-key="${escapeHtml(g.key)}" title="Ayrıntılar ve işlem için tıklayın">
          <td><div class="proc-name-cell">${procAvatarHtml({ name: g.name, icon: iconUri })}<span class="proc-name-text"><b title="${escapeHtml(g.name)}">${escapeHtml(g.name)}</b><small>${g.isBrowser ? 'Tarayıcı' : 'Uygulama'} · ${escapeHtml(g.processName)}</small></span></div></td>
          <td><span class="badge badge-muted">${g.instanceCount} süreç</span></td>
          <td><div class="metric-cell"><span class="metric-bar"><span style="width: ${Math.max(2, cpuW)}%"></span></span><b>%${num(g.cpu, 1)}</b></div></td>
          <td><div class="metric-cell mem"><b>${fmtBytes(g.memoryBytes)}</b><small>%${num(g.memoryPercent, 1)} · ${g.instanceCount} süreç</small></div></td>
          <td><div class="last-used-cell" title="${escapeHtml(lastExact)}"><b>${escapeHtml(lastUseLabel(g.lastActiveAt))}</b><small>${g.lastActiveAt ? fmtTime(g.lastActiveAt) : '—'}</small></div></td>
          <td class="col-safety">${safetyBadge(g)}</td>
          <td class="align-right">${protectedProc
            ? `<button class="row-action" type="button" disabled title="${escapeHtml(g.reason || 'Korumalı süreç')}">${icon('lock')} Korumalı</button>`
            : `<button class="row-action ${g.safety === 'caution' ? 'caution' : ''}" type="button" data-action="kill-group" data-key="${escapeHtml(g.key)}" title="Görevi Sonlandır">${icon('power')} Sonlandır</button>`}</td>
        </tr>`;
      }).join('');
    } else {
      tbody.innerHTML = shown.map((p) => {
        const protectedProc = p.safety === 'protected';
        const cpuW = clamp(p.cpu || 0, 0, 100);
        const lastTitle = p.lastActiveAt ? `${lastUseLabel(p.lastActiveAt)} · ${fmtDate(p.lastActiveAt, true)} (tahmini)` : 'Son kullanım bilgisi yok';
        return `<tr class="proc-row" tabindex="0" data-pid="${p.pid}" title="Ayrıntılar için tıklayın">
          <td><div class="proc-name-cell">${procAvatarHtml(p)}<span class="proc-name-text"><b title="${escapeHtml(p.name)}">${escapeHtml(p.name)}</b><small>${escapeHtml(p.category || 'Süreç')}</small></span></div></td>
          <td class="mono">${p.pid}</td>
          <td><div class="metric-cell"><span class="metric-bar"><span style="width: ${Math.max(2, cpuW)}%"></span></span><b>%${num(p.cpu, 1)}</b></div></td>
          <td><div class="metric-cell mem"><b>${fmtBytes(p.memoryBytes)}</b><small>%${num(p.memoryPercent, 1)}</small></div></td>
          <td><div class="last-used-cell" title="${escapeHtml(lastTitle)}"><b>${escapeHtml(lastUseLabel(p.lastActiveAt))}</b><small>${p.lastActiveAt ? fmtTime(p.lastActiveAt) : '—'}</small></div></td>
          <td class="user-cell col-user" title="${escapeHtml(p.user || '—')}">${escapeHtml(shortUser(p.user))}</td>
          <td class="col-safety">${safetyBadge(p)}</td>
          <td class="align-right">${protectedProc
            ? `<button class="row-action" type="button" disabled title="${escapeHtml(p.reason || 'Korumalı süreç')}">${icon('lock')} Korumalı</button>`
            : `<button class="row-action ${p.safety === 'caution' ? 'caution' : ''}" type="button" data-action="kill" data-pid="${p.pid}">${icon('power')} Kapat</button>`}</td>
        </tr>`;
      }).join('');
    }

    if (footerInfo) {
      footerInfo.innerHTML = mode === 'groups'
        ? `<b>${fmtNum(filtered.length)}</b> uygulamadan <b>${fmtNum(shown.length)}</b> tanesi gösteriliyor · Bellek tüketimine göre sıralanır · Son güncelleme <b>${data.updatedAt ? fmtTime(data.updatedAt) : '—'}</b>`
        : `<b>${fmtNum(filtered.length)}</b> süreçten <b>${fmtNum(shown.length)}</b> tanesi gösteriliyor · Son güncelleme <b>${data.updatedAt ? fmtTime(data.updatedAt) : '—'}</b>`;
    }
    if (footerActions) {
      let actions = '';
      if (shown.length < filtered.length) {
        actions += `<button class="btn btn-ghost btn-sm" type="button" data-more="more">${icon('chevron-down')} ${mode === 'groups' ? 200 : 150} daha göster</button>`;
        if (filtered.length > shown.length + (mode === 'groups' ? 200 : 150)) actions += ` <button class="btn btn-ghost btn-sm" type="button" data-more="all">Tümünü göster (${fmtNum(filtered.length)})</button>`;
      }
      footerActions.innerHTML = actions;
    }
  }

  async function loadProcesses(silent = false, manual = false) {
    if (State.loadingProcesses) return;
    State.loadingProcesses = true;
    try {
      const res = await apiCall('get_processes');
      State.processes = res;
      State.icons = res.icons || {};
      updateNavBadges();
      if (State.page === 'processes') {
        ensureProcessesShell();
        renderProcessesTable();
      }
      if (State.page === 'overview') {
        updateOverviewTopProcesses();
        updateRestartSelect();
      }
    } catch (err) {
      if (!silent || manual) toast(err.message || 'Süreç listesi alınamadı.', { type: 'error' });
    } finally {
      State.loadingProcesses = false;
    }
  }

  function groupSummaryHtml(g) {
    return `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:11px">
      ${safetyBadge(g)}<span class="tag">${g.isBrowser ? 'Tarayıcı' : 'Uygulama'}</span><span class="tag">${icon('clock')} ${escapeHtml(lastUseLabel(g.lastActiveAt))}</span>
    </div>
    <div class="modal-info-grid">
      <div class="modal-info"><span>Toplam CPU</span><b>%${num(g.cpu, 1)}</b></div>
      <div class="modal-info"><span>Toplam Bellek</span><b>${fmtBytes(g.memoryBytes)} · %${num(g.memoryPercent, 1)}</b></div>
      <div class="modal-info"><span>Süreç Sayısı</span><b>${g.instanceCount} süreç</b></div>
      <div class="modal-info"><span>Kullanıcı</span><b>${escapeHtml(shortUser(g.user))}</b></div>
      <div class="modal-info"><span>İlk Başlangıç</span><b>${g.startedAt ? fmtDate(g.startedAt, true) : 'Bilinmiyor'}</b></div>
      <div class="modal-info"><span>Son Kullanım (tahmini)</span><b>${escapeHtml(lastUseLabel(g.lastActiveAt))}${g.lastActiveAt ? ' · ' + fmtTime(g.lastActiveAt) : ''}</b></div>
      <div class="modal-info full"><span>Çalıştırılabilir Dosya</span><b class="mono selectable">${escapeHtml(g.path || 'Konum bilgisi okunamadı')}</b></div>
      <div class="modal-info full"><span>PID Listesi (${(g.pids || []).length})</span><b class="mono selectable">${escapeHtml((g.pids || []).slice(0, 30).join(', ') + ((g.pids || []).length > 30 ? ' …' : ''))}</b></div>
    </div>
    <div class="modal-warning">${icon(g.safety === 'caution' ? 'alert-triangle' : 'info')}<span>${escapeHtml(g.reason || '')}</span></div>
    <p class="hint">Son kullanım zamanı, EFKPulse açıkken gözlenen CPU etkinliğine göre tahmin edilir. Görevi Sonlandır, bu uygulamaya ait tüm süreçleri ve alt süreçlerini gerçekten kapatır.</p>`;
  }

  function openGroupModal(key) {
    const g = findGroup(key);
    if (!g) { toast('Uygulama artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' }); loadProcesses(true, false); return; }
    const protectedProc = g.safety === 'protected';
    const caution = g.safety === 'caution';
    const root = Modal.open({
      title: g.name, subtitle: `${g.instanceCount} süreç · ${g.processName}`, size: 'wide',
      iconName: protectedProc ? 'lock' : caution ? 'shield-alert' : 'processes', iconTone: protectedProc ? '' : caution ? 'warn' : 'good',
      body: groupSummaryHtml(g),
      footer: protectedProc
        ? `<button class="btn" type="button" data-modal-close>Kapat</button><button class="btn" type="button" disabled>${icon('lock')} Korumalı uygulama</button>`
        : `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn" type="button" id="group-restart-btn">${icon('refresh')} Yeniden Başlat</button><button class="btn btn-danger" type="button" id="group-kill-btn">${icon('power')} Görevi Sonlandır</button>`
    });
    const killBtn = root.querySelector('#group-kill-btn');
    if (killBtn) killBtn.addEventListener('click', () => {
      if (caution) { Modal.close(true); setTimeout(() => openGroupKillModal(key), 70); return; }
      performGroupKill(g, false, root, killBtn);
    });
    const restartBtn = root.querySelector('#group-restart-btn');
    if (restartBtn) restartBtn.addEventListener('click', async () => {
      Modal.lock();
      root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
      restartBtn.innerHTML = '<span class="spinner"></span> Yeniden başlatılıyor…';
      try {
        const res = await apiCall('restart_process', [g.leaderPid, g.processName]);
        Modal.unlock(); Modal.close(true);
        toast(res.message || `'${g.name}' yeniden başlatıldı.`, { type: 'success', title: 'Uygulama yeniden başlatıldı', duration: 5000 });
        setTimeout(() => loadProcesses(true, false), 900);
      } catch (err) {
        Modal.unlock();
        if (restartBtn.isConnected) { root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = false; }); restartBtn.innerHTML = `${icon('refresh')} Yeniden Başlat`; }
        toast(err.message || 'Uygulama yeniden başlatılamadı.', { type: 'error', title: 'Yeniden başlatma başarısız', duration: 5500 });
      }
    });
  }

  async function performGroupKill(g, force, root, triggerBtn) {
    Modal.lock();
    root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = true; });
    if (triggerBtn) triggerBtn.innerHTML = '<span class="spinner"></span> Sonlandırılıyor…';
    try {
      const res = await apiCall('kill_process', [g.leaderPid, g.processName, !!force, g.pids || []]);
      Modal.unlock(); Modal.close(true);
      toast(res.message || `'${g.name}' sonlandırıldı.`, { type: 'success', title: 'Görev sonlandırıldı', duration: 5500 });
      await loadProcesses(true, false);
      pollSnapshot(false);
      loadRecommendations(true, false);
      setTimeout(() => loadProcesses(true, false), 700);
    } catch (err) {
      Modal.unlock();
      const payload = err.result || {};
      if (root && root.isConnected) {
        root.querySelectorAll('.modal-footer .btn, .modal-x').forEach((b) => { b.disabled = false; });
        if (triggerBtn) triggerBtn.innerHTML = `${icon('power')} ${force ? 'Yine de Sonlandır' : 'Görevi Sonlandır'}`;
      }
      toast(err.message || (payload.requiresForce ? 'Bu sistem bileşeni için ek onay gerekiyor.' : 'Görev sonlandırılamadı.'), { type: 'error', title: 'Görev sonlandırılamadı', duration: 6000 });
    }
  }

  function openGroupKillModal(key) {
    const g = findGroup(key);
    if (!g) { toast('Uygulama artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' }); loadProcesses(true, false); return; }
    if (g.safety === 'protected') { openGroupModal(key); return; }
    const caution = g.safety === 'caution';
    const root = Modal.open({
      title: caution ? 'Sistem uygulamasını sonlandır?' : 'Görevi sonlandır?',
      subtitle: `${g.name} · ${g.instanceCount} süreç · ${fmtBytes(g.memoryBytes)} RAM`,
      iconName: caution ? 'alert-triangle' : 'power', iconTone: 'danger',
      body: `<p><strong>${escapeHtml(g.name)}</strong> uygulamasına ait <strong>${g.instanceCount} süreç</strong> ve alt süreçleri sonlandırılacak. Yaklaşık <strong>${fmtBytes(g.memoryBytes)}</strong> RAM boşalması beklenir.</p>
        ${caution
          ? `<div class="modal-warning danger">${icon('alert-triangle')}<span>Bu uygulama sistem bileşeni olabilir. Kapatılması kararsızlığa yol açabilir; yalnızca eminsen devam et.</span></div>`
          : `<div class="modal-warning">${icon('info')}<span>Kaydedilmemiş veriler kaybolabilir. Önce terminate, gerekirse taskkill /T /F fallback ile gerçek kapatma denenir ve sonuç doğrulanır.</span></div>`}`,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-danger" type="button" id="group-kill-confirm">${icon('power')} ${caution ? 'Yine de Sonlandır' : 'Görevi Sonlandır'}</button>`
    });
    const confirmBtn = root.querySelector('#group-kill-confirm');
    confirmBtn.addEventListener('click', () => performGroupKill(g, caution, root, confirmBtn));
  }

  function openProcessDetail(pid) {
    const p = findProcess(pid);
    if (!p) { toast('Süreç artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' }); return; }
    const protectedProc = p.safety === 'protected';
    const caution = p.safety === 'caution';
    const root = Modal.open({
      title: p.name,
      subtitle: `PID ${p.pid} · ${p.category || 'Süreç'}`,
      iconName: protectedProc ? 'lock' : caution ? 'shield-alert' : 'activity',
      iconTone: protectedProc ? '' : caution ? 'warn' : 'good',
      size: 'wide',
      body: `
        <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 11px;">
          ${safetyBadge(p)}
          <span class="tag">${escapeHtml(p.category || 'Süreç')}</span>
          <span class="tag">${icon('clock')} Son kullanım: ${escapeHtml(lastUseLabel(p.lastActiveAt))}</span>
        </div>
        <div class="modal-info-grid">
          <div class="modal-info"><span>CPU Kullanımı</span><b>%${num(p.cpu, 1)}</b></div>
          <div class="modal-info"><span>Bellek</span><b>${fmtBytes(p.memoryBytes)} · %${num(p.memoryPercent, 1)}</b></div>
          <div class="modal-info"><span>Kullanıcı</span><b>${escapeHtml(shortUser(p.user))}</b></div>
          <div class="modal-info"><span>Başlangıç</span><b>${p.startedAt ? fmtDate(p.startedAt, true) : 'Bilinmiyor'}</b></div>
          <div class="modal-info"><span>Son kullanım (tahmini)</span><b>${p.lastActiveAt ? `${lastUseLabel(p.lastActiveAt)} · ${fmtTime(p.lastActiveAt)}` : 'Bilinmiyor'}</b></div>
          <div class="modal-info"><span>Güvenlik durumu</span><b>${escapeHtml(p.safetyLabel || safetyInfo(p.safety).label)}</b></div>
          <div class="modal-info full"><span>Çalıştırılabilir dosya</span><b class="mono selectable">${escapeHtml(p.path || 'Konum bilgisi okunamadı (yönetici izni gerekebilir)')}</b></div>
        </div>
        <div class="modal-warning">${icon(caution ? 'alert-triangle' : 'info')}<span>${escapeHtml(p.reason || '')}</span></div>
        <p class="hint">Son kullanım zamanı, EFKPulse çalıştığı süre boyunca gözlenen CPU etkinliğine göre tahmin edilir; kesin bir Windows kullanım geçmişi değildir.</p>`,
      footer: protectedProc
        ? `<button class="btn" type="button" data-modal-close>Kapat</button><button class="btn" type="button" disabled>${icon('lock')} Korumalı süreç</button>`
        : `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-danger" type="button" id="detail-kill-btn">${icon('power')} ${caution ? 'Yine de Kapat' : 'Görevi Sonlandır'}</button>`
    });
    const killBtn = root.querySelector('#detail-kill-btn');
    if (killBtn) killBtn.addEventListener('click', () => { Modal.close(true); setTimeout(() => openKillModal(pid), 70); });
  }

  function openKillModal(pid) {
    const p = findProcess(pid);
    if (!p) { toast('Süreç artık çalışmıyor olabilir; liste yenileniyor.', { type: 'warning' }); loadProcesses(true, false); return; }
    if (p.safety === 'protected') { openProcessDetail(pid); return; }
    const caution = p.safety === 'caution';
    const root = Modal.open({
      title: caution ? 'Sistem sürecini kapat?' : 'Görevi sonlandır?',
      subtitle: `${p.name} · PID ${p.pid} · ${fmtBytes(p.memoryBytes)} RAM`,
      iconName: caution ? 'alert-triangle' : 'power', iconTone: 'danger',
      body: `<p><strong>${escapeHtml(p.name)}</strong> ve varsa alt süreçleri sonlandırılacak. Yaklaşık <strong>${fmtBytes(p.memoryBytes)}</strong> RAM boşalması beklenir; kaydedilmemiş veriler kaybolabilir.</p>
        ${caution
          ? `<div class="modal-warning danger">${icon('alert-triangle')}<span>Bu süreç bir Windows veya sistem bileşeni olabilir. Kapatılması sistem kararsızlığına yol açabilir; yalnızca eminsen devam et.</span></div>`
          : `<div class="modal-warning">${icon('info')}<span>${escapeHtml(p.reason || 'Kullanıcı uygulaması; kapatmadan önce kaydedilmemiş verileri kontrol edin.')}</span></div>`}`,
      footer: `<button class="btn" type="button" data-modal-close id="kill-cancel">Vazgeç</button><button class="btn btn-danger" type="button" id="kill-confirm">${icon('power')} ${caution ? 'Yine de Sonlandır' : 'Görevi Sonlandır'}</button>`
    });
    const confirmBtn = root.querySelector('#kill-confirm');
    const cancelBtn = root.querySelector('#kill-cancel');
    const closeX = root.querySelector('.modal-x');
    confirmBtn.addEventListener('click', async () => {
      Modal.lock();
      confirmBtn.disabled = true;
      if (cancelBtn) cancelBtn.disabled = true;
      if (closeX) closeX.disabled = true;
      confirmBtn.innerHTML = `<span class="spinner"></span> Sonlandırılıyor…`;
      try {
        const res = await apiCall('kill_process', [p.pid, p.name, caution, null]);
        Modal.unlock();
        Modal.close(true);
        toast(res.message || `'${p.name}' kapatıldı.`, { type: 'success', title: 'Görev sonlandırıldı', duration: 5200 });
        await loadProcesses(true, false);
        pollSnapshot(false);
        loadRecommendations(true, false);
        setTimeout(() => loadProcesses(true, false), 700);
      } catch (err) {
        Modal.unlock();
        if (confirmBtn.isConnected) {
          confirmBtn.disabled = false;
          if (cancelBtn) cancelBtn.disabled = false;
          if (closeX) closeX.disabled = false;
          confirmBtn.innerHTML = `${icon('power')} Tekrar Dene`;
        }
        toast(err.message || 'Süreç kapatılamadı.', { type: 'error', title: 'Süreç kapatılamadı', duration: 6000 });
      }
    });
  }

  // =========================================================================== AKILLI TEMİZLİK
  function cleanerCategories() {
    if (State.scan && State.scan.categories) return State.scan.categories;
    return (State.categories || []).map((c) => ({ ...c, bytes: null, files: null, skipped: null, error: null, available: c.available !== false }));
  }

  function renderCleanerPage() {
    const page = document.getElementById('page-cleaner');
    if (!page) return;
    const scanned = !!State.scan;
    const cats = cleanerCategories();
    const busy = State.cleanerBusy;
    const selectingDisabled = (c) => busy !== null || (scanned && (!c.available || (c.files || 0) === 0));
    const selectable = cats.filter((c) => !selectingDisabled(c));
    // Geçersiz seçimleri temizle
    const validIds = new Set(cats.map((c) => c.id));
    Array.from(State.cleanerSelected).forEach((id) => { if (!validIds.has(id)) State.cleanerSelected.delete(id); });
    const chosen = scanned ? cats.filter((c) => State.cleanerSelected.has(c.id) && (c.files || 0) > 0) : [];
    const selectedBytes = chosen.reduce((sum, c) => sum + (c.bytes || 0), 0);
    const selectedFiles = chosen.reduce((sum, c) => sum + (c.files || 0), 0);
    const totalBytes = scanned ? State.scan.total_bytes || 0 : 0;
    const totalFiles = scanned ? State.scan.total_files || 0 : 0;
    const cleanResult = State.lastCleanResult && !State.lastCleanDismissed ? State.lastCleanResult : null;

    const heading = busy === 'scan'
      ? 'Sistem taranıyor…'
      : scanned
        ? (totalBytes > 0 ? 'Sisteminde temizlenecek alan var.' : 'Sistemin pırıl pırıl görünüyor.')
        : 'Sistemi tara, gereksiz yükü kaldır.';
    const paragraph = busy === 'scan'
      ? 'Geçici dosyalar, tarayıcı önbellekleri ve sistem kayıtları güvenli kurallarla analiz ediliyor. Bu işlem birkaç saniye sürebilir.'
      : scanned
        ? `${totalBytes > 0 ? `${fmtNum(totalFiles)} dosyada toplam ${fmtBytes(totalBytes)} bulundu.` : 'Taranan kategorilerde temizlenecek dosya kalmadı.'} Seçili kategorileri güvenle temizleyebilir, dilersen listeden seçimini değiştirebilirsin.`
        : 'Geçici dosyalar, tarayıcı önbellekleri ve gereksiz sistem kayıtları tek taramada analiz edilir. Sen onaylamadan hiçbir dosya silinmez.';

    const adminNotice = State.admin ? '' : `
      <div class="notice">
        ${icon('lock')}
        <div class="notice-text"><b>Sınırlı erişim:</b> Yönetici izni olmadan sistem klasörlerindeki bazı öğeler güvenle atlanır. Tam erişim için uygulamayı yönetici olarak yeniden başlatabilirsin.</div>
        <button class="btn btn-sm" type="button" data-action="elevate">${icon('shield')} Yönetici Olarak Başlat</button>
      </div>`;

    const resultBanner = cleanResult ? `
      <div class="result-banner">
        <span class="result-icon">${icon('check-circle')}</span>
        <div class="result-text">
          <b>${fmtBytes(cleanResult.freed_bytes)} serbest bırakıldı</b>
          <span>${fmtNum(cleanResult.deleted_files)} dosya temizlendi · ${fmtNum(cleanResult.skipped || 0)} dosya atlandı${cleanResult.errors ? ` · ${fmtNum(cleanResult.errors)} hata` : ''} · ${(Number(cleanResult.duration_ms || 0) / 1000).toFixed(1)} sn · ${fmtTime(Date.parse(cleanResult.finished_at) || Date.now())}</span>
        </div>
        <button class="icon-btn" type="button" id="result-dismiss" title="Bildirimi kapat" aria-label="Sonuç bildirimini kapat">${icon('x')}</button>
      </div>` : '';

    const catsHtml = cats.map((c) => {
      const selected = State.cleanerSelected.has(c.id) && !selectingDisabled(c);
      const disabled = selectingDisabled(c);
      const iconName = CATEGORY_ICONS[c.id] || 'folder';
      const color = CATEGORY_COLORS[c.id] || 'var(--accent)';
      const risk = c.risk || 'low';
      const errorText = c.error ? String(c.error) : '';
      let sizeMain, sizeSub, sizeClass = '';
      if (!scanned) { sizeMain = '—'; sizeSub = 'Taranmadı'; }
      else if (!c.available || errorText) { sizeMain = '—'; sizeSub = 'Erişilemedi'; sizeClass = 'error'; }
      else if ((c.files || 0) === 0) { sizeMain = '0 B'; sizeSub = 'Temiz'; sizeClass = 'clean'; }
      else { sizeMain = fmtBytes(c.bytes); sizeSub = `${fmtNum(c.files)} dosya`; sizeClass = 'has-data'; }
      const metaTags = [
        `<span class="tag tag-${risk}">${icon(risk === 'low' ? 'shield-check' : 'shield-alert')} ${RISK_LABELS[risk] || risk}</span>`,
        c.requires_admin ? `<span class="tag">${icon('lock')} Yönetici</span>` : '',
        errorText && scanned ? `<span class="tag tag-medium" title="${escapeHtml(errorText)}">${icon('alert-triangle')} ${escapeHtml(errorText)}</span>` : '',
        scanned && (c.skipped || 0) > 0 ? `<span class="tag">${fmtNum(c.skipped)} atlandı</span>` : ''
      ].join('');
      return `
        <label class="clean-cat ${selected ? 'selected' : ''} ${disabled ? 'disabled' : ''}" style="--ci: ${color}">
          <input type="checkbox" data-cat="${escapeHtml(c.id)}" ${selected ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
          <span class="cat-check">${icon('check')}</span>
          <span class="cat-icon">${icon(iconName)}</span>
          <span class="cat-info">
            <span class="cat-name">${escapeHtml(c.name)}</span>
            <p class="cat-desc">${escapeHtml(c.description || '')}</p>
            <span class="cat-meta">${metaTags}</span>
          </span>
          <span class="cat-size ${sizeClass}"><b>${sizeMain}</b><small>${sizeSub}</small></span>
        </label>`;
    }).join('');

    let cleanBtnHtml = '';
    if (busy === 'clean') cleanBtnHtml = `<button class="btn btn-lg" type="button" disabled><span class="spinner"></span> Temizleniyor…</button>`;
    else if (scanned && selectedBytes > 0) cleanBtnHtml = `<button class="btn btn-primary btn-lg" id="cleaner-clean-btn" type="button">${icon('sparkles')} Seçilenleri Temizle <span class="count-chip">${fmtBytes(selectedBytes)}</span></button>`;

    const scanDateText = scanned && State.scan.scanned_at ? fmtDate(State.scan.scanned_at, true) : null;

    page.innerHTML = `
      ${adminNotice}
      ${resultBanner}
      <section class="clean-hero ${busy === 'scan' ? 'is-scanning' : ''}">
        <div class="clean-hero-main">
          <span class="eyebrow">${icon('sparkles')} Akıllı Temizlik</span>
          <h2>${heading}</h2>
          <p>${paragraph}</p>
          <div class="clean-hero-actions">
            <button class="btn ${scanned ? '' : 'btn-primary'} btn-lg" id="cleaner-scan-btn" type="button" ${busy ? 'disabled' : ''}>
              ${busy === 'scan' ? '<span class="spinner"></span> Taranıyor…' : `${icon('scan')} ${scanned ? 'Yeniden Tara' : 'Taramayı Başlat'}`}
            </button>
            ${cleanBtnHtml}
          </div>
        </div>
        <div class="clean-hero-stat">
          <div class="clean-orbit">${icon(busy === 'scan' ? 'scan' : 'sparkles')}</div>
          <span>${scanned ? 'Toplam bulunan' : busy === 'scan' ? 'Taranıyor' : 'Taranmayı bekliyor'}</span>
          <strong>${scanned ? fmtBytes(totalBytes) : '—'}</strong>
          <small>${scanned ? `${fmtNum(totalFiles)} dosya · ${((Number(State.scan.duration_ms) || 0) / 1000).toFixed(1)} sn` : 'Güvenli kurallarla'}</small>
          <div class="selected-pill">Seçili: <b>${scanned ? fmtBytes(selectedBytes) : '—'}</b>${scanned && selectedFiles ? ` · ${fmtNum(selectedFiles)} dosya` : ''}</div>
        </div>
      </section>
      <div class="cleaner-layout">
        <section class="card clean-cats">
          <div class="clean-cats-head">
            <b>Temizlik Kategorileri</b>
            <span>${scanned ? `${cats.length} kategori · ${fmtNum(totalFiles)} dosya` : `${orDash(cats.length)} kategori · tarama bekleniyor`}</span>
          </div>
          ${catsHtml}
        </section>
        <aside class="cleaner-side">
          <section class="card">
            <div class="card-head" style="margin-bottom: 10px">
              <div><h3 class="card-title">${icon('shield-check')} Güvenli Temizlik</h3><p class="card-sub">EFKPulse temizlik motoru nasıl korur?</p></div>
            </div>
            <div class="tip-list">
              <div class="tip"><span class="tip-icon">${icon('folder')}</span><div><b>İzin verilen klasörler</b>Yalnızca bilinen önbellek ve geçici dosya dizinleri taranır; kişisel dosyalarına dokunulmaz.</div></div>
              <div class="tip"><span class="tip-icon">${icon('clock')}</span><div><b>Yaş eşiği koruması</b>Yeni oluşturulmuş dosyalar varsayılan olarak atlanır; aktif kullanılan önbellek silinmez.</div></div>
              <div class="tip"><span class="tip-icon">${icon('lock')}</span><div><b>Kilitli dosyalar atlanır</b>Kullanımdaki dosyalar silinmez; işlem takılmadan devam eder.</div></div>
              <div class="tip"><span class="tip-icon">${icon('link')}</span><div><b>Bağlantılar izlenmez</b>Symlink ve junction noktaları takip edilmez; kök klasörler asla silinmez.</div></div>
            </div>
          </section>
          ${(State.maintenance && State.maintenance.browserCaches && State.maintenance.browserCaches.length) ? `
          <section class="card">
            <div class="card-head" style="margin-bottom: 8px">
              <div><h3 class="card-title">${icon('globe')} Tarayıcı Önbellekleri</h3><p class="card-sub">Yalnızca Cache ve Code Cache boyutları</p></div>
            </div>
            <div class="side-browser-list">
              ${State.maintenance.browserCaches.map((b) => `<div class="side-browser-item"><div class="sb-top"><b>${escapeHtml(b.name)}</b><span>${fmtBytes(b.totalBytes)}</span></div><div class="sb-rows"><span>Cache <b>${fmtBytes(b.cacheBytes)}</b></span><span>Code Cache <b>${fmtBytes(b.codeCacheBytes)}</b></span></div></div>`).join('')}
            </div>
            <p class="hint">Önbellekler yalnızca “Tarayıcı Önbellekleri” kategorisi seçilip temizlik onaylandığında silinir; çerezler ve oturumlar korunur.</p>
          </section>` : ''}
          <section class="card">
            <div class="card-head" style="margin-bottom: 6px">
              <div><h3 class="card-title">${icon('chart')} Son Tarama</h3><p class="card-sub">${scanDateText ? `Son tarama: ${scanDateText}` : 'Henüz bir tarama yapılmadı.'}</p></div>
            </div>
            <div class="scan-meta-grid">
              <div class="scan-meta"><strong>${scanned ? fmtNum(totalFiles) : '—'}</strong><span>Dosya</span></div>
              <div class="scan-meta"><strong>${scanned ? fmtNum(State.scan.categories.reduce((s, c) => s + (c.skipped || 0), 0)) : '—'}</strong><span>Atlanan</span></div>
              <div class="scan-meta"><strong>${scanned ? (Number(State.scan.duration_ms) / 1000).toFixed(1) + ' sn' : '—'}</strong><span>Süre</span></div>
            </div>
            <p class="hint">${scanned ? (State.scan.admin ? 'Yönetici modu etkin: sistem klasörleri dahil tüm erişilebilir kategoriler tarandı.' : 'Standart mod: erişilemeyen sistem klasörleri güvenle atlandı.') : 'Taramayı başlattığında kategorilerin boyutları ve dosya sayıları burada özetlenecek.'}</p>
          </section>
        </aside>
      </div>`;

    // Olaylar
    const scanBtn = document.getElementById('cleaner-scan-btn');
    if (scanBtn) scanBtn.addEventListener('click', runCleanerScan);
    const cleanBtn = document.getElementById('cleaner-clean-btn');
    if (cleanBtn) cleanBtn.addEventListener('click', openCleanConfirmModal);
    const dismiss = document.getElementById('result-dismiss');
    if (dismiss) dismiss.addEventListener('click', () => { State.lastCleanDismissed = true; renderCleanerPage(); });
    $$('input[data-cat]', page).forEach((input) => {
      input.addEventListener('change', () => {
        const id = input.dataset.cat;
        if (input.checked) State.cleanerSelected.add(id); else State.cleanerSelected.delete(id);
        renderCleanerPage();
      });
    });
  }

  function orDash(v) { return v === null || v === undefined ? '—' : v; }

  async function runCleanerScan() {
    if (State.cleanerBusy) return;
    State.cleanerBusy = 'scan';
    State.lastCleanDismissed = true;
    renderCleanerPage();
    try {
      const [res] = await Promise.all([apiCall('scan_cleaner', [null, null]), wait(420)]);
      State.scan = res;
      State.lastCleanDismissed = false;
      updateNavBadges();
      loadMaintenance(false).then(() => loadRecommendations(true, false)).catch(() => {});
      if (res.total_files > 0) {
        toast(`${fmtNum(res.total_files)} dosyada ${fmtBytes(res.total_bytes)} temizlenebilir alan bulundu.`, { type: 'success', title: 'Tarama tamamlandı' });
      } else {
        toast('Taranan kategorilerde temizlenecek dosya bulunamadı.', { type: 'info', title: 'Sistem temiz görünüyor' });
      }
    } catch (err) {
      toast(err.message || 'Temizlik taraması başarısız.', { type: 'error', title: 'Tarama başarısız', duration: 6000 });
    } finally {
      State.cleanerBusy = null;
      if (State.page === 'cleaner') renderCleanerPage();
    }
  }

  function openCleanConfirmModal() {
    if (State.cleanerBusy) return;
    const chosen = cleanerCategories().filter((c) => State.cleanerSelected.has(c.id) && (c.files || 0) > 0 && c.available);
    if (!chosen.length) { toast('Temizlenecek kategori seçilmedi.', { type: 'warning' }); return; }
    const totalBytes = chosen.reduce((s, c) => s + (c.bytes || 0), 0);
    const totalFiles = chosen.reduce((s, c) => s + (c.files || 0), 0);
    const listHtml = chosen.map((c) => `<div class="modal-clean-item"><span>${icon(CATEGORY_ICONS[c.id] || 'folder')} ${escapeHtml(c.name)}</span><b>${fmtBytes(c.bytes)} · ${fmtNum(c.files)} dosya</b></div>`).join('');
    const hasRecycle = chosen.some((c) => c.id === 'recycle_bin');
    const root = Modal.open({
      title: 'Temizliği onayla',
      subtitle: `${chosen.length} kategori · ${fmtNum(totalFiles)} dosya`,
      iconName: 'trash',
      iconTone: 'warn',
      size: 'wide',
      body: `
        <p>Aşağıdaki kategorilerde bulunan uygun dosyalar silinecek. Devam etmek istediğine emin ol.</p>
        <div class="modal-clean-list">${listHtml}</div>
        <div class="modal-total"><span>Toplam serbest kalacak alan</span><b>${fmtBytes(totalBytes)}</b></div>
        <div class="modal-warning danger">${icon('alert-triangle')}<span>Bu işlem geri alınamaz${hasRecycle ? '; Geri Dönüşüm Kutusu seçildiyse kutu tamamen boşaltılır' : ''}. Kilitli veya izin gerektiren dosyalar güvenle atlanır.</span></div>`,
      footer: `<button class="btn" type="button" data-modal-close id="clean-cancel">Vazgeç</button><button class="btn btn-primary" type="button" id="clean-confirm">${icon('sparkles')} ${fmtBytes(totalBytes)} Temizle</button>`
    });
    const confirmBtn = root.querySelector('#clean-confirm');
    const cancelBtn = root.querySelector('#clean-cancel');
    const closeX = root.querySelector('.modal-x');
    confirmBtn.addEventListener('click', async () => {
      Modal.lock();
      confirmBtn.disabled = true;
      if (cancelBtn) cancelBtn.disabled = true;
      if (closeX) closeX.disabled = true;
      confirmBtn.innerHTML = `<span class="spinner"></span> Temizleniyor…`;
      State.cleanerBusy = 'clean';
      try {
        const res = await apiCall('clean_files', [chosen.map((c) => c.id), null]);
        Modal.unlock();
        Modal.close(true);
        State.cleanerBusy = null;
        applyCleanSuccess(res, 'Temizlik tamamlandı');
        if (State.page === 'cleaner') renderCleanerPage();
      } catch (err) {
        State.cleanerBusy = null;
        Modal.unlock();
        if (confirmBtn.isConnected) {
          confirmBtn.disabled = false;
          if (cancelBtn) cancelBtn.disabled = false;
          if (closeX) closeX.disabled = false;
          confirmBtn.innerHTML = `${icon('sparkles')} Tekrar Dene`;
        }
        toast(err.message || 'Temizlik işlemi başarısız.', { type: 'error', title: 'Temizlik tamamlanamadı', duration: 6500 });
        if (State.page === 'cleaner') renderCleanerPage();
      }
    });
  }

  async function rescanAfterClean() {
    try {
      const fresh = await apiCall('scan_cleaner', [null, null]);
      State.scan = fresh;
      updateNavBadges();
      if (State.page === 'cleaner') renderCleanerPage();
    } catch (err) { /* sessiz: sonraki manuel taramada güncellenir */ }
  }

  // =========================================================================== BAŞLANGIÇ
  async function loadStartup(silent = false) {
    if (State.startupLoading) return;
    State.startupLoading = true;
    if (State.page === 'startup' && !State.startup) renderStartupPage();
    try {
      State.startup = await apiCall('get_startup_items');
      State.startupError = null;
      updateNavBadges();
    } catch (err) {
      State.startupError = err.message || 'Başlangıç öğeleri alınamadı.';
      if (!silent) toast(State.startupError, { type: 'error', title: 'Başlangıç listesi alınamadı' });
    } finally {
      State.startupLoading = false;
      if (State.page === 'startup') renderStartupPage();
    }
  }

  function renderStartupPage() {
    const page = document.getElementById('page-startup');
    if (!page) return;
    if (!State.startup) {
      page.innerHTML = State.startupError
        ? `<div class="card"><div class="empty-state"><span class="empty-icon">${icon('alert-triangle')}</span><b>Başlangıç öğeleri okunamadı</b><p>${escapeHtml(State.startupError)}</p><button class="btn btn-primary" type="button" id="startup-retry">${icon('refresh')} Tekrar Dene</button></div></div>`
        : `<div class="page-loading"><span class="spinner lg"></span>Başlangıç öğeleri taranıyor…</div>`;
      const retry = document.getElementById('startup-retry');
      if (retry) retry.addEventListener('click', () => loadStartup(false));
      return;
    }
    const data = State.startup;
    const counts = data.counts || {};
    const items = data.items || [];
    const filter = State.startupFilter;
    const filtered = items.filter((it) => filter === 'all' ? true : filter === 'enabled' ? it.enabled : !it.enabled);
    const adminNotice = State.admin ? '' : `
      <div class="notice">
        ${icon('lock')}
        <div class="notice-text"><b>Sistem geneli öğeler salt okunur:</b> HKLM kayıt defteri ve ortak başlangıç klasöründeki öğeleri değiştirmek için yönetici izni gerekir. Kullanıcı öğelerini her zaman düzenleyebilirsin.</div>
        <button class="btn btn-sm" type="button" data-action="elevate">${icon('shield')} Yönetici Olarak Başlat</button>
      </div>`;
    const rows = filtered.map((it) => {
      const busy = State.toggleBusy.has(it.id);
      const lockReason = it.protected ? 'Windows güvenlik bileşeni; değiştirilemez.' : 'Bu öğeyi değiştirmek için yönetici izni gerekli.';
      return `
        <div class="startup-item ${it.enabled ? '' : 'is-disabled'}">
          <span class="startup-ico" style="--av: ${avatarColor(it.name)}">${escapeHtml(initialOf(it.name))}</span>
          <div class="startup-info">
            <div class="startup-name-row">
              <b>${escapeHtml(it.name)}</b>
              ${it.note ? `<span class="tag">${icon(it.enabled ? 'info' : 'minus')} ${escapeHtml(it.note)}</span>` : ''}
            </div>
            <div class="startup-cmd" title="${escapeHtml(it.command || '')}">${escapeHtml(it.command || '—')}</div>
            <div class="startup-meta">
              <span class="tag">${icon(it.kind === 'registry' ? 'server' : 'folder')} ${escapeHtml(it.sourceShort || it.source || 'Başlangıç')}</span>
              <span class="tag tag-${it.impact === 'high' ? 'medium' : 'low'}" title="Açılışa etkisi">${icon('zap')} Etki: ${escapeHtml(it.impactLabel || 'Düşük')}</span>
              ${it.requiresAdmin ? `<span class="tag">${icon('lock')} Sistem geneli</span>` : ''}
            </div>
          </div>
          <div class="startup-right">
            ${it.editable ? '' : `<span class="startup-lock" title="${escapeHtml(lockReason)}">${icon('lock')} ${it.protected ? 'Korunan' : 'Yönetici gerekli'}</span>`}
            <button class="switch ${it.enabled ? 'on' : ''} ${busy ? 'busy' : ''}" type="button" role="switch" aria-checked="${it.enabled ? 'true' : 'false'}"
              aria-label="${escapeHtml(it.name)} başlangıçta ${it.enabled ? 'etkin' : 'devre dışı'}"
              data-startup-toggle="${escapeHtml(it.id)}" data-enabled="${it.enabled ? '1' : '0'}"
              title="${it.editable ? (it.enabled ? 'Başlangıçtan devre dışı bırak' : 'Başlangıçta etkinleştir') : escapeHtml(lockReason)}"
              ${(it.editable && !busy) ? '' : 'disabled'}><span></span></button>
          </div>
        </div>`;
    }).join('');
    page.innerHTML = `
      ${adminNotice}
      <div class="startup-summary">
        <div class="card stat-card" style="--sc: var(--c-mint)"><span class="stat-ico">${icon('power')}</span><div><b>${fmtNum(counts.enabled || 0)}</b><span>Etkin başlangıç öğesi</span></div></div>
        <div class="card stat-card" style="--sc: var(--c-lavender)"><span class="stat-ico">${icon('minus')}</span><div><b>${fmtNum(counts.disabled || 0)}</b><span>Devre dışı bırakılan</span></div></div>
        <div class="card stat-card" style="--sc: var(--c-blue)"><span class="stat-ico">${icon('settings')}</span><div><b>${fmtNum(counts.editable || 0)}</b><span>Düzenlenebilir öğe</span></div></div>
        <div class="card stat-card" style="--sc: var(--c-pink)"><span class="stat-ico">${icon('rocket')}</span><div><b>${fmtNum(counts.total || 0)}</b><span>Toplam öğe</span></div></div>
      </div>
      <div class="card startup-list-card">
        <div class="startup-toolbar">
          <div class="startup-toolbar-left">
            <h3>Başlangıç Öğeleri</h3>
            <div class="segmented" id="startup-filter" role="group" aria-label="Başlangıç filtresi">
              <button class="seg-btn ${filter === 'all' ? 'active' : ''}" type="button" data-filter="all">Tümü <span class="count">${fmtNum(counts.total || 0)}</span></button>
              <button class="seg-btn ${filter === 'enabled' ? 'active' : ''}" type="button" data-filter="enabled">Etkin <span class="count">${fmtNum(counts.enabled || 0)}</span></button>
              <button class="seg-btn ${filter === 'disabled' ? 'active' : ''}" type="button" data-filter="disabled">Devre Dışı <span class="count">${fmtNum(counts.disabled || 0)}</span></button>
            </div>
          </div>
          <button class="btn btn-ghost btn-sm" type="button" id="startup-refresh" ${State.startupLoading ? 'disabled' : ''}>${State.startupLoading ? '<span class="spinner"></span>' : icon('refresh')} Yenile</button>
        </div>
        <div class="startup-items" id="startup-items">
          ${rows || `<div class="empty-state"><span class="empty-icon">${icon('rocket')}</span><b>Bu filtrede öğe yok</b><p>Başlangıçta otomatik açılan uygulama veya kayıt bulunamadı.</p></div>`}
        </div>
      </div>
      <div class="notice info" style="margin-top: 16px; margin-bottom: 0;">
        ${icon('info')}
        <div class="notice-text"><b>Geri alınabilir düzenleme:</b> Devre dışı bırakılan kayıt defteri öğeleri silinmez; <code>%APPDATA%\\EFKPulse\\DisabledStartup</code> altında saklanır. Anahtarı tekrar açtığında öğe eski yerine döner.</div>
      </div>`;

    const filterBox = document.getElementById('startup-filter');
    if (filterBox) filterBox.addEventListener('click', (ev) => {
      const btn = ev.target.closest('.seg-btn');
      if (!btn) return;
      State.startupFilter = btn.dataset.filter;
      renderStartupPage();
    });
    const refreshBtn = document.getElementById('startup-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', () => loadStartup(false));
    const list = document.getElementById('startup-items');
    if (list) list.addEventListener('click', (ev) => {
      const sw = ev.target.closest('button[data-startup-toggle]');
      if (!sw || sw.disabled) return;
      toggleStartup(sw.dataset.startupToggle, sw.dataset.enabled === '1', sw);
    });
  }

  async function toggleStartup(id, currentlyEnabled, switchEl) {
    if (State.toggleBusy.has(id)) return;
    State.toggleBusy.add(id);
    if (switchEl) { switchEl.disabled = true; switchEl.classList.add('busy'); }
    try {
      const res = await apiCall('toggle_startup', [id, !currentlyEnabled]);
      toast(res.message || (currentlyEnabled ? 'Öğe başlangıçtan devre dışı bırakıldı.' : 'Öğe başlangıçta etkinleştirildi.'), { type: 'success' });
      State.toggleBusy.delete(id);
      await loadStartup(true);
    } catch (err) {
      State.toggleBusy.delete(id);
      toast(err.message || 'Başlangıç ayarı değiştirilemedi.', { type: 'error', title: 'İşlem başarısız', duration: 6000 });
      if (State.page === 'startup') renderStartupPage();
    }
  }

  // =========================================================================== DONANIM
  async function loadHardware(force = false) {
    if (State.hardwareBusy) return;
    State.hardwareBusy = true;
    State.hardwareError = null;
    if (State.page === 'hardware') renderHardwarePage();
    try {
      const res = await apiCall('get_hardware_info', [!!force]);
      State.hardware = res.info;
    } catch (err) {
      State.hardwareError = err.message || 'Donanım bilgileri alınamadı.';
      toast(State.hardwareError, { type: 'error', title: 'Donanım bilgisi alınamadı' });
    } finally {
      State.hardwareBusy = false;
      if (State.page === 'hardware') renderHardwarePage();
    }
  }

  function pickCpuTemp(sensors) {
    const list = (sensors || []).filter((t) => t && Number.isFinite(Number(t.value)) && Number(t.value) > -20 && Number(t.value) <= 150);
    const cpuLike = (t) => t.kind === 'cpu' || /cpu|package|core|tctl|tdie|ryzen|intel|i[3579]|işlemci|termal bölge/i.test(String(t.name || '') + ' ' + String(t.label || ''));
    const real = list.filter((t) => cpuLike(t) && !t.estimated);
    const pool = real.length ? real : list.filter((t) => cpuLike(t));
    const candidates = pool.length ? pool : list;
    if (!candidates.length) return null;
    const best = candidates.reduce((a, b) => (Number(b.value) > Number(a.value) ? b : a));
    const display = sensorDisplay(best);
    return {
      value: Number(best.value),
      label: best.label || 'CPU',
      name: display.name || best.label || 'İşlemci (CPU)',
      detail: display.detail || '',
      source: best.source || 'Sensör',
      estimated: !!best.estimated
    };
  }

  async function exportHardwareReport(mode) {
    try {
      const res = await apiCall('export_hardware_report', [mode]);
      if (!res || res.ok === false) throw new Error((res && res.error) || 'Donanım raporu oluşturulamadı.');
      toast(res.message || 'Donanım raporu hazır.', { type: 'success', title: 'Donanım Raporu', duration: 3800 });
    } catch (err) {
      toast(err.message || 'Donanım raporu oluşturulamadı.', { type: 'error', title: 'Donanım Raporu', duration: 4400 });
    }
  }

  function renderHardwarePage() {
    const page = document.getElementById('page-hardware');
    if (!page) return;
    if (!State.hardware) {
      if (State.hardwareBusy) {
        page.innerHTML = `<div class="card"><div class="page-loading"><span class="spinner lg"></span>Donanım envanteri taranıyor…<span style="font-size:10.5px;color:var(--text-muted)">CIM / WMI ve depolama sayaçları okunuyor</span></div></div>`;
      } else {
        page.innerHTML = `<div class="card"><div class="empty-state" style="padding:40px 16px"><span class="empty-icon">${icon('hardware')}</span><b>Donanım bilgisi alınamadı</b><p>${escapeHtml(State.hardwareError || 'Bilinmeyen bir hata oluştu.')}</p><button class="btn btn-primary" type="button" id="hw-retry">${icon('refresh')} Tekrar Dene</button></div></div>`;
        const retry = document.getElementById('hw-retry');
        if (retry) retry.addEventListener('click', () => loadHardware(false));
      }
      return;
    }

    const info = State.hardware;
    const sys = info.system || {}, osInfo = info.os || {}, cpu = info.cpu || {}, memory = info.memory || {}, board = info.motherboard || {}, bios = info.bios || {};
    const snap = State.snapshot || {};
    const snapCpu = snap.cpu || {}, snapMem = snap.memory || {}, snapGpu = snap.gpu || {}, snapDisk = snap.disks || [];
    const gpus = info.gpus || [];
    const volumes = info.volumes && info.volumes.length ? info.volumes : snapDisk;
    const physical = info.physicalDisks || [];
    const adapters = info.network || [];
    const battery = info.battery || { present: false };
    const modules = memory.modules || [];
    const genericModel = /system product name|to be filled|default string|not specified/i.test(String(sys.model || ''));
    const displayModel = sys.model && !genericModel ? sys.model : (board.product || sys.model || '');
    const modelText = [sys.manufacturer, displayModel].filter(Boolean).join(' · ') || osInfo.hostname || 'Bu bilgisayar';
    const osLine = [osInfo.caption || 'Windows', osInfo.build ? `Build ${osInfo.build}` : '', osInfo.architecture || ''].filter(Boolean).join(' · ');

    // Sensörleri birleştir: canlı termal + depolama güvenilirlik sıcaklıkları
    const sensorList = [...(info.thermal || [])];
    physical.forEach((d) => {
      if (d.temperatureC != null && !sensorList.some((t) => String(t.label || '').includes(d.name))) {
        sensorList.push({ label: `${d.name} (Disk)`, value: d.temperatureC, source: 'Storage Reliability', kind: 'disk' });
      }
    });

    const heroTags = [
      `<span class="tag ${State.admin ? 'tag-low' : 'tag-medium'}">${icon('shield')} ${State.admin ? 'Yönetici modu' : 'Standart mod'}</span>`,
      `<span class="tag">${icon('monitor')} ${escapeHtml(osInfo.caption || 'Windows')}</span>`,
      bios.version ? `<span class="tag">${icon('server')} BIOS ${escapeHtml(bios.version)}</span>` : '',
      gpus[0] ? `<span class="tag">${icon('gauge')} ${escapeHtml(gpus[0].name)}</span>` : '',
      battery.present ? `<span class="tag">${icon('battery')} %${num(battery.percent, 0)} ${battery.plugged ? '· Şarjda' : ''}</span>` : '',
      `<span class="tag">${icon('clock')} ${fmtTime(info.generatedAt)}</span>`
    ].join('');

    const liveTemp = pickCpuTemp(sensorList);
    const cpuSpecs = [
      ['İşlemci Sıcaklığı (CPU)', liveTemp ? `${num(liveTemp.value, 0)} °C · ${liveTemp.source}${liveTemp.estimated ? ' (tahmini)' : ''}` : 'Sensör yok'],
      ['Çekirdek', `${cpu.cores ?? '—'} fiziksel`], ['İş Parçacığı', `${cpu.threads ?? '—'} mantıksal`],
      ['Maks. Hız', cpu.maxClockMhz ? `${fmtNum(cpu.maxClockMhz)} MHz` : '—'], ['Anlık Hız', cpu.currentClockMhz ? `${fmtNum(cpu.currentClockMhz)} MHz` : (snapCpu.freqMhz ? `${fmtNum(snapCpu.freqMhz)} MHz` : '—')],
      ['Soket', cpu.socket || '—'], ['L2 Önbellek', cpu.l2CacheMb ? `${num(cpu.l2CacheMb, 1)} MB` : '—'],
      ['L3 Önbellek', cpu.l3CacheMb ? `${num(cpu.l3CacheMb, 1)} MB` : '—'], ['Mimari', cpu.architecture || '—'], ['Üretici', cpu.manufacturer || '—']
    ].map(([k, v]) => `<div class="spec"><span>${escapeHtml(k)}</span><b>${escapeHtml(v)}</b></div>`).join('');

    const memPercent = snapMem.total ? snapMem.percent : (memory.totalBytes ? null : null);
    const memBarWidth = snapMem.total ? clamp(snapMem.used / snapMem.total * 100, 0, 100) : 0;
    const modulesHtml = modules.length ? modules.map((m) => `
      <div class="module">
        <div style="min-width:0"><b>${escapeHtml(m.slot || 'Bellek Yuvası')}</b><small>${escapeHtml([m.manufacturer, m.partNumber].filter(Boolean).join(' · ') || 'Üretici bilgisi yok')}</small></div>
        <div class="module-right"><b>${fmtBytes(m.capacityBytes)}</b><small>${fmtNum(m.configuredMhz || m.speedMhz || 0)} MHz</small></div>
      </div>`).join('') : `<p class="hint">Bellek modülü ayrıntıları bu sistemde okunamadı.</p>`;

    const gpuHtml = gpus.length ? gpus.map((g, i) => {
      const live = i === 0 ? snapGpu : null;
      const liveUsage = live && live.usage !== null && live.usage !== undefined ? live.usage : null;
      const specGpu = [
        ['Saat', g.clockMhz ? `${fmtNum(g.clockMhz)} MHz` : '—'], ['Sıcaklık', g.temperatureC != null ? `${num(g.temperatureC, 0)} °C` : '—'],
        ['VRAM', g.vramTotalBytes ? fmtBytes(g.vramTotalBytes) : '—'], ['Sürücü', g.driverVersion || '—'],
        ['Çözünürlük', g.resolution || '—'], ['Yenileme', g.refreshRate ? `${g.refreshRate} Hz` : '—'], ['İşlemci', g.processor || '—']
      ].map(([k, v]) => `<div class="spec"><span>${escapeHtml(k)}</span><b title="${escapeHtml(v)}">${escapeHtml(v)}</b></div>`).join('');
      const usageText = liveUsage !== null ? `%${num(liveUsage, 1)}${live.engine ? ' · ' + escapeHtml(live.engine) : ''}` : 'Sayaç kullanılamıyor';
      const memUsed = live && live.memoryUsed != null ? live.memoryUsed : null;
      return `
        <div class="${i > 0 ? 'volume-row' : ''}">
          <div class="hw-lead">${escapeHtml(g.name)}</div>
          <div class="spec-grid" style="grid-template-columns: repeat(3, minmax(0, 1fr));">${specGpu}</div>
          <div style="display:flex; justify-content:space-between; gap:10px; margin-top:11px; font-size:10.5px; font-weight:600; color:var(--text-muted)">
            <span>Anlık GPU kullanımı</span><span style="color:var(--text-soft)"><b>${usageText}</b>${memUsed != null ? ` · ${fmtBytes(memUsed)} VRAM` : ''}</span>
          </div>
          <div class="bar-track" style="margin-top:5px"><span class="bar-fill" style="width:${clamp(liveUsage || 0, 0, 100)}%; background: linear-gradient(90deg, var(--c-mint), #f5c87e)"></span></div>
        </div>`;
    }).join('') : `<div class="empty-state small"><b>Ekran kartı bilgisi bulunamadı</b></div>`;

    const volumesHtml = volumes.length ? volumes.map((v) => {
      const pct = clamp(v.percent || 0, 0, 100);
      const cls = pct >= 90 ? 'bad' : pct >= 80 ? 'warn' : '';
      return `
        <div class="volume-row">
          <div class="volume-head"><b>${escapeHtml(v.device)} <small>${escapeHtml(v.label || v.fstype || '')}</small></b><span>${fmtBytes(v.used)} / ${fmtBytes(v.total)} · %${num(pct, 0)}</span></div>
          <div class="bar-track"><span class="bar-fill ${cls}" style="width:${pct}%"></span></div>
          <div class="volume-meta"><span>${escapeHtml(v.fstype || 'Dosya sistemi')}</span><span>${fmtBytes(v.free)} boş</span></div>
        </div>`;
    }).join('') : `<p class="hint">Birim bilgisi okunamadı.</p>`;

    const disksHtml = physical.length ? physical.map((d) => {
      const healthy = String(d.healthRaw || '').toLowerCase() === 'healthy';
      const details = [d.mediaType, d.busType, fmtBytes(d.sizeBytes)].filter(Boolean).join(' · ');
      const extra = [
        d.temperatureC != null ? `${num(d.temperatureC, 0)} °C` : null,
        d.wearPercent != null ? `Aşınma %${num(d.wearPercent, 0)}` : null,
        d.powerOnHours != null ? `${fmtNum(d.powerOnHours)} saat` : null
      ].filter(Boolean).join(' · ');
      return `
        <div class="disk-row">
          <div style="min-width:0"><b>${escapeHtml(d.name)}</b><small>${escapeHtml(details || '—')}${extra ? ' · ' + escapeHtml(extra) : ''}${d.firmware ? ' · Firmware ' + escapeHtml(d.firmware) : ''}</small></div>
          <span class="badge ${healthy ? 'badge-good' : 'badge-warn'}">${icon(healthy ? 'shield-check' : 'shield-alert')} ${escapeHtml(d.health || 'Bilinmiyor')}</span>
        </div>`;
    }).join('') : `<p class="hint" style="margin-top:10px">Fiziksel disk sağlık bilgisi bulunamadı.</p>`;

    const boardSpecs = [
      ['Anakart', board.product || '—'], ['Üretici', board.manufacturer || '—'], ['Revizyon', board.version || '—'],
      ['BIOS Üretici', bios.manufacturer || '—'], ['BIOS Sürümü', bios.version || '—'], ['BIOS Tarihi', bios.releaseDate ? fmtDate(bios.releaseDate) : '—'],
      ['Sistem Modeli', displayModel || '—'], ['Sistem Üretici', sys.manufacturer || '—'], ['Kurulum Tarihi', osInfo.installDate ? fmtDate(osInfo.installDate) : '—']
    ].map(([k, v]) => `<div class="spec"><span>${escapeHtml(k)}</span><b title="${escapeHtml(v)}">${escapeHtml(v)}</b></div>`).join('');

    const adaptersHtml = adapters.length ? adapters.map((a) => `
      <div class="net-adapter">
        <div class="net-adapter-head"><span class="status-dot ${a.isUp ? '' : 'off'}"></span><b>${escapeHtml(a.name)}</b><span class="tag ${a.isUp ? 'tag-low' : ''}">${a.isUp ? 'Bağlı' : 'Bağlı değil'}</span></div>
        <div class="net-adapter-desc">${escapeHtml(a.description || '')}${a.manufacturer ? ' · ' + escapeHtml(a.manufacturer) : ''}</div>
        <div class="net-adapter-meta">
          <span>IPv4 <b>${escapeHtml((a.ipv4 || []).join(', ') || '—')}</b></span>
          <span>MAC <b>${escapeHtml(a.mac || '—')}</b></span>
          <span>Hız <b>${a.speedMbps ? `${fmtNum(a.speedMbps)} Mbps` : '—'}</b></span>
        </div>
      </div>`).join('') : `<div class="empty-state small"><b>Ağ bağdaştırıcısı bulunamadı</b></div>`;

    const sensorsHtml = sensorList.length
      ? renderSensorTiles(sensorList)
      : `<div class="empty-state hw-empty"><span class="empty-icon">${icon('thermometer')}</span><b>Sıcaklık sensörü bulunamadı</b><p>Windows bu sistemde ACPI termal bölgesi veya depolama sıcaklığı sunmuyor. Sensör desteği anakart ve sürücüye bağlıdır.</p></div>`;

    page.innerHTML = `
      <section class="card hw-hero">
        <div class="hw-hero-top">
          <div class="hw-identity">
            <span class="hw-identity-icon">${icon('monitor')}</span>
            <div class="hw-identity-text">
              <h2>${escapeHtml(modelText)}</h2>
              <p>${escapeHtml(osLine)}${osInfo.hostname ? ` · ${escapeHtml(osInfo.hostname)}` : ''}</p>
            </div>
          </div>
          <div class="hw-hero-meta">
            <div class="hw-meta-item"><span>Kullanıcı</span><b title="${escapeHtml(osInfo.username || '')}">${escapeHtml(shortUser(osInfo.username))}</b></div>
            <div class="hw-meta-item"><span>Çalışma Süresi</span><b>${fmtUptime(info.uptime || snap.uptime)}</b></div>
            <div class="hw-meta-item"><span>Kurulum</span><b>${osInfo.installDate ? fmtDate(osInfo.installDate) : '—'}</b></div>
            <div class="hw-meta-item"><span>Python</span><b>${escapeHtml((State.app && State.app.python) || (State.platform && State.platform.python) || '3.12')}</b></div>
          </div>
        </div>
        <div class="hw-hero-tags">
          ${heroTags}
          <button class="btn btn-ghost btn-sm" type="button" id="hw-refresh" style="margin-left: auto" ${State.hardwareBusy ? 'disabled' : ''}>${State.hardwareBusy ? '<span class="spinner"></span> Taranıyor…' : `${icon('refresh')} Tüm Donanımı Yeniden Tara`}</button>
          <button class="btn btn-ghost btn-sm" type="button" id="hw-copy-report">${icon('file-text')} Raporu Kopyala</button>
          <button class="btn btn-ghost btn-sm" type="button" id="hw-export-report">${icon('download')} Raporu Dışa Aktar</button>
        </div>
      </section>
      <div class="hw-grid">
        <article class="card hw-card span-6">
          <div class="hw-title"><span class="hw-title-icon">${icon('cpu')}</span><div><h3>İşlemci</h3><small>${escapeHtml(cpu.manufacturer || 'CPU')} · ${escapeHtml(cpu.architecture || '')}</small></div></div>
          <p class="hw-lead">${escapeHtml(cpu.name || 'İşlemci')}</p>
          <div class="spec-grid">${cpuSpecs}</div>
        </article>
        <article class="card hw-card span-6">
          <div class="hw-title"><span class="hw-title-icon">${icon('memory')}</span><div><h3>Bellek (RAM)</h3><small>${fmtNum(memory.moduleCount || modules.length)} modül · ${escapeHtml(memory.totalBytes ? fmtBytes(memory.totalBytes) : '—')}</small></div></div>
          <p class="hw-lead">${fmtBytes(memory.totalBytes)} <span style="font-size:11px;font-weight:600;color:var(--text-muted)">toplam fiziksel bellek</span></p>
          ${snapMem.total ? `<div class="volume-head" style="margin-bottom:5px"><b style="font-size:10.5px;color:var(--text-muted)">Anlık kullanım</b><span>${fmtBytes(snapMem.used)} / ${fmtBytes(snapMem.total)} · %${num(snapMem.percent, 0)}</span></div><div class="bar-track"><span class="bar-fill" style="width:${memBarWidth}%; background: linear-gradient(90deg, var(--c-pink), #ffb09e)"></span></div>` : ''}
          <div class="module-list">${modulesHtml}</div>
        </article>
        <article class="card hw-card span-6">
          <div class="hw-title"><span class="hw-title-icon">${icon('gauge')}</span><div><h3>Ekran Kartı</h3><small>${gpus.length} GPU · Windows PDH canlı kullanım</small></div></div>
          ${gpuHtml}
        </article>
        <article class="card hw-card span-6">
          <div class="hw-title"><span class="hw-title-icon">${icon('hard-drive')}</span><div><h3>Depolama</h3><small>${volumes.length} birim · ${physical.length} fiziksel disk</small></div></div>
          ${volumesHtml}
          ${disksHtml}
        </article>
        <article class="card hw-card span-4">
          <div class="hw-title"><span class="hw-title-icon">${icon('server')}</span><div><h3>Anakart &amp; BIOS</h3><small>Sistem donanım kimliği</small></div></div>
          <p class="hw-lead" style="font-size:13px">${escapeHtml([board.manufacturer, board.product].filter(Boolean).join(' ') || 'Anakart bilgisi yok')}</p>
          <div class="spec-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr))">${boardSpecs}</div>
        </article>
        <article class="card hw-card span-4">
          <div class="hw-title"><span class="hw-title-icon">${icon('wifi')}</span><div><h3>Ağ Bağdaştırıcıları</h3><small>Fiziksel ağ kartları ve adres bilgileri</small></div></div>
          ${adaptersHtml}
        </article>
        <article class="card hw-card span-4">
          <div class="hw-title"><span class="hw-title-icon">${icon('thermometer')}</span><div><h3>Sıcaklık Sensörleri</h3><small>Bileşenlere göre sıcaklıklar · ACPI WMI, sensör ve depolama sayaçları</small></div></div>
          ${sensorsHtml}
        </article>
      </div>`;

    const refreshBtn = document.getElementById('hw-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', () => loadHardware(true));
    const copyReportBtn = document.getElementById('hw-copy-report');
    if (copyReportBtn) copyReportBtn.addEventListener('click', () => exportHardwareReport('clipboard'));
    const exportReportBtn = document.getElementById('hw-export-report');
    if (exportReportBtn) exportReportBtn.addEventListener('click', () => exportHardwareReport('file'));
  }

  // =========================================================================== AYARLAR & HAKKINDA
  function renderSettingsPage() {
    const page = document.getElementById('page-settings');
    if (!page) return;
    const app = State.app || {};
    const branding = State.branding || {};
    const platform = State.platform || {};
    const paths = State.paths || {};
    const version = app.version || '1.0.0';
    const t = { ...DEFAULT_THRESHOLDS, ...(State.thresholds || {}) };
    const currentMeta = PALETTE_META[State.theme] || PALETTE_META.blush;
    const pollLabel = State.pollMs === 1000 ? 'Hızlı' : State.pollMs === 3000 ? 'Ekonomik' : 'Dengeli';
    const pollOptions = [[1000, 'Hızlı', '1 saniyede bir yenile · en güncel veriler'], [2000, 'Dengeli', '2 saniyede bir yenile · önerilen'], [3000, 'Ekonomik', '3 saniyede bir yenile · daha az kaynak']];
    const sources = [
      ['processes', 'psutil'], ['cpu', 'Win32 API'], ['gauge', 'Windows PDH'], ['server', 'CIM / WMI'], ['settings', 'Kayıt Defteri'], ['monitor', 'PowerShell'], ['chart', 'Canvas 2D']
    ];
    const thresholdRows = [
      ['cpuTemp', 'CPU sıcaklığı', 60, 100, 1, '°C'],
      ['gpuTemp', 'GPU sıcaklığı', 60, 105, 1, '°C'],
      ['diskTemp', 'Disk sıcaklığı', 40, 90, 1, '°C'],
      ['ram', 'RAM kullanımı', 50, 98, 1, '%'],
      ['diskFullness', 'Disk doluluğu', 60, 99, 1, '%'],
      ['diskBusy', 'Disk meşguliyeti', 40, 100, 1, '%'],
      ['cpuLoad', 'CPU yükü', 50, 100, 1, '%']
    ];
    const themeCards = VALID_THEMES.map((id) => {
      const m = PALETTE_META[id];
      return `<button class="theme-option ${State.theme === id ? 'active' : ''}" type="button" data-theme-set="${id}">
        <span class="theme-swatch" style="--p-bg: ${m.bg}; --p-accent: ${m.accent}; --p-accent2: ${m.accent2}"><span class="ts-bar"></span><span class="ts-card"></span><span class="ts-dot"></span></span>
        <span class="theme-option-text"><b>${m.name}</b><span>${m.desc}</span><span class="theme-mode-tag">${m.mode === 'dark' ? 'Gece Modu' : 'Gündüz Modu'}</span></span>
        <span class="theme-check">${icon('check')}</span>
      </button>`;
    }).join('');
    const overlayState = State.overlay || { supported: false, visible: false, topmost: true, busy: false };
    const overlaySupported = !!overlayState.supported;
    const overlayVisible = !!overlayState.visible;
    const overlayTopmost = overlayState.topmost !== false;
  const overlayOpacity = Math.round(Number(overlayState.opacity)) || 80;

    page.innerHTML = `
      <div class="settings-grid">
        <article class="card span-7">
          <div class="card-head"><div><h3 class="card-title">${icon('palette')} Görünüm &amp; Pastel Temalar</h3><p class="card-sub">Dört pastel tema ve gündüz/gece geçişi. Seçimin <code>settings.json</code> içinde saklanır; sağ üstteki palet ve ay/güneş düğmeleriyle de değiştirebilirsin.</p></div></div>
          <div class="theme-options four">${themeCards}</div>
          <p class="hint">Aktif tema: <b>${currentMeta.name}</b> (${currentMeta.mode === 'dark' ? 'Gece' : 'Gündüz'}). Gece/gündüz düğmesi son seçtiğin açık tema ile Koyu Arduvaz arasında geçiş yapar.</p>
        </article>
        <article class="card span-5">
          <div class="card-head"><div><h3 class="card-title">${icon('clock')} İzleme Sıklığı &amp; Bildirimler</h3><p class="card-sub">Arayüz yenileme hızı ve masaüstü bildirim tercihi</p></div></div>
          <div class="poll-options" id="poll-options">
            ${pollOptions.map(([ms, name, desc]) => `<button class="poll-option ${State.pollMs === ms ? 'active' : ''}" type="button" data-poll="${ms}"><span><b>${name}</b> · ${desc}</span><span>${ms / 1000} sn</span></button>`).join('')}
          </div>
          <div class="setting-toggle-row">
            <span class="toggle-ico">${icon('bell')}</span>
            <div class="toggle-text"><b>Windows masaüstü bildirimleri</b><small>Eşik aşıldığında tepsi bildirimi gönderilir; uygulama içi uyarı her zaman görünür.</small></div>
            <button class="switch ${State.notificationsEnabled ? 'on' : ''}" type="button" role="switch" aria-checked="${State.notificationsEnabled ? 'true' : 'false'}" id="notif-toggle" title="Masaüstü bildirimlerini aç / kapat"><span></span></button>
          </div>
          <p class="hint">Arka uç her saniye örnek toplar; yenileme sıklığı yalnızca arayüzü etkiler. Şu an: <b>${pollLabel}</b> (${State.pollMs / 1000} sn).</p>
        </article>

        <article class="card span-12" id="overlay-settings-card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('overlay')} Arka Plan / Oyun Modu Overlay Widget'ı</h3><p class="card-sub">Uygulama küçültüldüğünde, arka planda veya oyun açıkken ekranın sol üst köşesinde kalan kompakt canlı widget. CPU %, sıcaklık, RAM, anlık ağ hızı ve ping değerlerini gösterir.</p></div>
            <span class="badge ${overlaySupported ? (overlayVisible ? 'badge-good' : 'badge-muted') : 'badge-warn'}">${icon('monitor')} ${overlaySupported ? (overlayVisible ? 'Görünür' : 'Kapalı') : 'Masaüstü modu gerekli'}</span>
          </div>
          <div class="overlay-settings-grid">
            <div class="setting-toggle-row">
              <span class="toggle-ico">${icon('overlay')}</span>
              <div class="toggle-text"><b>Overlay widget'ını göster</b><small>Sol üst köşede kompakt canlı panel açar; ana penceredeki üst çubuk düğmesiyle de tek tıkla açıp kapatabilirsin.</small></div>
              <button class="switch ${overlayVisible ? 'on' : ''}" type="button" role="switch" aria-checked="${overlayVisible ? 'true' : 'false'}" id="overlay-visible-toggle" title="Overlay widget'ını aç / kapat"><span></span></button>
            </div>
            <div class="setting-toggle-row">
              <span class="toggle-ico">${icon('pin')}</span>
              <div class="toggle-text"><b>Her zaman üstte (Always on Top)</b><small>Overlay diğer pencerelerin ve oyunların üzerinde kalır. Kapalıyken normal pencere gibi davranır.</small></div>
              <button class="switch ${overlayTopmost ? 'on' : ''}" type="button" role="switch" aria-checked="${overlayTopmost ? 'true' : 'false'}" id="overlay-topmost-toggle" title="Her zaman üstte modunu aç / kapat"><span></span></button>
            </div>
          </div>
          <div class="setting-toggle-row overlay-opacity-row">
            <div class="toggle-text"><b>Overlay Şeffaflığı</b><small>Widget'ın saydamlığı: %20 çok saydam, %90 belirgin. Değişiklik açık overlay'e anında uygulanır ve kaydedilir.</small></div>
            <div class="overlay-opacity-control">
              <input type="range" id="overlay-opacity-range" min="20" max="90" step="5" value="${overlayOpacity}" aria-label="Overlay şeffaflığı">
              <output id="overlay-opacity-value">%${overlayOpacity}</output>
            </div>
            <div class="overlay-opacity-presets">
              <button type="button" class="btn btn-ghost btn-sm" data-opacity="30">Saydam</button>
              <button type="button" class="btn btn-ghost btn-sm" data-opacity="60">Dengeli</button>
              <button type="button" class="btn btn-ghost btn-sm" data-opacity="85">Belirgin</button>
            </div>
          </div>
          <p class="hint">${overlaySupported
            ? `Overlay ${overlayVisible ? 'şu anda görünür' : 'şu anda gizli'} ve ${overlayTopmost ? 'her zaman üstte' : 'normal katmanda'}. Widget üzerindeki × düğmesi yalnızca overlay'i gizler; ana penceredeki üst çubuk düğmesinden yeniden açabilirsin.`
            : 'Tarayıcı yedek modunda ayrı overlay penceresi oluşturulamaz; masaüstü uygulamasında (baslat.bat veya EFKPulse.exe) kullanılabilir.'}</p>
        </article>

        <article class="card span-12" id="thresholds-card">
          <div class="card-head">
            <div><h3 class="card-title">${icon('sliders')} Termal &amp; Yük Uyarı Eşikleri</h3><p class="card-sub">Eşik aşıldığında üst çubukta pastel uyarı rozeti belirir ve bildirimler açıksa Windows masaüstü bildirimi gönderilir. Değişiklikler anında kaydedilir.</p></div>
            <span class="badge badge-accent">${icon('alert-triangle')} ${State.alerts.length ? `${State.alerts.length} aktif uyarı` : 'Aktif uyarı yok'}</span>
          </div>
          <div class="threshold-grid">
            ${thresholdRows.map(([key, label, min, max, step, unit]) => `<div class="threshold-row">
              <div class="th-head"><span>${escapeHtml(label)}</span><b id="th-${key}-val">${t[key]}${unit}</b></div>
              <input type="range" class="threshold-range" data-threshold="${key}" data-unit="${unit}" min="${min}" max="${max}" step="${step}" value="${t[key]}" aria-label="${escapeHtml(label)} uyarı eşiği">
              <div class="th-scale"><span>${min}${unit}</span><span>${max}${unit}</span></div>
            </div>`).join('')}
          </div>
          <p class="hint">Sıcaklıklar önce psutil, ardından ACPI/WMI, LibreHardwareMonitor/OpenHardwareMonitor ve PowerShell/CIM katmanlarıyla okunur. Gerçek sensör bulunamazsa sistem yüküne dayalı “Tahmini Yük Isısı” güvenli yedek olarak gösterilir. Varsayılanlar: CPU 85°C, GPU 85°C, Disk 60°C, RAM %85, disk doluluğu %90, disk yükü %85, CPU yükü %90.</p>
        </article>

        <article class="card span-5">
          <div class="card-head"><div><h3 class="card-title">${icon('sparkles')} Marka &amp; Logo</h3><p class="card-sub">EFKSoft marka kimliği otomatik algılanır</p></div></div>
          <div class="brand-preview">
            <img src="${escapeHtml(branding.dataUri || '')}" alt="EFKSoft logo">
            <div class="brand-preview-text">
              <div class="bp-line"><b>EFKPulse</b><i>|</i><strong>EFKSoft</strong></div>
              <small>Sistem İzleme, Analiz, Akıllı Temizlik ve Hızlı Bakım · v${escapeHtml(version)}</small>
            </div>
          </div>
          <div class="info-rows">
            <div class="info-row"><span>Logo kaynağı</span><b>${branding.isCustom ? 'Özel logo algılandı' : 'Paket logosu (EFKSoft)'}</b></div>
            <div class="info-row"><span>Pencere ikonu</span><b>${branding.iconPath ? 'Hazır' : 'Varsayılan'}</b></div>
          </div>
          <code class="code-block">${escapeHtml(branding.sourceFile || 'assets/efkpulse.png')}</code>
          <p class="hint">${State.frozen
            ? '<code>EFKPulse.exe</code> yanına veya <code>assets/</code>, <code>images/</code>, <code>img/</code>, <code>logo/</code> klasörlerine <code>.png</code>, <code>.jpg</code>, <code>.webp</code>, <code>.svg</code> ya da <code>.ico</code> uzantılı bir logo bırakman yeterli. EFKPulse klasörleri birkaç saniyede bir tarar; yeni logoyu otomatik algılayıp arayüze uygular.'
            : 'Proje köküne veya <code>assets/</code>, <code>images/</code>, <code>img/</code>, <code>logo/</code> klasörlerine bir görsel eklemen yeterli. EFKPulse klasörleri düzenli olarak tarar; sonradan eklenen logoyu otomatik algılayıp arayüze uygular.'}</p>
        </article>

        <article class="card span-7">
          <div class="card-head"><div><h3 class="card-title">${icon('info')} Uygulama &amp; Veri Kaynakları</h3><p class="card-sub">EFKPulse ${escapeHtml(version)} · ${escapeHtml(app.company || 'EFKSoft')}</p></div></div>
          <div class="info-rows">
            <div class="info-row"><span>Çalışma modu</span><b>${State.admin ? 'Yönetici (tam erişim)' : 'Standart kullanıcı'}</b></div>
            <div class="info-row"><span>Çekirdek sürümü</span><b>v${escapeHtml(app.coreVersion || version)}</b></div>
            <div class="info-row"><span>Platform</span><b>${app.osCaption ? escapeHtml(app.osCaption) + ' · ' : ''}Python ${escapeHtml(platform.python || '—')} · ${escapeHtml(platform.machine || '')}</b></div>
            <div class="info-row"><span>Veri klasörü</span><b class="selectable">${escapeHtml(paths.data || '%LOCALAPPDATA%\\EFKPulse')}</b></div>
            <div class="info-row"><span>Pencere geometrisi</span><b>${escapeHtml(String((State.settings && State.settings.window && State.settings.window.width) || 1440))} × ${escapeHtml(String((State.settings && State.settings.window && State.settings.window.height) || 900))} · settings.json</b></div>
          </div>
          <div class="source-chips">
            ${sources.map(([ic, label]) => `<span class="source-chip">${icon(ic)} ${label}</span>`).join('')}
          </div>
          <p class="hint">Süreç CPU/bellek verileri Windows yerel API'leriyle, GPU kullanımı ve disk meşguliyeti PDH sayaçlarıyla, donanım envanteri ve sıcaklıklar CIM/WMI + depolama güvenilirlik sayaçlarıyla okunur. Hiçbir veri dışarıya gönderilmez.</p>
          <div class="settings-actions">
            <button class="btn" type="button" id="settings-open-data">${icon('folder')} Veri Klasörünü Aç</button>
            ${State.admin ? '' : `<button class="btn btn-primary" type="button" data-action="elevate">${icon('shield')} Yönetici Olarak Yeniden Başlat</button>`}
            <button class="btn" type="button" id="settings-quit" style="margin-left: auto">${icon('power')} Uygulamayı Kapat</button>
          </div>
        </article>
      </div>`;

    $$('[data-theme-set]', page).forEach((btn) => btn.addEventListener('click', () => {
      if (State.theme === btn.dataset.themeSet) return;
      selectTheme(btn.dataset.themeSet);
    }));
    $$('[data-poll]', page).forEach((btn) => btn.addEventListener('click', () => {
      const ms = Number(btn.dataset.poll);
      if (![1000, 2000, 3000].includes(ms) || State.pollMs === ms) return;
      State.pollMs = ms;
      Prefs.set('pollMs', ms);
      restartSnapshotTimer();
      renderSettingsPage();
      toast(`Arayüz yenileme sıklığı ${ms / 1000} saniye olarak ayarlandı.`, { type: 'info', duration: 2000 });
    }));
    const notifToggle = document.getElementById('notif-toggle');
    if (notifToggle) notifToggle.addEventListener('click', async () => {
      State.notificationsEnabled = !State.notificationsEnabled;
      await saveSettings({ notifications_enabled: State.notificationsEnabled });
      renderSettingsPage();
      toast(State.notificationsEnabled ? 'Masaüstü bildirimleri açıldı.' : 'Masaüstü bildirimleri kapatıldı.', { type: 'info', duration: 2200 });
    });
    const overlayVisibleToggle = document.getElementById('overlay-visible-toggle');
    if (overlayVisibleToggle) overlayVisibleToggle.addEventListener('click', async () => {
      await setOverlayOptions({ visible: !overlayVisible });
    });
    const overlayTopmostToggle = document.getElementById('overlay-topmost-toggle');
    if (overlayTopmostToggle) overlayTopmostToggle.addEventListener('click', async () => {
      await setOverlayOptions({ topmost: !overlayTopmost });
    });
    const opacityRange = document.getElementById('overlay-opacity-range');
    const opacityOutput = document.getElementById('overlay-opacity-value');
    const applyOverlayOpacity = async (value) => {
      const next = Math.min(90, Math.max(20, Math.round(Number(value) / 5) * 5));
      if (opacityRange) opacityRange.value = String(next);
      if (opacityOutput) opacityOutput.textContent = `%${next}`;
      if (State.overlay) State.overlay.opacity = next;
      try {
        const res = await apiCall('set_overlay_opacity', [next]);
        if (res && res.ok === false) toast(res.error || 'Overlay şeffaflığı ayarlanamadı.', { type: 'error', duration: 3400 });
      } catch (err) {
        toast(err.message || 'Overlay şeffaflığı ayarlanamadı.', { type: 'error', duration: 3400 });
      }
    };
    if (opacityRange) {
      opacityRange.addEventListener('input', () => { if (opacityOutput) opacityOutput.textContent = `%${opacityRange.value}`; });
      opacityRange.addEventListener('change', () => applyOverlayOpacity(opacityRange.value));
    }
    $$('[data-opacity]', page).forEach((btn) => btn.addEventListener('click', () => applyOverlayOpacity(btn.dataset.opacity)));
    let thresholdSaveTimer = null;
    $$('.threshold-range', page).forEach((input) => {
      const applyThreshold = () => {
        const key = input.dataset.threshold;
        const unit = input.dataset.unit || '';
        const value = Number(input.value);
        State.thresholds[key] = value;
        if (State.settings) State.settings.thresholds = { ...DEFAULT_THRESHOLDS, ...(State.settings.thresholds || {}), [key]: value };
        setText(`th-${key}-val`, `${value}${unit}`);
        const min = Number(input.min) || 0, max = Number(input.max) || 100;
        input.style.setProperty('--range-pct', `${Math.round(((value - min) / Math.max(1, max - min)) * 100)}%`);
        if (State.snapshot) handleAlerts(evaluateAlerts(State.snapshot), State.snapshot, false);
      };
      applyThreshold();
      input.addEventListener('input', () => {
        applyThreshold();
        clearTimeout(thresholdSaveTimer);
        thresholdSaveTimer = setTimeout(async () => {
          await saveSettings({ thresholds: { ...State.thresholds } });
          const badge = document.querySelector('#thresholds-card .badge');
          if (badge) { badge.className = 'badge badge-accent'; badge.innerHTML = `${icon('alert-triangle')} ${State.alerts.length ? `${State.alerts.length} aktif uyarı` : 'Aktif uyarı yok'}`; }
        }, 350);
      });
      input.addEventListener('change', () => { applyThreshold(); });
    });
    const openDataBtn = document.getElementById('settings-open-data');
    if (openDataBtn) openDataBtn.addEventListener('click', async () => {
      try {
        const res = await apiCall('open_data_folder', []);
        toast('Veri klasörü açıldı.', { type: 'success', duration: 2000 });
        if (res && res.path) console.info('EFKPulse veri klasörü:', res.path);
      } catch (err) { toast(err.message || 'Veri klasörü açılamadı.', { type: 'error' }); }
    });
    const quitBtn = document.getElementById('settings-quit');
    if (quitBtn) quitBtn.addEventListener('click', openQuitModal);
  }

  function openQuitModal() {
    const root = Modal.open({
      title: 'EFKPulse kapatılsın mı?',
      subtitle: 'Canlı izleme ve arka plan servisleri durdurulacak.',
      iconName: 'power', iconTone: 'danger',
      body: `<p>Pencere kapatıldığında izleme durur. Temizlik geçmişi ve tercihlerin bir sonraki açılışta korunur.</p>`,
      footer: `<button class="btn" type="button" data-modal-close id="quit-cancel">Vazgeç</button><button class="btn btn-danger" type="button" id="quit-confirm">${icon('power')} Uygulamayı Kapat</button>`
    });
    const confirmBtn = root.querySelector('#quit-confirm');
    const cancelBtn = root.querySelector('#quit-cancel');
    confirmBtn.addEventListener('click', async () => {
      Modal.lock();
      confirmBtn.disabled = true;
      if (cancelBtn) cancelBtn.disabled = true;
      confirmBtn.innerHTML = `<span class="spinner"></span> Kapatılıyor…`;
      try {
        await apiCall('quit_app', []);
        if (window.EFK.Bridge.mode === 'web') {
          Modal.unlock(); Modal.close(true);
          toast('EFKPulse kapatıldı. Bu sekmeyi kapatabilirsin.', { type: 'info', duration: 5000 });
          try { window.close(); } catch (e) { /* tarayıcı izin vermeyebilir */ }
        }
      } catch (err) {
        Modal.unlock(); Modal.close(true);
        if (window.EFK.Bridge.mode !== 'desktop') toast(err.message || 'Uygulama kapatılamadı.', { type: 'error' });
      }
    });
  }

  async function elevateApp() {
    try {
      const res = await apiCall('restart_as_admin', []);
      if (res && res.already) { toast('EFKPulse zaten yönetici olarak çalışıyor.', { type: 'info' }); return; }
      toast(res.message || 'EFKPulse yönetici olarak yeniden başlatılıyor…', { type: 'info', title: 'Yönetici izni isteniyor', duration: 5000 });
    } catch (err) {
      const msg = err.message || 'Yönetici olarak yeniden başlatılamadı.';
      toast(msg, { type: /iptal/i.test(msg) ? 'warning' : 'error', title: 'Yönetici olarak başlatma' });
    }
  }

  // =========================================================================== UYARILAR / EŞİKLER
  function evaluateAlerts(snap) {
    const t = State.thresholds || DEFAULT_THRESHOLDS;
    const alerts = [];
    if (!snap) return alerts;
    const push = (id, type, title, message, value, limit, high) => {
      alerts.push({ id, type, title, message, value, limit, severity: high ? 'high' : 'medium', icon: type === 'temperature' ? 'thermometer' : type === 'memory' ? 'memory' : type === 'disk' ? 'hard-drive' : 'cpu' });
    };
    const sensors = getSensorSummary(snap);
    sensors.all.forEach((tm) => {
      const kind = (tm.kind === 'cpu' || tm.kind === 'gpu' || tm.kind === 'disk') ? tm.kind : sensorKind(tm.name || tm.label);
      const limit = kind === 'cpu' ? Number(t.cpuTemp) : kind === 'gpu' ? Number(t.gpuTemp) : kind === 'disk' ? Number(t.diskTemp) : null;
      if (!limit) return;
      const val = Number(tm.value);
      if (val >= limit) {
        const displayName = tm.name || sensorDisplay(tm).name || tm.label;
        push(`temp:${kind}:${tm.label}`, 'temperature', `${displayName}: ${num(val, 0)} °C`, `Sıcaklık uyarı eşiği ${limit} °C aşıldı (${num(val, 1)} °C).`, val, limit, val >= limit + 6);
      }
    });
    const cpuP = Number((snap.cpu || {}).percent) || 0;
    if (cpuP >= Number(t.cpuLoad)) push('cpu:load', 'cpu', `İşlemci yükü %${num(cpuP, 0)}`, `CPU yük eşiği %${t.cpuLoad} aşıldı. Yoğun uygulamaları kapatmayı düşünebilirsin.`, cpuP, Number(t.cpuLoad), cpuP >= Number(t.cpuLoad) + 5);
    const mem = snap.memory || {};
    const memP = Number(mem.percent) || 0;
    if (memP >= Number(t.ram)) push('memory:ram', 'memory', `RAM kullanımı %${num(memP, 0)}`, `Bellek eşiği %${t.ram} aşıldı (${fmtBytes(mem.used)} / ${fmtBytes(mem.total)}).`, memP, Number(t.ram), memP >= Number(t.ram) + 4);
    (snap.disks || []).forEach((d) => {
      const pct = Number(d.percent) || 0;
      if (pct >= Number(t.diskFullness)) push(`disk:full:${d.device}`, 'disk', `${d.device} doluluğu %${num(pct, 0)}`, `${d.device} diski %${t.diskFullness} doluluk eşiğini aştı (${fmtBytes(d.free)} boş).`, pct, Number(t.diskFullness), pct >= Number(t.diskFullness) + 3);
    });
    const busy = snap.diskIo && snap.diskIo.busyPercent != null ? Number(snap.diskIo.busyPercent) : null;
    if (busy != null && busy >= Number(t.diskBusy)) push('disk:busy', 'disk', `Disk meşguliyeti %${num(busy, 0)}`, `Disk yük eşiği %${t.diskBusy} aşıldı. Arka plan işlemleri diski yoğun kullanıyor olabilir.`, busy, Number(t.diskBusy), busy >= Number(t.diskBusy) + 6);
    return alerts;
  }

  function handleAlerts(alerts, snap, notify) {
    State.alerts = alerts;
    updateAlertsUI();
    if (!notify) return;
    if (!alerts.length) { State.alertSignature = ''; return; }
    const idSig = alerts.map((a) => a.id).sort().join('|');
    if (idSig === State.alertSignature) return;
    State.alertSignature = idSig;
    const high = alerts.some((a) => a.severity === 'high');
    if (State.notificationsEnabled) {
      const now = Date.now();
      if (idSig !== State.lastNotifiedKey || now - State.lastNotifiedAt > 300000) {
        State.lastNotifiedKey = idSig;
        State.lastNotifiedAt = now;
        apiCall('send_notification', ['EFKPulse Uyarısı', alerts.slice(0, 2).map((a) => `${a.title} — ${a.message}`).join(' | '), high ? 'warning' : 'info']).catch(() => {});
      }
    }
    toast(`${alerts[0].title} — ${alerts[0].message}`, { type: high ? 'error' : 'warning', title: 'Eşik uyarısı', duration: 6500 });
  }

  function updateAlertsUI() {
    const alerts = State.alerts || [];
    const pill = document.getElementById('alert-pill');
    const count = document.getElementById('alert-count');
    if (pill) {
      pill.hidden = alerts.length === 0;
      pill.classList.toggle('high', alerts.some((a) => a.severity === 'high'));
      if (count) count.textContent = String(alerts.length);
    }
    const banner = document.getElementById('overview-alerts');
    if (banner) {
      if (!alerts.length) {
        banner.hidden = true;
        banner.innerHTML = '';
      } else {
        const high = alerts.some((a) => a.severity === 'high');
        banner.hidden = false;
        banner.className = `alert-banner ${high ? 'high' : 'medium'}`;
        banner.innerHTML = `<span class="alert-pill-icon">${icon('alert-triangle')}</span><div class="alert-text"><b>${alerts.length} eşik uyarısı${high ? ' · yüksek öncelik' : ''}</b><span>${alerts.slice(0, 2).map((a) => escapeHtml(a.title)).join(' · ')}${alerts.length > 2 ? ` · +${alerts.length - 2}` : ''}</span></div><button class="btn btn-sm" type="button" data-action="open-alerts">Uyarıları Gör</button>`;
      }
    }
  }

  function openAlertsModal() {
    const alerts = State.alerts || [];
    const t = State.thresholds || DEFAULT_THRESHOLDS;
    const list = alerts.length
      ? alerts.map((a) => `<div class="alert-modal-item ${a.severity}"><span class="alert-modal-ico">${icon(a.icon || 'alert-triangle')}</span><div><b>${escapeHtml(a.title)}</b><p>${escapeHtml(a.message)}</p></div><span class="tag">Eşik: ${num(a.limit, 0)}</span></div>`).join('')
      : `<div class="empty-state small"><span class="empty-icon">${icon('shield-check')}</span><b>Şu an aktif uyarı yok</b><p>Tüm izlenen değerler belirlediğin eşiklerin altında.</p></div>`;
    const root = Modal.open({
      title: 'Eşik Uyarıları', subtitle: 'Termal ve yük eşiklerine göre canlı değerlendirme', iconName: 'alert-triangle', iconTone: alerts.some((a) => a.severity === 'high') ? 'danger' : 'warn', size: 'wide',
      body: `<div class="alert-modal-list">${list}</div>
        <div class="threshold-summary">
          <span class="tag">${icon('cpu')} CPU ${t.cpuTemp}°C</span><span class="tag">${icon('gauge')} GPU ${t.gpuTemp}°C</span><span class="tag">${icon('hard-drive')} Disk ${t.diskTemp}°C</span><span class="tag">${icon('memory')} RAM %${t.ram}</span><span class="tag">${icon('hard-drive')} Doluluk %${t.diskFullness}</span><span class="tag">${icon('activity')} Disk yükü %${t.diskBusy}</span><span class="tag">${icon('cpu')} CPU yükü %${t.cpuLoad}</span>
        </div>
        <p class="hint">Sıcaklık sensörü bulunmayan bileşenler için sıcaklık uyarısı üretilmez; sensör verisi geldiğinde otomatik değerlendirilir. Masaüstü bildirimleri: <b>${State.notificationsEnabled ? 'açık' : 'kapalı'}</b>.</p>`,
      footer: `<button class="btn" type="button" data-modal-close>Kapat</button><button class="btn btn-primary" type="button" id="alerts-open-thresholds">${icon('settings')} Eşikleri Ayarlar</button>`
    });
    const btn = root.querySelector('#alerts-open-thresholds');
    if (btn) btn.addEventListener('click', () => {
      Modal.close(true);
      navigate('settings');
      setTimeout(() => { const el = document.getElementById('thresholds-card'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, 250);
    });
  }

  // =========================================================================== BAKIM / ÖNERİ / TEST / HIZLI KOMUTLAR
  async function loadMaintenance(force = false) {
    if (State.maintenanceBusy) return;
    State.maintenanceBusy = true;
    updateQuickMaintenanceUI();
    try {
      const res = await apiCall('get_maintenance_overview', [!!force]);
      State.maintenance = res;
      if (res.scan) State.scan = res.scan;
      updateNavBadges();
    } catch (err) {
      if (force) toast(err.message || 'Bakım özeti alınamadı.', { type: 'error' });
    } finally {
      State.maintenanceBusy = false;
      updateQuickMaintenanceUI();
      if (State.page === 'overview') updateOverview();
      if (State.page === 'processes') updateProcessBrowserCaches();
      if (State.page === 'cleaner' && State.cleanerBusy === null) renderCleanerPage();
    }
  }

  async function loadRecommendations(force = false, notifyError = false) {
    if (State.recommendationsLoading) return;
    State.recommendationsLoading = true;
    updateRecommendationsUI();
    try {
      const res = await apiCall('get_recommendations', [!!force]);
      State.recommendations = res.recommendations || [];
    } catch (err) {
      if (notifyError) toast(err.message || 'Öneriler alınamadı.', { type: 'error' });
    } finally {
      State.recommendationsLoading = false;
      updateRecommendationsUI();
    }
  }

  const REC_SEVERITY = {
    high: { label: 'Öncelikli', cls: 'badge-bad' },
    medium: { label: 'Öneri', cls: 'badge-warn' },
    low: { label: 'Hafif', cls: 'badge-accent' },
    info: { label: 'Bilgi', cls: 'badge-accent' }
  };

  function updateRecommendationsUI() {
    const box = document.getElementById('recommendations-list');
    if (!box) return;
    const recs = State.recommendations || [];
    if (State.recommendationsLoading && !recs.length) {
      setHtmlIfChanged(box, `<div class="empty-state small"><span class="spinner"></span><p>Akıllı öneriler hazırlanıyor…</p></div>`);
      return;
    }
    if (!recs.length) {
      setHtmlIfChanged(box, `<div class="empty-state"><span class="empty-icon">${icon('shield-check')}</span><b>Şu an önerilen işlem yok</b><p>Sistemin dengeli görünüyor. Yeni tarama ve testlerden sonra öneriler burada güncellenir.</p></div>`);
      return;
    }
    const html = recs.map((rec) => {
      const busy = State.recBusy.has(rec.id);
      const sev = REC_SEVERITY[rec.severity] || REC_SEVERITY.info;
      return `<div class="rec-item ${escapeHtml(rec.severity || 'info')}">
        <span class="rec-ico">${icon(rec.icon || 'zap')}</span>
        <div class="rec-main">
          <div class="rec-title-row"><b>${escapeHtml(rec.title || '')}</b><span class="badge ${sev.cls}">${sev.label}</span></div>
          <p>${escapeHtml(rec.description || '')}</p>
        </div>
        <button class="btn btn-sm ${rec.severity === 'high' ? 'btn-primary' : ''} rec-apply" type="button" data-rec="${escapeHtml(rec.id)}" ${(busy || State.fullTestBusy) ? 'disabled' : ''}>${busy ? '<span class="spinner"></span> Uygulanıyor…' : `${icon('zap')} ${escapeHtml(rec.actionLabel || 'Uygula')}`}</button>
      </div>`;
    }).join('');
    setHtmlIfChanged(box, html);
  }

  async function executeRecommendation(id, btn) {
    const rec = (State.recommendations || []).find((r) => r.id === id);
    if (!rec || State.recBusy.has(id)) return;
    const action = rec.action || {};
    State.recBusy.add(id);
    updateRecommendationsUI();
    try {
      if (action.kind === 'kill') {
        const pids = Array.isArray(action.pids) ? action.pids : [];
        const res = await apiCall('kill_process', [Number(action.pid), action.name || null, !!action.force, pids]);
        State.recBusy.delete(id);
        toast(res.message || `${action.label || 'Uygulama'} sonlandırıldı.`, { type: 'success', title: 'Görev sonlandırıldı', duration: 5200 });
        await loadProcesses(true, false);
        await pollSnapshot(false);
        await loadRecommendations(true, false);
        setTimeout(() => { loadProcesses(true, false); }, 700);
        return;
      }
      if (action.kind === 'clean') {
        const ids = Array.isArray(action.categoryIds) ? action.categoryIds : [];
        if (!ids.length) { toast('Temizlenecek kategori bulunamadı.', { type: 'warning' }); return; }
        const res = await apiCall('clean_files', [ids, null]);
        State.recBusy.delete(id);
        State.lastCleanResult = res;
        State.lastCleanDismissed = true;
        if (Array.isArray(res.history)) {
          State.testHistory = res.history;
          if (State.settings) State.settings.test_history = res.history;
        }
        updateHistoryUI();
        toast(`${fmtBytes(res.freed_bytes)} serbest bırakıldı · ${fmtNum(res.deleted_files)} dosya temizlendi.`, { type: 'success', title: rec.actionLabel || 'Temizlik tamamlandı', duration: 5200 });
        State.recommendationsLoading = false;
        await loadMaintenance(true);
        await loadRecommendations(true, false);
        await pollSnapshot(false);
        if (State.page === 'cleaner') renderCleanerPage();
        return;
      }
      if (action.kind === 'flush_dns') {
        const res = await apiCall('flush_dns', []);
        State.recBusy.delete(id);
        updateRecommendationsUI();
        if (res.needsAdmin || (!res.ok && /yönetici/i.test(String(res.message || '')))) {
          const msg = res.message || 'DNS önbelleğini temizlemek için yönetici yetkisi gerekiyor.';
          toast(msg, { type: 'warning', title: 'Yönetici izni gerekli', duration: 5000 });
          showAdminRequiredModal(msg, 'DNS için yönetici izni gerekiyor');
        } else {
          toast(res.message || (res.ok ? 'DNS önbelleği temizlendi.' : 'DNS önbelleği temizlenemedi.'), { type: res.ok ? 'success' : 'error', duration: 3600 });
          if (res.ok) loadRecommendations(true, false);
        }
        return;
      }
      if (action.kind === 'navigate') {
        State.recBusy.delete(id);
        navigate(action.page || 'cleaner');
        return;
      }
      State.recBusy.delete(id);
      toast('Bu öneri için işlem tanımlı değil.', { type: 'info' });
    } catch (err) {
      State.recBusy.delete(id);
      toast(err.message || 'Öneri uygulanamadı.', { type: 'error', title: 'İşlem başarısız', duration: 5500 });
    } finally {
      State.recBusy.delete(id);
      updateRecommendationsUI();
    }
  }

  function applyCleanSuccess(res, title = 'Temizlik tamamlandı') {
    State.lastCleanResult = res;
    State.lastCleanDismissed = false;
    if (Array.isArray(res.history)) {
      State.testHistory = res.history;
      if (State.settings) State.settings.test_history = res.history;
    }
    updateHistoryUI();
    toast(`${fmtBytes(res.freed_bytes)} serbest bırakıldı · ${fmtNum(res.deleted_files)} dosya temizlendi.`, { type: 'success', title, duration: 5200 });
    loadMaintenance(true).then(() => loadRecommendations(true, false)).catch(() => {});
  }

  async function quickCleanAll() {
    if (State.quickCleanBusy) return;
    const m = State.maintenance;
    const ids = (m && m.cleanableIds) || [];
    if (!ids.length) { toast('Temizlenecek önbellek veya geçici dosya bulunmuyor.', { type: 'info' }); return; }
    State.quickCleanBusy = true;
    updateQuickMaintenanceUI();
    try {
      const res = await apiCall('clean_files', [ids, null]);
      State.quickCleanBusy = false;
      applyCleanSuccess(res, 'Önbellek ve geçici dosyalar temizlendi');
    } catch (err) {
      State.quickCleanBusy = false;
      toast(err.message || 'Temizlik tamamlanamadı.', { type: 'error', title: 'Temizlik başarısız', duration: 5500 });
    } finally {
      State.quickCleanBusy = false;
      updateQuickMaintenanceUI();
    }
  }

  async function quickEmptyRecycle() {
    if (State.quickCleanBusy) return;
    const rb = State.maintenance && State.maintenance.recycleBin;
    if (!rb || !(rb.bytes > 0)) { toast('Geri Dönüşüm Kutusu zaten boş.', { type: 'info' }); return; }
    State.quickCleanBusy = true;
    updateQuickMaintenanceUI();
    try {
      const res = await apiCall('clean_files', [['recycle_bin'], null]);
      State.quickCleanBusy = false;
      applyCleanSuccess(res, 'Geri Dönüşüm Kutusu boşaltıldı');
    } catch (err) {
      State.quickCleanBusy = false;
      toast(err.message || 'Geri Dönüşüm Kutusu boşaltılamadı.', { type: 'error', duration: 5000 });
    } finally {
      State.quickCleanBusy = false;
      updateQuickMaintenanceUI();
    }
  }

  function showAdminRequiredModal(message, title = 'Yönetici izni gerekiyor') {
    Modal.open({
      title, subtitle: 'Bu işlem için UAC onayı gerekir', iconName: 'shield', iconTone: 'warn',
      body: `<p>${escapeHtml(message || 'Bu işlem için yönetici yetkisi gerekiyor.')}</p><p class="hint">EFKPulse'u yönetici olarak yeniden başlatıp bu komutu tekrar çalıştırabilirsin. Standart modda erişilemeyen sistem öğeleri güvenle atlanır.</p>`,
      footer: `<button class="btn" type="button" data-modal-close>Vazgeç</button><button class="btn btn-primary" type="button" data-action="elevate">${icon('shield')} Yönetici Olarak Yeniden Başlat</button>`
    });
  }

  async function quickFlushDns(btn) {
    if (btn) { if (btn.disabled) return; btn.disabled = true; if (!btn.dataset.label) btn.dataset.label = btn.innerHTML; btn.innerHTML = '<span class="spinner"></span>'; }
    try {
      const res = await apiCall('flush_dns', []);
      if (res.needsAdmin || (!res.ok && /yönetici/i.test(String(res.message || '')))) {
        const msg = res.message || 'DNS önbelleğini temizlemek için yönetici yetkisi gerekiyor.';
        toast(msg, { type: 'warning', title: 'Yönetici izni gerekli', duration: 5200 });
        showAdminRequiredModal(msg, 'DNS için yönetici izni gerekiyor');
      } else {
        toast(res.message || (res.ok ? 'DNS önbelleği temizlendi.' : 'DNS önbelleği temizlenemedi.'), { type: res.ok ? 'success' : 'error', title: 'DNS Yenile', duration: 4200 });
        if (res.ok) loadRecommendations(true, false);
      }
    } catch (err) {
      toast(err.message || 'DNS önbelleği temizlenemedi.', { type: 'error', title: 'DNS Yenile' });
    } finally {
      if (btn) { btn.disabled = false; if (btn.dataset.label) { btn.innerHTML = btn.dataset.label; delete btn.dataset.label; } }
    }
  }

  async function quickRenewNetwork(btn) {
    if (btn) { if (btn.disabled) return; btn.disabled = true; if (!btn.dataset.label) btn.dataset.label = btn.innerHTML; btn.innerHTML = '<span class="spinner"></span>'; }
    try {
      const res = await apiCall('renew_network', []);
      if (res.needsAdmin) {
        const msg = res.message || 'Ağ adaptörünü yenilemek için yönetici yetkisi gerekiyor.';
        toast(msg, { type: 'warning', title: 'Yönetici izni gerekli', duration: 5200 });
        showAdminRequiredModal(msg, 'Ağ adaptörü için yönetici izni gerekiyor');
      } else {
        toast(res.message || (res.ok ? 'Ağ adaptörü yenilendi.' : 'Ağ adaptörü yenilenemedi.'), { type: res.ok ? 'success' : 'error', title: 'Ağ Adaptörünü Yenile', duration: 5200 });
      }
    } catch (err) {
      toast(err.message || 'Ağ adaptörü yenilenemedi.', { type: 'error' });
    } finally {
      if (btn) { btn.disabled = false; if (btn.dataset.label) { btn.innerHTML = btn.dataset.label; delete btn.dataset.label; } }
    }
  }

  function updateRestartSelect() {
    const sel = document.getElementById('restart-app-select');
    const btn = document.getElementById('restart-app-btn');
    if (!sel) return;
    const prev = sel.value;
    const groups = (State.processes && State.processes.groups) || [];
    const candidates = groups.filter((g) => g.safety === 'safe' && g.leaderPid && g.processName).sort((a, b) => (b.memoryBytes || 0) - (a.memoryBytes || 0)).slice(0, 40);
    if (!candidates.length) {
      sel.innerHTML = `<option value="">Güvenli uygulama bulunamadı</option>`;
      sel.disabled = true;
      if (btn) btn.disabled = true;
      return;
    }
    sel.disabled = false;
    sel.innerHTML = candidates.map((g) => {
      const value = `${g.leaderPid}|${g.processName}`;
      return `<option value="${escapeHtml(value)}">${escapeHtml(g.name)} (${g.instanceCount} süreç · ${fmtBytes(g.memoryBytes)})</option>`;
    }).join('');
    if (candidates.some((g) => `${g.leaderPid}|${g.processName}` === prev)) sel.value = prev;
    if (btn) btn.disabled = false;
  }

  async function quickRestartApp() {
    const sel = document.getElementById('restart-app-select');
    const btn = document.getElementById('restart-app-btn');
    if (!sel || !sel.value) { toast('Yeniden başlatmak için güvenli bir uygulama seç.', { type: 'info' }); return; }
    const [pidStr, ...nameParts] = sel.value.split('|');
    const expected = nameParts.join('|');
    const group = ((State.processes && State.processes.groups) || []).find((g) => g.leaderPid === Number(pidStr) && g.processName === expected);
    if (!group) { toast('Seçilen uygulama artık çalışmıyor.', { type: 'warning' }); updateRestartSelect(); return; }
    if (btn) { btn.disabled = true; if (!btn.dataset.label) btn.dataset.label = btn.innerHTML; btn.innerHTML = '<span class="spinner"></span> Yeniden başlatılıyor…'; }
    try {
      const res = await apiCall('restart_process', [group.leaderPid, group.processName]);
      toast(res.message || `'${group.name}' yeniden başlatıldı.`, { type: 'success', title: 'Uygulama yeniden başlatıldı', duration: 5000 });
      setTimeout(() => loadProcesses(true, false), 900);
    } catch (err) {
      const payload = err.result || {};
      if (payload.requiresAdmin) {
        toast(err.message || 'Bu uygulamayı yeniden başlatmak için yönetici yetkisi gerekiyor.', { type: 'warning', title: 'Yetki gerekli', duration: 5200 });
      } else {
        toast(err.message || 'Uygulama yeniden başlatılamadı.', { type: 'error', title: 'Yeniden başlatma başarısız', duration: 5000 });
      }
    } finally {
      if (btn) { btn.disabled = false; if (btn.dataset.label) { btn.innerHTML = btn.dataset.label; delete btn.dataset.label; } }
    }
  }

  async function handleQuickCommand(cmd, btn) {
    if (cmd === 'dns') { await quickFlushDns(btn); return; }
    if (cmd === 'renew') { await quickRenewNetwork(btn); return; }
    if (cmd === 'logs') {
      if (btn) btn.disabled = true;
      try {
        const res = await apiCall('open_logs_folder', []);
        toast(res.path ? `Klasör açıldı: ${res.path}` : 'Log ve çıktı klasörü açıldı.', { type: 'success', title: 'Log Klasörü', duration: 3800 });
      } catch (err) {
        toast(err.message || 'Log klasörü açılamadı.', { type: 'error', title: 'Klasör açılamadı' });
      } finally { if (btn) btn.disabled = false; }
    }
  }

  async function runFullTest() {
    if (State.fullTestBusy) return;
    State.fullTestBusy = true;
    updateQuickMaintenanceUI();
    updateRecommendationsUI();
    try {
      const res = await apiCall('run_full_test', []);
      State.snapshot = res.snapshot || State.snapshot;
      if (res.processes) {
        State.processes = res.processes;
        State.icons = res.processes.icons || State.icons || {};
        updateNavBadges();
      }
      if (res.hardware) State.hardware = res.hardware;
      if (res.scan) State.scan = res.scan;
      if (res.maintenance) State.maintenance = res.maintenance;
      if (Array.isArray(res.recommendations)) State.recommendations = res.recommendations;
      if (Array.isArray(res.history)) {
        State.testHistory = res.history;
        if (State.settings) State.settings.test_history = res.history;
      }
      State.lastSnapshotAt = Date.now();
      State.online = true;
      updateLiveStatus();
      updateSidebarLive(State.snapshot);
      handleAlerts(evaluateAlerts(State.snapshot), State.snapshot, false);
      updateOverview();
      updateQuickMaintenanceUI();
      updateRecommendationsUI();
      updateHistoryUI();
      updateRestartSelect();
      if (State.page === 'performance') updatePerformance();
      if (State.page === 'hardware') renderHardwarePage();
      if (State.page === 'cleaner') renderCleanerPage();
      if (State.page === 'processes') renderProcessesTable();
      toast(`Tüm sensörler, diskler, önbellekler ve süreçler yeniden test edildi (${((res.durationMs || 0) / 1000).toFixed(1)} sn).`, { type: 'success', title: 'Sistem testi tamamlandı', duration: 4600 });
    } catch (err) {
      toast(err.message || 'Sistem testi tamamlanamadı.', { type: 'error', title: 'Test başarısız', duration: 5500 });
    } finally {
      State.fullTestBusy = false;
      updateQuickMaintenanceUI();
      updateRecommendationsUI();
    }
  }

  async function checkBrandingUpdate() {
    if (!State.ready || State._brandingChecking) return;
    State._brandingChecking = true;
    try {
      const res = await apiCall('refresh_branding', []);
      const next = res.branding || null;
      if (!next) return;
      const prev = State.branding || {};
      if (next.sourceFile !== prev.sourceFile || !!next.isCustom !== !!prev.isCustom) {
        State.branding = next;
        applyBranding();
        if (State.page === 'settings') renderSettingsPage();
        toast(next.isCustom ? 'Yeni marka logosu otomatik algılandı ve arayüze uygulandı.' : 'Marka logosu varsayılan EFKSoft logosuna döndü.', { type: 'info', title: 'Logo güncellendi', duration: 4200 });
      }
    } catch (err) { /* sessiz */ }
    finally { State._brandingChecking = false; }
  }

  function updateHistoryUI() {
    const box = document.getElementById('history-list');
    if (!box) return;
    const hist = State.testHistory || [];
    if (!hist.length) {
      setHtmlIfChanged(box, `<div class="empty-state small"><span class="empty-icon">${icon('clock')}</span><b>Henüz test kaydı yok</b><p>“Her Şeyi Yeniden Test Et” veya bir temizlik çalıştırdığında önce/sonra karşılaştırması burada birikir.</p></div>`);
      return;
    }
    const html = hist.slice(0, 8).map((h, idx) => {
      const isClean = h.kind === 'clean';
      const when = h.ts ? new Date(h.ts) : new Date();
      let deltaHtml = '';
      if (isClean) {
        const rd = Number(h.ramDelta) || 0;
        const dd = Number(h.diskDelta) || 0;
        const ramTxt = rd < 0 ? `RAM ${fmtBytes(Math.abs(rd))} azaldı` : rd > 0 ? `RAM ${fmtBytes(rd)} arttı` : 'RAM değişmedi';
        const diskTxt = dd > 0 ? `Disk ${fmtBytes(dd)} açıldı` : dd < 0 ? `Disk ${fmtBytes(Math.abs(dd))} azaldı` : 'Disk değişmedi';
        deltaHtml = `<div class="hist-deltas"><span class="hist-delta ${rd <= 0 ? 'good' : 'warn'}">${ramTxt}</span><span class="hist-delta ${dd >= 0 ? 'good' : 'warn'}">${diskTxt}</span></div>`;
      } else {
        const prev = hist[idx + 1];
        if (prev && prev.ramUsed) {
          const dr = (Number(h.ramUsed) || 0) - (Number(prev.ramUsed) || 0);
          const dd = (Number(h.diskFree) || 0) - (Number(prev.diskFree) || 0);
          deltaHtml = `<div class="hist-deltas"><span class="hist-delta ${dr <= 0 ? 'good' : 'warn'}">RAM ${dr <= 0 ? '-' : '+'}${fmtBytes(Math.abs(dr))}</span><span class="hist-delta ${dd >= 0 ? 'good' : 'warn'}">Disk ${dd >= 0 ? '+' : '-'}${fmtBytes(Math.abs(dd))}</span></div>`;
        }
      }
      const metrics = [
        `CPU %${num(h.cpuPercent, 0)}`,
        `RAM ${fmtBytes(h.ramUsed || 0)} (%${num(h.ramPercent, 0)})`,
        h.maxTemp != null ? `${num(h.maxTemp, 0)} °C` : null,
        `Disk boş ${fmtBytes(h.diskFree || 0)}`,
        isClean ? `${fmtBytes(h.freedBytes || 0)} temizlendi` : null
      ].filter(Boolean).map((m) => `<span>${escapeHtml(m)}</span>`).join('');
      return `<div class="history-item ${isClean ? 'clean' : 'test'}">
        <div class="history-top">
          <span class="history-kind ${isClean ? 'clean' : 'test'}">${icon(isClean ? 'sparkles' : 'refresh')} ${isClean ? 'Temizlik' : 'Test'}</span>
          <b>${fmtTime(when.getTime())}</b><small>${fmtDate(when.getTime())}</small>
        </div>
        <div class="history-title">${escapeHtml(h.label || (isClean ? 'Temizlik' : 'Her Şeyi Yeniden Test Et'))}</div>
        <div class="history-metrics">${metrics}</div>
        ${deltaHtml}
      </div>`;
    }).join('');
    setHtmlIfChanged(box, html);
  }

  // =========================================================================== GEZİNME & BOOT
  async function navigate(page) {
    if (!PAGE_META[page] || !State.ready) return;
    State.page = page;
    $$('.nav-item[data-page]').forEach((btn) => btn.classList.toggle('active', btn.dataset.page === page));
    $$('[data-page-panel]').forEach((sec) => sec.classList.toggle('active', sec.id === `page-${page}`));
    setText('page-title', PAGE_META[page].title);
    setText('page-subtitle', PAGE_META[page].subtitle);
    const scroller = document.getElementById('page-scroll');
    if (scroller) scroller.scrollTop = 0;
    if (page === 'overview') {
      buildOverviewShell();
      updateOverview();
      updateAlertsUI();
      updateQuickMaintenanceUI();
      updateRecommendationsUI();
      updateHistoryUI();
      updateRestartSelect();
      if (!State.maintenance) loadMaintenance(false);
      if (!State.recommendations.length && !State.recommendationsLoading) loadRecommendations(false, false);
    } else if (page === 'performance') {
      buildPerformanceShell();
      updatePerformance();
      requestAnimationFrame(() => { if (State.page === 'performance') { updatePerformance(); } });
    } else if (page === 'processes') {
      ensureProcessesShell();
      renderProcessesTable();
      updateProcessBrowserCaches();
      loadProcesses(true, false);
      if (!State.maintenance) loadMaintenance(false);
    } else if (page === 'tabs') {
      if (window.EFK.tabControl) window.EFK.tabControl.open();
    } else if (page === 'benchmark') {
      if (window.EFK.benchmarkPage) window.EFK.benchmarkPage.open();
      else toast('Benchmark arayüzü yüklenemedi.', { type: 'error' });
    } else if (page === 'cleaner') {
      renderCleanerPage();
    } else if (page === 'startup') {
      renderStartupPage();
      if (!State.startup && !State.startupLoading) loadStartup(false);
      else if (State.startup) loadStartup(true);
    } else if (page === 'hardware') {
      if (State.hardware) renderHardwarePage();
      else { renderHardwarePage(); loadHardware(false); }
    } else if (page === 'ag-speedtest') {
      if (window.EFK.speedtestPage) window.EFK.speedtestPage.open();
      else toast('Speedtest arayüzü yüklenemedi.', { type: 'error' });
    } else if (page === 'settings') {
      renderSettingsPage();
    }
    requestAnimationFrame(() => { if (State.page === page) redrawActiveCharts(); });
  }

  function setBootStatus(text) {
    const el = document.getElementById('boot-status');
    if (el) el.textContent = text;
  }

  function setBootStep(step, text) {
    setBootStatus(text || '');
    const widths = [26, 58, 86];
    const bar = document.querySelector('#boot-bar span');
    if (bar) bar.style.width = `${widths[step] || 12}%`;
    $$('.boot-stage').forEach((el, i) => {
      el.classList.toggle('active', i === step);
      el.classList.toggle('done', i < step);
    });
  }

  async function finishBoot() {
    const bar = document.querySelector('#boot-bar span');
    if (bar) bar.style.width = '100%';
    $$('.boot-stage').forEach((el) => { el.classList.remove('active'); el.classList.add('done'); });
    setBootStatus('Hazır · İyi kullanımlar');
    await wait(300);
    State.ready = true;
    const app = document.getElementById('app');
    if (app) { app.classList.add('ready'); app.setAttribute('aria-hidden', 'false'); }
    const boot = document.getElementById('boot-screen');
    if (boot) {
      boot.classList.add('done');
      setTimeout(() => { if (boot && boot.parentNode) boot.style.display = 'none'; }, 800);
    }
  }

  function showBootError(error) {
    const msg = String(error && error.message ? error.message : error || 'Bilinmeyen hata');
    const progress = document.getElementById('boot-progress');
    const stages = document.getElementById('boot-stages');
    const box = document.getElementById('boot-error');
    const text = document.getElementById('boot-error-text');
    if (progress) progress.hidden = true;
    if (stages) stages.hidden = true;
    if (text) text.textContent = /köprüsü bulunamadı/i.test(msg)
      ? 'EFKPulse arka ucuna ulaşılamadı. Uygulamayı proje klasöründeki baslat.bat dosyasıyla başlatın; arayüzü doğrudan tarayıcıda açmayın.'
      : msg;
    if (box) box.hidden = false;
  }

  function bindStaticEvents() {
    $$('.nav-item[data-page]').forEach((btn) => btn.addEventListener('click', () => navigate(btn.dataset.page)));
    const brandHome = document.getElementById('brand-home');
    if (brandHome) brandHome.addEventListener('click', () => navigate('overview'));
    const corner = document.getElementById('corner-badge');
    if (corner) corner.addEventListener('click', () => navigate('settings'));
    const themeBtn = document.getElementById('theme-btn');
    if (themeBtn) themeBtn.addEventListener('click', toggleDayNight);
    const overlayBtn = document.getElementById('overlay-toggle-btn');
    if (overlayBtn) overlayBtn.addEventListener('click', toggleOverlayFromTopbar);
    window.addEventListener('focus', () => {
      if (State.ready && State.overlay && !State.overlay.busy) refreshOverlayState();
    });
    const paletteBtn = document.getElementById('palette-btn');
    if (paletteBtn) paletteBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const menu = document.getElementById('palette-menu');
      if (menu) menu.classList.toggle('show');
    });
    renderPaletteMenu();
    const alertPill = document.getElementById('alert-pill');
    if (alertPill) alertPill.addEventListener('click', openAlertsModal);
    const refreshBtn = document.getElementById('refresh-btn');
    if (refreshBtn) refreshBtn.addEventListener('click', manualRefresh);

    document.addEventListener('click', (ev) => {
      const menu = document.getElementById('palette-menu');
      if (menu && menu.classList.contains('show') && !ev.target.closest('#palette-menu') && !ev.target.closest('#palette-btn')) menu.classList.remove('show');
      const navEl = ev.target.closest('[data-nav]');
      if (navEl) { navigate(navEl.dataset.nav); return; }
      const openAlerts = ev.target.closest('[data-action="open-alerts"]');
      if (openAlerts) { openAlertsModal(); return; }
      const actEl = ev.target.closest('[data-action="elevate"]');
      if (actEl) elevateApp();
    });
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { const menu = document.getElementById('palette-menu'); if (menu) menu.classList.remove('show'); } });

    const onResize = window.EFK.debounce(() => redrawActiveCharts(), 120);
    window.addEventListener('resize', onResize);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && State.ready) {
        pollSnapshot(false);
        if (State.overlay && !State.overlay.busy) refreshOverlayState();
      }
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'F5' || ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'r')) {
        ev.preventDefault();
        if (State.ready) manualRefresh();
      }
    });
  }

  async function init() {
    const bootStarted = performance.now();
    applyTheme(State.theme, { persist: false });
    hydrateIcons();
    tickClock();
    bindStaticEvents();
    try {
      setBootStep(0, 'EFKPulse arka ucuna bağlanıyor…');
      await window.EFK.Bridge.init();
      setBootStep(1, 'Bu bilgisayarın sistem bilgileri okunuyor…');
      const boot = await apiCall('get_bootstrap', []);
      State.app = boot.app || {};
      State.branding = boot.branding || null;
      State.admin = !!boot.admin;
      State.frozen = !!boot.frozen;
      State.paths = boot.paths || {};
      State.categories = boot.cleanerCategories || [];
      State.platform = Object.assign({}, boot.platform || {}, { python: (boot.platform && boot.platform.python) || '' });
      if (boot.settings) applySettings(boot.settings);
      else applyTheme(State.theme, { persist: false });
      renderPaletteMenu();
      if (State.app.title) document.title = State.app.title;
      applyBranding();
      applyAdminState();
      updateNavBadges();
      updateOverlayButton();
      setBootStep(2, 'Canlı sistem verileri hazırlanıyor…');
      buildOverviewShell();
      // Açılış ASLA ağır bakım/öneri/tarama işlerini beklemez; ilk veriler en fazla 2,5 sn beklenir.
      await Promise.all([
        Promise.race([pollSnapshot(true), wait(2500)]),
        Promise.race([loadProcesses(true, false), wait(2500)])
      ]);
      updateOverview();
      updateAlertsUI();
      updateQuickMaintenanceUI();
      updateRecommendationsUI();
      updateHistoryUI();
      updateRestartSelect();
      // Kurumsal açılış ekranının göz kaybolmadan görünmesi için en az ~1,1 sn
      const remaining = 1150 - (performance.now() - bootStarted);
      if (remaining > 0) await wait(remaining);
      await finishBoot();
      scheduleTimers();
      // Ağır işler (bakım taraması, öneriler, overlay, başlangıç, sekmeler) arka planda;
      // ana arayüz bunları beklemeden anında açılır.
      setTimeout(() => { try { refreshOverlayState(); } catch (e) { /* yoksay */ } }, 500);
      setTimeout(() => { loadMaintenance(false); }, 150);
      setTimeout(() => { loadRecommendations(false, false); }, 350);
      setTimeout(() => loadStartup(true), 900);
      setTimeout(() => { try { if (window.EFK.tabControl) window.EFK.tabControl.prefetch(); } catch (e) { /* yoksay */ } }, 1800);
    } catch (err) {
      console.error('EFKPulse başlatma hatası:', err);
      showBootError(err);
    }
  }

  // Hata ayıklama / otomasyon için salt okunur durum referansı
  window.EFK.State = State;
  window.EFK.app = {
    navigate, pollSnapshot, loadProcesses, loadRecommendations, loadMaintenance, runFullTest,
    quickCleanAll, quickEmptyRecycle, quickFlushDns, quickRenewNetwork, toggleDayNight, selectTheme,
    procAvatarHtml, openGroupModal, openGroupKillModal, updateNavBadges,
    refreshOverlayState, setOverlayOptions, toggleOverlayFromTopbar
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
