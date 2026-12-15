/* EFKPulse — Canvas grafikleri ve SVG halka göstergeleri (bağımlılıksız) */
(function () {
  'use strict';
  const EFK = window.EFK;

  function resolveColor(color) {
    if (!color) return '#e0344a';
    const text = String(color).trim();
    const match = text.match(/^var\((--[^)]+)\)$/);
    if (match) return EFK.cssVar(match[1]) || '#e0344a';
    return text;
  }

  function niceMax(value) {
    const v = Number(value) || 0;
    if (v <= 0) return 1;
    const exponent = Math.floor(Math.log10(v));
    const fraction = v / Math.pow(10, exponent);
    let nice;
    if (fraction <= 1) nice = 1;
    else if (fraction <= 2) nice = 2;
    else if (fraction <= 2.5) nice = 2.5;
    else if (fraction <= 5) nice = 5;
    else nice = 10;
    return nice * Math.pow(10, exponent);
  }

  function prepareCanvas(canvas) {
    if (!canvas || !canvas.isConnected) return null;
    const rect = canvas.getBoundingClientRect();
    const w = Math.floor(rect.width), h = Math.floor(rect.height);
    if (w < 8 || h < 8) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const targetW = Math.floor(w * dpr), targetH = Math.floor(h * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h };
  }

  function pathSmooth(ctx, points) {
    if (points.length === 0) return;
    ctx.moveTo(points[0].x, points[0].y);
    if (points.length === 1) return;
    if (points.length === 2) {
      ctx.lineTo(points[1].x, points[1].y);
      return;
    }
    for (let i = 0; i < points.length - 1; i++) {
      const cur = points[i], next = points[i + 1];
      const mx = (cur.x + next.x) / 2, my = (cur.y + next.y) / 2;
      if (i === 0) ctx.quadraticCurveTo(cur.x, cur.y, mx, my);
      else ctx.quadraticCurveTo(cur.x, cur.y, mx, my);
    }
    const last = points[points.length - 1];
    ctx.lineTo(last.x, last.y);
  }

  /**
   * Çok serili alan/çizgi grafiği.
   * series: [{ values:[], color:'var(--accent)'|'#hex', fill:true, width:2.5 }]
   */
  function drawLineChart(canvas, series, opts = {}) {
    const env = prepareCanvas(canvas);
    if (!env) return;
    const { ctx, w, h } = env;
    const list = (series || []).map((s) => ({ ...s, color: resolveColor(s.color) })).filter((s) => Array.isArray(s.values));
    if (!list.length) return;

    const gridColor = EFK.cssVar('--chart-grid') || 'rgba(255,170,150,.12)';
    const labelColor = EFK.cssVar('--chart-label') || 'rgba(220,168,158,.76)';
    const xLabels = opts.xLabels !== false;
    const pad = Object.assign({ left: opts.yFormat ? 54 : 40, right: 14, top: 12, bottom: xLabels ? 24 : 8 }, opts.pad || {});
    const plotW = Math.max(10, w - pad.left - pad.right);
    const plotH = Math.max(10, h - pad.top - pad.bottom);
    const yTicks = opts.yTicks || 4;

    // Tüm serileri eşit uzunluğa getir (kısa olanların başına 0 ekle).
    const maxLen = Math.max(...list.map((s) => s.values.length));
    list.forEach((s) => {
      while (s.values.length < maxLen) s.values.unshift(0);
    });

    let dataMax = 0, dataMin = opts.min !== undefined ? opts.min : 0;
    list.forEach((s) => s.values.forEach((v) => {
      const n = Number(v);
      if (Number.isFinite(n)) { if (n > dataMax) dataMax = n; if (n < dataMin) dataMin = n; }
    }));
    let yMin = opts.min !== undefined ? opts.min : Math.min(0, dataMin);
    let yMax = opts.max !== undefined ? opts.max : niceMax(dataMax * 1.12);
    if (yMax <= yMin) yMax = yMin + 1;
    const range = yMax - yMin;
    const yFormat = opts.yFormat || ((v) => `${Math.round(v)}%`);

    ctx.font = '600 10px "Segoe UI Variable", "Segoe UI", sans-serif';
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';

    // Yatay ızgara ve Y etiketleri
    for (let i = 0; i <= yTicks; i++) {
      const ratio = i / yTicks;
      const y = Math.round(pad.top + plotH * ratio) + 0.5;
      ctx.beginPath();
      ctx.strokeStyle = gridColor;
      ctx.lineWidth = 1;
      ctx.setLineDash(i === yTicks ? [] : [3, 5]);
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = labelColor;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      const value = yMax - range * ratio;
      ctx.fillText(String(yFormat(value, yMax)), pad.left - 8, y);
    }

    if (maxLen < 2) {
      ctx.fillStyle = labelColor;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.font = '600 11px "Segoe UI", sans-serif';
      ctx.fillText('Veriler toplanıyor…', pad.left + plotW / 2, pad.top + plotH / 2);
      return;
    }

    const xFor = (i) => pad.left + (maxLen === 1 ? plotW : (i / (maxLen - 1)) * plotW);
    const yFor = (v) => pad.top + plotH - ((Math.max(yMin, Math.min(yMax, Number(v) || 0)) - yMin) / range) * plotH;

    // X ekseni etiketleri
    if (xLabels) {
      ctx.fillStyle = labelColor;
      ctx.font = '600 10px "Segoe UI Variable", "Segoe UI", sans-serif';
      ctx.textBaseline = 'top';
      const secs = Math.max(1, maxLen - 1);
      const steps = 4;
      for (let s = 0; s <= steps; s++) {
        const ratio = s / steps;
        const x = pad.left + plotW * ratio;
        let label = s === steps ? 'şimdi' : `-${Math.round(secs * (1 - ratio))} sn`;
        if (maxLen < 10 && s !== 0 && s !== steps) continue;
        ctx.textAlign = s === 0 ? 'left' : s === steps ? 'right' : 'center';
        ctx.fillText(label, x, pad.top + plotH + 8);
      }
    }

    // Seriler
    list.forEach((s) => {
      const points = s.values.map((v, i) => ({ x: xFor(i), y: yFor(v) }));
      ctx.save();
      ctx.beginPath();
      ctx.rect(pad.left, pad.top - 4, plotW, plotH + 8);
      ctx.clip();

      if (s.fill !== false) {
        const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + plotH);
        grad.addColorStop(0, EFK.hexToRgba(s.color, s.fillAlpha !== undefined ? s.fillAlpha : 0.26));
        grad.addColorStop(0.72, EFK.hexToRgba(s.color, 0.04));
        grad.addColorStop(1, EFK.hexToRgba(s.color, 0));
        ctx.beginPath();
        pathSmooth(ctx, points);
        ctx.lineTo(points[points.length - 1].x, pad.top + plotH);
        ctx.lineTo(points[0].x, pad.top + plotH);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }

      ctx.beginPath();
      pathSmooth(ctx, points);
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.width || 2.4;
      ctx.setLineDash(s.dashed ? [5, 5] : []);
      ctx.shadowColor = EFK.hexToRgba(s.color, 0.35);
      ctx.shadowBlur = 8;
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.setLineDash([]);
      ctx.restore();

      // Son değer işareti
      const last = points[points.length - 1];
      ctx.beginPath();
      ctx.fillStyle = EFK.hexToRgba(s.color, 0.2);
      ctx.arc(last.x, last.y, 6.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.fillStyle = s.color;
      ctx.arc(last.x, last.y, 3.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.strokeStyle = EFK.cssVar('--surface-solid') || '#160b0e';
      ctx.lineWidth = 1.5;
      ctx.arc(last.x, last.y, 3.2, 0, Math.PI * 2);
      ctx.stroke();
    });
  }

  /** Kart içi küçük alan grafiği. */
  function drawSparkline(canvas, values, color, opts = {}) {
    const env = prepareCanvas(canvas);
    if (!env) return;
    const { ctx, w, h } = env;
    const colorHex = resolveColor(color);
    const vals = (values || []).map((v) => Number(v) || 0);
    const padX = 2, padTop = 4, padBottom = 3;
    const plotW = Math.max(4, w - padX * 2), plotH = Math.max(4, h - padTop - padBottom);

    if (vals.length === 0) return;
    while (vals.length < 14) vals.unshift(vals[0] || 0);
    const dataMax = Math.max(...vals);
    let yMax = niceMax(dataMax * 1.15);
    if (opts.max !== undefined) yMax = opts.max;
    if (yMax <= 0) yMax = 1;
    const min = opts.min !== undefined ? opts.min : 0;
    const range = Math.max(0.0001, yMax - min);
    const points = vals.map((v, i) => ({
      x: padX + (vals.length === 1 ? 0 : (i / (vals.length - 1)) * plotW),
      y: padTop + plotH - ((Math.max(min, Math.min(yMax, v)) - min) / range) * plotH
    }));

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, w, h);
    ctx.clip();
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, EFK.hexToRgba(colorHex, 0.30));
    grad.addColorStop(1, EFK.hexToRgba(colorHex, 0));
    ctx.beginPath();
    pathSmooth(ctx, points);
    ctx.lineTo(points[points.length - 1].x, h);
    ctx.lineTo(points[0].x, h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    pathSmooth(ctx, points);
    ctx.strokeStyle = colorHex;
    ctx.lineWidth = opts.lineWidth || 2;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();
    ctx.restore();

    const last = points[points.length - 1];
    ctx.beginPath();
    ctx.fillStyle = colorHex;
    ctx.arc(last.x, last.y, 2.4, 0, Math.PI * 2);
    ctx.fill();
  }

  /** SVG halka göstergesinin dolgu oranını ayarlar. */
  function setRing(circle, percent) {
    if (!circle) return;
    const r = circle.r.baseVal.value;
    const circumference = 2 * Math.PI * r;
    const ratio = EFK.clamp(Number(percent) || 0, 0, 100) / 100;
    circle.style.strokeDasharray = `${circumference}`;
    circle.style.strokeDashoffset = `${circumference * (1 - ratio)}`;
  }

  EFK.niceMax = niceMax;
  EFK.resolveColor = resolveColor;
  EFK.drawLineChart = drawLineChart;
  EFK.drawSparkline = drawSparkline;
  EFK.setRing = setRing;
})();
