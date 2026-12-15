/* ==========================================================================
   EFKPulse — Masaüstü Canlı Overlay (bağımsız script, bağımlılıksız)
   pywebview API: get_overlay_snapshot() · hide_overlay()
   Tarayıcıda doğrudan açılırsa ~1 sn sonra demo/önizleme verisiyle çalışır.
   ========================================================================== */
(function () {
  'use strict';

  var THEMES = ['blush', 'nude', 'sage', 'slate'];
  var POLL_MS = 1000;
  var DEMO_FALLBACK_MS = 1000;
  var BRIDGE_POLL_MS = 120;
  var TWEEN_MS = 380;
  var DEMO_RAM_TOTAL_GB = 16;

  /* mode: 'boot' (pywebview bekleniyor) | 'live' | 'demo' | 'manual' (EFKOverlay.render) */
  var mode = 'boot';
  var inFlight = false;
  var lastSnapshot = null;
  var bootStartedAt = 0;
  var bootTimer = 0;
  var demoInterval = 0;
  var demoStep = 0;
  var pollTimer = 0;
  var tweens = {};
  var els = {};

  var CHIP_STATES = {
    waiting: { label: 'Canlı', title: 'Bağlantı kuruluyor…' },
    live: { label: 'Canlı', title: 'Canlı veri akışı' },
    offline: { label: 'Bekliyor', title: 'Bağlantı bekleniyor' },
    demo: { label: 'Demo', title: 'Önizleme — örnek veriler' }
  };

  /* ------------------------------------------------------------ yardımcılar */
  function byId(id) {
    return document.getElementById(id);
  }

  function finiteOrNull(value) {
    if (value === null || value === undefined || value === '' || typeof value === 'boolean') return null;
    var n = Number(value);
    return isFinite(n) ? n : null;
  }

  function clamp(n, lo, hi) {
    return Math.max(lo, Math.min(hi, n));
  }

  function clampOrNull(value, lo, hi) {
    var n = finiteOrNull(value);
    return n === null ? null : clamp(n, lo, hi);
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function formatClock(ms) {
    var d = new Date(ms);
    if (isNaN(d.getTime())) return '--:--:--';
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }

  function timestampOf(snap) {
    var t = finiteOrNull(snap && snap.updatedAt);
    if (t === null) t = finiteOrNull(snap && snap.ts);
    if (t === null || t <= 0) return Date.now();
    if (t < 100000000000) t *= 1000; /* saniye cinsinden gelirse ms'e çevir */
    return t;
  }

  function normalizeTheme(theme) {
    var name = typeof theme === 'string' ? theme.trim().toLowerCase() : '';
    return THEMES.indexOf(name) === -1 ? 'blush' : name;
  }

  function levelOf(percent, warnAt, hotAt) {
    if (percent === null) return 'ok';
    if (percent >= hotAt) return 'hot';
    if (percent >= warnAt) return 'warn';
    return 'ok';
  }

  function prefersReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (err) {
      return false;
    }
  }

  function getApi() {
    var pw = window.pywebview;
    return pw && pw.api ? pw.api : null;
  }

  function hasSnapshotApi() {
    var api = getApi();
    return !!(api && typeof api.get_overlay_snapshot === 'function');
  }

  function estimatedNote(snap) {
    return snap && snap.cpuTempEstimated === true && finiteOrNull(snap.cpuTemp) !== null
      ? 'Tahmini Yük Isısı'
      : '';
  }

  /* --------------------------------------------------- yumuşak sayı geçişleri */
  function animateValue(key, target, apply) {
    var st = tweens[key] || (tweens[key] = { current: null, raf: 0 });
    if (st.raf) {
      cancelAnimationFrame(st.raf);
      st.raf = 0;
    }

    if (target === null || !isFinite(target)) {
      st.current = null;
      apply(null);
      return;
    }

    var from = st.current;
    if (from === null || from === target || prefersReducedMotion()) {
      st.current = target;
      apply(target);
      return;
    }

    var startedAt = 0;
    var step = function (now) {
      if (!startedAt) startedAt = now;
      var p = Math.min(1, (now - startedAt) / TWEEN_MS);
      var eased = 1 - Math.pow(1 - p, 3); /* easeOutCubic */
      var value = p >= 1 ? target : from + (target - from) * eased;
      st.current = value;
      apply(value);
      if (p < 1) {
        st.raf = requestAnimationFrame(step);
      } else {
        st.raf = 0;
        st.current = target;
      }
    };
    st.raf = requestAnimationFrame(step);
  }

  function cancelTween(key) {
    var st = tweens[key];
    if (!st) return;
    if (st.raf) {
      cancelAnimationFrame(st.raf);
      st.raf = 0;
    }
    st.current = null;
  }

  function cancelAllTweens() {
    Object.keys(tweens).forEach(cancelTween);
  }

  /* ------------------------------------------------------------- DOM durumları */
  function setChip(state) {
    var info = CHIP_STATES[state] || CHIP_STATES.waiting;
    els.liveChip.setAttribute('data-state', state);
    els.liveLabel.textContent = info.label;
    els.liveChip.title = info.title;
  }

  function setFooter(text, note, tone) {
    els.footerStatus.textContent = text || '';
    els.footerStatus.setAttribute('data-tone', tone || 'normal');
    var hasNote = !!(note && note.length);
    els.footerNote.textContent = hasNote ? note : '';
    els.footerNote.hidden = !hasNote;
  }

  function applyTheme(theme) {
    var name = normalizeTheme(theme);
    if (document.documentElement.getAttribute('data-theme') !== name) {
      document.documentElement.setAttribute('data-theme', name);
    }
  }

  function applyPinned(topmost) {
    var on = topmost === true;
    els.pinChip.classList.toggle('is-active', on);
    var text = on ? 'Her zaman üstte: açık' : 'Her zaman üstte: kapalı';
    els.pinChip.setAttribute('aria-label', text);
    els.pinChip.title = text;
  }

  function setBar(el, percent) {
    var p = finiteOrNull(percent);
    el.style.width = (p === null ? 0 : clamp(p, 0, 100)).toFixed(1) + '%';
  }

  /* -------------------------------------------------------------- metrik çizimi */
  function applyCpu(snap) {
    var cpu = clampOrNull(snap.cpuPercent, 0, 100);
    animateValue('cpu', cpu, function (value) {
      var missing = value === null;
      els.cpuPercent.textContent = missing ? '—' : String(Math.round(value));
      els.cpuPrefix.hidden = missing;
    });
    setBar(els.cpuBar, cpu === null ? 0 : cpu);
    els.cpuTile.setAttribute('data-level', levelOf(cpu, 82, 93));

    var temp = finiteOrNull(snap.cpuTemp);
    var estimated = snap.cpuTempEstimated === true;
    var source = typeof snap.cpuTempSource === 'string' ? snap.cpuTempSource.trim() : '';
    var showEstimated = estimated && temp !== null;

    els.cpuTempTag.hidden = !showEstimated;
    if (showEstimated) {
      els.cpuTempTag.title = 'Sıcaklık yük tahmininden hesaplanıyor' + (source ? ' (' + source + ')' : '');
    } else {
      els.cpuTempTag.removeAttribute('title');
    }

    if (temp === null) {
      els.cpuTemp.textContent = '—';
      els.cpuTempSep.hidden = false;
      els.cpuTempNote.textContent = 'sensör yok';
      els.cpuTempRow.title = 'Sıcaklık verisi kullanılamıyor';
    } else {
      var tempText = String(Math.round(temp)) + ' °C';
      var note = source || (estimated ? 'Yük Tahmini' : '');
      els.cpuTemp.textContent = tempText;
      els.cpuTempSep.hidden = !note;
      els.cpuTempNote.textContent = note;
      els.cpuTempRow.title =
        'Sıcaklık: ' + tempText + (note ? ' · Kaynak: ' + note : '') + (estimated ? ' (tahmini)' : '');
    }

    els.cpuTile.title =
      'CPU kullanımı: ' + (cpu === null ? '—' : '%' + Math.round(cpu)) +
      (temp === null ? '' : ' · ' + Math.round(temp) + ' °C');
  }

  function applyRam(snap) {
    var ram = clampOrNull(snap.ramPercent, 0, 100);
    animateValue('ram', ram, function (value) {
      var missing = value === null;
      els.ramPercent.textContent = missing ? '—' : String(Math.round(value));
      els.ramPrefix.hidden = missing;
    });
    setBar(els.ramBar, ram === null ? 0 : ram);
    els.ramTile.setAttribute('data-level', levelOf(ram, 82, 93));

    var used = finiteOrNull(snap.ramUsedGb);
    var total = finiteOrNull(snap.ramTotalGb);
    if (used !== null) used = Math.max(0, used);
    if (total !== null) total = Math.max(0, total);

    var totalText = total === null ? null : total.toFixed(1) + ' GB';
    animateValue('ramUsed', used, function (value) {
      var usedText = value === null ? null : value.toFixed(1);
      if (usedText === null) {
        els.ramDetail.textContent = totalText === null ? '—' : '— / ' + totalText;
      } else {
        els.ramDetail.textContent = usedText + ' / ' + (totalText === null ? '— GB' : totalText);
      }
    });

    var detail =
      used === null && total === null
        ? '—'
        : (used === null ? '—' : used.toFixed(1)) + ' / ' + (total === null ? '— GB' : totalText);
    var title = 'RAM kullanımı: ' + (ram === null ? '—' : '%' + Math.round(ram));
    if (used !== null || total !== null) title += ' · ' + detail;
    els.ramTile.title = title;
  }

  function networkPercent(mbps) {
    if (mbps === null || mbps <= 0) return 0;
    /* 0–100 Mbps aralığında logaritmik ölçek: düşük hızlar da çubukta görünür kalır */
    var scaled = (Math.log(1 + mbps) / Math.log(101)) * 100;
    return clamp(scaled, 3.5, 100);
  }

  function applyNet(snap) {
    var down = finiteOrNull(snap.netDownMbps);
    var up = finiteOrNull(snap.netUpMbps);
    var total = finiteOrNull(snap.networkMbps);
    if (down !== null) down = Math.max(0, down);
    if (up !== null) up = Math.max(0, up);
    if (total !== null) total = Math.max(0, total);
    if (total === null && (down !== null || up !== null)) total = (down || 0) + (up || 0);

    animateValue('netTotal', total, function (value) {
      var missing = value === null;
      var text = missing ? '—' : value.toFixed(2);
      els.netTotal.textContent = text;
      els.netUnit.hidden = missing;
      els.netValue.classList.toggle('is-long', !missing && text.length > 6);
    });
    animateValue('netDown', down, function (value) {
      els.netDown.textContent = value === null ? '—' : value.toFixed(2);
    });
    animateValue('netUp', up, function (value) {
      els.netUp.textContent = value === null ? '—' : value.toFixed(2);
    });
    setBar(els.netBar, networkPercent(total));

    var title = 'Ağ hızı: ' + (total === null ? '—' : total.toFixed(2) + ' Mbps');
    if (down !== null || up !== null) {
      title +=
        ' · ↓ ' + (down === null ? '—' : down.toFixed(2) + ' Mbps') +
        ' · ↑ ' + (up === null ? '—' : up.toFixed(2) + ' Mbps');
    }
    els.netTile.title = title;
  }

  function applyPing(snap) {
    var raw = finiteOrNull(snap.pingMs);
    var target = typeof snap.pingTarget === 'string' ? snap.pingTarget.trim().slice(0, 64) : '';
    var ok = snap.pingOk === undefined || snap.pingOk === null ? raw !== null : snap.pingOk === true;
    var reachable = ok && raw !== null && raw >= 0;
    var failed = !ok;

    els.pingTarget.textContent = target || '—';
    if (target) {
      els.pingTarget.title = 'Ping hedefi: ' + target;
    } else {
      els.pingTarget.removeAttribute('title');
    }

    els.pingDot.classList.remove('is-ok', 'is-fail');
    els.pingTile.classList.toggle('is-fail', failed);

    els.pingFail.hidden = !failed;
    els.pingFailSep.hidden = !failed;

    if (reachable) {
      els.pingDot.classList.add('is-ok');
      animateValue('ping', raw, function (value) {
        var missing = value === null;
        var text = missing ? '—' : String(Math.round(value));
        els.pingMs.textContent = text;
        els.pingUnit.hidden = missing;
        els.pingValue.classList.toggle('is-long', !missing && text.length > 3);
      });

      var quality = raw <= 60 ? 'good' : raw <= 150 ? 'medium' : 'bad';
      els.pingTile.setAttribute('data-quality', quality);
      setBar(els.pingBar, clamp(100 - (raw / 200) * 100, 5, 100));
      els.pingTile.title = 'Ping: ' + Math.round(raw) + ' ms' + (target ? ' · Hedef: ' + target : '');
    } else {
      cancelTween('ping');
      els.pingMs.textContent = '—';
      els.pingUnit.hidden = true;
      els.pingValue.classList.remove('is-long');
      els.pingTile.setAttribute('data-quality', failed ? 'fail' : 'none');
      setBar(els.pingBar, 0);

      if (failed) {
        els.pingDot.classList.add('is-fail');
        els.pingTile.title = 'Ping başarısız' + (target ? ' · Hedef: ' + target + ' erişilemiyor' : '');
      } else {
        els.pingTile.title = 'Ping ölçülüyor' + (target ? ' · Hedef: ' + target : '');
      }
    }
  }

  function applySnapshot(snap) {
    applyTheme(snap.theme);
    applyPinned(snap.topmost);
    applyCpu(snap);
    applyRam(snap);
    applyNet(snap);
    applyPing(snap);
  }

  function resetValues() {
    cancelAllTweens();

    els.cpuPrefix.hidden = true;
    els.cpuPercent.textContent = '—';
    els.cpuTemp.textContent = '—';
    els.cpuTempTag.hidden = true;
    els.cpuTempTag.removeAttribute('title');
    els.cpuTempSep.hidden = true;
    els.cpuTempNote.textContent = '';
    els.cpuTempRow.removeAttribute('title');
    els.cpuTile.setAttribute('data-level', 'ok');
    els.cpuTile.removeAttribute('title');
    setBar(els.cpuBar, 0);

    els.ramPrefix.hidden = true;
    els.ramPercent.textContent = '—';
    els.ramDetail.textContent = '—';
    els.ramTile.setAttribute('data-level', 'ok');
    els.ramTile.removeAttribute('title');
    setBar(els.ramBar, 0);

    els.netTotal.textContent = '—';
    els.netUnit.hidden = true;
    els.netValue.classList.remove('is-long');
    els.netDown.textContent = '—';
    els.netUp.textContent = '—';
    els.netTile.removeAttribute('title');
    setBar(els.netBar, 0);

    els.pingMs.textContent = '—';
    els.pingUnit.hidden = true;
    els.pingValue.classList.remove('is-long');
    els.pingTarget.textContent = '—';
    els.pingTarget.removeAttribute('title');
    els.pingFail.hidden = true;
    els.pingFailSep.hidden = true;
    els.pingDot.classList.remove('is-ok', 'is-fail');
    els.pingTile.classList.remove('is-fail');
    els.pingTile.setAttribute('data-quality', 'none');
    els.pingTile.removeAttribute('title');
    setBar(els.pingBar, 0);
  }

  function resetVisualState() {
    resetValues();
    applyPinned(false);
    setChip('waiting');
    setFooter('Veri bekleniyor…', '', 'waiting');
  }

  /* ------------------------------------------------------------- canlı veri akışı */
  function applyLiveSnapshot(snap) {
    lastSnapshot = snap;
    applySnapshot(snap);
    setChip('live');
    setFooter('Son güncelleme: ' + formatClock(timestampOf(snap)), estimatedNote(snap), 'normal');
  }

  function handleLiveFailure() {
    if (mode !== 'live') return;
    /* Son değerler korunur; yalnızca durum satırı ve rozet güncellenir. */
    setChip('offline');
    setFooter('Bağlantı bekleniyor', '', 'offline');
  }

  function tick() {
    if (mode !== 'live' || inFlight) return;

    var api = getApi();
    if (!api || typeof api.get_overlay_snapshot !== 'function') {
      handleLiveFailure();
      return;
    }

    var request;
    inFlight = true;
    try {
      request = api.get_overlay_snapshot();
    } catch (err) {
      inFlight = false;
      handleLiveFailure();
      return;
    }

    Promise.resolve(request)
      .then(function (snapshot) {
        inFlight = false;
        if (mode !== 'live') return;
        if (!snapshot || typeof snapshot !== 'object' || snapshot.ok === false) {
          handleLiveFailure();
          return;
        }
        applyLiveSnapshot(snapshot);
      })
      .catch(function () {
        inFlight = false;
        if (mode === 'live') handleLiveFailure();
      });
  }

  function startLive() {
    stopTimers();
    window.removeEventListener('pywebviewready', onPywebviewReady);

    mode = 'live';
    inFlight = false;
    lastSnapshot = null;
    resetVisualState();

    tick();
    pollTimer = setInterval(tick, POLL_MS);
  }

  function onPywebviewReady() {
    if (mode === 'live') return;
    if (hasSnapshotApi()) {
      startLive();
    } else if (mode === 'boot') {
      waitForBridge();
    }
  }

  function waitForBridge() {
    if (mode !== 'boot') return;
    if (hasSnapshotApi()) {
      startLive();
      return;
    }
    if (!bootStartedAt) bootStartedAt = Date.now();
    if (Date.now() - bootStartedAt >= DEMO_FALLBACK_MS) {
      startDemo();
      return;
    }
    bootTimer = setTimeout(waitForBridge, BRIDGE_POLL_MS);
  }

  /* ----------------------------------------------------- demo / önizleme verisi */
  function demoSnapshot(step) {
    var t = step;
    var cpu = clamp(36 + Math.sin(t * 0.55) * 9 + Math.sin(t * 0.21 + 1.2) * 4, 8, 86);
    var ramPct = clamp(61.8 + Math.sin(t * 0.19) * 1.4 + Math.sin(t * 0.47 + 0.5) * 0.5, 30, 90);
    var down = Math.max(0, 2.15 + Math.sin(t * 0.72 + 0.4) * 1.35 + Math.sin(t * 1.85) * 0.32);
    var up = Math.max(0, 0.46 + Math.sin(t * 0.63 + 1.1) * 0.24 + Math.sin(t * 1.4 + 0.3) * 0.06);
    var ping = Math.max(9, Math.round(21 + Math.sin(t * 0.41 + 0.2) * 4 + Math.sin(t * 1.1) * 1.5));
    var temp = Math.round(41 + cpu * 0.25 + Math.sin(t * 0.3) * 0.9);
    var now = Date.now();

    return {
      ok: true,
      ts: now,
      cpuPercent: Math.round(cpu * 10) / 10,
      cpuTemp: temp,
      cpuTempEstimated: true,
      cpuTempSource: 'Yük Tahmini',
      ramPercent: Math.round(ramPct * 10) / 10,
      ramUsedGb: Math.round((DEMO_RAM_TOTAL_GB * ramPct) / 10) / 10,
      ramTotalGb: DEMO_RAM_TOTAL_GB,
      networkMbps: Math.round((down + up) * 100) / 100,
      netDownMbps: Math.round(down * 100) / 100,
      netUpMbps: Math.round(up * 100) / 100,
      pingMs: ping,
      pingTarget: '1.1.1.1',
      pingOk: true,
      topmost: true,
      visible: true,
      theme: 'blush',
      uptimeSec: 754 + t,
      updatedAt: now
    };
  }

  function applyDemoFrame() {
    var snap = demoSnapshot(demoStep);
    lastSnapshot = snap;
    applySnapshot(snap);
    setChip('demo');
    setFooter('Son güncelleme: ' + formatClock(snap.updatedAt), estimatedNote(snap), 'normal');
  }

  function startDemo() {
    clearBootTimer();
    clearPollTimer();
    clearDemoTimer();

    mode = 'demo';
    demoStep = 0;
    lastSnapshot = null;
    resetVisualState();
    setChip('demo');
    applyDemoFrame();

    demoInterval = setInterval(function () {
      if (mode !== 'demo') return;
      if (hasSnapshotApi()) {
        /* pywebviewready kaçırılmış olsa bile API görünür olur olmaz canlıya geç */
        startLive();
        return;
      }
      demoStep += 1;
      applyDemoFrame();
    }, POLL_MS);
  }

  /* --------------------------------------------------------------- zamanlayıcılar */
  function clearBootTimer() {
    if (bootTimer) {
      clearTimeout(bootTimer);
      bootTimer = 0;
    }
  }

  function clearDemoTimer() {
    if (demoInterval) {
      clearInterval(demoInterval);
      demoInterval = 0;
    }
  }

  function clearPollTimer() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = 0;
    }
  }

  function stopTimers() {
    clearBootTimer();
    clearDemoTimer();
    clearPollTimer();
  }

  /* ------------------------------------------------------------------ eylemler */
  function hideOverlay() {
    var api = getApi();
    if (!api || typeof api.hide_overlay !== 'function') return;
    try {
      var result = api.hide_overlay();
      if (result && typeof result.then === 'function') {
        result.then(function () {}, function () {});
      }
    } catch (err) {
      /* sessizce yoksay */
    }
  }

  function showBrandFallback() {
    if (els.brandLogo) els.brandLogo.style.display = 'none';
    if (els.brandFallback) els.brandFallback.removeAttribute('hidden');
  }

  function stopDrag(event) {
    event.stopPropagation();
  }

  function bindUi() {
    /* pywebview easy_drag mousedown dinleyicisi window üzerinde; butona ulaşmasını engelle */
    ['pointerdown', 'mousedown', 'touchstart'].forEach(function (type) {
      els.hideBtn.addEventListener(type, stopDrag, { passive: true });
    });
    els.hideBtn.addEventListener('dblclick', stopDrag);
    els.hideBtn.addEventListener('click', function (event) {
      event.preventDefault();
      event.stopPropagation();
      hideOverlay();
    });

    if (els.brandLogo) {
      els.brandLogo.addEventListener('error', showBrandFallback);
      if (els.brandLogo.complete && els.brandLogo.naturalWidth === 0) showBrandFallback();
    }
  }

  /* ---------------------------------------------------------- hata ayıklama kancası */
  function getLast() {
    return lastSnapshot;
  }

  function debugRender(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return getLast();
    if (mode !== 'live') {
      stopTimers();
      mode = 'manual';
      setChip('live');
    }
    lastSnapshot = snapshot;
    applySnapshot(snapshot);
    setFooter('Son güncelleme: ' + formatClock(timestampOf(snapshot)), estimatedNote(snapshot), 'normal');
    return lastSnapshot;
  }

  /* ---------------------------------------------------------------------- başlat */
  function cacheElements() {
    els.overlay = byId('overlay');
    els.brandLogo = byId('brand-logo');
    els.brandFallback = byId('brand-fallback');
    els.liveChip = byId('live-chip');
    els.liveLabel = byId('live-label');
    els.pinChip = byId('pin-chip');
    els.hideBtn = byId('hide-btn');

    els.cpuTile = byId('metric-cpu');
    els.cpuValue = byId('cpu-value');
    els.cpuPrefix = byId('cpu-prefix');
    els.cpuPercent = byId('cpu-percent');
    els.cpuTempRow = byId('cpu-temp-row');
    els.cpuTemp = byId('cpu-temp');
    els.cpuTempTag = byId('cpu-temp-tag');
    els.cpuTempSep = byId('cpu-temp-sep');
    els.cpuTempNote = byId('cpu-temp-note');
    els.cpuBar = byId('cpu-bar');

    els.ramTile = byId('metric-ram');
    els.ramValue = byId('ram-value');
    els.ramPrefix = byId('ram-prefix');
    els.ramPercent = byId('ram-percent');
    els.ramDetail = byId('ram-detail');
    els.ramBar = byId('ram-bar');

    els.netTile = byId('metric-net');
    els.netValue = byId('net-value');
    els.netTotal = byId('net-total');
    els.netUnit = byId('net-unit');
    els.netDown = byId('net-down');
    els.netUp = byId('net-up');
    els.netBar = byId('net-bar');

    els.pingTile = byId('metric-ping');
    els.pingValue = byId('ping-value');
    els.pingMs = byId('ping-ms');
    els.pingUnit = byId('ping-unit');
    els.pingDot = byId('ping-dot');
    els.pingTarget = byId('ping-target');
    els.pingFail = byId('ping-fail');
    els.pingFailSep = byId('ping-fail-sep');
    els.pingBar = byId('ping-bar');

    els.footerStatus = byId('footer-status');
    els.footerNote = byId('footer-note');
  }

  function init() {
    cacheElements();
    bindUi();
    resetVisualState();

    window.EFKOverlay = { render: debugRender, getLast: getLast };

    bootStartedAt = Date.now();
    window.addEventListener('pywebviewready', onPywebviewReady);
    if (hasSnapshotApi()) {
      startLive();
    } else {
      bootTimer = setTimeout(waitForBridge, BRIDGE_POLL_MS);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
