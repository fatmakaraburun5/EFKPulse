"""EFKPulse — Sistem İzleme, Analiz ve Akıllı Temizlik.

Tek komutla çalışan masaüstü uygulaması:
    python app.py                 → pywebview (Edge WebView2) penceresi
    python app.py --web           → yerel HTTP + tarayıcı (yedek mod / hata ayıklama)
    python app.py --web --no-browser --port 8765

Mimari: Python arka uç (psutil + Windows yerel API'leri + PowerShell CIM) ve
bağımlılıksız, çevrimdışı çalışan HTML5/CSS3/JS arayüzü.
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import psutil

APP_DIR = Path(__file__).resolve().parent
IS_FROZEN = bool(getattr(sys, "frozen", False))
# PyInstaller onefile: kaynaklar geçici _MEIPASS klasöründe, kalıcı veriler %LOCALAPPDATA%\EFKPulse içinde tutulur.
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", str(APP_DIR))).resolve()
for _path in (str(RESOURCE_ROOT), str(APP_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)
ROOT = RESOURCE_ROOT


def _resolve_data_dir() -> Path:
    if IS_FROZEN:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "EFKPulse"
    return APP_DIR / "data"


DATA_DIR = _resolve_data_dir()
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
# Kullanıcının exe yanına bıraktığı özel logoları taramak için gerçek uygulama klasörü.
USER_ROOT = (Path(sys.executable).resolve().parent if IS_FROZEN else APP_DIR)

APP_NAME = "EFKPulse"
COMPANY = "EFKSoft"
VERSION = "1.0.0"
APP_TITLE = "EFKPulse — Sistem İzleme, Analiz ve Akıllı Temizlik"

# Windows'ta pythonw / pencereli EXE ile başlatıldığında stdout/stderr None olabilir.
# Tanılama için EFKPULSE_STDERR_FILE ortam değişkeni verilirse pywebview günlükleri oraya yazılır.
def _null_or_debug_stream() -> Any:
    target = os.environ.get("EFKPULSE_STDERR_FILE")
    if target:
        try:
            path = Path(target)
            path.parent.mkdir(parents=True, exist_ok=True)
            return open(path, "a", encoding="utf-8", buffering=1)
        except Exception:
            pass
    try:
        return open(os.devnull, "w", encoding="utf-8")
    except Exception:
        return None


_debug_log_target = os.environ.get("EFKPULSE_STDERR_FILE")
if _debug_log_target:
    try:
        _debug_stream = open(_debug_log_target, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _debug_stream
        sys.stderr = _debug_stream
    except Exception:
        pass
if sys.stdout is None:
    sys.stdout = _null_or_debug_stream()
if sys.stderr is None:
    sys.stderr = _null_or_debug_stream()

from core import __version__ as CORE_VERSION  # noqa: E402
from core.advisor import RecommendationEngine  # noqa: E402
from core.browser_tabs import BrowserTabService  # noqa: E402
try:  # Benchmark motoru ayrı modül; yoksa uygulama diğer özelliklerle çalışmaya devam eder.
    from core.benchmark import BenchmarkService  # noqa: E402
except Exception:  # pragma: no cover
    BenchmarkService = None  # type: ignore[assignment]
from core.cleaner import SafeCleaner  # noqa: E402
from core.hardware import HardwareInfo, copy_text_to_clipboard, format_hardware_report  # noqa: E402
from core.logo import LogoResolver  # noqa: E402
from core.maintenance import browser_cache_breakdown, flush_dns as _flush_dns, renew_network as _renew_network  # noqa: E402
try:  # Ağ / Speedtest modülü yoksa uygulama diğer özelliklerle çalışmaya devam eder.
    from core.network import network_manager, refresh_public_ip_info as _refresh_public_ip_info  # noqa: E402
except Exception:  # pragma: no cover
    network_manager = None  # type: ignore[assignment]
    _refresh_public_ip_info = None  # type: ignore[assignment]
from core.monitor import SystemMonitor  # noqa: E402
from core.notify import send_desktop_notification  # noqa: E402
from core.processes import ProcessManager  # noqa: E402
from core.settings import SettingsStore  # noqa: E402
from core.startup import StartupManager  # noqa: E402
from core.util import is_admin, safe_float, setup_logging  # noqa: E402

log = logging.getLogger("efkpulse.app")

WEB_DIR = RESOURCE_ROOT / "web"
ASSETS_DIR = RESOURCE_ROOT / "assets"

CLEANABLE_CATEGORY_IDS = (
    "user_temp", "windows_temp", "prefetch", "browser_cache", "gpu_shader_cache",
    "thumbnail_cache", "crash_dumps", "windows_logs", "update_cache", "app_caches",
)

API_METHODS = {
    "get_branding",
    "refresh_branding",
    "get_bootstrap",
    "get_snapshot",
    "get_processes",
    "kill_process",
    "restart_process",
    "get_startup_items",
    "toggle_startup",
    "scan_cleaner",
    "clean_files",
    "get_hardware_info",
    "export_hardware_report",
    "get_settings",
    "update_settings",
    "get_browser_windows",
    "close_browser_tab",
    "close_browser_window_tabs",
    "get_overlay_state",
    "set_overlay_visible",
    "set_overlay_topmost",
    "set_overlay_opacity",
    "hide_overlay",
    "get_overlay_snapshot",
    "start_benchmark",
    "get_benchmark_status",
    "get_recommendations",
    "get_maintenance_overview",
    "get_browser_caches",
    "run_full_test",
    "flush_dns",
    "renew_network",
    "send_notification",
    "open_data_folder",
    "open_logs_folder",
    "quit_app",
    "restart_as_admin",
    "ping",
    "get_network_status",
    "start_speedtest",
    "get_speedtest_result",
    "refresh_public_ip_info",
}


class EFKPulseApi:
    """pywebview JS API'si ve HTTP yedek modu tarafından paylaşılan köprü."""

    def __init__(self) -> None:
        self.root = RESOURCE_ROOT
        self.hardware = HardwareInfo(cache_ttl=120.0)
        self.monitor = SystemMonitor(hardware=self.hardware)
        self.processes = ProcessManager()
        self.cleaner = SafeCleaner()
        self.startup = StartupManager()
        extra_logo_roots = [USER_ROOT] if USER_ROOT != RESOURCE_ROOT else None
        self.logo = LogoResolver(RESOURCE_ROOT, extra_roots=extra_logo_roots, data_dir=DATA_DIR)
        self.settings = SettingsStore(DATA_DIR)
        self.network = network_manager
        self.recommender = RecommendationEngine(self.cleaner, settings_store=self.settings, startup_manager=self.startup)
        try:
            self.browser_tabs = BrowserTabService(cache_ttl=1.5)
        except Exception as exc:
            log.warning("Tarayıcı sekme servisi başlatılamadı: %s", exc)
            self.browser_tabs = None
        self._overlay_window: Any = None
        self._overlay_lock = threading.RLock()
        self._overlay_init_lock = threading.Lock()
        self._overlay_visible = False
        self._overlay_ping: dict[str, Any] = {"ts": 0.0, "ms": None, "target": "1.1.1.1", "ok": False}
        self._overlay_ping_running = False
        self.benchmark: Any = None
        if BenchmarkService is not None:
            try:
                self.benchmark = BenchmarkService(
                    history_path=DATA_DIR / "benchmark_history.json",
                    monitor=self.monitor,
                    processes=self.processes,
                )
            except Exception as exc:
                log.warning("Benchmark servisi başlatılamadı: %s", exc)
                self.benchmark = None
        self._started_at = time.time()
        self._window: Any = None
        self._web_shutdown: Any = None
        self._started = False
        self._maintenance_scan: dict[str, Any] | None = None
        self._maintenance_scan_at = 0.0

    # --------------------------------------------------------------- ayar / metrik yardımcıları
    def get_settings(self) -> dict[str, Any]:
        try:
            return {"ok": True, "settings": self.settings.load()}
        except Exception as exc:
            return self._error(exc, "Ayarlar okunamadı")

    def update_settings(self, patch: Any = None) -> dict[str, Any]:
        try:
            if not isinstance(patch, dict):
                return {"ok": False, "error": "Geçersiz ayar verisi."}
            saved = self.settings.update(patch)
            if self._overlay_window is not None:
                if "overlay_topmost" in patch:
                    try:
                        self._overlay_window.on_top = bool(saved.get("overlay_topmost", True))
                    except Exception as exc:
                        log.debug("Overlay on_top ayarlanamadı: %s", exc)
                if "overlay_enabled" in patch:
                    want = saved.get("overlay_enabled", True) is not False
                    if want != self._overlay_visible:
                        self._apply_overlay_window_state(want, saved.get("overlay_topmost", True) is not False)
            return {"ok": True, "settings": saved}
        except Exception as exc:
            return self._error(exc, "Ayarlar kaydedilemedi")

    def capture_window_geometry(self, window: Any = None) -> None:
        """Pencere kapanırken konum ve boyutu settings.json'a yazar.

        FormClosing içinde pywebview'in ``window.x/width`` özellikleri ``shown`` olayını
        bekleyip UI iş parçacığını kilitleyebildiği için önce yerel Win32 penceresinden
        hızlıca okunur; olmazsa eski yönteme düşülür.
        """
        try:
            win = window or self._window
            if win is None:
                return
            x = y = None
            width = height = None
            native = getattr(win, "native", None)
            if native is not None:
                try:
                    import ctypes
                    from ctypes import wintypes

                    hwnd = int(native.Handle)
                    rect = wintypes.RECT()
                    if hwnd and ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        scale = float(getattr(native, "_scale", 1.0) or 1.0)
                        if scale <= 0:
                            scale = 1.0
                        width = max(0, int((rect.right - rect.left) / scale))
                        height = max(0, int((rect.bottom - rect.top) / scale))
                        lx = int(rect.left / scale)
                        ly = int(rect.top / scale)
                        # Simge durumundaki pencerelerin koordinatı -32000 olabilir; konumu kaydetme.
                        if lx > -10000 and ly > -10000:
                            x, y = lx, ly
                except Exception as exc:
                    log.debug("Win32 pencere geometrisi okunamadı: %s", exc)
            if width is None or height is None:
                x, y = int(win.x), int(win.y)
                width, height = int(win.width), int(win.height)
            geo = {"x": x, "y": y, "width": int(width), "height": int(height)}
            self.settings.update({"window": geo})
            log.debug("Pencere geometrisi kaydedildi: %s", geo)
        except Exception as exc:
            log.debug("Pencere geometrisi kaydedilemedi: %s", exc)

    def _capture_metrics(self) -> dict[str, Any]:
        """Temizlik/test öncesi-sonrası karşılaştırması için canlı anlık metrikler."""
        now = time.time()
        result: dict[str, Any] = {
            "ts": int(now * 1000), "ramUsed": 0, "ramPercent": 0.0, "ramFree": 0,
            "diskFree": 0, "diskTotal": 0, "cpuPercent": 0.0, "maxTemp": None,
        }
        try:
            vm = psutil.virtual_memory()
            result["ramUsed"] = int(vm.total - vm.available)
            result["ramPercent"] = round(float(vm.percent), 1)
            result["ramFree"] = int(vm.available)
        except Exception:
            pass
        try:
            free_total = total_total = 0
            for part in psutil.disk_partitions(all=False):
                opts = (part.opts or "").lower()
                if "cdrom" in opts or "removable" in opts:
                    continue
                try:
                    usage = psutil.disk_usage(part.mountpoint)
                except Exception:
                    continue
                free_total += int(usage.free)
                total_total += int(usage.total)
            result["diskFree"] = free_total
            result["diskTotal"] = total_total
        except Exception:
            pass
        try:
            latest = self.monitor.get_latest()
            result["cpuPercent"] = safe_float((latest.get("cpu") or {}).get("percent"), 0.0)
            temps = [safe_float(t.get("value"), 0.0) for t in latest.get("thermal") or []]
            result["maxTemp"] = round(max(temps), 1) if temps else None
        except Exception:
            pass
        return result

    def _scan_all(self, force: bool = False, max_age: float = 20.0) -> dict[str, Any]:
        """Tüm kategorileri tarar; kısa süreli önbellek ile tekrarlı taramayı önler."""
        now = time.time()
        if not force and self._maintenance_scan is not None and (now - self._maintenance_scan_at) < max_age:
            return self._maintenance_scan
        scan = self.cleaner.scan(None)
        self._maintenance_scan = scan
        self._maintenance_scan_at = now
        return scan

    def _invalidate_maintenance(self) -> None:
        self._maintenance_scan = None
        self._maintenance_scan_at = 0.0

    # --------------------------------------------------------------- yaşam döngüsü
    def start(self) -> None:
        if self._started:
            return
        self.monitor.start()
        self.processes.start()
        self._started = True

    def stop(self) -> None:
        try:
            self.processes.stop()
        except Exception:
            pass
        try:
            self.monitor.stop()
        except Exception:
            pass
        try:
            if self.browser_tabs is not None:
                self.browser_tabs.shutdown()
        except Exception:
            pass
        try:
            if self.benchmark is not None:
                self.benchmark.shutdown()
        except Exception:
            pass
        try:
            self.destroy_overlay()
        except Exception:
            pass
        self._started = False

    def attach_window(self, window: Any) -> None:
        self._window = window

    def attach_web_shutdown(self, callback: Any) -> None:
        self._web_shutdown = callback

    def attach_overlay_window(self, window: Any) -> None:
        """Arka plan / oyun modu overlay penceresini bağlar (GUI modu)."""
        self._overlay_window = window

    def ensure_overlay_window(self) -> bool:
        """Overlay penceresini yalnızca ana pencere çalışırken, gerektiğinde oluşturur.

        İki WebView2 penceresini aynı anda başlatmak (özellikle tek dosya EXE'de) ana
        pencerenin WebView2 başlatmasıyla yarışıp açılışın takılmasına yol açabiliyor.
        Bu yüzden overlay ana sayfa yüklendikten sonra ilk ihtiyaçta (veya kısa süre
        sonra arka planda) güvenli biçimde oluşturulur.
        """
        if self._overlay_window is not None:
            return True
        with self._overlay_init_lock:
            if self._overlay_window is not None:
                return True
            if self._window is None or os.environ.get("EFKPULSE_NO_OVERLAY") == "1":
                return False
            overlay_html = WEB_DIR / "overlay.html"
            if not overlay_html.is_file():
                return False
            try:
                import webview

                saved_overlay = self.settings.load()
                overlay = webview.create_window(
                    "EFKPulse Overlay",
                    url=overlay_html.as_uri(),
                    js_api=self,
                    width=200,
                    height=96,
                    x=16,
                    y=16,
                    resizable=False,
                    frameless=True,
                    transparent=True,
                    easy_drag=True,
                    hidden=True,
                    on_top=saved_overlay.get("overlay_topmost", True) is not False,
                    focus=False,
                    background_color="#11141c",
                    text_select=False,
                    zoomable=False,
                    confirm_close=False,
                )
                if overlay is None:
                    return False
                self._overlay_window = overlay

                def _wait_loaded_and_show() -> None:
                    try:
                        try:
                            overlay.events.loaded.wait(10.0)
                        except Exception:
                            time.sleep(0.5)
                        s = self.settings.load()
                        if self._overlay_window is overlay and s.get("overlay_enabled", True) is not False:
                            self._apply_overlay_window_state(True, s.get("overlay_topmost", True) is not False)
                    except Exception as exc:
                        log.debug("Overlay açılışta gösterilemedi: %s", exc)

                try:
                    threading.Thread(target=_wait_loaded_and_show, name="EFKPulse-OverlayShow", daemon=True).start()
                except Exception:
                    pass
                return True
            except Exception as exc:
                log.warning("Overlay penceresi oluşturulamadı: %s", exc)
                return False

    def destroy_overlay(self) -> None:
        """Overlay penceresini kapatır (uygulama kapanırken veya yeniden başlatılırken)."""
        with self._overlay_lock:
            win = self._overlay_window
            self._overlay_window = None
            self._overlay_visible = False
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    @staticmethod
    def _as_bool(value: Any, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on", "açık", "acik"):
                return True
            if low in ("false", "0", "no", "off", "kapalı", "kapali"):
                return False
        return default

    def _ui_post(self, fn) -> bool:
        """WinForms UI thread'ine async gönder (JS API worker'ından çağrılırken deadlock önler).

        pywebview JS bridge, Python API dönüşünü beklerken UI thread'i bloklar.
        Bu sırada window.show/hide/on_top gibi WinForms Invoke gerektiren çağrılar
        deadlock'a yol açar. Bu yüzden pencere işlemlerini BeginInvoke ile async post ederiz.
        """
        try:
            from webview.platforms.winforms import BrowserView  # type: ignore[import-not-found]
        except Exception:
            return False
        for win in (self._overlay_window, self._window):
            if win is None:
                continue
            native = BrowserView.instances.get(getattr(win, "uid", None))
            begin = getattr(native, "BeginInvoke", None)
            if begin is None:
                continue
            try:
                import System  # type: ignore[import-not-found]  # pythonnet (pywebview WinForms)

                begin(System.Action(fn))
                return True
            except Exception:
                try:
                    begin(fn)
                    return True
                except Exception:
                    continue
        return False

    def _overlay_opacity_percent(self) -> int:
        try:
            value = self.settings.load().get("overlay_opacity", 80)
            return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 80
        except Exception:
            return 80

    def _apply_overlay_opacity(self, percent: int) -> None:
        """Overlay penceresinin saydamlığını (WinForms Form.Opacity) gerçek zamanlı uygular."""
        win = self._overlay_window
        if win is None:
            return
        alpha = max(0.2, min(0.9, float(percent) / 100.0))

        def _do() -> None:
            try:
                from webview.platforms.winforms import BrowserView  # type: ignore[import-not-found]

                form = BrowserView.instances.get(getattr(win, "uid", None))
                if form is not None:
                    form.Opacity = alpha
            except Exception as exc:
                log.debug("Overlay saydamlığı uygulanamadı: %s", exc)

        if not self._ui_post(_do):
            _do()

    def set_overlay_opacity(self, opacity: Any = 80) -> dict[str, Any]:
        try:
            saved = self.settings.update({"overlay_opacity": float(opacity)})
            percent = int(saved.get("overlay_opacity", 80))
            self._apply_overlay_opacity(percent)
            return {
                "ok": True, "supported": self._overlay_window is not None, "opacity": percent,
                "message": f"Overlay şeffaflığı %{percent} olarak ayarlandı.",
            }
        except Exception as exc:
            return self._error(exc, "Overlay şeffaflığı ayarlanamadı")

    def _apply_overlay_window_state(self, show: bool, topmost: bool) -> tuple[bool, str | None]:
        win = self._overlay_window
        if win is None:
            return False, None
        if show:
            self._apply_overlay_opacity(self._overlay_opacity_percent())

        def _do() -> None:
            try:
                win.on_top = bool(topmost)
            except Exception as exc:
                log.debug("Overlay on_top ayarlanamadı: %s", exc)
            try:
                if show:
                    win.show()
                    self._overlay_visible = True
                    try:
                        win.on_top = bool(topmost)
                    except Exception:
                        pass
                else:
                    win.hide()
                    self._overlay_visible = False
            except Exception as exc:
                log.debug("Overlay pencere durumu uygulanamadı: %s", exc)

        posted = self._ui_post(_do)
        if not posted:
            # WinForms dışı backend / tarayıcı modu: doğrudan uygula.
            try:
                _do()
            except Exception as exc:
                return False, f"Overlay penceresi {'gösterilemedi' if show else 'gizlenemedi'}: {exc}"
        else:
            # Async post edildi; durum iyimser güncellenir (UI thread birazdan uygular).
            self._overlay_visible = bool(show)
        return True, None

    # --------------------------------------------------------------- iç yardımcılar
    @staticmethod
    def _error(exc: Exception, prefix: str) -> dict[str, Any]:
        log.exception("%s: %s", prefix, exc)
        return {"ok": False, "error": f"{prefix}: {exc}"}

    def _app_info(self) -> dict[str, Any]:
        return {
            "name": APP_NAME,
            "company": COMPANY,
            "version": VERSION,
            "coreVersion": CORE_VERSION,
            "tagline": "Sistem İzleme, Analiz ve Akıllı Temizlik",
            "title": APP_TITLE,
        }

    # --------------------------------------------------------------- genel API
    def ping(self) -> dict[str, Any]:
        return {"ok": True, "ts": int(time.time() * 1000), "app": APP_NAME, "version": VERSION}

    # --------------------------------------------------------------- ağ / speedtest
    def get_network_status(self) -> dict[str, Any]:
        """Anlık indirme/yükleme hızı ve son ölçüm ping'i."""
        if self.network is None:
            return {"ok": False, "error": "Ağ ölçüm modülü yüklenemedi.", "downloadMbps": None, "uploadMbps": None, "pingMs": None}
        try:
            return self.network.get_status()
        except Exception as exc:
            return self._error(exc, "Ağ durumu okunamadı")

    def start_speedtest(self) -> dict[str, Any]:
        """İndirme / yükleme / ping ölçümünü arka planda başlatır."""
        if self.network is None:
            return {"ok": False, "error": "Ağ ölçüm modülü yüklenemedi."}
        try:
            return self.network.start_speedtest()
        except Exception as exc:
            return self._error(exc, "Speedtest başlatılamadı")

    def get_speedtest_result(self) -> dict[str, Any]:
        """Ölçüm durumunu ve sonucunu döndürür (UI polling için)."""
        if self.network is None:
            return {"ok": False, "error": "Ağ ölçüm modülü yüklenemedi.", "running": False, "status": "error", "message": "Ağ ölçüm modülü yüklenemedi."}
        try:
            return self.network.get_speedtest_result()
        except Exception as exc:
            return self._error(exc, "Speedtest durumu okunamadı")

    def refresh_public_ip_info(self) -> dict[str, Any]:
        """Çıkış IP'sini ve internet sağlayıcısını yeniden sorgular."""
        if _refresh_public_ip_info is None or self.network is None:
            return {"ok": False, "error": "Ağ ölçüm modülü yüklenemedi.", "ip": "", "isp": "Bilinmiyor"}
        try:
            info = _refresh_public_ip_info()
            return {"ok": bool(info.get("ok")), **info}
        except Exception as exc:
            return self._error(exc, "Çıkış IP bilgisi alınamadı")

    def get_branding(self) -> dict[str, Any]:
        try:
            branding = self.logo.get_branding()
            return {"ok": True, "branding": branding, "app": self._app_info()}
        except Exception as exc:
            return self._error(exc, "Marka bilgisi yüklenemedi")

    def refresh_branding(self) -> dict[str, Any]:
        """Logo klasörlerini yeniden tarar (sonradan eklenen logo otomatik algılanır)."""
        try:
            branding = self.logo.refresh()
            return {"ok": True, "branding": branding, "app": self._app_info()}
        except Exception as exc:
            return self._error(exc, "Marka logosu yenilenemedi")

    def get_bootstrap(self) -> dict[str, Any]:
        try:
            branding = self.logo.get_branding()
            categories = []
            try:
                categories = self.cleaner.list_categories()
            except Exception as exc:
                log.warning("Temizlik kategorileri alınamadı: %s", exc)
            app_info = self._app_info()
            try:
                cached = self.hardware.peek()
                if cached and (cached.get("os") or {}).get("caption"):
                    app_info["osCaption"] = cached["os"]["caption"]
            except Exception:
                pass
            return {
                "ok": True,
                "app": app_info,
                "branding": branding,
                "admin": is_admin(),
                "platform": {
                    "system": os.name,
                    "release": sys.getwindowsversion().platform_version if hasattr(sys, "getwindowsversion") else "",
                    "python": sys.version.split()[0],
                    "machine": os.environ.get("PROCESSOR_ARCHITECTURE", ""),
                },
                "paths": {"root": str(USER_ROOT), "data": str(DATA_DIR), "resource": str(RESOURCE_ROOT)},
                "frozen": IS_FROZEN,
                "cleanerCategories": categories,
                "settings": self.settings.load(),
                "startedAt": int(self._started_at * 1000),
            }
        except Exception as exc:
            return self._error(exc, "Başlangıç bilgileri yüklenemedi")

    def get_snapshot(self) -> dict[str, Any]:
        try:
            snapshot = self.monitor.get_snapshot()
            snapshot["ok"] = True
            snapshot["meta"] = {"admin": is_admin(), "version": VERSION}
            return snapshot
        except Exception as exc:
            return self._error(exc, "Sistem anlık görüntüsü alınamadı")

    # --------------------------------------------------------------- süreçler
    def get_processes(self) -> dict[str, Any]:
        try:
            result = self.processes.get_processes()
            result["ok"] = True
            return result
        except Exception as exc:
            return self._error(exc, "Süreç listesi alınamadı")

    def kill_process(
        self,
        pid: Any,
        expected_name: Any = None,
        force: Any = False,
        extra_pids: Any = None,
    ) -> dict[str, Any]:
        try:
            extras: list[int] = []
            if isinstance(extra_pids, (list, tuple)):
                for item in extra_pids[:250]:
                    try:
                        extras.append(int(item))
                    except (TypeError, ValueError):
                        continue
            result = self.processes.terminate(
                int(pid),
                str(expected_name) if expected_name else None,
                bool(force),
                extras or None,
            )
            log.info(
                "Süreç sonlandırma isteği: pid=%s name=%s force=%s extra=%s -> ok=%s message=%s",
                pid, expected_name, force, len(extras), result.get("ok"), result.get("message") or result.get("error"),
            )
            return result
        except Exception as exc:
            return self._error(exc, "Süreç sonlandırılamadı")

    def restart_process(self, pid: Any, expected_name: Any = None) -> dict[str, Any]:
        try:
            result = self.processes.restart(int(pid), str(expected_name) if expected_name else None)
            log.info("Uygulama yeniden başlatma: pid=%s name=%s -> ok=%s", pid, expected_name, result.get("ok"))
            return result
        except Exception as exc:
            return self._error(exc, "Uygulama yeniden başlatılamadı")

    # --------------------------------------------------------------- başlangıç
    def get_startup_items(self) -> dict[str, Any]:
        try:
            result = self.startup.list_items()
            result["ok"] = True
            return result
        except Exception as exc:
            return self._error(exc, "Başlangıç öğeleri alınamadı")

    def toggle_startup(self, item_id: Any, enable: Any = False) -> dict[str, Any]:
        try:
            result = self.startup.toggle(str(item_id), bool(enable))
            log.info("Başlangıç öğesi değişikliği: id=%s enable=%s -> ok=%s", item_id, enable, result.get("ok"))
            return result
        except Exception as exc:
            return self._error(exc, "Başlangıç öğesi değiştirilemedi")

    # --------------------------------------------------------------- temizlik
    def scan_cleaner(self, category_ids: Any = None, min_age_hours: Any = None) -> dict[str, Any]:
        try:
            ids = self._sanitize_ids(category_ids)
            age = self._sanitize_age(min_age_hours)
            result = self.cleaner.scan(ids, min_age_hours=age)
            if ids is None:
                self._maintenance_scan = result
                self._maintenance_scan_at = time.time()
            result["ok"] = True
            return result
        except Exception as exc:
            return self._error(exc, "Temizlik taraması başarısız")

    def clean_files(self, category_ids: Any = None, min_age_hours: Any = None) -> dict[str, Any]:
        try:
            ids = self._sanitize_ids(category_ids)
            age = self._sanitize_age(min_age_hours)
            if ids is not None and len(ids) == 0:
                return {"ok": False, "error": "Temizlenecek kategori seçilmedi."}
            before = self._capture_metrics()
            result = self.cleaner.clean(ids, min_age_hours=age)
            after = self._capture_metrics()
            result["ok"] = True
            self._invalidate_maintenance()
            try:
                invalidate = getattr(self.recommender, "invalidate", None)
                if callable(invalidate):
                    invalidate()
            except Exception:
                pass
            entry = {
                "kind": "clean",
                "label": "Temizlik: " + (", ".join(ids) if ids else "tüm kategoriler"),
                "freedBytes": int(result.get("freed_bytes") or 0),
                "deletedFiles": int(result.get("deleted_files") or 0),
                "skipped": int(result.get("skipped") or 0),
                "categories": list(ids or []),
                "before": before,
                "after": after,
                "ramDelta": int(after["ramUsed"] - before["ramUsed"]),
                "diskDelta": int(after["diskFree"] - before["diskFree"]),
                "cpuPercent": after.get("cpuPercent", 0.0),
                "ramPercent": after.get("ramPercent", 0.0),
                "ramUsed": after.get("ramUsed", 0),
                "maxTemp": after.get("maxTemp"),
                "diskFree": after.get("diskFree", 0),
            }
            try:
                history = self.settings.append_history(entry)
            except Exception:
                history = []
            result["historyEntry"] = entry
            result["history"] = history
            log.info(
                "Temizlik tamamlandı: %s dosya, %s bayt serbest, %s atlandı",
                result.get("deleted_files"), result.get("freed_bytes"), result.get("skipped"),
            )
            return result
        except Exception as exc:
            return self._error(exc, "Temizlik işlemi başarısız")

    @staticmethod
    def _sanitize_ids(category_ids: Any) -> list[str] | None:
        if category_ids is None:
            return None
        if not isinstance(category_ids, (list, tuple)):
            return None
        cleaned = [str(cid) for cid in category_ids if isinstance(cid, (str, int))][:30]
        return cleaned

    @staticmethod
    def _sanitize_age(min_age_hours: Any) -> float | None:
        if min_age_hours is None or min_age_hours == "":
            return None
        try:
            value = float(min_age_hours)
        except (TypeError, ValueError):
            return None
        if value < 0 or value > 24 * 365:
            return None
        return value

    # --------------------------------------------------------------- tarayıcı & sekme kontrolü
    def get_browser_windows(self, force: Any = False) -> dict[str, Any]:
        empty = {"ok": False, "uiaAvailable": False, "windows": [], "browsers": [], "totalWindows": 0, "totalTabs": 0, "error": None}
        if self.browser_tabs is None:
            return {**empty, "error": "Tarayıcı sekme servisi kullanılamıyor."}
        try:
            result = self.browser_tabs.list_windows(force=bool(force))
            if not isinstance(result, dict):
                return {**empty, "error": "Tarayıcı pencereleri okunamadı."}
            result.setdefault("ok", True)
            return result
        except Exception as exc:
            error = self._error(exc, "Tarayıcı pencereleri taranamadı")
            return {**empty, **error}

    def close_browser_tab(self, hwnd: Any, tab_title: Any = None, tab_index: Any = None) -> dict[str, Any]:
        if self.browser_tabs is None:
            return {"ok": False, "code": "not_supported", "error": "Tarayıcı sekme servisi kullanılamıyor."}
        try:
            idx: int | None
            try:
                idx = int(tab_index) if tab_index is not None and tab_index != "" else None
            except (TypeError, ValueError):
                idx = None
            result = self.browser_tabs.close_tab(
                int(hwnd),
                str(tab_title) if tab_title is not None and str(tab_title) != "" else None,
                idx,
            )
            log.info("Tek sekme kapatma: hwnd=%s title=%s idx=%s -> ok=%s msg=%s", hwnd, tab_title, idx, result.get("ok"), result.get("message") or result.get("error"))
            return result
        except Exception as exc:
            return self._error(exc, "Sekme kapatılamadı")

    def close_browser_window_tabs(self, hwnd: Any) -> dict[str, Any]:
        if self.browser_tabs is None:
            return {"ok": False, "error": "Tarayıcı sekme servisi kullanılamıyor."}
        try:
            result = self.browser_tabs.close_window_tabs(int(hwnd))
            log.info("Pencere toplu sekme kapatma: hwnd=%s -> ok=%s msg=%s", hwnd, result.get("ok"), result.get("message") or result.get("error"))
            return result
        except Exception as exc:
            return self._error(exc, "Penceredeki sekmeler kapatılamadı")

    # --------------------------------------------------------------- arka plan / oyun modu overlay
    def get_overlay_state(self) -> dict[str, Any]:
        try:
            supported = self.ensure_overlay_window() if self._window is not None else (self._overlay_window is not None)
            settings = self.settings.load()
            return {
                "ok": True,
                "supported": bool(supported),
                "visible": bool(supported and self._overlay_visible),
                "topmost": settings.get("overlay_topmost", True) is not False,
                "enabled": settings.get("overlay_enabled", True) is not False,
                "opacity": settings.get("overlay_opacity", 80),
            }
        except Exception as exc:
            return {"ok": False, "supported": False, "visible": False, "topmost": True, "enabled": False, "error": f"Overlay durumu okunamadı: {exc}"}

    def set_overlay_visible(self, visible: Any = True, topmost: Any = None) -> dict[str, Any]:
        try:
            show = self._as_bool(visible, True)
            patch: dict[str, Any] = {"overlay_enabled": show}
            if topmost is not None:
                patch["overlay_topmost"] = self._as_bool(topmost, True)
            saved = self.settings.update(patch)
            top = saved.get("overlay_topmost", True) is not False
            if self._window is not None and self._overlay_window is None:
                self.ensure_overlay_window()
            if self._overlay_window is None:
                return {
                    "ok": True, "supported": False, "visible": False, "topmost": top, "enabled": show,
                    "message": "Overlay widget'ı yalnızca masaüstü uygulamasında kullanılabilir; tarayıcı yedek modunda ayrı pencere açılamaz.",
                }
            applied, error = self._apply_overlay_window_state(show, top)
            if not applied:
                if error:
                    log.warning("Overlay durumu uygulanamadı: %s", error)
                    return {"ok": False, "supported": True, "visible": self._overlay_visible, "topmost": top, "enabled": show, "error": error}
            return {
                "ok": True, "supported": True, "visible": bool(self._overlay_visible), "topmost": top, "enabled": show,
                "message": ("Overlay widget açıldı; sol üst köşede " + ("her zaman üstte kalır." if top else "normal katmanda görünür."))
                if show else "Overlay widget gizlendi.",
            }
        except Exception as exc:
            return self._error(exc, "Overlay durumu değiştirilemedi")

    def set_overlay_topmost(self, topmost: Any = True) -> dict[str, Any]:
        try:
            value = self._as_bool(topmost, True)
            saved = self.settings.update({"overlay_topmost": value})
            if self._window is not None and self._overlay_window is None:
                self.ensure_overlay_window()
            supported = self._overlay_window is not None
            if supported:
                def _do() -> None:
                    try:
                        win = self._overlay_window
                        if win is not None:
                            win.on_top = value
                    except Exception as exc:
                        log.debug("Overlay her zaman üstte ayarlanamadı: %s", exc)
                if not self._ui_post(_do):
                    try:
                        self._overlay_window.on_top = value
                    except Exception as exc:
                        log.warning("Overlay her zaman üstte ayarlanamadı: %s", exc)
                        return {"ok": False, "supported": True, "visible": bool(self._overlay_visible), "topmost": saved.get("overlay_topmost", True) is not False, "enabled": saved.get("overlay_enabled", True) is not False, "error": f"Her zaman üstte modu değiştirilemedi: {exc}"}
            return {
                "ok": True, "supported": supported, "visible": bool(supported and self._overlay_visible),
                "topmost": value, "enabled": saved.get("overlay_enabled", True) is not False,
                "message": f"Her zaman üstte modu {'açıldı.' if value else 'kapatıldı.'}",
            }
        except Exception as exc:
            return self._error(exc, "Her zaman üstte modu değiştirilemedi")

    def hide_overlay(self) -> dict[str, Any]:
        try:
            saved = self.settings.update({"overlay_enabled": False})
            win = self._overlay_window
            if win is not None:
                def _do() -> None:
                    try:
                        win.hide()
                    except Exception as exc:
                        log.debug("Overlay gizlenemedi: %s", exc)
                if not self._ui_post(_do):
                    try:
                        win.hide()
                    except Exception as exc:
                        log.debug("Overlay gizlenemedi: %s", exc)
            self._overlay_visible = False
            return {
                "ok": True, "supported": self._overlay_window is not None, "visible": False,
                "topmost": saved.get("overlay_topmost", True) is not False, "enabled": False,
                "message": "Overlay widget gizlendi. Ana penceredeki üst çubuk düğmesinden yeniden açabilirsin.",
            }
        except Exception as exc:
            return self._error(exc, "Overlay gizlenemedi")

    def _get_ping_helper(self) -> Any:
        try:
            from core.benchmark import ping_host  # geç import: benchmark modülü yoksa overlay yine çalışır
            return ping_host
        except Exception:
            return None

    def _trigger_overlay_ping(self) -> None:
        now = time.time()
        with self._overlay_lock:
            if self._overlay_ping_running:
                return
            if now - float(self._overlay_ping.get("ts") or 0.0) < 1.5:
                return
            ping_fn = self._get_ping_helper()
            if ping_fn is None:
                return
            self._overlay_ping_running = True

        def _worker() -> None:
            try:
                res = ping_fn("1.1.1.1", count=1, timeout_ms=700)
                ok = bool(res.get("ok")) if isinstance(res, dict) else False
                avg = res.get("avgMs") if isinstance(res, dict) else None
                if avg is None and isinstance(res, dict):
                    avg = res.get("minMs")
                ms = round(float(avg), 1) if ok and avg is not None else None
                target = str(res.get("host") or "1.1.1.1") if isinstance(res, dict) else "1.1.1.1"
                with self._overlay_lock:
                    self._overlay_ping = {"ts": time.time(), "ms": ms, "target": target or "1.1.1.1", "ok": bool(ok and ms is not None)}
            except Exception as exc:
                log.debug("Overlay ping ölçümü başarısız: %s", exc)
                with self._overlay_lock:
                    self._overlay_ping = {"ts": time.time(), "ms": None, "target": "1.1.1.1", "ok": False}
            finally:
                with self._overlay_lock:
                    self._overlay_ping_running = False

        try:
            threading.Thread(target=_worker, name="EFKPulse-OverlayPing", daemon=True).start()
        except Exception as exc:
            log.debug("Overlay ping iş parçacığı başlatılamadı: %s", exc)
            with self._overlay_lock:
                self._overlay_ping_running = False

    def get_overlay_snapshot(self) -> dict[str, Any]:
        try:
            self._trigger_overlay_ping()
            try:
                latest = self.monitor.get_latest()
            except Exception:
                latest = {}
            cpu = latest.get("cpu") or {}
            mem = latest.get("memory") or {}
            net = latest.get("network") or {}
            thermal = latest.get("thermal") or []

            chosen: dict[str, Any] | None = None
            for item in thermal:
                if not isinstance(item, dict):
                    continue
                low = str(item.get("label") or "").lower()
                src = str(item.get("source") or "").lower()
                if any(k in low for k in ("cpu", "package", "core", "tctl", "tdie", "ryzen", "intel", "tahmini")) or "tahmin" in src:
                    chosen = item
                    break
            if chosen is None and thermal:
                valid = [t for t in thermal if isinstance(t, dict) and safe_float(t.get("value"), -999.0) > -20]
                if valid:
                    chosen = max(valid, key=lambda t: safe_float(t.get("value"), 0.0))
            cpu_temp: float | None = None
            temp_estimated = False
            temp_source = ""
            temp_label = ""
            if chosen is not None:
                val = safe_float(chosen.get("value"), -999.0)
                if -20.0 <= val <= 150.0:
                    cpu_temp = round(val, 1)
                temp_source = str(chosen.get("source") or "")
                temp_label = str(chosen.get("label") or "")
                temp_estimated = bool(chosen.get("estimated")) or "tahmin" in temp_source.lower() or "tahmini" in temp_label.lower()

            down_bps = max(0.0, safe_float(net.get("downBps"), 0.0))
            up_bps = max(0.0, safe_float(net.get("upBps"), 0.0))
            net_down = round(down_bps * 8.0 / 1_000_000.0, 2)
            net_up = round(up_bps * 8.0 / 1_000_000.0, 2)
            net_total = round((down_bps + up_bps) * 8.0 / 1_000_000.0, 2)

            mem_total = max(0.0, safe_float(mem.get("total"), 0.0))
            mem_used = max(0.0, safe_float(mem.get("used"), 0.0))
            gib = 1024.0 ** 3
            settings = self.settings.load()
            theme = settings.get("theme", "blush")
            if theme not in ("blush", "nude", "sage", "slate"):
                theme = "blush"
            with self._overlay_lock:
                ping = dict(self._overlay_ping)
            return {
                "ok": True,
                "ts": int(time.time() * 1000),
                "cpuPercent": round(max(0.0, min(100.0, safe_float(cpu.get("percent"), 0.0))), 1),
                "cpuTemp": cpu_temp,
                "cpuTempEstimated": bool(temp_estimated),
                "cpuTempSource": temp_source,
                "cpuTempLabel": temp_label,
                "ramPercent": round(max(0.0, min(100.0, safe_float(mem.get("percent"), 0.0))), 1),
                "ramUsedGb": round(mem_used / gib, 2),
                "ramTotalGb": round(mem_total / gib, 2),
                "networkMbps": net_total,
                "netDownMbps": net_down,
                "netUpMbps": net_up,
                "pingMs": ping.get("ms"),
                "pingTarget": ping.get("target") or "1.1.1.1",
                "pingOk": bool(ping.get("ok")),
                "topmost": settings.get("overlay_topmost", True) is not False,
                "opacity": settings.get("overlay_opacity", 80),
                "visible": bool(self._overlay_window is not None and self._overlay_visible),
                "theme": theme,
                "uptimeSec": latest.get("uptime"),
                "updatedAt": int(latest.get("ts") or int(time.time() * 1000)),
            }
        except Exception as exc:
            log.exception("Overlay anlık görüntüsü alınamadı: %s", exc)
            return {
                "ok": False, "ts": int(time.time() * 1000), "error": f"Overlay verisi alınamadı: {exc}",
                "cpuPercent": 0, "cpuTemp": None, "cpuTempEstimated": False, "cpuTempSource": "",
                "ramPercent": 0, "ramUsedGb": 0, "ramTotalGb": 0, "networkMbps": 0, "netDownMbps": 0, "netUpMbps": 0,
                "pingMs": None, "pingTarget": "1.1.1.1", "pingOk": False, "topmost": True, "visible": False,
                "theme": "blush", "uptimeSec": None, "updatedAt": int(time.time() * 1000),
            }

    # --------------------------------------------------------------- total benchmark
    def start_benchmark(self) -> dict[str, Any]:
        if self.benchmark is None:
            return {"ok": False, "error": "Benchmark servisi kullanılamıyor."}
        try:
            result = self.benchmark.start()
            if isinstance(result, dict):
                result.setdefault("ok", True)
                return result
            return {"ok": False, "error": "Benchmark başlatılamadı."}
        except Exception as exc:
            return self._error(exc, "Benchmark başlatılamadı")

    def get_benchmark_status(self, job_id: Any = None) -> dict[str, Any]:
        empty = {
            "ok": False, "status": "error", "progress": 0, "stage": "idle", "message": "",
            "jobId": None, "startedAt": None, "finishedAt": None, "error": None,
            "partial": None, "result": None, "history": [],
        }
        if self.benchmark is None:
            return {**empty, "error": "Benchmark servisi kullanılamıyor.", "message": "Benchmark servisi kullanılamıyor."}
        try:
            jid = str(job_id) if job_id is not None and str(job_id) != "" else None
            result = self.benchmark.status(jid)
            if isinstance(result, dict):
                result.setdefault("ok", True)
                return result
            return {**empty, "error": "Benchmark durumu okunamadı."}
        except Exception as exc:
            err = self._error(exc, "Benchmark durumu okunamadı")
            return {**empty, **err, "message": err.get("error", "")}

    # --------------------------------------------------------------- bakım, öneri, test
    def _build_maintenance_overview(self, scan: dict[str, Any]) -> dict[str, Any]:
        cats = scan.get("categories") or []
        by_id = {c.get("id"): c for c in cats if isinstance(c, dict)}
        cleanable = []
        cleanable_bytes = 0
        cleanable_files = 0
        for cid in CLEANABLE_CATEGORY_IDS:
            cat = by_id.get(cid)
            if not cat or not cat.get("available"):
                continue
            b = int(cat.get("bytes") or 0)
            if b > 0:
                cleanable.append(cid)
                cleanable_bytes += b
                cleanable_files += int(cat.get("files") or 0)
        recycle = by_id.get("recycle_bin") or {}
        metrics = self._capture_metrics()
        try:
            browsers = browser_cache_breakdown()
        except Exception:
            browsers = []
        return {
            "scan": scan,
            "cleanableBytes": cleanable_bytes,
            "cleanableFiles": cleanable_files,
            "cleanableIds": cleanable,
            "recycleBin": {
                "bytes": int(recycle.get("bytes") or 0),
                "items": int(recycle.get("files") or 0),
                "available": bool(recycle.get("available", False)),
            },
            "browserCaches": browsers,
            "diskFree": metrics.get("diskFree", 0),
            "diskTotal": metrics.get("diskTotal", 0),
            "admin": is_admin(),
            "generatedAt": int(time.time() * 1000),
        }

    def get_maintenance_overview(self, force: Any = False) -> dict[str, Any]:
        try:
            scan = self._scan_all(force=bool(force))
            data = self._build_maintenance_overview(scan)
            data["ok"] = True
            return data
        except Exception as exc:
            return self._error(exc, "Bakım özeti alınamadı")

    def get_browser_caches(self) -> dict[str, Any]:
        try:
            return {"ok": True, "browsers": browser_cache_breakdown()}
        except Exception as exc:
            return self._error(exc, "Tarayıcı önbellekleri okunamadı")

    def get_recommendations(self, force: Any = False) -> dict[str, Any]:
        try:
            snap = self.monitor.get_latest()
            proc = self.processes.get_processes()
            scan = self._scan_all(force=bool(force))
            recs = self.recommender.build(snap, proc.get("groups") or [], scan, force=bool(force))
            return {"ok": True, "recommendations": recs, "generatedAt": int(time.time() * 1000)}
        except Exception as exc:
            return self._error(exc, "Öneriler oluşturulamadı")

    def run_full_test(self) -> dict[str, Any]:
        """Tüm sensörleri, diskleri, önbellekleri ve süreçleri sıfırdan test eder."""
        started = time.time()
        try:
            hw = self.hardware.get(force=True)
            try:
                self.processes.refresh()
            except Exception:
                pass
            snap = self.monitor.refresh_sensors_now()
            try:
                hw["thermal"] = snap.get("thermal", [])
                hw["uptime"] = snap.get("uptime", 0)
            except Exception:
                pass
            scan = self.cleaner.scan(None)
            self._maintenance_scan = scan
            self._maintenance_scan_at = time.time()
            proc = self.processes.get_processes()
            overview = self._build_maintenance_overview(scan)
            recs = self.recommender.build(snap, proc.get("groups") or [], scan, force=True)
            hotspot = snap.get("hotspot") or {}
            entry = {
                "kind": "test",
                "label": "Her Şeyi Yeniden Test Et",
                "cpuPercent": (snap.get("cpu") or {}).get("percent", 0.0),
                "ramPercent": (snap.get("memory") or {}).get("percent", 0.0),
                "ramUsed": (snap.get("memory") or {}).get("used", 0),
                "maxTemp": max([safe_float(t.get("value"), 0.0) for t in snap.get("thermal") or []] or [0.0]) or None,
                "diskFree": overview.get("diskFree", 0),
                "diskTotal": overview.get("diskTotal", 0),
                "cleanableBytes": overview.get("cleanableBytes", 0),
                "processCount": (proc.get("summary") or {}).get("total", 0),
                "hotspotTitle": hotspot.get("title"),
            }
            history = self.settings.append_history(entry)
            duration_ms = int((time.time() - started) * 1000)
            return {
                "ok": True,
                "snapshot": snap,
                "processes": proc,
                "hardware": hw,
                "scan": scan,
                "maintenance": overview,
                "recommendations": recs,
                "history": history,
                "historyEntry": entry,
                "durationMs": duration_ms,
            }
        except Exception as exc:
            return self._error(exc, "Sistem testi tamamlanamadı")

    def flush_dns(self) -> dict[str, Any]:
        try:
            result = _flush_dns()
            if isinstance(result, dict) and not result.get("ok") and "yönetici" in str(result.get("message", "")).lower():
                result["needsAdmin"] = True
            return result
        except Exception as exc:
            return self._error(exc, "DNS önbelleği temizlenemedi")

    def renew_network(self) -> dict[str, Any]:
        try:
            return _renew_network()
        except Exception as exc:
            return self._error(exc, "Ağ adaptörü yenilenemedi")

    def send_notification(self, title: Any = "EFKPulse", message: Any = "", kind: Any = "info") -> dict[str, Any]:
        try:
            return send_desktop_notification(str(title or "EFKPulse")[:120], str(message or "")[:280], str(kind or "info"))
        except Exception as exc:
            return self._error(exc, "Masaüstü bildirimi gönderilemedi")

    # --------------------------------------------------------------- donanım
    def export_hardware_report(self, mode: Any = "file") -> dict[str, Any]:
        try:
            info = self.hardware.get()
            text = format_hardware_report(info)
            if str(mode).lower() == "clipboard":
                copied = copy_text_to_clipboard(text)
                return {
                    "ok": copied, "copied": copied,
                    "message": "Donanım raporu panoya kopyalandı." if copied else "Donanım raporu panoya kopyalanamadı.",
                }
            out_dir = DATA_DIR / "reports"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"donanim_raporu_{time.strftime('%Y%m%d_%H%M%S')}.txt"
            path.write_text(text, encoding="utf-8")
            return {"ok": True, "path": str(path), "message": f"Donanım raporu kaydedildi: {path}"}
        except Exception as exc:
            return self._error(exc, "Donanım raporu oluşturulamadı")

    def get_hardware_info(self, force: Any = False) -> dict[str, Any]:
        try:
            info = self.hardware.get(force=bool(force))
            try:
                latest = self.monitor.get_latest()
                info["thermal"] = latest.get("thermal", [])
                info["uptime"] = latest.get("uptime", 0)
            except Exception:
                info["thermal"] = []
                info["uptime"] = 0
            return {"ok": True, "info": info, "app": self._app_info()}
        except Exception as exc:
            return self._error(exc, "Donanım bilgileri alınamadı")

    # --------------------------------------------------------------- yardımcı işlemler
    def open_data_folder(self) -> dict[str, Any]:
        try:
            path = DATA_DIR
            path.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(path))  # type: ignore[attr-defined]
                return {"ok": True, "path": str(path)}
            return {"ok": False, "error": "Klasör açma bu platformda desteklenmiyor.", "path": str(path)}
        except Exception as exc:
            return self._error(exc, "Veri klasörü açılamadı")

    def open_logs_folder(self) -> dict[str, Any]:
        return self.open_data_folder()

    def quit_app(self) -> dict[str, Any]:
        try:
            if self._window is not None:
                try:
                    # Ana pencereyi kapat; closed olayı overlay'i güvenle kapatır.
                    self._window.destroy()
                except Exception:
                    pass
            elif self._web_shutdown is not None:
                threading.Thread(target=self._web_shutdown, daemon=True).start()
            return {"ok": True}
        except Exception as exc:
            return self._error(exc, "Uygulama kapatılamadı")

    def restart_as_admin(self) -> dict[str, Any]:
        """Uygulamayı UAC onayıyla yönetici olarak yeniden başlatır."""
        if os.name != "nt":
            return {"ok": False, "error": "Yönetici olarak yeniden başlatma yalnızca Windows'ta desteklenir."}
        if is_admin():
            return {"ok": True, "already": True, "message": "EFKPulse zaten yönetici olarak çalışıyor."}
        try:
            import ctypes

            executable = sys.executable
            params = ""
            workdir = str(USER_ROOT)
            if not IS_FROZEN:
                try:
                    pythonw = Path(executable).with_name("pythonw.exe")
                    if pythonw.is_file():
                        executable = str(pythonw)
                except Exception:
                    pass
                params = f'"{Path(__file__).resolve()}"'
                workdir = str(APP_DIR)
            window = self._window
            web_shutdown = self._web_shutdown
            _release_single_instance()
            result = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params if params else None, workdir, 1)
            if result <= 32:
                _acquire_single_instance()
                return {"ok": False, "error": "Yönetici izni iptal edildi veya yeni süreç başlatılamadı."}
            log.info("EFKPulse yönetici olarak yeniden başlatılıyor (ShellExecute=%s)", result)

            def _close_old() -> None:
                time.sleep(0.45)
                if window is not None:
                    try:
                        window.destroy()
                    except Exception:
                        pass
                elif web_shutdown is not None:
                    try:
                        web_shutdown()
                    except Exception:
                        pass

            threading.Thread(target=_close_old, name="EFKPulse-Elevate", daemon=True).start()
            return {"ok": True, "message": "EFKPulse yönetici olarak yeniden başlatılıyor…"}
        except Exception as exc:
            try:
                _acquire_single_instance()
            except Exception:
                pass
            return self._error(exc, "Yönetici olarak yeniden başlatılamadı")


# ============================================================================ HTTP yedek modu
def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def start_web_server(api: EFKPulseApi, port: int = 0) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    web_root = WEB_DIR.resolve()
    assets_root = ASSETS_DIR.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "EFKPulse/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # sessiz HTTP günlüğü
            log.debug("HTTP %s - %s", self.address_string(), fmt % args)

        def _send(self, status: int, body: bytes, content_type: str, cache: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_json(self, status: int, payload: Any) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == "/api/ping":
                self._send_json(200, api.ping())
                return
            if path in ("/", "/index.html"):
                target = web_root / "index.html"
            elif path.startswith("/assets/"):
                target = (assets_root / path[len("/assets/"):]).resolve()
                if not _is_within(target, assets_root):
                    self._send_json(404, {"ok": False, "error": "Bulunamadı"})
                    return
            elif path.startswith("/web/"):
                target = (web_root / path[len("/web/"):]).resolve()
                if not _is_within(target, web_root):
                    self._send_json(404, {"ok": False, "error": "Bulunamadı"})
                    return
            else:
                target = (web_root / path.lstrip("/")).resolve()
                if not _is_within(target, web_root):
                    self._send_json(404, {"ok": False, "error": "Bulunamadı"})
                    return
            if not target.is_file():
                self._send_json(404, {"ok": False, "error": "Bulunamadı"})
                return
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if target.suffix.lower() == ".js":
                ctype = "text/javascript; charset=utf-8"
            elif target.suffix.lower() == ".css":
                ctype = "text/css; charset=utf-8"
            elif target.suffix.lower() in (".html", ".htm"):
                ctype = "text/html; charset=utf-8"
            elif target.suffix.lower() == ".svg":
                ctype = "image/svg+xml"
            try:
                body = target.read_bytes()
            except OSError:
                self._send_json(404, {"ok": False, "error": "Dosya okunamadı"})
                return
            self._send(200, body, ctype, cache=target.suffix.lower() not in (".html", ".js", ".css"))

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self._send_json(404, {"ok": False, "error": "Bulunamadı"})
                return
            method = parsed.path[len("/api/"):].strip("/")
            if method not in API_METHODS:
                self._send_json(404, {"ok": False, "error": "Bilinmeyen API metodu"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = 0
            if length > 1_000_000:
                self._send_json(413, {"ok": False, "error": "İstek çok büyük"})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                params = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(params, dict):
                    params = {}
            except Exception:
                params = {}
            try:
                fn = getattr(api, method)
                result = fn(**params)
            except TypeError as exc:
                result = {"ok": False, "error": f"Geçersiz parametre: {exc}"}
            except Exception as exc:
                log.exception("HTTP API hatası (%s): %s", method, exc)
                result = {"ok": False, "error": str(exc)}
            self._send_json(200, _json_safe(result))

    # Port 0 ise boş port seç; 8765 doluysa sıradaki porta geç.
    server: ThreadingHTTPServer | None = None
    for candidate in ([port] if port else [0, 8765, 8766, 8767, 8768]):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            break
        except OSError:
            continue
    if server is None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    actual_port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, name="EFKPulse-HTTP", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{actual_port}/"
    return server, thread, url


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


# ============================================================================ tek örnek koruması
_MUTEX_HANDLE: Any = None


def _acquire_single_instance() -> bool:
    """Aynı anda ikinci bir EFKPulse penceresi açılmasını engeller."""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        # Sürüm 2: eski sürümden kalan kilitli/yükseltilmiş örneklerle çakışmamak için
        # tek örnek adı yenilendi; aynı sürümün ikinci kopyası yine engellenir.
        # Test kopyaları EFKPULSE_MUTEX_SUFFIX ile ayrı kilit kullanabilir.
        suffix = "".join(ch for ch in os.environ.get("EFKPULSE_MUTEX_SUFFIX", "").strip() if ch.isalnum() or ch in "_-")[:32]
        mutex_name = "Local\\EFKPulse_SingleInstance_v2" + (f"_{suffix}" if suffix else "")
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = ctypes.get_last_error()
        if not handle:
            return True
        _MUTEX_HANDLE = handle
        if last_error == 183:  # ERROR_ALREADY_EXISTS
            return False
        return True
    except Exception:
        return True


def _release_single_instance() -> None:
    """Yönetici olarak yeniden başlatmadan önce tek örnek mutex'ini serbest bırakır."""
    global _MUTEX_HANDLE
    if _MUTEX_HANDLE:
        try:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(_MUTEX_HANDLE)
        except Exception:
            pass
        _MUTEX_HANDLE = None


def _show_info_box(title: str, message: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, title, 0x40)
    except Exception:
        pass


# ============================================================================ giriş noktası
def run_web_mode(api: EFKPulseApi, port: int, open_browser: bool) -> int:
    api.start()
    server, thread, url = start_web_server(api, port=port)
    api.attach_web_shutdown(server.shutdown)
    log.info("EFKPulse web modu hazır: %s", url)
    print(f"EFKPulse çalışıyor: {url}")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
        api.stop()
    return 0


def run_gui_mode(api: EFKPulseApi, debug: bool) -> int:
    try:
        import webview
    except Exception as exc:
        log.warning("pywebview yüklenemedi (%s); tarayıcı moduna geçiliyor.", exc)
        return run_web_mode(api, port=0, open_browser=True)

    index = WEB_DIR / "index.html"
    if not index.is_file():
        log.error("Arayüz dosyası bulunamadı: %s", index)
        return run_web_mode(api, port=0, open_browser=True)

    api.start()
    try:
        branding = api.logo.get_branding()
        icon_path = branding.get("iconPath") if branding else None
    except Exception:
        icon_path = None

    try:
        # Son kullanılan pencere konum/boyutu settings.json'dan geri yüklenir.
        saved_window: dict[str, Any] = {}
        try:
            saved_window = api.settings.load().get("window") or {}
        except Exception:
            saved_window = {}
        win_kwargs: dict[str, Any] = {
            "width": 1440,
            "height": 900,
            "min_size": (1120, 720),
            "background_color": "#0f1219",
            "text_select": False,
            "zoomable": False,
            "confirm_close": False,
        }
        try:
            sw = int(saved_window.get("width") or 0)
            sh = int(saved_window.get("height") or 0)
            if 1000 <= sw <= 5000:
                win_kwargs["width"] = max(1120, sw)
            if 640 <= sh <= 3500:
                win_kwargs["height"] = max(720, sh)
            sx, sy = saved_window.get("x"), saved_window.get("y")
            if sx is not None and sy is not None and -20000 <= int(sx) <= 20000 and -20000 <= int(sy) <= 20000:
                win_kwargs["x"] = int(sx)
                win_kwargs["y"] = int(sy)
        except Exception:
            pass
        window = webview.create_window(
            APP_TITLE,
            url=index.as_uri(),
            js_api=api,
            **win_kwargs,
        )
        api.attach_window(window)
        # Overlay penceresi webview.start() öncesinde oluşturulur; çalışan UI'da sonradan
        # ikinci WebView2 penceresi açmak ana pencerenin donmasına neden oluyordu.
        api.ensure_overlay_window()

        # Arka plan / oyun modu overlay penceresi ana pencere yüklendikten sonra
        # (get_overlay_state çağrısı veya aşağıdaki arka plan göreviyle) oluşturulur.
        # Böylece iki WebView2 penceresinin başlatma yarışı açılışı kilitlemez.

        def _ensure_overlay_after_start(*_args: Any) -> None:
            try:
                try:
                    window.events.loaded.wait(12.0)
                except Exception:
                    pass
                # Ana arayüz açılışını (boot) bekletmemek için overlay'i biraz sonra oluştur.
                time.sleep(3.0)
                api.ensure_overlay_window()
            except Exception as exc:
                log.debug("Overlay arka plan başlatması: %s", exc)

        def _remember_geometry(*_args: Any) -> None:
            # Yalnızca geometriyi kaydet. Overlay penceresini burada (FormClosing içinde)
            # yok etmek UI iş parçacığında kilitlenmeye yol açıyor; ana pencere kapanınca
            # pywebview döngüsü sonlanır ve api.stop() overlay'i güvenle kapatır.
            log.info("Ana pencere kapanıyor; geometri kaydediliyor.")
            api.capture_window_geometry(window)

        def _close_overlay_after_main(*_args: Any) -> None:
            # Ana pencere kapandıktan sonra (closed olayı ayrı iş parçacığında çalışır)
            # overlay'i kapat; aksi halde overlay penceresi açık kaldığı için uygulama
            # döngüsü sonlanmaz. FormClosing içinde yok etmek kilitlenmeye yol açıyordu.
            log.info("Ana pencere kapandı; overlay kapatılıyor.")
            try:
                api.destroy_overlay()
            except Exception as exc:
                log.debug("Overlay ana pencere kapanınca kapatılamadı: %s", exc)

        try:
            window.events.closing += _remember_geometry
            window.events.closed += _close_overlay_after_main
        except Exception:
            pass
        storage = DATA_DIR / "webview"
        storage.mkdir(parents=True, exist_ok=True)
        log.info("EFKPulse masaüstü penceresi açılıyor (ikon: %s)", icon_path)
        webview.start(
            func=None,
            icon=icon_path if icon_path and os.path.isfile(icon_path) else None,
            debug=debug,
            private_mode=False,
            storage_path=str(storage),
        )
    except Exception as exc:
        log.exception("Masaüstü penceresi başlatılamadı (%s); tarayıcı moduna geçiliyor.", exc)
        try:
            return run_web_mode(api, port=0, open_browser=True)
        except Exception:
            return 1
    finally:
        api.stop()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="EFKPulse — Sistem İzleme, Analiz ve Akıllı Temizlik")
    parser.add_argument("--web", action="store_true", help="Masaüstü penceresi yerine yerel tarayıcı modunda çalıştır")
    parser.add_argument("--port", type=int, default=0, help="Web modu portu (varsayılan: boş port / 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Web modunda tarayıcıyı otomatik açma")
    parser.add_argument("--debug", action="store_true", help="Ayrıntılı günlük ve geliştirici araçları")
    parser.add_argument("--version", action="store_true", help="Sürümü yazdır ve çık")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {VERSION} — {COMPANY}")
        return 0
    setup_logging(DATA_DIR, debug=args.debug)
    try:
        if args.web:
            api = EFKPulseApi()
            return run_web_mode(api, port=args.port, open_browser=not args.no_browser)
        if not _acquire_single_instance():
            _show_info_box(APP_NAME, "EFKPulse zaten çalışıyor. Açık olan pencereyi kullanabilirsiniz.")
            return 0
        api = EFKPulseApi()
        return run_gui_mode(api, debug=args.debug)
    except Exception as exc:  # pragma: no cover - son güvenlik ağı
        log.exception("EFKPulse başlatılamadı: %s", exc)
        try:
            (DATA_DIR / "startup_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        _show_info_box(APP_NAME, f"EFKPulse başlatılamadı:\n{exc}\n\nAyrıntılar için data\\efkpulse.log dosyasına bakın.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
