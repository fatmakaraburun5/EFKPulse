/* EFKPulse overlay: kompakt HUD.
   pywebview API: get_overlay_snapshot() ve hide_overlay().
   Tarayıcıda doğrudan açılırsa önizleme (demo) verisiyle çalışır. */
(function () {
  'use strict';

  var POLL_MS = 1000;
  var BRIDGE_POLL_MS = 150;
  var DEMO_AFTER_MS = 1200;

  var els = {};
  var busy = false;
  var pollTimer = 0;
  var bridgeTimer = 0;
  var demoTimer = 0;
  var demoStep = 0;
  var bootStartedAt = 0;

  function getApi() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  function hasSnapshotApi() {
    var api = getApi();
    return !!(api && typeof api.get_overlay_snapshot === 'function');
  }

  function finiteOrNull(v) {
    return typeof v === 'number' && isFinite(v) ? v : null;
  }

  function setValue(el, text, level) {
    el.textContent = text;
    if (level) el.setAttribute('data-level', level);
    else el.removeAttribute('data-level');
  }

  function levelFor(value, warn, crit) {
    if (value === null) return '';
    if (value >= crit) return 'crit';
    if (value >= warn) return 'warn';
    return '';
  }

  function render(s) {
    var cpu = finiteOrNull(s.cpuPercent);
    var cpuTemp = finiteOrNull(s.cpuTemp);
    var cpuText = cpu === null ? '\u2014' : '%' + Math.round(cpu);
    if (cpuTemp !== null) cpuText += ' \u00B7 ' + Math.round(cpuTemp) + '\u00B0C';
    setValue(els.cpu, cpuText, levelFor(cpu, 75, 90));

    var ram = finiteOrNull(s.ramPercent);
    var ramUsed = finiteOrNull(s.ramUsedGb);
    var ramText = ram === null ? '\u2014' : '%' + Math.round(ram);
    if (ramUsed !== null) ramText += ' (' + ramUsed.toFixed(1) + 'G)';
    setValue(els.ram, ramText, levelFor(ram, 80, 92));

    var down = finiteOrNull(s.netDownMbps);
    var up = finiteOrNull(s.netUpMbps);
    var netText = down === null || up === null
      ? '\u2014'
      : '\u2193 ' + down.toFixed(1) + ' / \u2191 ' + up.toFixed(1) + ' Mbps';
    setValue(els.net, netText, '');

    var ping = finiteOrNull(s.pingMs);
    var pingText = ping !== null && s.pingOk !== false ? Math.round(ping) + ' ms' : '\u2014';
    setValue(els.ping, pingText, ping !== null && ping >= 150 ? 'warn' : '');
  }

  function demoSnapshot() {
    demoStep += 1;
    var t = demoStep / 4;
    var cpu = 30 + Math.sin(t) * 12 + Math.sin(t * 2.3) * 6;
    var ram = 64 + Math.sin(t * 0.5) * 3;
    return {
      ok: true,
      cpuPercent: cpu,
      cpuTemp: 53 + Math.sin(t) * 3,
      ramPercent: ram,
      ramUsedGb: 9.4 + Math.sin(t * 0.5) * 0.3,
      netDownMbps: Math.max(0, 12.4 + Math.sin(t * 1.7) * 6),
      netUpMbps: Math.max(0, 3.1 + Math.sin(t * 1.1) * 2),
      pingMs: 11 + Math.abs(Math.sin(t * 0.9)) * 4,
      pingOk: true
    };
  }

  function startDemo() {
    if (demoTimer) return;
    render(demoSnapshot());
    demoTimer = setInterval(function () {
      render(demoSnapshot());
    }, POLL_MS);
  }

  function tick() {
    var api = getApi();
    if (!api || typeof api.get_overlay_snapshot !== 'function' || busy) return;
    busy = true;
    Promise.resolve()
      .then(function () {
        return api.get_overlay_snapshot();
      })
      .then(function (snapshot) {
        busy = false;
        if (snapshot && snapshot.ok !== false) render(snapshot);
      }, function () {
        busy = false;
      });
  }

  function startLive() {
    if (bridgeTimer) clearInterval(bridgeTimer);
    bridgeTimer = 0;
    if (demoTimer) clearInterval(demoTimer);
    demoTimer = 0;
    tick();
    if (!pollTimer) pollTimer = setInterval(tick, POLL_MS);
  }

  function waitForBridge() {
    if (hasSnapshotApi()) {
      startLive();
      return;
    }
    if (Date.now() - bootStartedAt > DEMO_AFTER_MS) {
      startDemo();
    }
  }

  function hideOverlay() {
    var api = getApi();
    if (!api || typeof api.hide_overlay !== 'function') return;
    try {
      var result = api.hide_overlay();
      if (result && typeof result.then === 'function') result.then(function () {}, function () {});
    } catch (err) {
      /* sessizce yoksay */
    }
  }

  function stopDrag(event) {
    event.stopPropagation();
  }

  function init() {
    els.cpu = document.getElementById('cpu-val');
    els.ram = document.getElementById('ram-val');
    els.net = document.getElementById('net-val');
    els.ping = document.getElementById('ping-val');
    var hide = document.getElementById('hide-btn');

    ['pointerdown', 'mousedown', 'touchstart'].forEach(function (type) {
      hide.addEventListener(type, stopDrag, { passive: true });
    });
    hide.addEventListener('dblclick', stopDrag);
    hide.addEventListener('click', function (event) {
      event.preventDefault();
      event.stopPropagation();
      hideOverlay();
    });

    bootStartedAt = Date.now();
    window.addEventListener('pywebviewready', function () {
      if (hasSnapshotApi()) startLive();
    });
    if (hasSnapshotApi()) {
      startLive();
    } else {
      bridgeTimer = setInterval(waitForBridge, BRIDGE_POLL_MS);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
