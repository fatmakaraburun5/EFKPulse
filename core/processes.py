"""Süreç izleme, son kullanım tahmini ve güvenli sonlandırma mantığı.

Performans için CPU/bellek/başlangıç zamanı Windows yerel API'leriyle
(GetProcessTimes + GetProcessMemoryInfo) okunur; ad/kullanıcı/yol için psutil
kullanılır. Erişim korumalı sistem süreçleri sessizce atlanır.

Her süreç için son gözlenen CPU etkinliği "son kullanım" zamanı olarak tutulur.
Sonlandırma isteğinde PID yeniden kullanımına karşı süreç adı ve başlangıç
zamanı doğrulanır; kritik süreçler korunur, sistem bileşenleri için ek onay
(``force=True``) istenir.
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import threading
import time
from ctypes import wintypes
from typing import Any

import psutil

from .util import IS_WINDOWS, clamp, safe_int

# İkon sağlayıcı isteğe bağlıdır: modül henüz yoksa veya yüklenemezse
# simge sözlüğü boş döner ve süreç listesi çalışmaya devam eder.
try:
    from .icons import IconProvider  # type: ignore[attr-defined]
except Exception:  # ImportError dahil
    IconProvider = None  # type: ignore[assignment, misc]

log = logging.getLogger("efkpulse.processes")

# Sonlandırılması asla önerilmeyen kritik Windows ve kabuk süreçleri.
PROTECTED_NAMES = {
    "system idle process",
    "system",
    "registry",
    "memory compression",
    "memcompression",
    "secure system",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "lsm.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "dwm.exe",
    "explorer.exe",
    "sihost.exe",
    "taskhostw.exe",
    "runtimebroker.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "searchapp.exe",
    "searchindexer.exe",
    "textinputhost.exe",
    "applicationframehost.exe",
    "lockapp.exe",
    "widgets.exe",
    "widgetservice.exe",
    "audiodg.exe",
    "ctfmon.exe",
    "conhost.exe",
    "msmpeng.exe",
    "nissrv.exe",
    "securityhealthservice.exe",
    "securityhealthsystray.exe",
    "wmiprvse.exe",
    "dashost.exe",
    "spoolsv.exe",
    "consent.exe",
    "logonui.exe",
    "useroobebroker.exe",
    "backgroundtaskhost.exe",
    "smartscreen.exe",
    "trustedinstaller.exe",
    "tiworker.exe",
    "sppsvc.exe",
    "wudfhost.exe",
    "unsecapp.exe",
    "dllhost.exe",
    "systemsettings.exe",
    "shelldll_host.exe",
    "comppkgsrv.exe",
    "lsaiso.exe",
    "vmmem",
    "vmmemwsl",
    "registry",
    "idle",
}

PROTECTED_REASONS = {
    "system idle process": "Sistem boşta kalma süreci; işletim sisteminin ayrılmaz parçası.",
    "system": "Windows çekirdeği; sonlandırılamaz.",
    "registry": "Kayıt defteri bellek önbelleği; kapatılamaz.",
    "memory compression": "Bellek sıkıştırma süreci; kapatılması sistemi kilitleyebilir.",
    "memcompression": "Bellek sıkıştırma süreci; kapatılması sistemi kilitleyebilir.",
    "explorer.exe": "Windows kabuğu; kapatılması masaüstü ve görev çubuğunu sonlandırır.",
    "dwm.exe": "Masaüstü pencere yöneticisi; kapatılması ekran görüntüsünü bozar.",
    "lsass.exe": "Güvenlik hesabı yöneticisi; kapatılması oturumu sonlandırır.",
    "csrss.exe": "İstemci/sunucu çalışma zamanı; kritik sistem süreci.",
    "winlogon.exe": "Oturum açma süreci; kritik sistem süreci.",
    "services.exe": "Hizmet denetim yöneticisi; kritik sistem süreci.",
    "smss.exe": "Oturum yöneticisi; kritik sistem süreci.",
    "svchost.exe": "Paylaşımlı Windows hizmetleri barındırıcısı; birçok sistemi etkiler.",
    "msmpeng.exe": "Microsoft Defender Antivirus motoru; güvenlik korumasını durdurur.",
}

STATUS_LABELS = {
    "running": "Çalışıyor",
    "sleeping": "Beklemede",
    "disk-sleep": "Disk bekliyor",
    "stopped": "Durduruldu",
    "suspended": "Askıda",
    "zombie": "Zombi",
    "waking": "Uyanıyor",
    "dead": "Sonlandı",
    "idle": "Boşta",
}

SAFETY_LABELS = {"safe": "Güvenli", "caution": "Dikkatli", "protected": "Korumalı"}

# Bilinen tarayıcılar: gruplamada dostça ad ve isBrowser=True için kullanılır.
BROWSER_DISPLAY_NAMES: dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave",
    "firefox.exe": "Mozilla Firefox",
    "opera.exe": "Opera",
    "opera_gx.exe": "Opera GX",
    "vivaldi.exe": "Vivaldi",
    "yandex.exe": "Yandex Browser",
    "chromium.exe": "Chromium",
}

# Sık kullanılan diğer süreçler için Türkçe dostça adlar (anahtar: küçük harf ad).
KNOWN_DISPLAY_NAMES: dict[str, str] = {
    "discord.exe": "Discord",
    "spotify.exe": "Spotify",
    "steam.exe": "Steam",
    "code.exe": "Visual Studio Code",
    "explorer.exe": "Windows Gezgini",
    "msedgewebview2.exe": "Microsoft Edge WebView2",
    "python.exe": "Python",
    "pythonw.exe": "Python (Arka Plan)",
    "powershell.exe": "PowerShell",
    "windowsterminal.exe": "Windows Terminal",
    "taskmgr.exe": "Görev Yöneticisi",
    "searchhost.exe": "Windows Arama",
    "startmenuexperiencehost.exe": "Başlat Menüsü",
    "shellexperiencehost.exe": "Windows Kabuğu",
    "textinputhost.exe": "Metin Girişi",
    "applicationframehost.exe": "Uygulama Çerçevesi",
    "runtimebroker.exe": "Çalışma Zamanı Aracısı",
    "svchost.exe": "Windows Hizmetleri (svchost)",
    "dwm.exe": "Masaüstü Pencere Yöneticisi",
    "csrss.exe": "İstemci/Sunucu Çalışma Zamanı",
    "wininit.exe": "Windows Başlatma",
    "services.exe": "Hizmet Denetim Yöneticisi",
    "lsass.exe": "Güvenlik Hesabı Yöneticisi",
    "msmpeng.exe": "Microsoft Defender",
    "registry": "Kayıt Defteri",
    "memcompression": "Bellek Sıkıştırma",
    "system": "Sistem",
    "system idle process": "Boşta Kalma Süreci",
}

# _build_groups içinde kullanılan tüm bilinen adlar.
_DISPLAY_NAMES: dict[str, str] = {**KNOWN_DISPLAY_NAMES, **BROWSER_DISPLAY_NAMES}


def _display_name(name: str) -> str:
    """Süreç adından kullanıcıya gösterilecek dostça adı üretir."""
    lname = (name or "").strip().lower()
    if lname in _DISPLAY_NAMES:
        return _DISPLAY_NAMES[lname]
    # Bilinmeyen adlarda .exe uzantısını at ve ilk harfi büyüt.
    base = lname[:-4] if lname.endswith(".exe") else lname
    if not base:
        return "Bilinmeyen süreç"
    return base[:1].upper() + base[1:]


def _format_ram(nbytes: int) -> str:
    """Bayt değerini '420 MB' veya '1,4 GB' biçiminde gösterir."""
    try:
        value = max(0.0, float(nbytes))
    except (TypeError, ValueError):
        value = 0.0
    if value < 1024.0 * 1024.0 * 1024.0:
        return f"{int(round(value / (1024.0 * 1024.0)))} MB"
    return f"{value / (1024.0 * 1024.0 * 1024.0):.1f} GB".replace(".", ",")


def _system_root() -> str:
    return os.environ.get("SystemRoot", r"C:\Windows").rstrip("\\").lower()


def classify_process(pid: int, name: str, exe: str | None, username: str | None) -> tuple[str, str, str]:
    """Süreç için (güvenlik, açıklama, kategori) üçlüsünü döndürür.

    güvenlik: ``safe`` (kullanıcı uygulaması), ``caution`` (sistem bileşeni /
    emin olunması gereken), ``protected`` (asla sonlandırılmaz).
    """
    lname = (name or "").strip().lower()
    own_pid = os.getpid()
    parent_pid = os.getppid()
    if pid in (0, 4):
        return "protected", "Çekirdek/boşta kalma süreci; işletim sisteminin ayrılmaz parçası.", "Sistem"
    if pid in (own_pid, parent_pid):
        return "protected", "EFKPulse uygulamasının kendi süreci; kapatılamaz.", "Uygulama"
    if lname.startswith("efkpulse"):
        return "protected", "EFKPulse süreci; uygulama tarafından korunuyor.", "Uygulama"
    if lname in PROTECTED_NAMES:
        reason = PROTECTED_REASONS.get(lname, "Kritik Windows bileşeni; kapatılması sistem kararlılığını bozabilir.")
        return "protected", reason, "Sistem"

    user_l = (username or "").lower()
    is_system_account = any(
        tag in user_l for tag in ("nt authority\\system", "local service", "network service", "nt authority\\local")
    )
    exe_l = (exe or "").strip().lower()
    win_dir = _system_root()
    in_windows = exe_l.startswith(win_dir + "\\") or exe_l.startswith("c:\\windows\\")

    if in_windows:
        return "caution", "Windows sistem dosyasından çalışıyor; kapatmadan önce emin olun.", "Windows"
    if not exe_l and is_system_account:
        return "caution", "Sistem hesabı altında çalışıyor ve konumu okunamadı; dikkatli olun.", "Sistem"
    if is_system_account:
        return "caution", "Sistem hesabı altında çalışan bir hizmet/arka plan süreci.", "Arka Plan"
    if not exe_l:
        return "caution", "Konum bilgisi okunamadı (Windows tarafından korunuyor veya yönetici izni gerekiyor).", "Sistem"
    return "safe", "Kullanıcı uygulaması; kapatmadan önce kaydedilmemiş verileri kontrol edin.", "Uygulama"


# --------------------------------------------------------------------------- Windows yerel API
class _ProcessMemoryCountersEx(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _WinProcessApi:
    """OpenProcess + GetProcessTimes + GetProcessMemoryInfo hızlı okuyucusu."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    EPOCH_DIFF_SECONDS = 11644473600.0

    def __init__(self) -> None:
        self.ok = False
        if not IS_WINDOWS:
            return
        try:
            self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.psapi = ctypes.WinDLL("psapi", use_last_error=True)
            self.k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.k32.OpenProcess.restype = wintypes.HANDLE
            self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
            self.k32.CloseHandle.restype = wintypes.BOOL
            self.k32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            self.k32.GetProcessTimes.restype = wintypes.BOOL
            self.psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCountersEx),
                wintypes.DWORD,
            ]
            self.psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            self._pmc_size = ctypes.sizeof(_ProcessMemoryCountersEx)
            self.ok = True
        except Exception as exc:  # pragma: no cover
            log.debug("Yerel süreç API'leri yüklenemedi: %s", exc)

    @staticmethod
    def _ft_to_int(ft: wintypes.FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    def read(self, pid: int) -> dict[str, Any] | None:
        """Süreç açılabiliyorsa CPU/bellek/başlangıç zamanını döndürür."""
        handle = self.k32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            creation = wintypes.FILETIME()
            exit_time = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            has_times = bool(
                self.k32.GetProcessTimes(
                    handle, ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(kernel), ctypes.byref(user)
                )
            )
            pmc = _ProcessMemoryCountersEx()
            pmc.cb = self._pmc_size
            has_mem = bool(self.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), self._pmc_size))
            if not has_times and not has_mem:
                return None
            cpu_seconds = (self._ft_to_int(kernel) + self._ft_to_int(user)) / 10_000_000.0 if has_times else 0.0
            created = self._ft_to_int(creation) / 10_000_000.0 - self.EPOCH_DIFF_SECONDS if has_times else 0.0
            return {
                "cpuTime": cpu_seconds,
                "rss": int(pmc.WorkingSetSize) if has_mem else 0,
                "created": max(0.0, created),
            }
        except Exception:
            return None
        finally:
            self.k32.CloseHandle(handle)


_NATIVE_API: _WinProcessApi | None = None


def _get_native_api() -> _WinProcessApi:
    global _NATIVE_API
    if _NATIVE_API is None:
        _NATIVE_API = _WinProcessApi()
    return _NATIVE_API


def _ppid_snapshot() -> dict[int, int] | None:
    # Windows'ta Process.ppid() her çağrıda tüm süreç tablosunu okur; yenileme başına tek seferde alınır.
    try:
        return dict(psutil._ppid_map())  # type: ignore[attr-defined]
    except Exception:
        return None


class ProcessManager:
    REFRESH_INTERVAL = 2.5

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[int, dict[str, Any]] = {}
        self._items: list[dict[str, Any]] = []
        self._by_pid: dict[int, dict[str, Any]] = {}
        self._groups: list[dict[str, Any]] = []
        # Yeniden başlatılan ayrık süreçlerin Popen nesnelerini canlı tut; aksi
        # halde çöp toplama sırasında ResourceWarning üretilebilir.
        self._restart_children: list[subprocess.Popen] = []
        self._updated_at = 0.0
        self._first_refresh_done = threading.Event()
        self._api = _get_native_api()
        try:
            self._icons = IconProvider() if IconProvider else None
        except Exception as exc:  # ikon sağlayıcı başlatılamasa bile süreçler çalışır
            log.debug("İkon sağlayıcı başlatılamadı: %s", exc)
            self._icons = None

    # --------------------------------------------------------------- yaşam döngüsü
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="EFKPulse-Processes", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            self.refresh()
        except Exception as exc:  # pragma: no cover
            log.debug("İlk süreç taraması başarısız: %s", exc)
        if self._stop.wait(0.75):
            self._first_refresh_done.set()
            return
        first_real = True
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as exc:  # pragma: no cover
                log.exception("Süreç taraması başarısız: %s", exc)
            if first_real:
                self._first_refresh_done.set()
                first_real = False
            if self._stop.wait(self.REFRESH_INTERVAL):
                break

    # --------------------------------------------------------------- toplama
    def _read_compat(self, proc: psutil.Process) -> dict[str, Any]:
        """Yerel API kullanılamadığında (ör. Windows dışı) psutil yedeği."""
        try:
            cpu_times = proc.cpu_times()
            mem_info = proc.memory_info()
            return {
                "cpuTime": float(cpu_times.user + cpu_times.system),
                "rss": int(getattr(mem_info, "rss", 0) or 0),
                "created": float(proc.create_time()),
            }
        except Exception:
            return {"cpuTime": 0.0, "rss": 0, "created": 0.0}

    def refresh(self) -> list[dict[str, Any]]:
        now = time.time()
        total_mem = psutil.virtual_memory().total or 1
        max_cpu = 100.0 * (psutil.cpu_count(logical=True) or 1)
        new_state: dict[int, dict[str, Any]] = {}
        items: list[dict[str, Any]] = []

        ppids = _ppid_snapshot()
        for pid in psutil.pids():
            try:
                proc = psutil.Process(pid)
                name = proc.name() or f"PID {pid}"
                try:
                    parent_pid = int(ppids[pid]) if ppids is not None and pid in ppids else int(proc.ppid() or 0)
                except Exception:
                    parent_pid = 0
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                continue

            native = self._api.read(pid) if self._api.ok else None
            if native is not None:
                cpu_time_total = native["cpuTime"]
                rss = native["rss"]
                create_time = native["created"]
            elif self._api.ok:
                # Windows'ta erişim korumalı sistem süreci: değerleri sıfır bırak.
                cpu_time_total = 0.0
                rss = 0
                create_time = 0.0
            else:
                compat = self._read_compat(proc)
                cpu_time_total = compat["cpuTime"]
                rss = compat["rss"]
                create_time = compat["created"]

            username = ""
            exe = ""
            try:
                username = proc.username()
            except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                username = ""
            try:
                exe = proc.exe()
            except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                exe = ""

            prev = self._state.get(pid)
            cpu = 0.0
            if prev is not None:
                elapsed = now - float(prev.get("sampledAt", now))
                if elapsed > 0.05:
                    cpu_delta = max(0.0, cpu_time_total - float(prev.get("cpuTime", cpu_time_total)))
                    cpu = (cpu_delta / elapsed) * 100.0
            cpu = float(clamp(cpu, 0.0, max_cpu))

            last_active = create_time
            if prev is not None:
                last_active = float(prev.get("lastActive", create_time or now))
                if cpu >= 1.0:
                    last_active = now
            elif cpu >= 1.0:
                last_active = now
            if last_active > 0:
                last_active = min(now, max(create_time or last_active, last_active))

            safety, reason, category = classify_process(pid, name, exe, username)
            safety_label = {"safe": "Güvenli", "caution": "Dikkatli", "protected": "Korumalı"}[safety]
            item = {
                "pid": pid,
                "name": name,
                "cpu": round(cpu, 1),
                "memoryBytes": rss,
                "memoryPercent": round((rss / total_mem) * 100.0, 2),
                "status": "running",
                "statusLabel": "Çalışıyor",
                "startedAt": int(create_time * 1000) if create_time else 0,
                "lastActiveAt": int(last_active * 1000) if last_active else 0,
                "user": username or "—",
                "path": exe or "",
                "threads": 0,
                "safety": safety,
                "safetyLabel": safety_label,
                "reason": reason,
                "category": category,
                "iconKey": exe.lower() if exe else name.lower(),
                "parentPid": parent_pid,
            }
            items.append(item)
            new_state[pid] = {
                "lastActive": last_active,
                "cpuTime": cpu_time_total,
                "sampledAt": now,
                "created": create_time,
                "name": name,
            }

        items.sort(key=lambda p: (-p["cpu"], -p["memoryBytes"], p["name"].lower()))
        by_pid = {p["pid"]: p for p in items}
        # Grupları kilit dışında oluştur (lider için cmdline sorgusu içerebilir).
        groups = self._build_groups(items)
        with self._lock:
            self._state = new_state
            self._items = items
            self._by_pid = by_pid
            self._groups = groups
            self._updated_at = now
        # İlk tarama tamamlandı; get_processes() artık beklemeden dönebilir.
        self._first_refresh_done.set()
        return items

    # --------------------------------------------------------------- gruplama
    @staticmethod
    def _has_type_flag(pid: int) -> bool:
        """Sürecin komut satırında Chromium alt süreç bayrağı (--type=) var mı?"""
        try:
            cmdline = psutil.Process(pid).cmdline()
            return any("--type=" in str(arg).lower() for arg in cmdline)
        except Exception:
            return False

    def _select_leader(self, members: list[dict[str, Any]], pid_set: set[int]) -> dict[str, Any]:
        """Grubun lider (ana) sürecini seçer.

        Öncelik: ebeveyni bu grupta olmayan üyeler, ardından en düşük başlangıç
        zamanı/PID. Çok üyeli gruplarda cmdline'ında ``--type=`` olmayan aday
        tercih edilir.
        """
        def sort_key(item: dict[str, Any]) -> tuple[bool, int, int]:
            started = safe_int(item.get("startedAt"), 0)
            return (started <= 0, started if started > 0 else 0, safe_int(item.get("pid"), 0))

        outside = [
            m for m in members if safe_int(m.get("parentPid"), 0) not in pid_set
        ]
        candidates = sorted(outside or members, key=sort_key)
        if len(members) > 1 and candidates:
            # Yalnızca ilk birkaç aday için cmdline sorgusu yap (performans).
            for candidate in candidates[:3]:
                if not self._has_type_flag(safe_int(candidate.get("pid"), 0)):
                    return candidate
        return candidates[0]

    def _build_groups(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Süreçleri görüntü adına (küçük harf) göre gruplar.

        Gruplar toplam belleğe göre azalan sırada döner. Her grup, aynı exe adına
        sahip tüm süreçlerin toplam CPU/bellek değerlerini ve en kısıtlayıcı
        güvenlik seviyesini taşır.
        """
        now = time.time()
        buckets: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            try:
                key = str(item.get("name") or "").strip().lower()
                if not key:
                    key = f"pid:{item.get('pid')}"
                buckets.setdefault(key, []).append(item)
            except Exception:
                continue

        groups: list[dict[str, Any]] = []
        for key, members in buckets.items():
            try:
                by_memory = sorted(
                    members,
                    key=lambda p: (
                        -safe_int(p.get("memoryBytes"), 0),
                        safe_int(p.get("pid"), 0),
                    ),
                )
                pids = [safe_int(m.get("pid"), 0) for m in by_memory]
                pid_set = set(pids)
                leader = self._select_leader(by_memory, pid_set)

                # En kısıtlayıcı güvenlik seviyesi ve gerekçesi.
                protected_member = next(
                    (m for m in by_memory if m.get("safety") == "protected"), None
                )
                caution_member = next(
                    (m for m in by_memory if m.get("safety") == "caution"), None
                )
                if protected_member is not None:
                    restrictive = protected_member
                    safety = "protected"
                elif caution_member is not None:
                    restrictive = caution_member
                    safety = "caution"
                else:
                    restrictive = by_memory[0]
                    safety = "safe"

                # Temsilci: liderin exe yolu yoksa yolu olan ilk üye.
                representative = leader
                if not representative.get("path"):
                    representative = next(
                        (m for m in by_memory if m.get("path")), leader
                    )

                process_name = str(leader.get("name") or by_memory[0].get("name") or key)
                rep_path = str(representative.get("path") or "")
                icon_key = rep_path.lower() if rep_path else process_name.lower()

                started_values = [
                    safe_int(m.get("startedAt"), 0)
                    for m in by_memory
                    if safe_int(m.get("startedAt"), 0) > 0
                ]
                started_at = min(started_values) if started_values else 0
                last_active_at = max(
                    (safe_int(m.get("lastActiveAt"), 0) for m in by_memory), default=0
                )
                idle_seconds = round(max(0.0, now - (last_active_at / 1000.0)), 1)

                group = {
                    "key": key,
                    "name": _display_name(process_name),
                    "processName": process_name,
                    "pids": pids,
                    "leaderPid": safe_int(leader.get("pid"), 0),
                    "cpu": round(sum(float(m.get("cpu") or 0.0) for m in by_memory), 1),
                    "memoryBytes": sum(safe_int(m.get("memoryBytes"), 0) for m in by_memory),
                    "memoryPercent": round(
                        sum(float(m.get("memoryPercent") or 0.0) for m in by_memory), 2
                    ),
                    "instanceCount": len(by_memory),
                    "startedAt": started_at,
                    "lastActiveAt": last_active_at,
                    "safety": safety,
                    "safetyLabel": SAFETY_LABELS.get(safety, "Güvenli"),
                    "reason": str(restrictive.get("reason") or ""),
                    "category": str(restrictive.get("category") or ""),
                    "iconKey": icon_key,
                    "path": rep_path,
                    "user": str(leader.get("user") or "—"),
                    "isBrowser": key in BROWSER_DISPLAY_NAMES,
                    "idleSeconds": idle_seconds,
                }
                groups.append(group)
            except Exception as exc:  # savunma katmanı: tek grup tüm listeyi düşürmez
                log.debug("Süreç grubu oluşturulamadı (%s): %s", key, exc)

        groups.sort(key=lambda g: (-g["memoryBytes"], g["name"].lower()))
        return groups

    # --------------------------------------------------------------- ikonlar
    @staticmethod
    def _icon_from_provider(provider: Any, key: str, path: str) -> str | None:
        """IconProvider API'si farklı adlandırılmış olabileceği için uyumlu çağrı."""
        for attr in ("get_icon", "icon_for", "resolve", "get_data_uri", "get", "lookup"):
            fn = getattr(provider, attr, None)
            if not callable(fn):
                continue
            # IconProvider.get(exe_path) gerçek dosya yolu bekler; bu yüzden
            # önce temsilci exe yolu, yoksa iconKey denenir.
            for arg in (path, key):
                if not arg:
                    continue
                try:
                    data = fn(arg)
                except Exception:
                    continue
                if isinstance(data, str) and data:
                    return data
                if isinstance(data, dict):
                    uri = data.get("dataUri") or data.get("data_uri") or data.get("uri")
                    if isinstance(uri, str) and uri:
                        return uri
        return None

    def _icons_for_groups(self, groups: list[dict[str, Any]]) -> dict[str, str]:
        """Yalnızca grupların iconKey'leri için {iconKey: dataUri} sözlüğü üretir."""
        icons: dict[str, str] = {}
        provider = self._icons
        if provider is None:
            return icons
        try:
            for group in groups:
                key = group.get("iconKey")
                if not isinstance(key, str) or not key or key in icons:
                    continue
                try:
                    data = self._icon_from_provider(provider, key, str(group.get("path") or ""))
                except Exception:
                    data = None
                if isinstance(data, str) and data:
                    icons[key] = data
        except Exception as exc:
            log.debug("İkonlar alınamadı: %s", exc)
            return {}
        return icons

    # --------------------------------------------------------------- dış API
    def get_processes(self) -> dict[str, Any]:
        self._first_refresh_done.wait(timeout=2.0)
        with self._lock:
            items = [dict(item) for item in self._items]
            groups = [dict(group, pids=list(group.get("pids", []))) for group in self._groups]
            updated = self._updated_at
        summary = {
            "total": len(items),
            "safe": sum(1 for p in items if p["safety"] == "safe"),
            "caution": sum(1 for p in items if p["safety"] == "caution"),
            "protected": sum(1 for p in items if p["safety"] == "protected"),
            "totalMemory": sum(p["memoryBytes"] for p in items),
            "totalCpu": round(sum(p["cpu"] for p in items), 1),
        }
        icons = self._icons_for_groups(groups)
        return {
            "processes": items,
            "groups": groups,
            "icons": icons,
            "summary": summary,
            "updatedAt": int(updated * 1000),
            "cores": psutil.cpu_count(logical=True) or 1,
        }

    def get_process(self, pid: int) -> dict[str, Any] | None:
        with self._lock:
            item = self._by_pid.get(pid)
            return dict(item) if item else None

    # --------------------------------------------------------------- sonlandırma yardımcıları
    @staticmethod
    def _terminate_response(
        ok: bool,
        pid: Any,
        name: str = "",
        terminated_count: int = 0,
        freed_bytes: int = 0,
        message: str = "",
        survivors: list[int] | None = None,
        error: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """terminate() dönüş sözleşmesini eksiksiz oluşturur."""
        freed = max(0, safe_int(freed_bytes, 0))
        result: dict[str, Any] = {
            "ok": bool(ok),
            "pid": pid,
            "name": name or "",
            "terminatedCount": max(0, safe_int(terminated_count, 0)),
            "freedBytes": freed,
            "freedMb": round(freed / (1024.0 * 1024.0), 2),
            "message": message or "",
            "survivors": list(survivors or []),
            "error": error,
        }
        result.update(extra)
        return result

    def _cached_start_mismatch(self, pid: int, create_time: float) -> bool:
        """Önbellekteki başlangıç zamanı ile canlı süreç uyuşmuyor mu? (PID yeniden kullanımı)"""
        try:
            cached = self.get_process(pid)
            cached_started = int(cached.get("startedAt", 0)) if cached else 0
        except Exception:
            cached_started = 0
        if cached_started > 0 and abs(cached_started - int(create_time * 1000)) > 1500:
            return True
        return False

    @staticmethod
    def _is_alive(pid: int, created: float | None = None) -> bool:
        """PID hâlâ aynı süreç tarafından mı kullanılıyor? (zombi/ölü sayılmaz)"""
        try:
            if not psutil.pid_exists(pid):
                return False
            proc = psutil.Process(pid)
            try:
                status = proc.status()
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                return False
            if status in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD):
                return False
            if created is not None and created > 0:
                try:
                    current_created = proc.create_time()
                    # PID yeniden kullanılmışsa eski süreç ölmüş kabul edilir.
                    if abs(current_created - created) > 1.0:
                        return False
                except (psutil.NoSuchProcess, psutil.ZombieProcess):
                    return False
                except psutil.AccessDenied:
                    pass
            return True
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return False
        except psutil.AccessDenied:
            return True  # erişilemiyor ama PID hâlâ mevcut
        except Exception:
            return False

    @staticmethod
    def _taskkill_tree(pid: int) -> bool:
        """Son çare olarak taskkill /PID <pid> /T /F çalıştırır (pencere açmaz)."""
        if not IS_WINDOWS:
            return False
        try:
            system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
            taskkill = os.path.join(system_root, "System32", "taskkill.exe")
            if not os.path.isfile(taskkill):
                taskkill = "taskkill"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.run(
                [taskkill, "/PID", str(int(pid)), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                creationflags=flags,
                check=False,
            )
            return True
        except Exception as exc:
            log.debug("taskkill çalıştırılamadı (pid=%s): %s", pid, exc)
            return False

    def _update_state_after_termination(self, removed_pids: list[int]) -> None:
        """Kapanan süreçleri iç durumdan (_state/_items/_by_pid/_groups) temizler."""
        removed = {safe_int(p, -1) for p in removed_pids}
        if not removed:
            return
        with self._lock:
            for p in removed:
                self._state.pop(p, None)
                self._by_pid.pop(p, None)
            remaining = [item for item in self._items if item.get("pid") not in removed]
            self._items = remaining
        try:
            groups = self._build_groups(remaining)
        except Exception:
            groups = []
        with self._lock:
            # Arada bir refresh yeni liste koyduysa onun gruplarını ezme.
            if self._items is remaining:
                self._groups = groups

    # --------------------------------------------------------------- sonlandırma
    def terminate(
        self,
        pid: int,
        expected_name: str | None = None,
        force: bool = False,
        extra_pids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Süreci (ve verilmişse aynı uygulama grubunun diğer PID'lerini) alt
        ağacıyla birlikte güvenlik kurallarına göre sonlandırır.

        Sıra: terminate + bekleme → kill + bekleme → taskkill /T /F → doğrulama.
        Kök PID'lerden biri bile yaşıyorsa ``ok=False`` döner.
        """
        try:
            pid = int(pid)
        except Exception:
            return self._terminate_response(False, pid, error="Geçersiz süreç kimliği.")
        own_pids = {0, 4, os.getpid(), os.getppid()}
        if pid in own_pids:
            return self._terminate_response(
                False, pid, error="Bu süreç EFKPulse veya Windows tarafından korunuyor."
            )

        # --- Temel süreci aç ve doğrula
        try:
            base_proc = psutil.Process(pid)
            with base_proc.oneshot():
                name = base_proc.name() or f"PID {pid}"
                try:
                    exe = base_proc.exe() or ""
                except Exception:
                    exe = ""
                try:
                    username = base_proc.username() or ""
                except Exception:
                    username = ""
                create_time = float(base_proc.create_time())
        except psutil.NoSuchProcess:
            return self._terminate_response(False, pid, error="Süreç zaten kapanmış.")
        except psutil.AccessDenied:
            return self._terminate_response(
                False, pid, error="Bu sürece erişim için yönetici yetkisi gerekiyor."
            )
        except Exception as exc:
            return self._terminate_response(False, pid, error=f"Süreç açılamadı: {exc}")

        if expected_name and name.strip().lower() != str(expected_name).strip().lower():
            return self._terminate_response(
                False,
                pid,
                name,
                error="PID başka bir süreç tarafından kullanılıyor; işlem güvenlik nedeniyle iptal edildi.",
            )
        if self._cached_start_mismatch(pid, create_time):
            return self._terminate_response(
                False,
                pid,
                name,
                error="PID yeniden atanmış; işlem güvenlik nedeniyle iptal edildi.",
            )

        safety, reason, _ = classify_process(pid, name, exe, username)
        if safety == "protected":
            return self._terminate_response(
                False, pid, name, error=f"'{name}' korumalı bir süreç. {reason}"
            )
        if safety == "caution" and not force:
            return self._terminate_response(
                False,
                pid,
                name,
                error="Bu süreç bir Windows/sistem bileşeni olabilir. Yine de sonlandırmak istediğinizi onaylayın.",
                requiresForce=True,
            )

        # --- Kökler: temel süreç + doğrulanmış ek PID'ler
        roots: dict[int, dict[str, Any]] = {
            pid: {"proc": base_proc, "name": name, "create_time": create_time}
        }
        extra_root_pids: set[int] = set()
        reference_name = (
            str(expected_name).strip().lower() if expected_name else name.strip().lower()
        )
        raw_extras: list[Any] = []
        if extra_pids:
            try:
                raw_extras = list(extra_pids)
            except TypeError:
                raw_extras = []
        for raw_extra in raw_extras:
            try:
                extra_pid = int(raw_extra)
            except Exception:
                continue
            if extra_pid in roots or extra_pid in own_pids:
                continue
            try:
                extra_proc = psutil.Process(extra_pid)
                with extra_proc.oneshot():
                    extra_name = extra_proc.name() or ""
                    try:
                        extra_exe = extra_proc.exe() or ""
                    except Exception:
                        extra_exe = ""
                    try:
                        extra_user = extra_proc.username() or ""
                    except Exception:
                        extra_user = ""
                    extra_created = float(extra_proc.create_time())
            except Exception:
                # Kapanmış/erişilemeyen ek PID'ler sessizce yok sayılır.
                continue
            # Farklı adlı PID'ler (yanlış grup üyesi) yok sayılır.
            if extra_name.strip().lower() != reference_name:
                continue
            if self._cached_start_mismatch(extra_pid, extra_created):
                continue
            extra_safety, _extra_reason, _ = classify_process(
                extra_pid, extra_name, extra_exe, extra_user
            )
            if extra_safety == "protected":
                continue  # korumalı ek PID'ler atlanır
            if extra_safety == "caution" and not force:
                return self._terminate_response(
                    False,
                    pid,
                    name,
                    error=(
                        "Grup içindeki bazı süreçler Windows/sistem bileşeni olabilir. "
                        "Yine de sonlandırmak istediğinizi onaylayın."
                    ),
                    requiresForce=True,
                )
            roots[extra_pid] = {
                "proc": extra_proc,
                "name": extra_name,
                "create_time": extra_created,
            }
            extra_root_pids.add(extra_pid)

        # --- Hedef küme: kökler + korumalı olmayan alt süreçler (PID'e göre tekil)
        targets: dict[int, dict[str, Any]] = {
            root_pid: {
                "proc": info["proc"],
                "name": info["name"],
                "create_time": info["create_time"],
            }
            for root_pid, info in roots.items()
        }
        for info in list(roots.values()):
            try:
                children = info["proc"].children(recursive=True)
            except Exception:
                children = []
            for child in children:
                try:
                    child_pid = int(child.pid)
                except Exception:
                    continue
                if child_pid in targets or child_pid in own_pids:
                    continue
                try:
                    with child.oneshot():
                        child_name = child.name() or f"PID {child_pid}"
                        try:
                            child_exe = child.exe() or ""
                        except Exception:
                            child_exe = ""
                        try:
                            child_user = child.username() or ""
                        except Exception:
                            child_user = ""
                        child_created = float(child.create_time())
                except Exception:
                    continue
                child_safety, _, _ = classify_process(
                    child_pid, child_name, child_exe, child_user
                )
                if child_safety == "protected":
                    continue  # korumalı alt süreçlere dokunma
                targets[child_pid] = {
                    "proc": child,
                    "name": child_name,
                    "create_time": child_created,
                }

        # --- Kapanmadan önce RSS toplamı ve adlar
        freed_total = 0
        for info in targets.values():
            rss = 0
            try:
                rss = int(info["proc"].memory_info().rss or 0)
            except Exception:
                rss = 0
            info["rss"] = rss
            freed_total += rss

        # --- (1) Nazik sonlandırma
        target_procs = [info["proc"] for info in targets.values()]
        for info in targets.values():
            try:
                info["proc"].terminate()
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                pass
            except Exception as exc:
                log.debug("terminate hatası (pid=%s): %s", info["proc"].pid, exc)
        try:
            _gone, alive = psutil.wait_procs(target_procs, timeout=1.8)
        except Exception:
            alive = [p for p in target_procs if self._is_alive(p.pid)]

        # --- (2) Hâlâ yaşayanları zorla sonlandır
        if alive:
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                    pass
                except Exception:
                    pass
            try:
                psutil.wait_procs(alive, timeout=1.5)
            except Exception:
                pass

        # --- (3) Hâlâ yaşayan kök PID'ler için taskkill /T /F
        try:
            for root_pid, info in roots.items():
                if self._is_alive(root_pid, info.get("create_time")):
                    self._taskkill_tree(root_pid)
        except Exception as exc:
            log.debug("taskkill aşaması atlandı: %s", exc)

        # --- (4) Doğrulama
        time.sleep(0.4)
        survivors: list[int] = [
            tpid
            for tpid, info in targets.items()
            if self._is_alive(tpid, info.get("create_time"))
        ]
        survivor_set = set(survivors)
        dead_targets = [tpid for tpid in targets if tpid not in survivor_set]
        terminated_count = len(dead_targets)
        surviving_roots = [
            root_pid
            for root_pid, info in roots.items()
            if self._is_alive(root_pid, info.get("create_time"))
        ]

        if surviving_roots:
            self._update_state_after_termination(dead_targets)
            root_list = ", ".join(str(p) for p in sorted(surviving_roots))
            error = (
                f"Bazı süreçler kapatılamadı (PID: {root_list}). "
                "Erişim reddedilmiş olabilir; bu süreçleri kapatmak için EFKPulse'u "
                "yönetici olarak çalıştırın."
            )
            freed_dead = sum(
                safe_int(info.get("rss"), 0)
                for tpid, info in targets.items()
                if tpid not in survivor_set
            )
            return self._terminate_response(
                False,
                pid,
                name,
                terminated_count=terminated_count,
                freed_bytes=freed_dead,
                survivors=survivors,
                error=error,
            )

        # --- Başarılı: görünen adı durum güncellenmeden önce gruplardan tahmin et
        display_name = name
        try:
            with self._lock:
                prior_groups = list(self._groups)
            match = next(
                (g for g in prior_groups if pid in (g.get("pids") or [])), None
            )
            if match is None and extra_root_pids:
                match = next(
                    (
                        g
                        for g in prior_groups
                        if set(g.get("pids") or []) & extra_root_pids
                    ),
                    None,
                )
            if match and match.get("name"):
                display_name = str(match["name"])
        except Exception:
            pass

        # --- İç durumu güncelle (_state, _items, _by_pid, _groups)
        self._update_state_after_termination(dead_targets)

        if len(targets) <= 1:
            message = f"'{name}' sonlandırıldı ({_format_ram(freed_total)} RAM boşaldı)."
        else:
            shown_count = terminated_count if terminated_count > 0 else len(targets)
            message = (
                f"{display_name} ({shown_count} süreç) sonlandırıldı "
                f"({_format_ram(freed_total)} RAM boşaldı)."
            )
        return self._terminate_response(
            True,
            pid,
            name,
            terminated_count=terminated_count,
            freed_bytes=freed_total,
            message=message,
            survivors=survivors,
            error=None,
        )

    # --------------------------------------------------------------- yeniden başlatma
    def restart(self, pid: int, expected_name: str | None = None) -> dict[str, Any]:
        """Yalnızca güvenli kullanıcı uygulamasını kapatıp komut satırıyla yeniden başlatır."""
        try:
            pid = int(pid)
        except Exception:
            return {"ok": False, "error": "Geçersiz süreç kimliği."}
        if pid in (0, 4, os.getpid(), os.getppid()):
            return {"ok": False, "error": "Bu süreç EFKPulse veya Windows tarafından korunuyor."}
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                name = proc.name() or f"PID {pid}"
                try:
                    exe = proc.exe() or ""
                except Exception:
                    exe = ""
                try:
                    username = proc.username() or ""
                except Exception:
                    username = ""
                create_time = float(proc.create_time())
            try:
                cmdline = [str(arg) for arg in proc.cmdline()]
            except Exception:
                cmdline = []
        except psutil.NoSuchProcess:
            return {"ok": False, "error": "Süreç zaten kapanmış."}
        except psutil.AccessDenied:
            return {"ok": False, "error": "Bu sürece erişim için yönetici yetkisi gerekiyor."}
        except Exception as exc:
            return {"ok": False, "error": f"Süreç açılamadı: {exc}"}

        if expected_name and name.strip().lower() != str(expected_name).strip().lower():
            return {
                "ok": False,
                "error": "PID başka bir süreç tarafından kullanılıyor; işlem güvenlik nedeniyle iptal edildi.",
            }
        if self._cached_start_mismatch(pid, create_time):
            return {
                "ok": False,
                "error": "PID yeniden atanmış; işlem güvenlik nedeniyle iptal edildi.",
            }

        safety, reason, _ = classify_process(pid, name, exe, username)
        if safety == "protected":
            return {
                "ok": False,
                "error": f"'{name}' korumalı bir süreç; yeniden başlatılamaz. {reason}",
            }
        if safety != "safe":
            return {
                "ok": False,
                "error": (
                    f"'{name}' bir Windows/sistem bileşeni olabilir; yalnızca güvenli "
                    f"kullanıcı uygulamaları yeniden başlatılabilir. {reason}"
                ),
            }

        # Boş komut satırı veya Chromium alt süreç bayrağı: yeniden başlatma reddedilir.
        if not cmdline or any("--type=" in arg.lower() for arg in cmdline):
            return {"ok": False, "error": "Bu bir alt süreç; ana uygulamayı seçin."}

        # Eski süreci alt ağacıyla güvenli biçimde kapat.
        close_result = self.terminate(pid, name, force=False)
        if not close_result.get("ok"):
            return {
                "ok": False,
                "pid": pid,
                "name": name,
                "error": (
                    f"'{name}' kapatılamadığı için yeniden başlatılamadı: "
                    f"{close_result.get('error') or 'bilinmeyen hata'}"
                ),
            }

        time.sleep(0.6)

        cwd: str | None = None
        exe_path = exe or (cmdline[0] if cmdline else "")
        try:
            if exe_path:
                folder = os.path.dirname(exe_path)
                if folder and os.path.isdir(folder):
                    cwd = folder
        except Exception:
            cwd = None

        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
        if cwd:
            popen_kwargs["cwd"] = cwd
        if IS_WINDOWS:
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            popen_kwargs["creationflags"] = 0x00000008 | 0x00000200
        try:
            child = subprocess.Popen(cmdline, **popen_kwargs)
        except Exception as exc:
            return {
                "ok": False,
                "pid": pid,
                "name": name,
                "oldTerminated": True,
                "error": (
                    f"'{name}' kapatıldı ancak yeniden başlatılamadı: {exc}. "
                    "Uygulamayı elle başlatmanız gerekebilir."
                ),
            }

        self._restart_children.append(child)
        # Kapanmış eski Popen kayıtlarını temizle (en fazla birkaç kayıt kalır).
        try:
            self._restart_children = [c for c in self._restart_children if c.poll() is None]
        except Exception:
            pass
        new_pid = int(child.pid)
        return {
            "ok": True,
            "pid": new_pid,
            "oldPid": pid,
            "name": name,
            "message": f"'{name}' yeniden başlatıldı (yeni PID {new_pid}).",
        }
