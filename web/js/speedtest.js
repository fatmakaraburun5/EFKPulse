/* EFKPulse — Ağ / Speedtest sayfası
   Anlık trafik ve arka planda çalışan indirme / yükleme / ping ölçümünü gösterir.
   Tüm API çağrıları try/catch içindedir; hata durumunda kart çökmez, anlaşılır
   bir durum mesajı gösterilir. */
(function () {
  'use strict';

  const EFK = window.EFK || {};
  const {
    icon, escapeHtml, apiCall, toast, fmtTime, relativeTime
  } = EFK;

  const POLL_MS = 1200;
  const nf1 = new Intl.NumberFormat('tr-TR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const nf0 = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 0 });

  const S = {
    built: false,
    active: false,
    loading: false,
    starting: false,
    status: 'idle',
    message: 'Henüz ölçüm yapılmadı.',
    error: '',
    live: null,
    result: null,
    history: [],
    pollTimer: null,
    lastErrorToast: ''
  };

  function byId(id) { return document.getElementById(id); }
  function pageEl() { return byId('page-ag-speedtest'); }

  function num(value) {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  function fmtRate(value, unit) {
    const n = num(value);
    if (n === null) return '—';
    return `${nf1.format(n)}${unit ? ' ' + unit : ''}`;
  }

  function fmtPing(value) {
    const n = num(value);
    if (n === null) return '—';
    return `${nf0.format(n)} ms`;
  }

  function setText(id, value) {
    const el = byId(id);
    if (el && el.textContent !== String(value)) el.textContent = String(value);
  }

  function setClass(id, className) {
    const el = byId(id);
    if (el && el.className !== className) el.className = className;
  }

  function metricCard(key, label, iconName, unit, foot) {
    return `<div class="card st-metric ${key}">
      <div class="st-metric-icon">${icon(iconName)}</div>
      <div class="st-metric-label">${escapeHtml(label)}</div>
      <div class="st-metric-value" id="st-metric-${key}">—</div>
      <div class="st-metric-unit">${escapeHtml(unit)}</div>
      <div class="st-metric-foot">${escapeHtml(foot)}</div>
    </div>`;
  }

  function ensureBuilt() {
    const page = pageEl();
    if (!page) return false;
    if (S.built) return true;
    page.innerHTML = `
      <div class="st-hero card">
        <div>
          <span class="st-free-badge">FREE</span>
          <h2 class="card-title">${icon('wifi')} Ağ / Speedtest</h2>
          <p class="card-sub">Bağlantını saniyeler içinde ölç — indirme, yükleme ve ping.</p>
        </div>
      </div>

      <div class="st-grid">
        ${metricCard('down', 'İndirme', 'download', 'Mbps', 'Son hız ölçümü')}
        ${metricCard('up', 'Yükleme', 'upload', 'Mbps', 'Son hız ölçümü')}
        ${metricCard('ping', 'Ping', 'activity', 'ms', 'Son hız ölçümü')}
      </div>

      <div class="st-live card">
        <div class="card-head">
          <div>
            <h3 class="card-title">${icon('gauge')} Anlık Bağlantı</h3>
            <p class="card-sub">Ağ arayüzü üzerinden canlı trafik okuması.</p>
          </div>
          <span class="st-dot" id="st-live-dot"></span>
        </div>
        <div class="st-live-stats">
          <div class="st-live-stat"><span>Şu an indirme</span><b id="st-live-down">—</b></div>
          <div class="st-live-stat"><span>Şu an yükleme</span><b id="st-live-up">—</b></div>
          <div class="st-live-stat"><span>Gecikme</span><b id="st-live-ping">—</b></div>
        </div>
        <div class="st-live-meta" id="st-live-meta">Bağlantı bilgisi alınamadı.</div>
      </div>

      <div class="st-connection card">
        <div class="card-head">
          <div>
            <h3 class="card-title">${icon('globe')} Çıkış Bağlantısı</h3>
            <p class="card-sub">İnternet sağlayıcın ve dış IP adresin.</p>
          </div>
          <button class="st-ip-refresh" type="button" id="st-ip-refresh-btn" title="Çıkış bilgilerini yenile">${icon('refresh')} Yenile</button>
        </div>
        <div class="st-info-row">
          <span class="st-info-label">Sağlayıcı</span>
          <span class="st-info-value"><span class="st-isp-badge" id="st-isp">Alınıyor…</span><small id="st-isp-raw"></small></span>
        </div>
        <div class="st-info-row">
          <span class="st-info-label">Çıkış IP</span>
          <strong class="st-info-value mono" id="st-public-ip">Alınıyor…</strong>
        </div>
        <div class="st-info-row">
          <span class="st-info-label">Konum / ASN</span>
          <span class="st-info-value" id="st-ip-location">—</span>
        </div>
        <div class="st-info-foot" id="st-ip-status">Çıkış bilgileri alınıyor…</div>
      </div>

      <div class="st-actions card">
        <div class="card-head">
          <div>
            <h3 class="card-title">${icon('zap')} Hız Ölçümü</h3>
            <p class="card-sub">Gerçek indirme, yükleme ve gecikme değerlerini ölçer.</p>
          </div>
          <span class="st-pill idle" id="st-status-pill">Hazır</span>
        </div>
        <div class="st-action-row">
          <button class="btn primary" type="button" id="st-start-btn" data-action="start">${icon('play')} Speedtest'i Başlat</button>
          <span class="st-hint">Ölçüm arka planda çalışır; sayfadan ayrılsan bile sonuçlanır.</span>
        </div>
      </div>

      <div class="st-result card">
        <div class="card-head">
          <div>
            <h3 class="card-title">${icon('chart')} Ölçüm Sonucu</h3>
            <p class="card-sub" id="st-result-summary">Henüz ölçüm yapılmadı.</p>
          </div>
        </div>
        <div class="st-result-grid" id="st-result-grid">
          <div><span class="st-result-label">İndirme</span><strong id="st-res-download">—</strong></div>
          <div><span class="st-result-label">Yükleme</span><strong id="st-res-upload">—</strong></div>
          <div><span class="st-result-label">Ping</span><strong id="st-res-ping">—</strong></div>
        </div>
        <div class="st-result-detail" id="st-result-detail">Ölçüm yapıldığında detaylar burada görünür.</div>
      </div>

      <div class="st-history card">
        <div class="card-head">
          <div>
            <h3 class="card-title">${icon('clock')} Son Ölçümler</h3>
            <p class="card-sub">Kaydedilen son speedtest sonuçları.</p>
          </div>
        </div>
        <div class="st-history-empty" id="st-history-empty">Henüz kaydedilmiş ölçüm yok.</div>
        <div class="st-history-list" id="st-history-list"></div>
      </div>

      <p class="st-note">Ölçümler public test sunucuları üzerinden yapılır; sonuçlar bağlantı kalitesine göre değişebilir.</p>
    `;
    S.built = true;
    bindPageEvents();
    return true;
  }

  function bindPageEvents() {
    const page = pageEl();
    if (!page || page.dataset.bound === '1') return;
    page.dataset.bound = '1';
    page.addEventListener('click', (ev) => {
      const startBtn = ev.target.closest('#st-start-btn');
      if (startBtn) {
        ev.preventDefault();
        startTest();
        return;
      }
      const ipBtn = ev.target.closest('#st-ip-refresh-btn');
      if (ipBtn) {
        ev.preventDefault();
        refreshIp();
      }
    });
  }

  function statusInfo(status) {
    switch (String(status || '').toLowerCase()) {
      case 'running': return { label: 'Ölçülüyor…', cls: 'st-pill running', dot: 'warn' };
      case 'ok': return { label: 'Tamamlandı', cls: 'st-pill ok', dot: 'ok' };
      case 'error': return { label: 'Başarısız', cls: 'st-pill bad', dot: 'bad' };
      default: return { label: 'Hazır', cls: 'st-pill idle', dot: 'idle' };
    }
  }

  function render() {
    if (!S.built) return;
    const live = S.live || {};
    const result = S.result && typeof S.result === 'object' ? S.result : {};
    const down = num(live.downloadMbps);
    const up = num(live.uploadMbps);
    const livePing = num(live.pingMs);
    const measuredDown = num(result.downloadMbps);
    const measuredUp = num(result.uploadMbps);
    const measuredPing = num(result.pingMs);

    // Üst kartlar son hız ölçümünü gösterir; ölçüm yoksa anlık trafiğe düşer.
    setText('st-metric-down', (measuredDown ?? down) === null ? '—' : nf1.format(measuredDown ?? down));
    setText('st-metric-up', (measuredUp ?? up) === null ? '—' : nf1.format(measuredUp ?? up));
    setText('st-metric-ping', (measuredPing ?? livePing) === null ? '—' : nf0.format(measuredPing ?? livePing));

    // "Anlık Bağlantı" kartı: şu anki trafik ve gecikme.
    setText('st-live-down', fmtRate(down, 'Mbps'));
    setText('st-live-up', fmtRate(up, 'Mbps'));
    setText('st-live-ping', fmtPing(livePing));

    const iface = String(live.interface || '');
    const localIp = String(live.localIp || '');
    let meta = 'Bağlantı bilgisi alınamadı.';
    if (iface || localIp) meta = [iface ? `Arayüz: ${iface}` : '', localIp ? `Yerel IP: ${localIp}` : ''].filter(Boolean).join(' · ');
    setText('st-live-meta', meta);

    const online = down !== null || up !== null || livePing !== null;
    const info = statusInfo(S.status);
    setText('st-status-pill', info.label);
    setClass('st-status-pill', info.cls);
    setClass('st-live-dot', `st-dot ${online ? 'ok' : info.dot}`);

    // Çıkış bağlantısı: dış IP ve internet sağlayıcısı.
    const ipStatus = String(live.ipStatus || 'loading');
    const isp = String(live.isp || 'Bilinmiyor');
    setText('st-isp', ipStatus === 'loading' ? 'Alınıyor…' : isp);
    const ispRaw = String(live.ispRaw || '');
    setText('st-isp-raw', ispRaw && ispRaw.toLowerCase() !== isp.toLowerCase() ? ispRaw : '');
    setText('st-public-ip', live.publicIp || (ipStatus === 'error' ? 'Alınamadı' : 'Alınıyor…'));
    let location = [live.city, live.country].filter(Boolean).join(', ');
    if (live.asn) location += (location ? ' · ' : '') + 'AS' + live.asn;
    setText('st-ip-location', location || '—');
    const ipStatusText = ipStatus === 'ok'
      ? 'Çıkış bilgileri güncel.'
      : ipStatus === 'error'
        ? 'Çıkış bilgisi alınamadı; “Yenile” ile tekrar dene.'
        : 'Çıkış bilgileri alınıyor…';
    setText('st-ip-status', ipStatusText);

    setText('st-result-summary', S.message || 'Henüz ölçüm yapılmadı.');
    setText('st-res-download', fmtRate(result.downloadMbps, 'Mbps'));
    setText('st-res-upload', fmtRate(result.uploadMbps, 'Mbps'));
    setText('st-res-ping', fmtPing(result.pingMs));

    let detail = 'Ölçüm yapıldığında detaylar burada görünür.';
    const measured = num(result.measuredAt);
    if (measured && measured > 0) {
      detail = `Ölçüm zamanı: ${fmtTime(measured)}`;
      const servers = result.servers || {};
      const host = String(servers.download || '').replace(/^https?:\/\//, '').split('/')[0];
      if (host) detail += ` · Sunucu: ${host}`;
      if (result.lossPercent !== null && result.lossPercent !== undefined) detail += ` · Paket kaybı: %${nf1.format(num(result.lossPercent) || 0)}`;
    }
    if (S.error && S.status === 'error') detail = S.error;
    setText('st-result-detail', detail);

    renderHistory();
  }

  function renderHistory() {
    const empty = byId('st-history-empty');
    const list = byId('st-history-list');
    if (!empty || !list) return;
    const items = Array.isArray(S.history) ? S.history : [];
    empty.style.display = items.length ? 'none' : '';
    if (!items.length) {
      if (list.innerHTML) list.innerHTML = '';
      return;
    }
    const html = items.slice(0, 8).map((item) => {
      const entry = item && typeof item === 'object' ? item : {};
      const result = entry.result || {};
      const ts = num(result.measuredAt);
      const time = ts && ts > 0 ? `${fmtTime(ts)} · ${relativeTime(ts)}` : '—';
      const summary = String(entry.message || 'Ölçüm').slice(0, 160);
      const tone = entry.status === 'error' ? 'bad' : 'ok';
      return `<div class="st-history-item"><span class="st-history-time">${escapeHtml(time)}</span><span class="st-history-summary ${tone}">${escapeHtml(summary)}</span></div>`;
    }).join('');
    if (list.innerHTML !== html) list.innerHTML = html;
  }

  function warnOnce(message) {
    if (!message || S.lastErrorToast === message) return;
    S.lastErrorToast = message;
    toast(message, { type: 'error', title: 'Ağ / Speedtest' });
  }

  async function fetchAll() {
    S.loading = true;
    try {
      const [statusResult, speedResult] = await Promise.allSettled([
        apiCall('get_network_status'),
        apiCall('get_speedtest_result')
      ]);
      if (statusResult.status === 'fulfilled' && statusResult.value) {
        S.live = statusResult.value;
      } else {
        const reason = statusResult.status === 'rejected' ? statusResult.reason : null;
        warnOnce(reason && reason.message ? reason.message : 'Anlık ağ durumu okunamadı.');
      }
      if (speedResult.status === 'fulfilled' && speedResult.value) {
        const value = speedResult.value;
        S.status = String(value.status || 'idle');
        S.message = String(value.message || '');
        S.error = String(value.error || '');
        S.result = value.result || null;
        S.history = Array.isArray(value.history) ? value.history : [];
      } else {
        const reason = speedResult.status === 'rejected' ? speedResult.reason : null;
        S.status = 'error';
        S.message = reason && reason.message ? reason.message : 'Speedtest durumu okunamadı.';
        warnOnce(S.message);
      }
      render();
    } catch (err) {
      S.status = 'error';
      S.message = err && err.message ? err.message : 'Ağ bilgileri alınamadı.';
      S.error = S.message;
      render();
    } finally {
      S.loading = false;
      syncPolling();
    }
  }

  async function startTest() {
    if (S.status === 'running' || S.starting) {
      toast('Ölçüm zaten devam ediyor.', { type: 'info' });
      return;
    }
    S.starting = true;
    try {
      const res = await apiCall('start_speedtest');
      S.status = 'running';
      S.message = String(res && res.message ? res.message : 'Ölçüm başlatıldı.');
      S.error = '';
      S.result = null;
      render();
      toast('Speedtest başlatıldı.', { type: 'success' });
      syncPolling();
      await fetchAll();
    } catch (err) {
      S.status = 'error';
      S.message = err && err.message ? err.message : 'Speedtest başlatılamadı.';
      S.error = S.message;
      render();
      warnOnce(S.message);
    } finally {
      S.starting = false;
    }
  }

  async function refreshIp() {
    try {
      const info = await apiCall('refresh_public_ip_info');
      if (S.live && typeof S.live === 'object') {
        Object.assign(S.live, {
          publicIp: info.ip || '',
          isp: info.isp || 'Bilinmiyor',
          ispRaw: info.ispRaw || '',
          asn: info.asn || '',
          city: info.city || '',
          country: info.country || '',
          ipStatus: info.ok ? 'ok' : 'error',
          ipError: info.error || ''
        });
      }
      render();
      toast(info.ok ? 'Çıkış bilgileri güncellendi.' : 'Çıkış bilgisi alınamadı.', { type: info.ok ? 'success' : 'error' });
    } catch (err) {
      const message = err && err.message ? err.message : 'Çıkış bilgileri yenilenemedi.';
      if (S.live) S.live.ipStatus = 'error';
      render();
      warnOnce(message);
    }
  }

  function clearPolling() {
    if (S.pollTimer !== null) {
      clearInterval(S.pollTimer);
      S.pollTimer = null;
    }
  }

  function syncPolling() {
    const shouldPoll = S.active || S.status === 'running';
    if (shouldPoll && S.pollTimer === null) {
      S.pollTimer = setInterval(() => {
        if (S.loading) return;
        fetchAll().catch(() => {});
      }, POLL_MS);
    } else if (!shouldPoll) {
      clearPolling();
    }
  }

  async function open() {
    S.active = true;
    ensureBuilt();
    await refresh(true);
  }

  async function refresh(force) {
    S.active = true;
    if (!ensureBuilt()) return;
    if (force) S.loading = false;
    await fetchAll();
  }

  function destroy() {
    S.active = false;
    clearPolling();
  }

  window.EFK = window.EFK || {};
  window.EFK.speedtestPage = {
    open,
    refresh,
    destroy,
    startTest,
    refreshIp,
    getState: () => S
  };
})();
