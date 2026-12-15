/* EFKPulse — Total Benchmark sayfası
   CPU, bellek, disk, ağ/ping ve sistem özetini tek akışta ölçer; test arka planda
   sürerken sayfa durumu API'den çeker, çalışırken 400 ms aralıkla ilerlemeyi yoklar. */
(function () {
  'use strict';

  const EFK = window.EFK || {};
  const {
    icon, escapeHtml, apiCall, toast,
    fmtBytes, fmtNum, fmtDate, fmtUptime, fmtPercent, num, clamp, relativeTime
  } = EFK;

  const POLL_MS = 400;
  const FIRST_POLL_MS = 120;
  const MAX_HISTORY = 8;

  const STAGES = [
    { key: 'cpu', label: 'CPU', icon: 'cpu' },
    { key: 'memory', label: 'RAM', icon: 'memory' },
    { key: 'disk', label: 'Disk', icon: 'hard-drive' },
    { key: 'network', label: 'Ağ', icon: 'globe' },
    { key: 'system', label: 'Sistem', icon: 'layers' }
  ];
  const STAGE_KEYS = STAGES.map((s) => s.key);
  const STATUSES = ['idle', 'running', 'done', 'error'];
  const TYPE_ICONS = {
    cpu: 'cpu', processor: 'cpu', memory: 'memory', ram: 'memory',
    disk: 'hard-drive', storage: 'hard-drive', network: 'globe', internet: 'wifi',
    gpu: 'monitor', graphics: 'monitor', thermal: 'thermometer', temperature: 'thermometer',
    system: 'layers'
  };
  const TYPE_LABELS = {
    cpu: 'İşlemci', processor: 'İşlemci', memory: 'Bellek', ram: 'Bellek',
    disk: 'Disk', storage: 'Disk', network: 'Ağ', internet: 'Ağ',
    gpu: 'Ekran Kartı', graphics: 'Ekran Kartı', thermal: 'Sıcaklık',
    temperature: 'Sıcaklık', system: 'Sistem'
  };

  // =========================================================================== durum
  const B = {
    built: false,
    active: false,
    loading: false,
    starting: false,
    status: 'idle',
    jobId: null,
    progress: 0,
    stage: 'idle',
    message: '',
    startedAt: null,
    finishedAt: null,
    error: null,
    errorLocal: null,
    errorKind: null,
    partial: null,
    result: null,
    history: [],
    data: null,
    lastFetchedAt: 0,
    pollTimer: null,
    statusSeq: 0,
    startSeq: 0,
    trackedJobId: null,
    notifiedDoneKeys: new Set(),
    lastErrorToastKey: null,
    sigs: Object.create(null)
  };

  // =========================================================================== küçük yardımcılar
  function byId(id) { return document.getElementById(id); }

  function isObj(v) { return !!v && typeof v === 'object' && !Array.isArray(v); }
  function asObj(v) { return isObj(v) ? v : {}; }
  function asObjOrNull(v) { return isObj(v) ? v : null; }

  function toNum(value) {
    if (value === null || value === undefined || value === '' || typeof value === 'boolean') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  function hasNum(value) { return toNum(value) !== null; }

  function textOf(value, fallback) {
    const fb = fallback === undefined ? '—' : fallback;
    if (value === null || value === undefined) return fb;
    if (typeof value === 'string') { const t = value.trim(); return t || fb; }
    if (typeof value === 'number') return Number.isFinite(value) ? String(value) : fb;
    if (typeof value === 'boolean') return value ? 'Evet' : 'Hayır';
    return fb;
  }

  function normalizeMs(ts) {
    const n = toNum(ts);
    if (n === null || n <= 0) return null;
    return n < 1e12 ? n * 1000 : n;
  }

  function normalizeStatus(value) {
    const s = String(value === null || value === undefined ? '' : value).trim().toLowerCase();
    return STATUSES.includes(s) ? s : 'idle';
  }
  function normalizeStage(value) {
    const s = String(value === null || value === undefined ? '' : value).trim().toLowerCase();
    return ['cpu', 'memory', 'disk', 'network', 'system', 'final', 'idle'].includes(s) ? s : '';
  }

  function stageIndexFor(stage, progress) {
    const key = String(stage || '').toLowerCase();
    if (key === 'final') return STAGES.length;
    const idx = STAGE_KEYS.indexOf(key);
    if (idx >= 0) return idx;
    const p = clamp(Number(progress) || 0, 0, 100);
    if (p <= 0) return 0;
    return Math.min(STAGES.length - 1, Math.floor(p / 20));
  }

  function setHtml(el, key, html) {
    if (!el) return;
    if (B.sigs[key] === html) return;
    B.sigs[key] = html;
    el.innerHTML = html;
  }

  function setText(id, text) {
    const el = byId(id);
    if (!el) return;
    const value = String(text);
    if (el.textContent !== value) el.textContent = value;
  }

  function setAttr(id, name, value) {
    const el = byId(id);
    if (!el) return;
    const v = String(value);
    if (el.getAttribute(name) !== v) el.setAttribute(name, v);
  }

  function toneForScore(value) {
    const n = toNum(value);
    if (n === null) return 'muted';
    if (n >= 75) return 'good';
    if (n >= 50) return 'warn';
    return 'bad';
  }
  function toneForUsage(value) {
    const n = toNum(value);
    if (n === null) return 'muted';
    if (n >= 85) return 'bad';
    if (n >= 65) return 'warn';
    return 'good';
  }

  function fmtScore(value) {
    const n = toNum(value);
    if (n === null) return '—';
    return num(clamp(n, 0, 100), 0);
  }
  function fmtSigned(value, digits) {
    const n = toNum(value);
    if (n === null) return '—';
    const abs = Math.abs(n);
    const d = digits === undefined ? (Number.isInteger(abs) ? 0 : 1) : digits;
    const t = num(abs, d);
    if (n > 0) return `+${t}`;
    if (n < 0) return `-${t}`;
    return t;
  }
  function fmtDuration(ms) {
    const n = toNum(ms);
    if (n === null || n < 0) return '—';
    if (n < 1000) return `${fmtNum(n)} ms`;
    const sec = n / 1000;
    if (sec < 60) return `${num(sec, sec < 10 ? 1 : 0)} sn`;
    const totalSec = Math.round(sec);
    return `${fmtNum(Math.floor(totalSec / 60))} dk ${fmtNum(totalSec % 60)} sn`;
  }
  function fmtTemp(value) {
    const n = toNum(value);
    return n === null ? '—' : `${num(n, 1)} °C`;
  }
  function fmtTempDelta(value) {
    const n = toNum(value);
    if (n === null) return '—';
    const t = num(Math.abs(n), 1);
    if (n > 0) return `+${t} °C`;
    if (n < 0) return `-${t} °C`;
    return `${t} °C`;
  }
  function fmtMBps(value) {
    const n = toNum(value);
    if (n === null) return '—';
    return `${num(n, n >= 100 ? 0 : 1)} MB/s`;
  }
  function fmtMbps(value) {
    const n = toNum(value);
    if (n === null) return '—';
    return `${num(n, n >= 100 ? 0 : 1)} Mbps`;
  }
  function fmtMs(value) {
    const n = toNum(value);
    return n === null ? '—' : `${num(n, 1)} ms`;
  }
  function fmtTestedMb(value) {
    const n = toNum(value);
    return n === null ? '—' : `${fmtNum(n)} MB`;
  }
  function fmtCapacity(value) {
    const n = toNum(value);
    if (n === null) return '—';
    if (Math.abs(n) >= 1048576) return fmtBytes(n, 1); // bayt cinsinden geldiyse
    return `${num(n, 1)} GB`; // GB cinsinden geldiyse
  }
  function lossPercentText(value) {
    if (!hasNum(value)) return '—';
    const n = toNum(value);
    return fmtPercent(n, n > 0 && n < 1 ? 1 : 0);
  }

  function osLabel(os) {
    if (typeof os === 'string') return textOf(os, '—');
    if (!isObj(os)) return '—';
    const cap = textOf(os.caption || os.name || os.title, '');
    const ver = textOf(os.version || os.release, '');
    if (cap && ver && cap !== ver) return `${cap} (${ver})`;
    if (cap) return cap;
    if (ver) return ver;
    return '—';
  }

  function pressureInfo(mem) {
    const raw = mem.pressure;
    const key = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
    const map = {
      low: ['Düşük', 'good'], düşük: ['Düşük', 'good'], dusuk: ['Düşük', 'good'],
      medium: ['Orta', 'warn'], moderate: ['Orta', 'warn'], orta: ['Orta', 'warn'],
      high: ['Yüksek', 'bad'], yüksek: ['Yüksek', 'bad'], yuksek: ['Yüksek', 'bad']
    };
    if (map[key]) return { label: map[key][0], tone: map[key][1] };
    const pp = toNum(mem.pressurePercent);
    if (pp !== null) {
      if (pp < 35) return { label: 'Düşük', tone: 'good' };
      if (pp < 70) return { label: 'Orta', tone: 'warn' };
      return { label: 'Yüksek', tone: 'bad' };
    }
    if (typeof raw === 'string' && raw.trim()) return { label: raw.trim(), tone: 'accent' };
    return { label: '—', tone: 'muted' };
  }

  function deltaTone(value) {
    const n = toNum(value);
    if (n === null || n === 0) return 'flat';
    return n > 0 ? 'up' : 'down';
  }
  function deltaIcon(value) {
    const n = toNum(value);
    if (n === null || n === 0) return 'minus';
    return n > 0 ? 'arrow-up' : 'arrow-down';
  }
  function pickDelta(obj, key) {
    const o = asObj(obj);
    if (o[key] !== undefined) return toNum(o[key]);
    if (o[`${key}Score`] !== undefined) return toNum(o[`${key}Score`]);
    return null;
  }

  function hasError() { return !!B.errorLocal || B.status === 'error'; }
  function isOnBenchmarkPage() {
    const st = window.EFK && window.EFK.State;
    return !st || st.page === 'benchmark';
  }
  function isActiveView() { return !!B.active && isOnBenchmarkPage(); }
  function isRunningNow() { return B.status === 'running' && !hasError(); }
  function effectiveProgress() {
    if (B.starting) return 0;
    const p = toNum(B.progress);
    return clamp(p === null ? 0 : p, 0, 100);
  }
  function stageLabelFor(stage, progress) {
    const key = String(stage || '').toLowerCase();
    const found = STAGES.find((s) => s.key === key);
    if (found) return found.label;
    if (key === 'final') return 'Sonuçlandırma';
    if (B.starting) return 'Hazırlık';
    const idx = stageIndexFor(key, progress);
    if (idx >= STAGES.length) return 'Sonuçlandırma';
    return STAGES[idx] ? STAGES[idx].label : 'Hazırlık';
  }
  function stageIconFor(stage, progress) {
    const key = String(stage || '').toLowerCase();
    const found = STAGES.find((s) => s.key === key);
    if (found) return found.icon;
    const idx = Math.min(STAGES.length - 1, stageIndexFor(key, progress));
    return STAGES[idx] ? STAGES[idx].icon : 'activity';
  }
  function currentStageLabel() {
    if (B.starting) return 'Hazırlık';
    return stageLabelFor(B.stage, effectiveProgress());
  }

  function totalScoreOf(result) {
    return toNum(asObj(asObj(result).score).total);
  }

  // =========================================================================== iskelet
  function ensureBuilt() {
    const page = byId('page-benchmark');
    if (!page) return null;
    if (page.dataset.built === '1' && byId('bm-start-btn')) return page;

    page.innerHTML = `
      <div class="bm-skeleton">
        <section class="bm-hero" aria-labelledby="bm-hero-title">
          <div class="bm-hero-main">
            <span class="bm-eyebrow">${icon('benchmark')} Total Benchmark</span>
            <h2 id="bm-hero-title">Sistemi <span>baştan sona</span> test et.</h2>
            <p class="bm-hero-desc">CPU, RAM, disk, ağ ve ping gecikmesini tek seferde ölç; süreç ve tarayıcı özetiyle birlikte sisteminin genel skorunu gör. Test arka planda sürer; sayfadan ayrılıp dönsen bile kaldığı yerden devam eder.</p>
          </div>
          <div class="bm-hero-side">
            <button class="btn btn-primary bm-start-btn" id="bm-start-btn" type="button" data-action="start">${icon('play')} <span>Benchmark'ı Başlat</span></button>
            <small class="bm-hero-note">${icon('shield-check')} <span>Test dosyaları otomatik silinir · Ölçüm sırasında yük kısa süre artabilir</span></small>
          </div>
          <div class="bm-hero-progress" id="bm-hero-progress" hidden>
            <div class="bm-progress-meta">
              <span id="bm-progress-text">Test hazırlanıyor…</span>
              <b id="bm-progress-pct">%0</b>
            </div>
            <div class="bm-progress-bar" id="bm-hero-bar" role="progressbar" aria-label="Benchmark ilerlemesi" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span id="bm-progress-fill"></span></div>
          </div>
          <div class="bm-stages" id="bm-stages" role="list" aria-label="Benchmark aşamaları"></div>
        </section>

        <div id="bm-error" class="bm-error-slot" hidden></div>
        <div id="bm-live" hidden></div>
        <div id="bm-result" hidden></div>
        <div id="bm-history" hidden></div>
      </div>`;

    page.dataset.built = '1';
    B.sigs = Object.create(null);
    B.built = true;
    page.addEventListener('click', handlePageClick);
    return page;
  }

  function handlePageClick(ev) {
    const target = ev.target && ev.target.closest ? ev.target.closest('[data-action]') : null;
    const page = byId('page-benchmark');
    if (!target || !page || !page.contains(target) || target.disabled) return;
    const action = target.dataset.action;
    if (action === 'start') { ev.preventDefault(); startBenchmark(); }
    else if (action === 'refresh') { ev.preventDefault(); refresh(true); }
  }

  // =========================================================================== API akışı
  function clearPollTimer() {
    if (B.pollTimer) {
      clearTimeout(B.pollTimer);
      B.pollTimer = null;
    }
  }

  function schedulePoll(delay) {
    clearPollTimer();
    if (!isActiveView()) return;
    B.pollTimer = setTimeout(() => {
      B.pollTimer = null;
      if (!isActiveView()) return; // sayfadan çıkıldıysa yoklama durur; open() yeniden başlatır
      if (B.starting) { schedulePoll(POLL_MS); return; }
      if (B.status === 'running' && !B.errorLocal) fetchStatus({ source: 'poll' });
    }, typeof delay === 'number' ? delay : POLL_MS);
  }

  function applyStatus(raw) {
    const res = asObj(raw);
    const nextStatus = normalizeStatus(res.status);
    const result = asObjOrNull(res.result);

    if (res.jobId !== undefined && res.jobId !== null && String(res.jobId).trim() !== '') {
      B.jobId = String(res.jobId).trim();
    } else if (nextStatus === 'idle') {
      B.jobId = null;
    }

    const p = toNum(res.progress);
    if (p !== null) B.progress = clamp(p, 0, 100);
    else if (nextStatus === 'done') B.progress = 100;
    else if (nextStatus === 'idle') B.progress = 0;

    const st = normalizeStage(res.stage);
    if (st) B.stage = st;
    else if (nextStatus === 'done') B.stage = 'final';
    else if (nextStatus === 'idle') B.stage = 'idle';

    B.status = nextStatus;
    B.message = textOf(res.message, '');
    B.startedAt = toNum(res.startedAt);
    B.finishedAt = toNum(res.finishedAt);
    if (nextStatus === 'done' && result) {
      if (B.startedAt === null) B.startedAt = toNum(result.startedAt);
      if (B.finishedAt === null) B.finishedAt = toNum(result.finishedAt);
    }
    B.error = res.error ? textOf(res.error, 'Bilinmeyen hata') : null;
    B.partial = asObjOrNull(res.partial);
    B.result = result;

    const topHist = Array.isArray(res.history) ? res.history.filter(isObj) : null;
    const resultHist = result && Array.isArray(result.history) ? result.history.filter(isObj) : null;
    if (topHist && resultHist) B.history = resultHist.length >= topHist.length ? resultHist : topHist;
    else if (resultHist) B.history = resultHist;
    else if (topHist) B.history = topHist;

    B.data = res;
    B.lastFetchedAt = Date.now();
  }

  function afterStatusApplied() {
    if (B.status === 'running') {
      if (B.jobId) B.trackedJobId = B.jobId;
      return;
    }
    if (B.status === 'done') {
      const tracked = B.trackedJobId === '__pending__' || (!!B.trackedJobId && B.trackedJobId === B.jobId);
      if (tracked) {
        const key = B.jobId || '__done__';
        if (!B.notifiedDoneKeys.has(key)) {
          B.notifiedDoneKeys.add(key);
          toast('Benchmark tamamlandı; sonuç özeti hazır.', { type: 'success', title: 'Test tamamlandı', duration: 4200 });
        }
      }
      B.trackedJobId = null;
      return;
    }
    if (B.status === 'error') {
      B.trackedJobId = null;
      const msg = B.error || B.message || 'Benchmark sırasında bir hata oluştu.';
      const key = `backend:${B.jobId || ''}:${msg}`;
      if (B.lastErrorToastKey !== key) {
        B.lastErrorToastKey = key;
        toast(msg, { type: 'error', title: 'Benchmark tamamlanamadı', duration: 6200 });
      }
    }
  }

  async function fetchStatus(opts) {
    const options = opts || {};
    const seq = ++B.statusSeq;
    const jobArg = (B.jobId !== undefined && B.jobId !== null && String(B.jobId).trim() !== '') ? B.jobId : null;
    try {
      const res = await apiCall('get_benchmark_status', [jobArg]);
      if (seq !== B.statusSeq) return null; // daha yeni bir istek var

      const hadLocalError = !!B.errorLocal;
      B.loading = false;
      B.errorLocal = null;
      B.errorKind = null;
      if (hadLocalError) B.lastErrorToastKey = null;

      applyStatus(res);
      afterStatusApplied();
      render();

      if (B.status === 'running' && !B.errorLocal) schedulePoll(POLL_MS);
      else clearPollTimer();
      return B.data;
    } catch (err) {
      if (seq !== B.statusSeq) return null;
      B.loading = false;
      const msg = errorMessage(err, 'Benchmark durumuna ulaşılamadı.');
      B.errorLocal = msg;
      B.errorKind = options.source || 'status';
      clearPollTimer(); // hata sonrası yoklama durur; kullanıcı "Tekrar Dene" ile yeniden dener
      const key = `local:${B.errorKind}:${msg}`;
      if (B.lastErrorToastKey !== key) {
        B.lastErrorToastKey = key;
        toast(msg, { type: 'error', title: 'Benchmark durumu alınamadı', duration: 6200 });
      }
      render();
      return null;
    }
  }

  function errorMessage(err, fallback) {
    const raw = err && err.message ? String(err.message) : (typeof err === 'string' ? err : '');
    const msg = raw.replace(/^Error:\s*/i, '').trim();
    return msg || fallback || 'Bilinmeyen bir hata oluştu.';
  }

  async function startBenchmark() {
    const alreadyRunning = B.status === 'running' && !hasError();
    if (B.starting || alreadyRunning) return;

    const startId = ++B.startSeq;
    B.statusSeq += 1; // bekleyen durum isteklerini geçersiz kıl
    clearPollTimer();
    B.starting = true;
    B.errorLocal = null;
    B.errorKind = null;
    B.lastErrorToastKey = null;
    B.loading = false;
    render();

    try {
      const res = await apiCall('start_benchmark', []);
      if (startId !== B.startSeq) return;
      const resObj = asObj(res);
      const resStatus = normalizeStatus(resObj.status);

      B.starting = false;
      if (resObj.jobId !== undefined && resObj.jobId !== null && String(resObj.jobId).trim() !== '') {
        B.jobId = String(resObj.jobId).trim();
      }
      B.trackedJobId = B.jobId || '__pending__';
      if (B.jobId) B.notifiedDoneKeys.delete(B.jobId);

      if (resStatus === 'done' || resStatus === 'error') {
        await fetchStatus({ source: 'start' });
        return;
      }

      // Hızlı yanıt: çalışma durumunu hemen göster, ilk durumu kısa süre sonra yokla
      B.status = 'running';
      B.progress = clamp(toNum(resObj.progress) === null ? 0 : toNum(resObj.progress), 0, 100);
      B.stage = normalizeStage(resObj.stage) || 'cpu';
      B.message = textOf(resObj.message, '') || 'Test başlatıldı; ilk ölçümler hazırlanıyor…';
      B.startedAt = toNum(resObj.startedAt);
      B.finishedAt = null;
      B.error = null;
      B.partial = asObjOrNull(resObj.partial);
      B.result = null; // yeni test başladı; önceki sonuç özeti canlı panele devreder
      render();
      schedulePoll(FIRST_POLL_MS);
    } catch (err) {
      if (startId !== B.startSeq) return;
      B.starting = false;
      B.loading = false;
      const msg = errorMessage(err, 'Benchmark başlatılamadı.');
      B.errorLocal = msg;
      B.errorKind = 'start';
      const key = `local:start:${msg}`;
      if (B.lastErrorToastKey !== key) {
        B.lastErrorToastKey = key;
        toast(msg, { type: 'error', title: 'Benchmark başlatılamadı', duration: 6200 });
      }
      render();
    }
  }

  // =========================================================================== hero / ilerleme
  function updateHero() {
    const btn = byId('bm-start-btn');
    const err = hasError();
    const running = isRunningNow();
    const initialLoading = B.loading && !B.data && !B.result && !B.history.length;
    const p = Math.round(effectiveProgress());

    let mode = 'idle';
    if (B.starting) mode = 'starting';
    else if (running) mode = 'running';
    else if (err) mode = 'error';
    else if (initialLoading) mode = 'loading';

    let label = `${icon('play')} <span>Benchmark'ı Başlat</span>`;
    let disabled = false;
    if (mode === 'starting') {
      disabled = true;
      label = '<span class="spinner"></span><span>Başlatılıyor…</span>';
    } else if (mode === 'running') {
      disabled = true;
      label = `<span class="spinner"></span><span>Test sürüyor… %${p}</span>`;
    } else if (mode === 'error') {
      label = `${icon('refresh')} <span>Tekrar Dene</span>`;
    } else if (mode === 'loading') {
      disabled = true;
      label = '<span class="spinner"></span><span>Durum alınıyor…</span>';
    }

    setHtml(btn, 'start-btn', label);
    if (btn) {
      if (btn.disabled !== disabled) btn.disabled = disabled;
      const busy = disabled && mode !== 'loading';
      if (btn.getAttribute('aria-busy') !== (busy ? 'true' : 'false')) btn.setAttribute('aria-busy', busy ? 'true' : 'false');
      btn.classList.toggle('is-busy', busy);
    }

    const showProgress = B.starting || running;
    const prog = byId('bm-hero-progress');
    if (prog && prog.hidden === showProgress) prog.hidden = !showProgress;
    if (showProgress) {
      const msg = B.starting ? 'Test hazırlanıyor…' : (B.message || `${currentStageLabel()} aşaması ölçülüyor…`);
      setText('bm-progress-text', msg);
      setText('bm-progress-pct', `%${p}`);
      const fill = byId('bm-progress-fill');
      if (fill) {
        const w = `${p}%`;
        if (fill.style.width !== w) fill.style.width = w;
      }
      setAttr('bm-hero-bar', 'aria-valuenow', p);
    }

    renderStages();
  }

  function renderStages() {
    const el = byId('bm-stages');
    if (!el) return;
    const err = hasError();
    let mode = 'idle';
    let index = -1;
    if (err) {
      mode = 'error';
      index = Math.min(STAGES.length - 1, stageIndexFor(B.stage, effectiveProgress()));
    } else if (B.status === 'done' || (B.result && !B.starting && !isRunningNow())) {
      mode = 'done';
    } else if (B.starting) {
      mode = 'running';
      index = 0;
    } else if (B.status === 'running') {
      mode = 'running';
      index = stageIndexFor(B.stage, effectiveProgress());
    }

    const parts = [];
    STAGES.forEach((st, i) => {
      let state = 'pending';
      if (mode === 'done') state = 'done';
      else if (mode === 'running') {
        if (i < index) state = 'done';
        else if (i === index) state = 'active';
      } else if (mode === 'error') {
        if (i < index) state = 'done';
        else if (i === index) state = 'error';
      }
      const dotIcon = state === 'done' ? icon('check') : state === 'error' ? icon('x') : icon(st.icon);
      const current = state === 'active' ? ' aria-current="step"' : '';
      parts.push(`<span class="bm-stage is-${state}" data-stage="${st.key}" role="listitem"${current}><span class="bm-stage-dot">${dotIcon}</span><span class="bm-stage-label">${escapeHtml(st.label)}</span></span>`);
      if (i < STAGES.length - 1) parts.push(`<span class="bm-stage-sep" aria-hidden="true">${icon('chevron-right')}</span>`);
    });
    setHtml(el, 'stages', parts.join(''));
  }

  // =========================================================================== hata / canlı / boş
  function renderError() {
    const el = byId('bm-error');
    if (!el) return;
    const backendErr = B.status === 'error' ? (B.error || B.message || 'Benchmark sırasında bilinmeyen bir hata oluştu.') : null;
    const msg = B.errorLocal || backendErr;
    let html = '';

    if (msg) {
      const isBackend = !B.errorLocal && B.status === 'error';
      const title = isBackend ? 'Benchmark tamamlanamadı' : (B.errorKind === 'start' ? 'Benchmark başlatılamadı' : 'Benchmark durumu alınamadı');
      const apiHint = /bulunamadı|not found|404|405|failed to fetch|sunucu hatası|bağlantı/i.test(String(msg))
        ? `<p class="bm-notice-hint">${escapeHtml('Arka uçtaki benchmark servisine ulaşılamadı. API bu sürümde etkin değilse uygulamayı güncel sürümle yeniden başlatmayı deneyin.')}</p>`
        : '';
      html = `<div class="bm-notice bm-notice-error" role="alert">
        <span class="bm-notice-ico">${icon('alert-triangle')}</span>
        <div class="bm-notice-body">
          <b>${escapeHtml(title)}</b>
          <p>${escapeHtml(String(msg))}</p>
          ${apiHint}
          <div class="bm-notice-actions">
            <button class="btn btn-primary btn-sm" type="button" data-action="start">${icon('refresh')} Tekrar Dene</button>
            <button class="btn btn-sm" type="button" data-action="refresh">${icon('activity')} Durumu Yenile</button>
          </div>
        </div>
      </div>`;
    } else if (B.status === 'done' && !B.result) {
      html = `<div class="bm-notice bm-notice-warn" role="status">
        <span class="bm-notice-ico">${icon('alert-triangle')}</span>
        <div class="bm-notice-body">
          <b>Sonuç verisi bulunamadı</b>
          <p>Test tamamlandı olarak raporlandı ancak sonuç paketi boş geldi. Durumu yenileyerek tekrar deneyebilirsin.</p>
          <div class="bm-notice-actions">
            <button class="btn btn-sm" type="button" data-action="refresh">${icon('refresh')} Durumu Yenile</button>
          </div>
        </div>
      </div>`;
    }

    el.hidden = !html;
    setHtml(el, 'error', html);
  }

  function liveCardHtml(iconName, title, info) {
    const data = info || {};
    const pending = !!data.pending;
    return `<div class="bm-lm${pending ? ' is-pending' : ''}">
      <span class="bm-lm-ico">${icon(iconName)}</span>
      <div class="bm-lm-body">
        <span>${escapeHtml(title)}</span>
        <b>${escapeHtml(data.value || 'Ölçülüyor…')}</b>
        <small>${escapeHtml(data.sub || 'Ölçüm bekleniyor')}</small>
      </div>
    </div>`;
  }

  function liveMetricsHtml(partial) {
    const p = asObj(partial);

    // CPU
    let cpuInfo = { pending: true, value: 'Ölçülüyor…', sub: 'Tek çekirdek puanı bekleniyor' };
    const pc = asObj(p.cpu);
    if (hasNum(pc.singleCoreScore)) {
      const bits = [];
      if (hasNum(pc.multiCoreScore)) bits.push(`Çok: ${fmtScore(pc.multiCoreScore)}`);
      else if (hasNum(pc.loadAvgPercent)) bits.push(`Yük ${fmtPercent(pc.loadAvgPercent, 0)}`);
      cpuInfo = { pending: false, value: `${fmtScore(pc.singleCoreScore)} puan`, sub: `Tek çekirdek${bits.length ? ` · ${bits.join(' · ')}` : ''}` };
    } else if (hasNum(pc.multiCoreScore)) {
      cpuInfo = { pending: false, value: `${fmtScore(pc.multiCoreScore)} puan`, sub: 'Çok çekirdek puanı' };
    } else if (hasNum(pc.loadAvgPercent)) {
      cpuInfo = { pending: false, value: fmtPercent(pc.loadAvgPercent, 1), sub: 'Anlık CPU yükü' };
    } else if (hasNum(pc.peakLoadPercent)) {
      cpuInfo = { pending: false, value: fmtPercent(pc.peakLoadPercent, 1), sub: 'Tepe CPU yükü' };
    }

    // Bellek
    let memInfo = { pending: true, value: 'Ölçülüyor…', sub: 'Bellek hızı bekleniyor' };
    const pm = asObj(p.memory);
    if (hasNum(pm.readMBps)) {
      const bits = [];
      if (hasNum(pm.writeMBps)) bits.push(`Yazma ${fmtMBps(pm.writeMBps)}`);
      if (hasNum(pm.copyMBps)) bits.push(`Kopyalama ${fmtMBps(pm.copyMBps)}`);
      memInfo = { pending: false, value: fmtMBps(pm.readMBps), sub: `Okuma${bits.length ? ` · ${bits.join(' · ')}` : ''}` };
    } else if (hasNum(pm.writeMBps)) {
      memInfo = { pending: false, value: fmtMBps(pm.writeMBps), sub: 'Yazma hızı' };
    } else if (hasNum(pm.copyMBps)) {
      memInfo = { pending: false, value: fmtMBps(pm.copyMBps), sub: 'Kopyalama hızı' };
    } else if (hasNum(pm.percent)) {
      memInfo = { pending: false, value: fmtPercent(pm.percent, 1), sub: 'Bellek kullanımı' };
    }

    // Disk
    let diskInfo = { pending: true, value: 'Ölçülüyor…', sub: 'Disk testi bekleniyor' };
    const partialDisks = Array.isArray(p.disks) ? p.disks.filter(isObj) : [];
    const pd = partialDisks.find((d) => d.skipped !== true && (hasNum(d.readMBps) || hasNum(d.writeMBps) || hasNum(d.latencyMs))) || partialDisks[0];
    if (pd) {
      const dev = textOf(pd.device, 'Disk');
      if (pd.skipped === true) {
        diskInfo = { pending: false, value: 'Atlandı', sub: `${dev} · ${textOf(pd.error || pd.reason, 'test edilmedi')}` };
      } else if (hasNum(pd.readMBps)) {
        const bits = [];
        if (hasNum(pd.writeMBps)) bits.push(`Yazma ${fmtMBps(pd.writeMBps)}`);
        diskInfo = { pending: false, value: fmtMBps(pd.readMBps), sub: `${dev} · Okuma${bits.length ? ` · ${bits.join(' · ')}` : ''}` };
      } else if (hasNum(pd.writeMBps)) {
        diskInfo = { pending: false, value: fmtMBps(pd.writeMBps), sub: `${dev} · Yazma` };
      } else if (hasNum(pd.latencyMs)) {
        diskInfo = { pending: false, value: fmtMs(pd.latencyMs), sub: `${dev} · Gecikme` };
      } else if (hasNum(pd.percent)) {
        diskInfo = { pending: false, value: fmtPercent(pd.percent, 0), sub: `${dev} · Doluluk` };
      }
    }

    // Ağ & Ping
    let netInfo = { pending: true, value: 'Ölçülüyor…', sub: 'Ping ve hız testi bekleniyor' };
    const pn = asObj(p.network);
    const pings = Array.isArray(pn.pings) ? pn.pings.filter(isObj) : [];
    const okPing = pings.find((x) => x.ok !== false && hasNum(x.avgMs));
    if (okPing) {
      const bits = [];
      if (hasNum(pn.activeDownMbps)) bits.push(`${fmtMbps(pn.activeDownMbps)} indirme`);
      netInfo = { pending: false, value: fmtMs(okPing.avgMs), sub: `${textOf(okPing.label, textOf(okPing.target, 'Ping'))} · ort. ping${bits.length ? ` · ${bits.join(' · ')}` : ''}` };
    } else if (pings.length) {
      netInfo = { pending: false, value: 'Erişilemiyor', sub: 'Ping hedeflerine ulaşılamadı' };
    } else if (hasNum(pn.activeDownMbps) || hasNum(pn.activeUpMbps)) {
      netInfo = hasNum(pn.activeDownMbps)
        ? { pending: false, value: fmtMbps(pn.activeDownMbps), sub: 'Aktif indirme hızı' }
        : { pending: false, value: fmtMbps(pn.activeUpMbps), sub: 'Aktif yükleme hızı' };
    } else if (hasNum(pn.downloadMbps)) {
      netInfo = { pending: false, value: fmtMbps(pn.downloadMbps), sub: 'İnternet indirme hızı' };
    }

    return [
      liveCardHtml('cpu', 'İşlemci', cpuInfo),
      liveCardHtml('memory', 'Bellek', memInfo),
      liveCardHtml('hard-drive', 'Disk', diskInfo),
      liveCardHtml('globe', 'Ağ & Ping', netInfo)
    ].join('');
  }

  function liveHtml() {
    const p = Math.round(effectiveProgress());
    const starting = B.starting;
    const stageLabel = starting ? 'Hazırlık' : stageLabelFor(B.stage, p);
    const stageIcon = starting ? 'activity' : stageIconFor(B.stage, p);
    const msg = starting ? 'Test isteği arka uca gönderiliyor; ölçümler birazdan başlayacak.' : (B.message || `${stageLabel} aşaması ölçülüyor…`);
    const metrics = liveMetricsHtml(B.partial);
    return `<section class="bm-live bm-card" role="status" aria-live="polite">
      <div class="bm-live-head">
        <span class="bm-live-ico">${starting ? '<span class="spinner"></span>' : icon(stageIcon)}</span>
        <div class="bm-live-copy">
          <span class="bm-eyebrow">${starting ? 'Hazırlanıyor' : 'Canlı Ölçüm'}</span>
          <h3>${starting ? 'Benchmark başlatılıyor' : 'Test sürüyor'}</h3>
          <p id="bm-live-message">${escapeHtml(msg)}</p>
        </div>
        <div class="bm-live-pct" aria-label="İlerleme yüzdesi">
          <b>%${p}</b>
          <span>${escapeHtml(stageLabel)}</span>
        </div>
      </div>
      <div class="bm-progress-bar bm-progress-bar-lg" role="progressbar" aria-label="Canlı benchmark ilerlemesi" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${p}"><span style="width:${p}%"></span></div>
      <div class="bm-live-metrics">${metrics}</div>
    </section>`;
  }

  function emptyHtml(options) {
    const opts = options || {};
    const title = opts.title || 'Henüz benchmark çalıştırılmadı';
    const desc = opts.desc || 'Tek tıkla CPU, bellek, disk ve ağ performansını ölç; genel skorunu gör ve önceki testlerinle karşılaştır.';
    const preview = [
      { icon: 'cpu', tone: 'accent', title: 'İşlemci', desc: 'Tek ve çok çekirdek puanı, hızlanma, iş parçacığı yükü ve sıcaklık.' },
      { icon: 'memory', tone: 'info', title: 'Bellek', desc: 'Okuma, yazma ve kopyalama hızı; gecikme ve bellek baskısı.' },
      { icon: 'hard-drive', tone: 'good', title: 'Disk', desc: 'Okuma/yazma hızı, gecikme, doluluk ve güvenli test boyutu.' },
      { icon: 'globe', tone: 'warn', title: 'Ağ & Ping', desc: 'Aktif hız, internet indirme, link hızı; hedef bazlı ping ve paket kaybı.' }
    ].map((c) => `<div class="bm-preview-card bm-tone-${c.tone}">
      <span class="bm-preview-ico">${icon(c.icon)}</span>
      <b>${escapeHtml(c.title)}</b>
      <p>${escapeHtml(c.desc)}</p>
    </div>`).join('');

    return `<section class="bm-empty bm-card">
      <div class="empty-state bm-empty-state">
        <span class="empty-icon">${icon('benchmark')}</span>
        <b>${escapeHtml(title)}</b>
        <p>${escapeHtml(desc)}</p>
      </div>
      <div class="bm-preview-grid">${preview}</div>
      <p class="bm-empty-hint">${icon('info')} <span>Test sırasında geçici dosyalar kullanılır ve işlem sonunda otomatik olarak silinir.</span></p>
    </section>`;
  }

  function renderLive() {
    const el = byId('bm-live');
    if (!el) return;
    const err = hasError();
    const running = B.status === 'running' && !err;
    const showLive = B.starting || running;
    let html = '';

    if (showLive) {
      html = liveHtml();
    } else if (B.result) {
      html = '';
    } else if (err) {
      // Hata kutusu ve "Tekrar Dene" butonu yeterli; yanıltıcı boş durum göstermeyiz.
      html = '';
    } else if (B.status === 'done' && !B.result) {
      html = emptyHtml({
        title: 'Sonuç paketi alınamadı',
        desc: 'Test tamamlandı ancak gösterilecek sonuç verisi gelmedi. Durumu yenileyebilir veya yeni bir test başlatabilirsin.'
      });
    } else if (B.loading && !B.data && !B.history.length) {
      html = `<section class="bm-loading bm-card" role="status" aria-live="polite">
        <span class="spinner lg"></span>
        <div><b>Benchmark durumu alınıyor…</b><span>Son test sonucu ve geçmiş kayıtlar arka uçtan isteniyor.</span></div>
      </section>`;
    } else {
      html = emptyHtml();
    }

    el.hidden = !html;
    setHtml(el, 'live', html);
  }

  // =========================================================================== sonuç — ortak parçalar
  function ringHtml(value) {
    const n = toNum(value);
    const pct = n === null ? 0 : clamp(n, 0, 100);
    const aria = n === null ? 'Genel skor yok' : `Genel skor ${num(clamp(n, 0, 100), 0)} / 100`;
    return `<div class="bm-ring" role="img" aria-label="${escapeHtml(aria)}">
      <svg viewBox="0 0 120 120" aria-hidden="true" focusable="false">
        <circle class="bm-ring-track" cx="60" cy="60" r="52"></circle>
        <circle class="bm-ring-fill" cx="60" cy="60" r="52" pathLength="100" stroke-dasharray="100" stroke-dashoffset="${100 - pct}"></circle>
      </svg>
      <div class="bm-ring-center"><b>${n === null ? '—' : num(clamp(n, 0, 100), 0)}</b><span>/ 100</span></div>
    </div>`;
  }

  function headScoreHtml(value) {
    const n = toNum(value);
    if (n === null) return '';
    return `<span class="bm-head-score bm-tone-${toneForScore(n)}"><b>${fmtScore(n)}</b><small>/100</small></span>`;
  }

  function kvRow(label, value) {
    return `<div class="bm-kv"><span>${escapeHtml(label)}</span><b>${escapeHtml(String(value))}</b></div>`;
  }

  function tileHtml(label, value, options) {
    const o = options || {};
    const cls = `bm-tile${o.text ? ' is-text' : ''}`;
    return `<div class="${cls}"><span>${escapeHtml(label)}</span><b>${escapeHtml(String(value))}</b></div>`;
  }

  function sectionHeadHtml(iconName, title, subtitle, extra) {
    return `<div class="bm-section-head">
      <span class="bm-section-ico">${icon(iconName)}</span>
      <div><h3>${escapeHtml(title)}</h3>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}</div>
      ${extra || ''}
    </div>`;
  }

  // =========================================================================== sonuç — genel bakış
  function subScoreCard(iconName, label, value, extra) {
    const n = toNum(value);
    const pct = n === null ? 0 : clamp(n, 0, 100);
    return `<div class="bm-subcard bm-tone-${toneForScore(n)}">
      <div class="bm-subcard-head">
        <span class="bm-subcard-ico">${icon(iconName)}</span>
        <span class="bm-subcard-label">${escapeHtml(label)}</span>
        <span class="bm-subcard-score">${n === null ? '—' : num(pct, 0)}<small>/100</small></span>
      </div>
      <div class="bm-bar"><span style="width:${pct}%"></span></div>
      <div class="bm-subcard-foot">${escapeHtml(extra || 'Bileşen puanı')}</div>
    </div>`;
  }

  function overviewHtml(result, score, sections) {
    const total = toNum(score.total);
    const tone = toneForScore(total);
    const grade = textOf(score.grade, '');
    const rating = textOf(score.rating, '');
    const title = rating || 'Benchmark Sonucu';
    const summary = textOf(result.summary, '') || 'Test tamamlandı; ayrıntılı ölçümler aşağıda listeleniyor.';
    const when = toNum(result.finishedAt) !== null ? toNum(result.finishedAt) : toNum(result.startedAt);
    const dateText = fmtDate(when, true);

    const c = asObj(sections.cpu);
    const m = asObj(sections.memory);
    const n = asObj(sections.network);
    const disks = Array.isArray(sections.disks) ? sections.disks.filter(isObj) : [];
    const pings = Array.isArray(n.pings) ? n.pings.filter(isObj) : [];

    const cpuExtra = (hasNum(c.singleCoreScore) || hasNum(c.multiCoreScore))
      ? `Tek ${fmtScore(c.singleCoreScore)} · Çok ${fmtScore(c.multiCoreScore)}`
      : 'Bileşen puanı';
    const memExtra = hasNum(m.percent) ? `${fmtPercent(m.percent, 0)} kullanım` : 'Bileşen puanı';
    const firstDisk = disks.find((d) => d.skipped !== true) || disks[0];
    const diskExtra = firstDisk
      ? `${textOf(firstDisk.device, 'Disk')} · ${fmtMBps(firstDisk.readMBps)} okuma`
      : (disks.length ? `${fmtNum(disks.length)} disk` : 'Bileşen puanı');
    const firstPing = pings.find((p) => p.ok !== false && hasNum(p.avgMs));
    const netExtra = firstPing
      ? `Ort. ping ${fmtMs(firstPing.avgMs)}`
      : (hasNum(n.activeDownMbps) ? `Aktif indirme ${fmtMbps(n.activeDownMbps)}` : 'Bileşen puanı');

    const gradeHtml = grade
      ? `<span class="bm-grade-badge bm-tone-${tone}">${icon('sparkles')} <b>${escapeHtml(grade)}</b> notu</span>`
      : `<span class="bm-grade-badge bm-tone-muted">${icon('minus')} Not —</span>`;

    return `<section class="bm-overview bm-card bm-tone-${tone}" aria-label="Genel benchmark sonucu">
      <div class="bm-overview-main">
        ${ringHtml(total)}
        <div class="bm-overview-copy">
          <span class="bm-eyebrow">${icon('sparkles')} Genel Sonuç</span>
          <div class="bm-overview-title-row">
            <h3>${escapeHtml(title)}</h3>
            ${gradeHtml}
          </div>
          <p class="bm-summary-text">${escapeHtml(summary)}</p>
          <div class="bm-summary-meta">
            <span class="bm-meta-pill">${icon('clock')} Test süresi <b>${escapeHtml(fmtDuration(result.durationMs))}</b></span>
            <span class="bm-meta-pill">${icon('activity')} Tarih <b>${escapeHtml(dateText)}</b></span>
          </div>
        </div>
      </div>
      <div class="bm-subscores">
        ${subScoreCard('cpu', 'CPU', score.cpu, cpuExtra)}
        ${subScoreCard('memory', 'Bellek', score.memory, memExtra)}
        ${subScoreCard('hard-drive', 'Disk', score.disk, diskExtra)}
        ${subScoreCard('globe', 'Ağ', score.network, netExtra)}
      </div>
    </section>`;
  }

  // =========================================================================== sonuç — karşılaştırma / darboğaz / sıcaklık
  function deltaChipHtml(value, label) {
    const n = toNum(value);
    if (n === null) return '';
    const cls = n > 0 ? 'is-up' : n < 0 ? 'is-down' : 'is-flat';
    return `<span class="bm-delta-chip ${cls}">${icon(deltaIcon(n))}<span>${escapeHtml(label)}</span><b>${escapeHtml(fmtSigned(n))}</b></span>`;
  }

  function comparisonHtml(result) {
    const cmp = asObj(result.comparison);
    const prev = asObjOrNull(cmp.previous);
    const deltaTotal = toNum(cmp.deltaTotal);
    const text = textOf(cmp.text, '');
    const head = sectionHeadHtml('chart', 'Önceki Testlerle Karşılaştırma', prev ? 'Son skorun önceki testle kıyaslanıyor.' : 'İlk testin referans noktan olacak.');

    if (!prev) {
      return `<section class="bm-insight bm-card bm-compare bm-tone-accent">
        ${head}
        <div class="bm-first-test">${icon('sparkles')}<p>${escapeHtml(text || 'Bu ilk benchmark testin. Sonraki testlerde skor değişimini burada karşılaştıracağız.')}</p></div>
      </section>`;
    }

    const prevScore = toNum(prev.totalScore);
    const prevGrade = textOf(prev.grade, '');
    const dTone = deltaTone(deltaTotal);
    const breakdown = cmp.deltaBreakdown;
    const chips = [
      deltaChipHtml(pickDelta(breakdown, 'cpu'), 'CPU'),
      deltaChipHtml(pickDelta(breakdown, 'memory'), 'Bellek'),
      deltaChipHtml(pickDelta(breakdown, 'disk'), 'Disk'),
      deltaChipHtml(pickDelta(breakdown, 'network'), 'Ağ')
    ].filter(Boolean).join('');
    const hasDelta = hasNum(deltaTotal);

    return `<section class="bm-insight bm-card bm-compare bm-tone-accent">
      ${head}
      <div class="bm-compare-top">
        <div class="bm-prev-score">
          <span>Önceki skor</span>
          <div><b>${prevScore === null ? '—' : num(clamp(prevScore, 0, 100), 0)}</b>${prevGrade ? `<span class="bm-prev-grade">${escapeHtml(prevGrade)}</span>` : ''}</div>
          <small>${escapeHtml(prev.ts ? fmtDate(prev.ts, true) : 'Tarih belirtilmedi')}</small>
        </div>
        <div class="bm-delta-total bm-delta-${dTone}">
          <span>Toplam değişim</span>
          <b>${hasDelta ? `${icon(deltaIcon(deltaTotal))} ${escapeHtml(fmtSigned(deltaTotal))}` : '—'}</b>
        </div>
      </div>
      ${chips ? `<div class="bm-delta-chips" aria-label="Alt skor değişimleri">${chips}</div>` : ''}
      ${text ? `<p class="bm-compare-text">${escapeHtml(text)}</p>` : ''}
    </section>`;
  }

  function bottleneckHtml(result) {
    const b = asObjOrNull(result.bottleneck);
    if (!b) {
      return `<section class="bm-insight bm-card bm-bn bm-tone-good">
        ${sectionHeadHtml('shield-check', 'En Çok Zorlanan Parça', 'Bileşenler arasındaki denge')}
        <div class="bm-first-test">${icon('check-circle')}<p>Belirgin bir darboğaz görülmüyor; tüm bileşenler dengeli görünüyor.</p></div>
      </section>`;
    }
    const sc = toNum(b.score);
    const tone = sc === null ? 'warn' : toneForScore(sc);
    const typeKey = textOf(b.type, '').toLowerCase();
    const typeLabel = TYPE_LABELS[typeKey] || textOf(b.type, 'Darboğaz');
    const ico = TYPE_ICONS[typeKey] || 'alert-triangle';
    const title = textOf(b.title, '') || `${typeLabel} darboğazı`;
    const detail = textOf(b.detail, '') || 'Bu bileşen diğerlerine göre daha düşük performans gösteriyor.';

    return `<section class="bm-insight bm-card bm-bn bm-tone-${tone}">
      ${sectionHeadHtml('alert-triangle', 'En Çok Zorlanan Parça', 'Sistemin en çok sınırlayan bileşeni')}
      <div class="bm-bn-main">
        <span class="bm-bn-ico">${icon(ico)}</span>
        <div class="bm-bn-copy">
          <span class="bm-type-tag">${escapeHtml(typeLabel)}</span>
          <h4>${escapeHtml(title)}</h4>
          <p>${escapeHtml(detail)}</p>
        </div>
        ${sc === null ? '' : `<div class="bm-bn-score"><b>${num(clamp(sc, 0, 100), 0)}</b><small>/ 100 skor</small></div>`}
      </div>
    </section>`;
  }

  function resolveHottest(result) {
    const h = asObjOrNull(result.hottest);
    if (h) {
      const val = toNum(h.value);
      const label = textOf(h.label, '');
      if (val !== null || label) return { label: label || 'Sıcaklık', value: val, estimated: h.estimated === true };
    }
    const temp = asObj(asObj(result.sections).cpu).temperature;
    if (isObj(temp)) {
      const peak = toNum(temp.peak);
      const end = toNum(temp.end);
      const val = peak !== null ? peak : end;
      if (val !== null) {
        return { label: 'CPU · Tepe', value: val, estimated: temp.estimated === true };
      }
    }
    return null;
  }

  function hottestHtml(result) {
    const h = resolveHottest(result);
    if (!h) {
      return `<section class="bm-insight bm-card bm-hot bm-tone-muted">
        ${sectionHeadHtml('thermometer', 'Sıcaklık Odağı', 'Test sırasındaki ısı durumu')}
        <div class="bm-first-test">${icon('thermometer')}<p>Bu testte sıcaklık bilgisi sağlanmadı. Gerçek sensör verisi olmadan sıcaklık tahmini gösterilmez.</p></div>
      </section>`;
    }
    const val = h.value;
    const tone = h.estimated ? 'warn' : (val !== null && val >= 85 ? 'bad' : val !== null && val >= 70 ? 'warn' : 'good');
    const badge = h.estimated
      ? `<span class="bm-est-badge">${icon('info')} Tahmini</span>`
      : `<span class="bm-real-badge">${icon('thermometer')} Sensör ölçümü</span>`;
    const note = h.estimated
      ? 'Gerçek sıcaklık sensörü okunamadığı için bu değer yük altındaki ısıyı gösteren "Tahmini Yük Isısı" hesabıdır.'
      : 'Bu değer test sırasında sıcaklık sensöründen raporlanan ölçümdür.';

    return `<section class="bm-insight bm-card bm-hot bm-tone-${tone}">
      ${sectionHeadHtml('thermometer', 'Sıcaklık Odağı', h.estimated ? 'Tahmini Yük Isısı — sensör verisi değil' : 'Test sırasındaki en yüksek sıcaklık')}
      <div class="bm-hot-main">
        <div class="bm-hot-temp">
          <span class="bm-hot-ico">${icon('thermometer')}</span>
          <div class="bm-hot-val"><b>${val === null ? '—' : num(val, 1)}</b><span>°C</span></div>
        </div>
        <div class="bm-hot-copy">
          <h4>${escapeHtml(h.label)}</h4>
          ${badge}
        </div>
      </div>
      <p class="bm-hot-note">${escapeHtml(note)}</p>
    </section>`;
  }

  // =========================================================================== sonuç — ayrıntı kartları
  function cpuHtml(rawCpu, score) {
    const c = asObj(rawCpu);
    const scoreVal = toNum(score.cpu);
    const cardTone = scoreVal === null ? 'accent' : toneForScore(scoreVal);
    const name = textOf(c.name, '') || 'Tek çekirdek ve çok çekirdek performansı';
    const hasTemp = isObj(c.temperature);
    const temp = asObj(c.temperature);
    const estimated = hasTemp && temp.estimated === true;
    const tStart = toNum(temp.start);
    const tEnd = toNum(temp.end);
    const tPeak = toNum(temp.peak);
    let tDelta = toNum(temp.delta);
    if (tDelta === null && tStart !== null && tEnd !== null) tDelta = tEnd - tStart;
    const tempLabel = textOf(temp.label, '');
    const tempSource = textOf(temp.source, '');
    const tempTitle = estimated ? 'Tahmini Yük Isısı' : 'Sıcaklık';

    const notes = [];
    if (!hasTemp) notes.push('Sıcaklık verisi sağlanmadı.');
    else {
      if (estimated) notes.push(`${tempLabel || 'Tahmini Yük Isısı'} — gerçek sensör okunamadığı için bu değer yük altındaki ısı tahminidir.`);
      else if (tempLabel) notes.push(tempLabel);
      if (tempSource && tempSource !== tempLabel) notes.push(`Kaynak: ${tempSource}`);
    }

    return `<section class="bm-detail bm-card bm-tone-${cardTone}">
      ${`<div class="bm-detail-head">
        <span class="bm-detail-ico">${icon('cpu')}</span>
        <div class="bm-detail-title"><h3>İşlemci</h3><p>${escapeHtml(name)}</p></div>
        ${headScoreHtml(scoreVal)}
      </div>`}
      <div class="bm-duo">
        <div class="bm-metric-tile">
          <span>Tek Çekirdek</span>
          <b>${fmtScore(c.singleCoreScore)}</b>
          <small>${hasNum(c.singleCoreOpsPerSec) ? `${fmtNum(c.singleCoreOpsPerSec)} işlem/sn` : 'puan / 100'}</small>
        </div>
        <div class="bm-metric-tile">
          <span>Çok Çekirdek</span>
          <b>${fmtScore(c.multiCoreScore)}</b>
          <small>${hasNum(c.multiCoreOpsPerSec) ? `${fmtNum(c.multiCoreOpsPerSec)} işlem/sn` : 'puan / 100'}</small>
        </div>
      </div>
      <div class="bm-temp-box${estimated ? ' is-estimated' : ''}">
        <div class="bm-temp-head">
          <span class="bm-temp-title">${icon('thermometer')} ${escapeHtml(tempTitle)}</span>
          ${estimated ? `<span class="bm-est-badge">${icon('info')} Tahmini</span>` : ''}
        </div>
        <div class="bm-temp-grid">
          <div><span>Başlangıç</span><b>${fmtTemp(tStart)}</b></div>
          <div><span>Bitiş</span><b>${fmtTemp(tEnd)}</b></div>
          <div><span>Tepe</span><b>${fmtTemp(tPeak)}</b></div>
          <div><span>Fark</span><b>${fmtTempDelta(tDelta)}</b></div>
        </div>
        ${notes.length ? `<p class="bm-temp-note">${escapeHtml(notes.join(' · '))}</p>` : ''}
      </div>
      <div class="bm-rows">
        ${kvRow('Hızlanma', hasNum(c.speedup) ? `×${num(c.speedup, 1)}` : '—')}
        ${kvRow('İş parçacığı', hasNum(c.threadsUsed) ? fmtNum(c.threadsUsed) : '—')}
        ${kvRow('Ortalama yük', fmtPercent(c.loadAvgPercent, 1))}
        ${kvRow('Tepe yük', fmtPercent(c.peakLoadPercent, 1))}
      </div>
    </section>`;
  }

  function memoryHtml(rawMem, score) {
    const m = asObj(rawMem);
    const scoreVal = toNum(score.memory);
    const cardTone = scoreVal === null ? 'accent' : toneForScore(scoreVal);
    const pctVal = toNum(m.percent);
    const pct = pctVal === null ? 0 : clamp(pctVal, 0, 100);
    const press = pressureInfo(m);
    const hasCap = hasNum(m.total) || hasNum(m.used) || hasNum(m.available);
    const extraPct = hasNum(m.pressurePercent) ? ` (${fmtPercent(m.pressurePercent, 0)})` : '';
    const memTitle = 'Bellek (RAM)';

    return `<section class="bm-detail bm-card bm-tone-${cardTone}">
      <div class="bm-detail-head">
        <span class="bm-detail-ico">${icon('memory')}</span>
        <div class="bm-detail-title"><h3>${escapeHtml(memTitle)}</h3><p>Kapasite, bant genişliği ve bellek baskısı</p></div>
        ${headScoreHtml(scoreVal)}
      </div>
      <div class="bm-mem-usage">
        <div class="bm-usage-top">
          <div class="bm-usage-big"><b>${fmtPercent(m.percent, 1)}</b><span>kullanım</span></div>
          <span class="bm-pressure-badge bm-tone-${press.tone}">${icon('gauge')} Bellek baskısı: ${escapeHtml(press.label)}</span>
        </div>
        <div class="bm-bar bm-bar-lg bm-tone-${toneForUsage(pctVal)}"><span style="width:${pct}%"></span></div>
        ${hasCap ? `<p class="bm-meta-line">${escapeHtml(fmtCapacity(m.used))} kullanılıyor · ${escapeHtml(fmtCapacity(m.available))} kullanılabilir</p>` : ''}
      </div>
      <div class="bm-tile-grid bm-mem-tiles">
        ${tileHtml('Toplam', fmtCapacity(m.total))}
        ${tileHtml('Kullanılan', fmtCapacity(m.used))}
        ${tileHtml('Boş', fmtCapacity(m.available))}
      </div>
      <div class="bm-rows">
        ${kvRow('Okuma hızı', fmtMBps(m.readMBps))}
        ${kvRow('Yazma hızı', fmtMBps(m.writeMBps))}
        ${kvRow('Kopyalama hızı', fmtMBps(m.copyMBps))}
        ${kvRow('Gecikme', hasNum(m.latencyNs) ? `${num(m.latencyNs, 1)} ns` : '—')}
        ${kvRow('Bellek baskısı', `${press.label}${extraPct}`)}
      </div>
    </section>`;
  }

  function diskItemHtml(d) {
    const skipped = d.skipped === true;
    const err = textOf(d.error, '') || textOf(d.reason, '');
    const device = textOf(d.device, 'Disk');
    const mount = textOf(d.mountpoint, '');
    const label = textOf(d.label, '');
    const subParts = [];
    if (mount && mount !== device) subParts.push(mount);
    if (label) subParts.push(label);
    const sub = subParts.join(' · ') || 'Depolama birimi';
    const pctVal = toNum(d.percent);
    const pct = pctVal === null ? 0 : clamp(pctVal, 0, 100);
    const hasCap = hasNum(d.total) || hasNum(d.used) || hasNum(d.free);
    const tags = [
      headScoreHtml(d.score),
      skipped ? `<span class="badge badge-warn">${icon('minus')} Atlandı</span>` : (err ? `<span class="badge badge-bad">${icon('alert-triangle')} Hata</span>` : '')
    ].filter(Boolean).join('');

    const reason = (skipped || err)
      ? `<div class="bm-disk-reason">${icon('info')}<span>${escapeHtml(err || 'Bu disk test edilmedi; neden belirtilmedi.')}</span></div>`
      : '';

    if (skipped) {
      return `<div class="bm-disk is-skipped">
        <div class="bm-disk-head">
          <div class="bm-disk-name"><span class="bm-disk-ico">${icon('hard-drive')}</span><div><b>${escapeHtml(device)}</b><small>${escapeHtml(sub)}</small></div></div>
          <div class="bm-disk-tags">${tags}</div>
        </div>
        ${reason}
      </div>`;
    }

    const capLine = hasCap
      ? `<p class="bm-meta-line">${escapeHtml(fmtCapacity(d.used))} kullanılan · ${escapeHtml(fmtCapacity(d.free))} boş · ${escapeHtml(fmtCapacity(d.total))} toplam</p>`
      : '';

    return `<div class="bm-disk">
      <div class="bm-disk-head">
        <div class="bm-disk-name"><span class="bm-disk-ico">${icon('hard-drive')}</span><div><b>${escapeHtml(device)}</b><small>${escapeHtml(sub)}</small></div></div>
        <div class="bm-disk-tags">${tags}</div>
      </div>
      ${reason}
      <div class="bm-tile-grid bm-disk-stats">
        ${tileHtml('Okuma', fmtMBps(d.readMBps))}
        ${tileHtml('Yazma', fmtMBps(d.writeMBps))}
        ${tileHtml('Gecikme', fmtMs(d.latencyMs))}
        ${tileHtml('Test boyutu', fmtTestedMb(d.testedMB))}
      </div>
      <div class="bm-disk-usage">
        <div class="bm-usage-line"><span>Doluluk</span><b>${fmtPercent(d.percent, 1)}</b></div>
        <div class="bm-bar bm-tone-${toneForUsage(pctVal)}"><span style="width:${pct}%"></span></div>
        ${capLine}
      </div>
    </div>`;
  }

  function disksHtml(rawDisks, score) {
    const disks = Array.isArray(rawDisks) ? rawDisks.filter(isObj) : [];
    const scoreVal = toNum(score.disk);
    const cardTone = scoreVal === null ? 'accent' : toneForScore(scoreVal);
    const listHtml = disks.length
      ? disks.map(diskItemHtml).join('')
      : '<div class="bm-empty-inline">Disk ölçümü bulunamadı veya bu testte disk verisi sağlanmadı.</div>';

    return `<section class="bm-detail bm-card bm-tone-${cardTone}">
      <div class="bm-detail-head">
        <span class="bm-detail-ico">${icon('hard-drive')}</span>
        <div class="bm-detail-title"><h3>Diskler</h3><p>Okuma, yazma, gecikme ve doluluk ölçümleri</p></div>
        ${headScoreHtml(scoreVal)}
      </div>
      <div class="bm-disk-list">${listHtml}</div>
      <p class="bm-detail-foot">${icon('shield-check')}<span>Test dosyaları işlem sonunda otomatik olarak silinir; diskte kalıcı test verisi bırakılmaz.</span></p>
    </section>`;
  }

  function pingRowHtml(p) {
    if (!isObj(p)) return '';
    const target = textOf(p.target, '');
    const label = textOf(p.label, '') || target || 'Hedef';
    const showSub = !!target && target !== label;
    const lossVal = toNum(p.lossPercent);
    const lossTone = lossVal === null ? 'muted' : lossVal === 0 ? 'good' : lossVal <= 5 ? 'warn' : 'bad';
    const targetHtml = `<div class="bm-ping-target"><b>${escapeHtml(label)}</b>${showSub ? `<small>${escapeHtml(target)}</small>` : ''}</div>`;

    if (p.ok === false) {
      return `<div class="bm-ping-row is-down">
        ${targetHtml}
        <div class="bm-ping-down">${icon('alert-triangle')} <span>Erişilemiyor</span></div>
        <div class="bm-ping-loss bm-tone-bad" title="Paket kaybı">${escapeHtml(lossPercentText(p.lossPercent))}</div>
      </div>`;
    }
    return `<div class="bm-ping-row">
      ${targetHtml}
      <div class="bm-ping-num">${fmtMs(p.minMs)}</div>
      <div class="bm-ping-num">${fmtMs(p.avgMs)}</div>
      <div class="bm-ping-num">${fmtMs(p.maxMs)}</div>
      <div class="bm-ping-loss bm-tone-${lossTone}" title="Paket kaybı">${escapeHtml(lossPercentText(p.lossPercent))}</div>
    </div>`;
  }

  function networkHtml(rawNet, score) {
    const n = asObj(rawNet);
    const scoreVal = toNum(score.network);
    const cardTone = scoreVal === null ? 'accent' : toneForScore(scoreVal);
    const pings = Array.isArray(n.pings) ? n.pings.filter(isObj) : [];

    const tiles = [
      tileHtml('Aktif İndirme', fmtMbps(n.activeDownMbps)),
      tileHtml('Aktif Yükleme', fmtMbps(n.activeUpMbps))
    ];
    if (hasNum(n.downloadMbps)) tiles.push(tileHtml('İnternet İndirme', fmtMbps(n.downloadMbps)));
    if (hasNum(n.uploadMbps)) tiles.push(tileHtml('İnternet Yükleme', fmtMbps(n.uploadMbps)));
    if (hasNum(n.linkMbps)) tiles.push(tileHtml('Bağlantı Hızı (Link)', fmtMbps(n.linkMbps)));

    const rows = [kvRow('Ölçüm yöntemi', textOf(n.method, '—'))];
    if (hasNum(n.score) && n.score !== score.network) rows.push(kvRow('Ağ bileşen puanı', `${fmtScore(n.score)} / 100`));

    const pingHtml = pings.length
      ? `<div class="bm-ping-list" role="group" aria-label="Ping hedefleri">
          <div class="bm-ping-row bm-ping-head" aria-hidden="true">
            <span>Hedef</span><span>Min</span><span>Ort.</span><span>Maks</span><span>Kayıp</span>
          </div>
          ${pings.map(pingRowHtml).join('')}
        </div>`
      : '<div class="bm-empty-inline">Ping hedefi ölçülmedi.</div>';

    return `<section class="bm-detail bm-card bm-tone-${cardTone}">
      <div class="bm-detail-head">
        <span class="bm-detail-ico">${icon('globe')}</span>
        <div class="bm-detail-title"><h3>Ağ &amp; Ping</h3><p>Aktif hız, internet ölçümü ve hedef gecikmeleri</p></div>
        ${headScoreHtml(scoreVal)}
      </div>
      <div class="bm-tile-grid bm-net-tiles">${tiles.join('')}</div>
      <div class="bm-rows">${rows.join('')}</div>
      <div class="bm-ping-block">
        <h4 class="bm-subhead">${icon('wifi')} Ping Sonuçları</h4>
        ${pingHtml}
      </div>
    </section>`;
  }

  function processRowHtml(p, index) {
    const name = textOf(p.name, 'Bilinmeyen süreç');
    const pidText = textOf(p.pid, '');
    const cpuVal = toNum(p.cpu) !== null ? toNum(p.cpu) : toNum(p.cpuPercent);
    return `<div class="bm-proc-row">
      <span class="bm-rank">${index + 1}</span>
      <div class="bm-proc-name"><b title="${escapeHtml(name)}">${escapeHtml(name)}</b><small>${pidText ? `PID ${escapeHtml(pidText)}` : 'PID —'}</small></div>
      <div class="bm-proc-stats">
        <span>${cpuVal === null ? '—' : fmtPercent(cpuVal, 1)}</span>
        <span>${fmtBytes(p.memoryBytes)}</span>
      </div>
    </div>`;
  }

  function browserRowHtml(b) {
    const name = textOf(b.name, 'Tarayıcı');
    const procVal = toNum(b.processes) !== null ? toNum(b.processes) : toNum(b.processCount);
    const bits = [procVal === null ? 'Süreç sayısı —' : `${fmtNum(procVal)} süreç`];
    if (hasNum(b.cpu)) bits.push(`CPU ${fmtPercent(b.cpu, 1)}`);
    return `<div class="bm-browser-row">
      <span class="bm-browser-ico">${icon('globe')}</span>
      <div class="bm-browser-name"><b title="${escapeHtml(name)}">${escapeHtml(name)}</b><small>${escapeHtml(bits.join(' · '))}</small></div>
      <div class="bm-browser-ram"><b>${fmtBytes(b.memoryBytes)}</b><small>RAM</small></div>
    </div>`;
  }

  function uptimeText(value) {
    if (hasNum(value)) return fmtUptime(toNum(value));
    return textOf(value, '—');
  }

  function systemHtml(rawSys) {
    const s = asObj(rawSys);
    const procs = Array.isArray(s.topProcesses) ? s.topProcesses.filter(isObj).slice(0, 8) : [];
    const browsers = Array.isArray(s.browsers) ? s.browsers.filter(isObj) : [];
    const osText = osLabel(s.os);

    const tiles = [
      tileHtml('Süreç Sayısı', hasNum(s.processCount) ? fmtNum(s.processCount) : '—'),
      tileHtml('Çalışma Süresi', uptimeText(s.uptime)),
      tileHtml('İşletim Sistemi', osText, { text: true })
    ];
    if (hasNum(s.browserCacheBytes)) tiles.push(tileHtml('Tarayıcı Önbelleği', fmtBytes(s.browserCacheBytes, 1)));
    if (hasNum(s.cleanableBytes)) tiles.push(tileHtml('Temizlenebilir Alan', fmtBytes(s.cleanableBytes, 1)));

    const procHtml = procs.length
      ? procs.map(processRowHtml).join('')
      : '<div class="bm-empty-inline">Süreç listesi sağlanmadı.</div>';
    const browserHtml = browsers.length
      ? browsers.map(browserRowHtml).join('')
      : '<div class="bm-empty-inline">Açık tarayıcı bilgisi bulunamadı.</div>';

    return `<section class="bm-detail bm-card bm-span-2 bm-tone-info">
      <div class="bm-detail-head">
        <span class="bm-detail-ico">${icon('layers')}</span>
        <div class="bm-detail-title"><h3>Sistem Özeti</h3><p>Süreçler, tarayıcılar ve temizlenebilir alan</p></div>
      </div>
      <div class="bm-tile-grid bm-sys-tiles">${tiles.join('')}</div>
      <div class="bm-sys-cols">
        <div class="bm-sys-col">
          <h4>${icon('processes')} En Yüksek Kaynak Kullanan Süreçler</h4>
          <div class="bm-proc-list">${procHtml}</div>
        </div>
        <div class="bm-sys-col">
          <h4>${icon('globe')} Tarayıcılar</h4>
          <div class="bm-browser-list">${browserHtml}</div>
        </div>
      </div>
    </section>`;
  }

  function buildResultHtml(result) {
    const r = asObj(result);
    const score = asObj(r.score);
    const sections = asObj(r.sections);
    return `<div class="bm-result">
      ${overviewHtml(r, score, sections)}
      <div class="bm-insight-grid">
        ${comparisonHtml(r)}
        ${bottleneckHtml(r)}
        ${hottestHtml(r)}
      </div>
      <div class="bm-detail-grid">
        ${cpuHtml(sections.cpu, score)}
        ${memoryHtml(sections.memory, score)}
        ${disksHtml(sections.disks, score)}
        ${networkHtml(sections.network, score)}
        ${systemHtml(sections.system)}
      </div>
    </div>`;
  }

  function renderResult() {
    const el = byId('bm-result');
    if (!el) return;
    const r = asObjOrNull(B.result);
    let html = '';
    if (r) {
      try {
        html = buildResultHtml(r);
      } catch (err) {
        console.error('EFKPulse benchmark sonucu çizilemedi:', err);
        html = `<div class="bm-notice bm-notice-warn" role="alert">
          <span class="bm-notice-ico">${icon('alert-triangle')}</span>
          <div class="bm-notice-body"><b>Sonuç görüntülenemedi</b><p>Sonuç verisi beklenmeyen bir yapıda geldi. Durumu yenileyerek tekrar deneyebilirsin.</p>
          <div class="bm-notice-actions"><button class="btn btn-sm" type="button" data-action="refresh">${icon('refresh')} Durumu Yenile</button></div></div>
        </div>`;
      }
    }
    el.hidden = !html;
    setHtml(el, 'result', html);
  }

  // =========================================================================== geçmiş
  function historyList() {
    let list = Array.isArray(B.history) ? B.history.filter(isObj).slice() : [];
    if (!list.length && B.result) {
      const r = asObj(B.result);
      const sc = asObj(r.score);
      list = [{
        id: r.jobId || B.jobId || '',
        ts: toNum(r.finishedAt) !== null ? toNum(r.finishedAt) : toNum(r.startedAt),
        totalScore: sc.total,
        grade: sc.grade,
        cpuScore: sc.cpu,
        memoryScore: sc.memory,
        diskScore: sc.disk,
        networkScore: sc.network,
        durationMs: r.durationMs,
        __current: true
      }];
    }
    list.sort((a, b) => (toNum(b.ts) || 0) - (toNum(a.ts) || 0));
    return list;
  }

  function historyRowHtml(entry, currentJobId) {
    const ts = toNum(entry.ts);
    const normTs = normalizeMs(entry.ts);
    const total = toNum(entry.totalScore);
    const grade = textOf(entry.grade, '');
    const current = entry.__current === true || (!!entry.id && !!currentJobId && String(entry.id) === String(currentJobId));
    const subs = [
      ['cpuScore', 'CPU'], ['memoryScore', 'Bellek'], ['diskScore', 'Disk'], ['networkScore', 'Ağ']
    ].map(([key, label]) => {
      const v = toNum(entry[key]);
      return v === null ? '' : `<span class="bm-hsub"><small>${label}</small><b>${num(clamp(v, 0, 100), 0)}</b></span>`;
    }).filter(Boolean).join('');
    const whenText = ts === null ? 'Tarih bilinmiyor' : fmtDate(ts, true);
    const relText = normTs === null ? '—' : relativeTime(normTs);

    return `<div class="bm-history-row${current ? ' is-current' : ''}">
      <div class="bm-history-when">
        <span class="bm-history-dot" aria-hidden="true"></span>
        <div><b>${escapeHtml(whenText)}</b><small>${escapeHtml(relText)}</small></div>
        ${current ? '<span class="bm-current-tag">Bu test</span>' : ''}
      </div>
      <div class="bm-history-score bm-tone-${toneForScore(total)}">
        <b>${total === null ? '—' : num(clamp(total, 0, 100), 0)}</b><small>${escapeHtml(grade || '—')}</small>
      </div>
      <div class="bm-history-subs">${subs || '<span class="bm-hsub"><small>Alt skor</small><b>—</b></span>'}</div>
      <div class="bm-history-dur">${icon('clock')} <span>${escapeHtml(fmtDuration(entry.durationMs))}</span></div>
    </div>`;
  }

  function renderHistory() {
    const el = byId('bm-history');
    if (!el) return;
    const all = historyList();
    if (!all.length) {
      el.hidden = true;
      setHtml(el, 'history', '');
      return;
    }
    const shown = all.slice(0, MAX_HISTORY);
    const rows = shown.map((entry) => historyRowHtml(entry, B.jobId)).join('');
    const countBadge = `<span class="badge badge-muted">${fmtNum(all.length)} kayıt</span>`;
    const foot = all.length > shown.length
      ? `<p class="bm-history-foot">Toplam ${fmtNum(all.length)} testten en son ${fmtNum(shown.length)} kayıt gösteriliyor.</p>`
      : '';

    const html = `<section class="bm-history bm-card">
      ${sectionHeadHtml('clock', 'Geçmiş Testler', 'Son benchmark sonuçların ve skor değişimlerin', countBadge)}
      <div class="bm-history-list">${rows}</div>
      ${foot}
    </section>`;
    el.hidden = false;
    setHtml(el, 'history', html);
  }

  // =========================================================================== ana çizim / dışa açılan yüz
  function render() {
    ensureBuilt();
    updateHero();
    renderError();
    renderLive();
    renderResult();
    renderHistory();
  }

  function open() {
    ensureBuilt();
    B.active = true;
    clearPollTimer();
    if (B.starting) { render(); return Promise.resolve(B.data); }
    if (!B.data && !B.result && !B.history.length) B.loading = true;
    render();
    return fetchStatus({ source: 'open' });
  }

  function refresh(force) {
    ensureBuilt();
    B.active = isOnBenchmarkPage();
    if (B.starting) { render(); return Promise.resolve(B.data); }
    clearPollTimer();
    if (force && !B.data && !B.result && !B.history.length) B.loading = true;
    return fetchStatus({ source: 'refresh' });
  }

  function destroy() {
    B.active = false;
    clearPollTimer();
  }

  window.EFK = window.EFK || {};
  window.EFK.benchmarkPage = {
    open,
    refresh,
    destroy,
    getState: () => B
  };
})();
