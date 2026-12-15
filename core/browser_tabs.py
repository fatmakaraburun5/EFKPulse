"""EFKPulse tarayıcı sekme servisi (Windows UI Automation + Win32 + psutil).

Desteklenen tarayıcıların görünür üst düzey pencerelerini ve bu pencerelerdeki
sekmeleri listeler; tek sekme kapatma ve bir penceredeki tüm sekmeleri kapatma
işlemlerini güvenli biçimde yürütür.

Tasarım notları:
- UI Automation (COM) çağrıları tek bir daemon worker thread üzerinde seri
  çalışır. Public metodlar işi bu thread'e kuyruk üzerinden gönderip sonucu
  zaman aşımıyla bekler; hiçbir public metod exception sızdırmaz.
- Kullanıcının açık pencerelerine listeden başka bir etki edilmez. Klavye
  yalnızca hedef pencere ön plana getirilebildiyse ve ön plan doğrulandıysa
  gönderilir.
- `uiautomation` paketi içe aktarılamazsa servis çökmez; pencereler Win32 +
  psutil ile listelenir, sekme bilgileri erişilemez olarak işaretlenir.
"""
from __future__ import annotations

import copy
import ctypes
import os
import queue
import re
import threading
import time
from typing import Any, Optional

import psutil

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

# (process adı, tarayıcı id, görünen ad) - sıra sabittir.
BROWSER_SPECS: list[tuple[str, str, str]] = [
    ("brave.exe", "brave", "Brave"),
    ("chrome.exe", "chrome", "Google Chrome"),
    ("msedge.exe", "edge", "Microsoft Edge"),
    ("firefox.exe", "firefox", "Mozilla Firefox"),
    ("opera.exe", "opera", "Opera"),
    ("opera_gx.exe", "opera_gx", "Opera GX"),
    ("vivaldi.exe", "vivaldi", "Vivaldi"),
    ("yandex.exe", "yandex", "Yandex Browser"),
    ("chromium.exe", "chromium", "Chromium"),
]
BROWSER_BY_PROCESS: dict[str, tuple[str, str]] = {
    proc: (bid, name) for proc, bid, name in BROWSER_SPECS
}
_BROWSER_ORDER: dict[str, int] = {
    bid: idx for idx, (_proc, bid, _name) in enumerate(BROWSER_SPECS)
}

# Pencere sınıfları
CHROMIUM_WINDOW_CLASSES = {"Chrome_WidgetWin_1"}
FIREFOX_WINDOW_CLASSES = {"MozillaWindowClass"}
ALL_BROWSER_WINDOW_CLASSES = CHROMIUM_WINDOW_CLASSES | FIREFOX_WINDOW_CLASSES

LIST_TIMEOUT = 12.0
CLOSE_TAB_TIMEOUT = 12.0
CLOSE_WINDOW_TIMEOUT = 45.0

UIA_SEARCH_TIMEOUT = 1.5
TAB_READ_BUDGET = 2.0          # tek pencere için sekme okuma süresi (sn)
LIST_UIA_BUDGET = 9.5          # list_windows içinde UIA taraması için toplam bütçe
MAX_TREE_DEPTH = 16
MAX_TREE_NODES = 4000
MAX_TITLE_LEN = 200

SINGLE_TAB_ERROR = (
    "Bu pencerede yalnızca 1 sekme var. Tek sekme kapatmak pencereyi de kapatır; "
    "bunun yerine 'Bu Penceredeki Tüm Sekmeleri Kapat' seçeneğini kullan."
)
NOT_FOUND_WINDOW_ERROR = "Tarayıcı penceresi bulunamadı; kapanmış olabilir."
ACTIVATION_ERROR = (
    "Tarayıcı penceresi öne getirilemedi; güvenlik için tuş gönderilmedi. "
    "Pencereyi elle öne getirip tekrar dene."
)
NOT_FOUND_TAB_ERROR = (
    "Sekme artık açık değil (başlık değişmiş veya sekme kapanmış olabilir)."
)
CLOSE_FAILED_ERROR = (
    "Sekme kapatılamadı; tarayıcı bir onay penceresi göstermiş veya erişim "
    "kısıtlı olabilir."
)

DEFAULT_TAB_TITLE = "Adsız sekme"

# Brave'in aktif sekme başlığına eklediği bellek soneki:
#   " - Bellek kullanımı - 19,0 MB"  /  " - Memory usage - 19.0 MB"
_MEMORY_SUFFIX_RE = re.compile(
    r"\s*[-\u2013\u2014]\s*(?:bellek\s+kullan[\u0131i]m[\u0131i]|memory\s+usage)"
    r"\s*[-\u2013\u2014:]\s*[\d.,]+\s*[KMGT]?i?B\b.*$",
    re.IGNORECASE,
)

# Win32 sabitleri
_GW_OWNER = 4
_SW_RESTORE = 9
_VK_CONTROL = 0x11
_VK_W = 0x57
_KEYEVENTF_KEYUP = 0x0002
_COINIT_APARTMENTTHREADED = 0x2
_S_OK = 0
_S_FALSE = 1

# ---------------------------------------------------------------------------
# uiautomation (opsiyonel içe aktarma)
# ---------------------------------------------------------------------------
try:  # pragma: no cover - ortama bağlı
    import uiautomation as _auto  # type: ignore

    _UIA_IMPORT_ERROR: Optional[str] = None
except Exception as _exc:  # pragma: no cover - ortama bağlı
    _auto = None  # type: ignore
    _UIA_IMPORT_ERROR = f"UI Automation kullanılamıyor: {type(_exc).__name__}: {_exc}"

_UIA_AVAILABLE = _auto is not None

# ---------------------------------------------------------------------------
# Win32 (ctypes) kurulumu
# ---------------------------------------------------------------------------
if os.name == "nt":  # pragma: no cover - Windows'a özgü
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _ole32 = ctypes.WinDLL("ole32")
    except Exception:
        _ole32 = None

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.AttachThreadInput.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.BOOL,
    ]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.SetFocus.argtypes = [wintypes.HWND]
    _user32.SetFocus.restype = wintypes.HWND
    if hasattr(_user32, "SwitchToThisWindow"):
        _user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        _user32.SwitchToThisWindow.restype = None
    _user32.keybd_event.argtypes = [
        wintypes.BYTE,
        wintypes.BYTE,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _user32.keybd_event.restype = None
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    if _ole32 is not None:
        _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        _ole32.CoInitializeEx.restype = ctypes.c_long
        _ole32.CoUninitialize.argtypes = []
        _ole32.CoUninitialize.restype = None
else:  # pragma: no cover - Windows dışı ortam
    wintypes = None  # type: ignore
    _user32 = None  # type: ignore
    _kernel32 = None  # type: ignore
    _ole32 = None  # type: ignore
    WNDENUMPROC = None  # type: ignore


# ---------------------------------------------------------------------------
# Başlık temizleme
# ---------------------------------------------------------------------------
def clean_tab_title(title: str) -> str:
    """Sekme başlığını güvenli, kısa ve soneklerden arındırılmış hale getirir."""
    try:
        if title is None:
            return DEFAULT_TAB_TITLE
        text = str(title)
    except Exception:
        return DEFAULT_TAB_TITLE

    text = text.replace("\x00", " ")
    # Bellek soneki birden fazla kez eklenmiş olabilir; döngüyle temizle.
    previous = None
    while previous != text:
        previous = text
        text = _MEMORY_SUFFIX_RE.sub("", text).strip()

    if not text:
        return DEFAULT_TAB_TITLE

    if len(text) > MAX_TITLE_LEN:
        text = text[: MAX_TITLE_LEN - 1].rstrip() + "\u2026"
    return text


# ---------------------------------------------------------------------------
# Win32 yardımcıları (worker thread içinden çağrılır)
# ---------------------------------------------------------------------------
def _to_hwnd(value: Any) -> Optional[int]:
    """Girdiyi geçerli bir pencere tutamacına dönüştürür; olmazsa None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        h = int(value)
    except Exception:
        return None
    if h <= 0 or h > 0xFFFFFFFFFFFFFFFF:
        return None
    return h


def _get_window_text(hwnd: int) -> str:
    if _user32 is None:
        return ""
    try:
        length = int(_user32.GetWindowTextLengthW(hwnd) or 0)
        if length <= 0:
            return ""
        length = min(length, 4096)
        buf = ctypes.create_unicode_buffer(length + 2)
        copied = int(_user32.GetWindowTextW(hwnd, buf, length + 2) or 0)
        if copied <= 0:
            return ""
        return str(buf.value)
    except Exception:
        return ""


def _get_class_name(hwnd: int) -> str:
    if _user32 is None:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, buf, 256)
        return str(buf.value)
    except Exception:
        return ""


def _get_pid(hwnd: int) -> int:
    if _user32 is None:
        return 0
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _get_foreground_window() -> int:
    if _user32 is None:
        return 0
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _is_foreground(hwnd: int) -> bool:
    fg = _get_foreground_window()
    return bool(fg) and fg == int(hwnd)


def _window_alive(hwnd: int, pid: Optional[int] = None) -> bool:
    if _user32 is None:
        return False
    try:
        if not _user32.IsWindow(hwnd):
            return False
        if pid is not None and _get_pid(hwnd) != pid:
            return False
        return True
    except Exception:
        return False


def _lookup_browser_process(pid: int) -> Optional[tuple[str, str, str, str]]:
    """PID tarayıcı sürecine aitse (browser_id, browser_name, proc_name, icon_key)."""
    try:
        proc = psutil.Process(pid)
        try:
            name = proc.name() or ""
        except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
            return None
        proc_key = name.strip().lower()
        spec = BROWSER_BY_PROCESS.get(proc_key)
        if spec is None:
            return None
        bid, bname = spec
        try:
            exe_path = proc.exe() or ""
        except Exception:
            exe_path = ""
        icon_key = (exe_path or proc_key).lower()
        return bid, bname, proc_key, icon_key
    except Exception:
        return None


def _window_info(hwnd_value: Any) -> Optional[dict]:
    """Pencere yaşıyor, sahipli dialog değil ve desteklenen tarayıcı penceresiyse bilgi döndürür."""
    h = _to_hwnd(hwnd_value)
    if h is None or _user32 is None:
        return None
    try:
        if not _user32.IsWindow(h):
            return None
        if not _user32.IsWindowVisible(h):
            return None
        if _user32.GetWindow(h, _GW_OWNER):
            return None
        title = _get_window_text(h).strip()
        if not title:
            return None
        cls = _get_class_name(h)
        if cls not in ALL_BROWSER_WINDOW_CLASSES:
            return None
        pid = _get_pid(h)
        if pid <= 0:
            return None
        pinfo = _lookup_browser_process(pid)
        if pinfo is None:
            return None
        bid, bname, proc_key, icon_key = pinfo
        allowed = FIREFOX_WINDOW_CLASSES if bid == "firefox" else CHROMIUM_WINDOW_CLASSES
        if cls not in allowed:
            return None
        try:
            minimized = bool(_user32.IsIconic(h))
        except Exception:
            minimized = False
        return {
            "hwnd": h,
            "browser": bid,
            "browserName": bname,
            "processName": proc_key,
            "pid": pid,
            "iconKey": icon_key,
            "title": title,
            "isMinimized": minimized,
        }
    except Exception:
        return None


def _enumerate_browser_windows() -> list[dict]:
    """Görünür üst düzey tarayıcı pencerelerini (sahipsiz, başlıklı) döndürür."""
    if _user32 is None:
        return []

    candidates: list[dict] = []

    def _callback(hwnd: Any, _lparam: Any) -> bool:
        try:
            h = int(hwnd or 0)
            if not h:
                return True
            if not _user32.IsWindowVisible(h):
                return True
            if _user32.GetWindow(h, _GW_OWNER):
                return True  # sahipli modal/dialog pencerelerini atla
            title = _get_window_text(h).strip()
            if not title:
                return True
            cls = _get_class_name(h)
            if cls not in ALL_BROWSER_WINDOW_CLASSES:
                return True
            pid = _get_pid(h)
            if pid <= 0:
                return True
            candidates.append({"hwnd": h, "title": title, "class": cls, "pid": pid})
        except Exception:
            pass
        return True

    try:
        callback = WNDENUMPROC(_callback)
        _user32.EnumWindows(callback, 0)
    except Exception:
        return []

    proc_cache: dict[int, Optional[tuple[str, str, str, str]]] = {}
    result: list[dict] = []
    for cand in candidates:
        pid = cand["pid"]
        if pid not in proc_cache:
            proc_cache[pid] = _lookup_browser_process(pid)
        pinfo = proc_cache[pid]
        if pinfo is None:
            continue
        bid, bname, proc_key, icon_key = pinfo
        allowed = FIREFOX_WINDOW_CLASSES if bid == "firefox" else CHROMIUM_WINDOW_CLASSES
        if cand["class"] not in allowed:
            continue
        try:
            minimized = bool(_user32.IsIconic(cand["hwnd"]))
        except Exception:
            minimized = False
        result.append(
            {
                "hwnd": cand["hwnd"],
                "browser": bid,
                "browserName": bname,
                "processName": proc_key,
                "pid": pid,
                "iconKey": icon_key,
                "title": cand["title"],
                "isMinimized": minimized,
            }
        )
    return result


def _attach_set_foreground(hwnd: int) -> bool:
    """AttachThreadInput + BringWindowToTop + SetForegroundWindow fallback'i."""
    if _user32 is None or _kernel32 is None:
        return False
    cur_tid = 0
    attached: list[int] = []
    try:
        cur_tid = int(_kernel32.GetCurrentThreadId())
        fg = _get_foreground_window()
        fg_tid = int(_user32.GetWindowThreadProcessId(fg, None) or 0) if fg else 0
        tgt_tid = int(_user32.GetWindowThreadProcessId(hwnd, None) or 0)
        for tid in (fg_tid, tgt_tid):
            if tid and tid != cur_tid and tid not in attached:
                try:
                    if _user32.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
                except Exception:
                    pass
        try:
            _user32.BringWindowToTop(hwnd)
        except Exception:
            pass
        try:
            _user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        try:
            _user32.SetFocus(hwnd)
        except Exception:
            pass
        return True
    except Exception:
        return False
    finally:
        for tid in attached:
            try:
                _user32.AttachThreadInput(cur_tid, tid, False)
            except Exception:
                pass


def _bring_to_front(hwnd: int, root: Any) -> bool:
    """Pencereyi öne getirir ve GetForegroundWindow()==hwnd olana kadar doğrular."""
    if _user32 is None:
        return False
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
            for _ in range(12):
                if not _user32.IsIconic(hwnd):
                    break
                time.sleep(0.03)
    except Exception:
        pass
    if _is_foreground(hwnd):
        return True

    # 1) UIA WindowControl.SetActive()
    activate = getattr(root, "SetActive", None)
    if callable(activate):
        try:
            activate(waitTime=0.05)
        except Exception:
            pass
    if _is_foreground(hwnd):
        return True

    # 2) ctypes SetForegroundWindow
    try:
        _user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.06)
    if _is_foreground(hwnd):
        return True

    # 3) AttachThreadInput + BringWindowToTop + SetForegroundWindow
    _attach_set_foreground(hwnd)
    time.sleep(0.08)
    if _is_foreground(hwnd):
        return True

    # 4) SwitchToThisWindow (son çare)
    if hasattr(_user32, "SwitchToThisWindow"):
        try:
            _user32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
    for _ in range(8):
        time.sleep(0.04)
        if _is_foreground(hwnd):
            return True
    return _is_foreground(hwnd)


def _ensure_foreground(hwnd: int, root: Any, attempts: int = 2) -> bool:
    """Tuş göndermeden hemen önce ön plan doğrulaması.

    Odak başka bir pencereye kaymışsa (bildirim, başka uygulama vb.) tuş
    göndermek yerine pencereyi yeniden öne getirmeyi dener; yalnızca
    GetForegroundWindow()==hwnd doğrulanırsa True döner.
    """
    if _is_foreground(hwnd):
        return True
    for _ in range(max(0, int(attempts))):
        if _bring_to_front(hwnd, root) and _is_foreground(hwnd):
            return True
        time.sleep(0.03)
    return _is_foreground(hwnd)


def _send_ctrl_w_win32() -> bool:
    """ctypes keybd_event ile Ctrl+W gönderir (SendKeys fallback'i)."""
    if _user32 is None:
        return False
    try:
        _user32.keybd_event(_VK_CONTROL, 0, 0, None)
        _user32.keybd_event(_VK_W, 0, 0, None)
        time.sleep(0.03)
        _user32.keybd_event(_VK_W, 0, _KEYEVENTF_KEYUP, None)
        _user32.keybd_event(_VK_CONTROL, 0, _KEYEVENTF_KEYUP, None)
        return True
    except Exception:
        try:
            _user32.keybd_event(_VK_W, 0, _KEYEVENTF_KEYUP, None)
            _user32.keybd_event(_VK_CONTROL, 0, _KEYEVENTF_KEYUP, None)
        except Exception:
            pass
        return False


def _send_ctrl_w() -> bool:
    """uiautomation.SendKeys ile Ctrl+W; hata olursa Win32 keybd_event fallback."""
    if _auto is not None:
        try:
            _auto.SendKeys("{Ctrl}w", waitTime=0.08)
            return True
        except Exception:
            pass
    return _send_ctrl_w_win32()


# ---------------------------------------------------------------------------
# UI Automation ağacı yardımcıları (yalnızca worker thread'de kullanılır)
# ---------------------------------------------------------------------------
def _exc_text(exc: BaseException) -> str:
    text = str(exc).strip()
    if text:
        return f"{type(exc).__name__}: {text}"
    return type(exc).__name__


def _walk_tab_items(
    root: Any,
    deadline: float,
    max_depth: int = MAX_TREE_DEPTH,
    max_nodes: int = MAX_TREE_NODES,
) -> list[tuple[Any, str]]:
    """Kök altındaki TabItemControl düğümlerini belge sırasıyla toplar.

    Derinlik öncelikli (kontrollü) gezinme; DocumentControl/EditControl içine
    inilmez; derinlik, düğüm sayısı ve süre sınırlarına uyulur.
    """
    items: list[tuple[Any, str]] = []
    stack: list[tuple[Any, int]] = [(root, 0)]
    nodes = 0

    while stack:
        if time.monotonic() >= deadline or nodes >= max_nodes:
            break
        try:
            control, depth = stack.pop()
        except Exception:
            break
        nodes += 1
        if depth >= max_depth:
            continue
        try:
            children = control.GetChildren()
        except Exception:
            continue
        if not children:
            continue

        pending: list[tuple[Any, int]] = []
        for child in children:
            if time.monotonic() >= deadline or nodes >= max_nodes:
                break
            try:
                ctype = child.ControlTypeName
            except Exception:
                continue
            nodes += 1
            if ctype == "TabItemControl":
                try:
                    name = child.Name or ""
                except Exception:
                    name = ""
                items.append((child, clean_tab_title(name)))
                continue  # sekme öğesinin içine inilmez
            if ctype in ("DocumentControl", "EditControl"):
                continue  # sayfa içeriğine inilmez
            pending.append((child, depth + 1))

        # Belge sırası için ters çevirip yığına ekle (LIFO).
        for entry in reversed(pending):
            stack.append(entry)
    return items


def _select_tab_control(ctrl: Any) -> bool:
    """Hedef TabItem için SelectionItemPattern.Select(); olmazsa Click/SetFocus."""
    try:
        pattern = ctrl.GetSelectionItemPattern()
        if pattern is not None:
            pattern.Select()
            return True
    except Exception:
        pass
    try:
        ctrl.Click(simulateMove=False, waitTime=0.05)
        return True
    except Exception:
        pass
    try:
        ctrl.SetFocus()
        return True
    except Exception:
        return False


def _public_tabs(entries: list[dict]) -> list[dict]:
    return [
        {
            "index": int(entry["index"]),
            "title": entry["title"],
            "selected": bool(entry["selected"]),
        }
        for entry in entries
    ]


def _public_titles(entries: list[dict]) -> list[str]:
    return [entry["title"] for entry in entries]


def _find_target_index(
    tabs: list[dict], tab_title: Any = None, tab_index: Any = None
) -> Optional[int]:
    """Önce temizlenmiş başlık eşleşmesi (birden fazla varsa tab_index'e en yakın),
    yoksa geçerli tab_index."""
    wanted: Optional[str] = None
    if tab_title is not None:
        try:
            raw = str(tab_title)
        except Exception:
            raw = ""
        if raw.strip():
            wanted = clean_tab_title(raw)

    idx_hint: Optional[int] = None
    if tab_index is not None and not isinstance(tab_index, bool):
        try:
            idx_hint = int(tab_index)
        except Exception:
            idx_hint = None

    if wanted is not None:
        matches = [t["index"] for t in tabs if t["title"] == wanted]
        if not matches:
            folded = wanted.casefold()
            matches = [t["index"] for t in tabs if t["title"].casefold() == folded]
        if matches:
            if idx_hint is not None:
                return min(matches, key=lambda i: (abs(i - idx_hint), i))
            return matches[0]

    if idx_hint is not None and 0 <= idx_hint < len(tabs):
        return idx_hint
    return None


# ---------------------------------------------------------------------------
# İş nesnesi
# ---------------------------------------------------------------------------
class _Job:
    __slots__ = ("name", "args", "event", "result", "exc")

    def __init__(self, name: str, args: tuple) -> None:
        self.name = name
        self.args = args
        self.event = threading.Event()
        self.result: Any = None
        self.exc: Optional[BaseException] = None


# ---------------------------------------------------------------------------
# Servis
# ---------------------------------------------------------------------------
class BrowserTabService:
    """Thread-safe tarayıcı sekme servisi.

    Tüm UI Automation çağrıları tek bir daemon worker thread'de seri yürütülür.
    Public metodlar hiçbir zaman exception sızdırmaz; hata durumlarında
    ``ok=False`` ve açıklayıcı ``error`` içeren sözlük döndürür.
    """

    def __init__(self, cache_ttl: float = 1.5) -> None:
        try:
            self._cache_ttl = max(0.0, float(cache_ttl))
        except Exception:
            self._cache_ttl = 1.5
        self._cache: Optional[dict] = None
        self._cache_at = 0.0
        self._lock = threading.Lock()

        self._worker_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._queue: Optional[queue.Queue] = None

        # Worker thread tarafından yazılır (işler aynı thread'de okur).
        self._uia_ready = False
        self._uia_error: Optional[str] = None

    # ------------------------------------------------------------------ public
    def list_windows(self, force: bool = False) -> dict:
        """Açık tarayıcı pencerelerini ve sekmelerini listeler (TTL önbellekli)."""
        try:
            if not force and self._cache_ttl > 0:
                with self._lock:
                    cached = self._cache
                    if cached is not None and (time.monotonic() - self._cache_at) < self._cache_ttl:
                        return copy.deepcopy(cached)

            status, payload = self._submit("list_windows", (), LIST_TIMEOUT)
            if status == "timeout":
                return self._empty_listing(
                    ok=False,
                    uia_available=_UIA_AVAILABLE,
                    error=(
                        f"Pencere ve sekme listesi {int(LIST_TIMEOUT)} sn içinde alınamadı "
                        "(UI Automation yanıt vermiyor olabilir)."
                    ),
                )
            if status == "error" or not isinstance(payload, dict):
                return self._empty_listing(
                    ok=False,
                    uia_available=_UIA_AVAILABLE,
                    error=f"Pencere listesi alınamadı: {_exc_text(payload) if isinstance(payload, BaseException) else payload}",
                )

            with self._lock:
                self._cache = copy.deepcopy(payload)
                self._cache_at = time.monotonic()
            return payload
        except Exception as exc:  # asla exception sızdırma
            return self._empty_listing(
                ok=False, uia_available=_UIA_AVAILABLE, error=f"Pencere listesi alınamadı: {_exc_text(exc)}"
            )

    def refresh(self) -> dict:
        """Önbelleği atlayarak listeyi yeniler."""
        try:
            return self.list_windows(force=True)
        except Exception as exc:
            return self._empty_listing(
                ok=False, uia_available=_UIA_AVAILABLE, error=f"Pencere listesi alınamadı: {_exc_text(exc)}"
            )

    def close_tab(
        self,
        hwnd: int,
        tab_title: Optional[str] = None,
        tab_index: Optional[int] = None,
    ) -> dict:
        """Belirtilen pencerede tek bir sekmeyi (başlık veya indeksle) kapatır."""
        self._invalidate_cache()
        try:
            status, payload = self._submit(
                "close_tab", (hwnd, tab_title, tab_index), CLOSE_TAB_TIMEOUT
            )
            if status == "timeout":
                return {
                    "ok": False,
                    "code": "timeout",
                    "error": (
                        f"Sekme kapatma işlemi {int(CLOSE_TAB_TIMEOUT)} sn içinde tamamlanamadı "
                        "(UI Automation yanıt vermiyor olabilir)."
                    ),
                }
            if status == "error":
                return {
                    "ok": False,
                    "code": "error",
                    "error": f"Sekme kapatılamadı: {_exc_text(payload) if isinstance(payload, BaseException) else payload}",
                }
            if not isinstance(payload, dict):
                return {
                    "ok": False,
                    "code": "error",
                    "error": "Sekme kapatılamadı: beklenmeyen yanıt.",
                }
            return payload
        except Exception as exc:
            return {
                "ok": False,
                "code": "error",
                "error": f"Sekme kapatılamadı: {_exc_text(exc)}",
            }
        finally:
            self._invalidate_cache()

    def close_window_tabs(self, hwnd: int) -> dict:
        """Bir tarayıcı penceresindeki tüm sekmeleri sırayla kapatır."""
        self._invalidate_cache()
        try:
            status, payload = self._submit(
                "close_window_tabs", (hwnd,), CLOSE_WINDOW_TIMEOUT
            )
            if status == "timeout":
                err = (
                    f"Toplu sekme kapatma işlemi {int(CLOSE_WINDOW_TIMEOUT)} sn içinde "
                    "tamamlanamadı (UI Automation yanıt vermiyor olabilir)."
                )
                res = self._bulk_result(hwnd if isinstance(hwnd, int) else 0, [], [], False, err, err)
                res["code"] = "timeout"
                return res
            if status == "error":
                err = f"Sekmeler kapatılamadı: {_exc_text(payload) if isinstance(payload, BaseException) else payload}"
                res = self._bulk_result(hwnd if isinstance(hwnd, int) else 0, [], [], False, err, err)
                res["code"] = "error"
                return res
            if not isinstance(payload, dict):
                err = "Sekmeler kapatılamadı: beklenmeyen yanıt."
                res = self._bulk_result(hwnd if isinstance(hwnd, int) else 0, [], [], False, err, err)
                res["code"] = "error"
                return res
            return payload
        except Exception as exc:
            err = f"Sekmeler kapatılamadı: {_exc_text(exc)}"
            res = self._bulk_result(hwnd if isinstance(hwnd, int) else 0, [], [], False, err, err)
            res["code"] = "error"
            return res
        finally:
            self._invalidate_cache()

    def shutdown(self) -> None:
        """Worker thread'i nazikçe durdurur ve önbelleği temizler."""
        try:
            self._invalidate_cache()
        except Exception:
            pass
        try:
            with self._worker_lock:
                thread = self._thread
                q = self._queue
                self._thread = None
                self._queue = None
            if thread is not None and thread.is_alive() and q is not None:
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
                thread.join(timeout=2.0)
        except Exception:
            pass

    # ------------------------------------------------------------ cache / util
    def _invalidate_cache(self) -> None:
        try:
            with self._lock:
                self._cache = None
                self._cache_at = 0.0
        except Exception:
            pass

    def _empty_listing(self, ok: bool, uia_available: bool, error: Optional[str]) -> dict:
        return {
            "ok": bool(ok),
            "uiaAvailable": bool(uia_available),
            "error": error,
            "windows": [],
            "browsers": [],
            "totalWindows": 0,
            "totalTabs": 0,
            "generatedAt": int(time.time() * 1000),
        }

    def _bulk_result(
        self,
        hwnd: Any,
        detected_tabs: list[str],
        remaining_tabs: list[str],
        window_closed: bool,
        error: Optional[str],
        message: str,
    ) -> dict:
        n = len(detected_tabs)
        if window_closed:
            closed = n
            remaining: list[str] = []
        else:
            remaining = list(remaining_tabs)
            closed = max(0, min(n, n - len(remaining)))
        return {
            "ok": bool(window_closed or len(remaining) == 0),
            "hwnd": hwnd if isinstance(hwnd, int) else 0,
            "detectedTabs": list(detected_tabs),
            "detectedCount": n,
            "closedCount": closed,
            "remainingTabs": remaining,
            "remainingCount": len(remaining),
            "windowClosed": bool(window_closed),
            "error": error,
            "message": message,
        }

    # ------------------------------------------------------ worker yönetimi
    def _ensure_worker_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive() and self._queue is not None:
            return
        q: queue.Queue = queue.Queue()
        self._queue = q
        self._uia_ready = False
        self._uia_error = None
        thread = threading.Thread(
            target=self._worker_main,
            args=(q,),
            name="EFKPulse-BrowserTabs-UIA",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _submit(self, name: str, args: tuple, timeout: float) -> tuple[str, Any]:
        """İşi worker thread'e gönderir; ('ok', sonuç) / ('timeout', None) / ('error', exc)."""
        try:
            with self._worker_lock:
                self._ensure_worker_locked()
                q = self._queue
                if q is None:
                    return "error", RuntimeError("Worker kuyruğu oluşturulamadı.")
                job = _Job(name, args)
                q.put_nowait(job)
        except Exception as exc:
            return "error", exc
        if not job.event.wait(timeout):
            return "timeout", None
        if job.exc is not None:
            return "error", job.exc
        return "ok", job.result

    def _worker_main(self, q: queue.Queue) -> None:
        com_initialized = False
        uia_initialized = False
        try:
            # COM'u bu thread için başlat (STA)
            if _ole32 is not None:
                try:
                    hr = int(_ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED))
                    if hr in (_S_OK, _S_FALSE):
                        com_initialized = True
                except Exception:
                    pass
            if _auto is None:
                self._uia_error = _UIA_IMPORT_ERROR
            else:
                try:
                    _auto.InitializeUIAutomationInCurrentThread()
                    uia_initialized = True
                except Exception as exc:
                    self._uia_error = _exc_text(exc)
                if uia_initialized:
                    try:
                        _auto.SetGlobalSearchTimeout(UIA_SEARCH_TIMEOUT)
                        self._uia_ready = True
                    except Exception as exc:
                        self._uia_error = _exc_text(exc)
        except Exception as exc:
            self._uia_error = _exc_text(exc)
            self._uia_ready = False

        try:
            while True:
                job = q.get()
                if job is None:
                    break
                try:
                    job.result = self._dispatch(job.name, job.args)
                except BaseException as exc:  # worker asla ölmemeli
                    job.exc = exc
                finally:
                    job.event.set()
        finally:
            if uia_initialized and _auto is not None:
                try:
                    _auto.UninitializeUIAutomationInCurrentThread()
                except Exception:
                    pass
            if com_initialized and _ole32 is not None:
                try:
                    _ole32.CoUninitialize()
                except Exception:
                    pass

    def _dispatch(self, name: str, args: tuple) -> Any:
        if name == "list_windows":
            return self._op_list_windows()
        if name == "close_tab":
            return self._op_close_tab(*args)
        if name == "close_window_tabs":
            return self._op_close_window_tabs(*args)
        raise ValueError(f"Bilinmeyen iş: {name}")

    # -------------------------------------------------------- UIA durumu
    def _uia_status(self) -> tuple[bool, Optional[str]]:
        if _auto is None:
            return False, _UIA_IMPORT_ERROR or "UI Automation kullanılamıyor: uiautomation modülü yok."
        if not self._uia_ready:
            detail = self._uia_error or "UI Automation başlatılamadı."
            if detail.startswith("UI Automation kullanılamıyor"):
                return False, detail
            return False, f"UI Automation kullanılamıyor: {detail}"
        return True, None

    def _read_tabs_detailed(
        self, hwnd: int, deadline: Optional[float] = None
    ) -> tuple[Any, list[dict]]:
        """Kökteki TabItem kontrollerini (kontrol ref'leriyle birlikte) döndürür.

        Worker thread içinde çağrılmalıdır. Hata durumunda exception yükseltir.
        """
        if _auto is None:
            raise RuntimeError(_UIA_IMPORT_ERROR or "UI Automation kullanılamıyor.")
        if deadline is None:
            deadline = time.monotonic() + TAB_READ_BUDGET
        root = _auto.ControlFromHandle(int(hwnd))
        if root is None:
            raise RuntimeError("Pencereye UI Automation üzerinden erişilemedi.")
        items = _walk_tab_items(root, deadline)
        entries: list[dict] = []
        for idx, (ctrl, title) in enumerate(items):
            selected = False
            try:
                pattern = ctrl.GetSelectionItemPattern()
                if pattern is not None:
                    selected = bool(pattern.IsSelected)
            except Exception:
                selected = False
            entries.append(
                {"index": idx, "title": title, "selected": selected, "control": ctrl}
            )
        return root, entries

    def _read_tabs(self, hwnd: int) -> list[dict]:
        _root, entries = self._read_tabs_detailed(hwnd)
        return _public_tabs(entries)

    # ----------------------------------------------------------- list işlemi
    def _op_list_windows(self) -> dict:
        uia_ok, uia_error = self._uia_status()
        try:
            raw_windows = _enumerate_browser_windows()
        except Exception:
            raw_windows = []

        raw_windows.sort(
            key=lambda w: (_BROWSER_ORDER.get(w["browser"], 999), w["hwnd"])
        )
        overall_deadline = time.monotonic() + LIST_UIA_BUDGET
        per_browser: dict[str, int] = {}
        windows_out: list[dict] = []

        for info in raw_windows:
            n = per_browser.get(info["browser"], 0) + 1
            per_browser[info["browser"]] = n
            tabs: list[dict] = []
            accessible = False
            err: Optional[str] = None
            if not uia_ok:
                err = uia_error
            else:
                remaining_budget = overall_deadline - time.monotonic()
                if remaining_budget <= 0.05:
                    err = "Sekmeler zaman sınırı içinde okunamadı."
                else:
                    try:
                        budget = min(TAB_READ_BUDGET, remaining_budget)
                        _root, entries = self._read_tabs_detailed(
                            info["hwnd"], time.monotonic() + budget
                        )
                        tabs = _public_tabs(entries)
                        accessible = True
                        err = None
                    except Exception as exc:
                        tabs = []
                        accessible = False
                        err = _exc_text(exc)

            windows_out.append(
                {
                    "hwnd": info["hwnd"],
                    "browser": info["browser"],
                    "browserName": info["browserName"],
                    "processName": info["processName"],
                    "pid": info["pid"],
                    "iconKey": info["iconKey"],
                    "title": info["title"],
                    "displayTitle": f"{info['browserName']} \u2014 Pencere #{n}",
                    "windowNumber": n,
                    "tabCount": len(tabs),
                    "tabs": tabs,
                    "accessible": accessible,
                    "error": err,
                    "isMinimized": info["isMinimized"],
                }
            )

        browsers_out: list[dict] = []
        for _proc, bid, bname in BROWSER_SPECS:
            ws = [w for w in windows_out if w["browser"] == bid]
            if not ws:
                continue
            browsers_out.append(
                {
                    "id": bid,
                    "name": bname,
                    "iconKey": ws[0]["iconKey"],
                    "windowCount": len(ws),
                    "tabCount": sum(w["tabCount"] for w in ws),
                }
            )

        total_windows = len(windows_out)
        total_tabs = sum(w["tabCount"] for w in windows_out)
        return {
            "ok": True,
            "uiaAvailable": uia_ok,
            "error": None if uia_ok else uia_error,
            "windows": windows_out,
            "browsers": browsers_out,
            "totalWindows": total_windows,
            "totalTabs": total_tabs,
            "generatedAt": int(time.time() * 1000),
        }

    # ------------------------------------------------ sekme değişimi bekleme
    def _wait_for_tab_change(
        self,
        hwnd: int,
        pid: int,
        baseline_count: int,
        target_title: str,
        baseline_tabs: list[dict],
        timeout: float,
    ) -> tuple[bool, list[str], bool, list[dict]]:
        """Sekme sayısı azalana, hedef kaybolana veya pencere kapanana kadar bekler.

        Dönüş: (değişti_mi, kalan_başlıklar, pencere_kapandı_mı, son_sekmeler)
        """
        deadline = time.monotonic() + timeout
        last_tabs: list[dict] = list(baseline_tabs)
        while True:
            if not _window_alive(hwnd, pid):
                return True, [], True, []
            try:
                tabs_now = self._read_tabs(hwnd)
            except Exception:
                tabs_now = None
            # Boş liste, pencere hâlâ yaşarken güvenilir bir "kapandı" sinyali
            # değildir (geçici UIA okuma sorunu olabilir); yok say ve beklemeye devam et.
            if tabs_now:
                last_tabs = tabs_now
                titles_now = [t["title"] for t in tabs_now]
                if len(tabs_now) < baseline_count or target_title not in titles_now:
                    if not _window_alive(hwnd, pid):
                        return True, [], True, []
                    return True, titles_now, False, tabs_now
            if time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        if not _window_alive(hwnd, pid):
            return True, [], True, []
        return False, [t["title"] for t in last_tabs], False, last_tabs

    # --------------------------------------------------------- close_tab işi
    def _op_close_tab(
        self, hwnd: Any, tab_title: Any = None, tab_index: Any = None
    ) -> dict:
        info = _window_info(hwnd)
        if info is None:
            return {
                "ok": False,
                "code": "not_found_window",
                "error": NOT_FOUND_WINDOW_ERROR,
            }
        h = info["hwnd"]
        pid = info["pid"]

        uia_ok, uia_err = self._uia_status()
        if not uia_ok:
            return {"ok": False, "code": "not_accessible", "error": uia_err}

        try:
            root, entries = self._read_tabs_detailed(h)
        except Exception as exc:
            return {
                "ok": False,
                "code": "not_accessible",
                "error": f"Tarayıcı sekmeleri okunamadı: {_exc_text(exc)}",
            }
        if not entries:
            return {
                "ok": False,
                "code": "not_accessible",
                "error": "Bu pencerede UI Automation ile erişilebilir sekme bulunamadı.",
            }

        tabs = _public_tabs(entries)
        titles = [t["title"] for t in tabs]
        if len(tabs) == 1:
            return {
                "ok": False,
                "code": "single_tab",
                "error": SINGLE_TAB_ERROR,
                "remainingTabs": titles,
                "remainingCount": 1,
                "windowClosed": False,
            }

        target_index = _find_target_index(tabs, tab_title, tab_index)
        if target_index is None:
            return {
                "ok": False,
                "code": "not_found",
                "stale": True,
                "error": NOT_FOUND_TAB_ERROR,
                "remainingTabs": titles,
                "remainingCount": len(titles),
            }

        target_title = tabs[target_index]["title"]
        remaining: list[str] = titles
        window_closed = False
        closed_ok = False
        fail_error: Optional[str] = None

        for attempt in (0, 1):
            if attempt == 1:
                if not _window_alive(h, pid):
                    window_closed = True
                    closed_ok = True
                    break
                time.sleep(0.15)
                if not _window_alive(h, pid):
                    window_closed = True
                    closed_ok = True
                    break
                try:
                    root, entries = self._read_tabs_detailed(h)
                except Exception:
                    entries = []
                if not entries:
                    # Sekmeler yeniden okunamadı: son bilinen listeyle dur.
                    break
                tabs = _public_tabs(entries)
                remaining = [t["title"] for t in tabs]
                if len(tabs) <= 1:
                    break  # son sekmeyi kapatma; komutu tekrarlama
                idx_now = _find_target_index(tabs, tab_title, tab_index)
                if idx_now is None:
                    break
                target_index = idx_now

            if not entries or target_index >= len(entries):
                break
            target_ctrl = entries[target_index]["control"]

            if not _bring_to_front(h, root):
                return {
                    "ok": False,
                    "code": "activation_failed",
                    "error": ACTIVATION_ERROR,
                }
            _select_tab_control(target_ctrl)
            time.sleep(0.2)
            # Ön planı tekrar doğrula; odak kaymışsa tuş göndermeden önce
            # pencereyi yeniden öne getirmeyi dene, olmazsa iptal et.
            if not _ensure_foreground(h, root, 2):
                return {
                    "ok": False,
                    "code": "activation_failed",
                    "error": ACTIVATION_ERROR,
                }
            if not _send_ctrl_w():
                remaining = [t["title"] for t in tabs]
                return {
                    "ok": False,
                    "code": "close_failed",
                    "error": "Ctrl+W tuşu gönderilemedi; sekme kapatılamadı.",
                    "remainingTabs": remaining,
                    "remainingCount": len(remaining),
                    "windowClosed": False,
                }

            baseline = len(entries)
            changed, rem_titles, wclosed, _last_tabs = self._wait_for_tab_change(
                h, pid, baseline, target_title, tabs, 1.8
            )
            if wclosed:
                window_closed = True
                closed_ok = True
                remaining = []
                break
            remaining = rem_titles
            if changed:
                closed_ok = True
                break
            # Değişmedi: ilk denemeyse yeniden bulup bir kez daha dene.
            if attempt == 1:
                fail_error = CLOSE_FAILED_ERROR

        if not window_closed and not _window_alive(h, pid):
            window_closed = True

        if closed_ok or window_closed:
            if window_closed:
                return {
                    "ok": True,
                    "hwnd": h,
                    "closedTitle": target_title,
                    "remainingTabs": [],
                    "remainingCount": 0,
                    "windowClosed": True,
                    "message": (
                        f"'{target_title}' sekmesi kapatıldı. Pencere kapandı."
                    ),
                }
            count = len(remaining)
            return {
                "ok": True,
                "hwnd": h,
                "closedTitle": target_title,
                "remainingTabs": list(remaining),
                "remainingCount": count,
                "windowClosed": False,
                "message": (
                    f"'{target_title}' sekmesi kapatıldı. Pencerede {count} sekme kaldı."
                ),
            }

        return {
            "ok": False,
            "code": "close_failed",
            "error": fail_error or CLOSE_FAILED_ERROR,
            "remainingTabs": list(remaining),
            "remainingCount": len(remaining),
            "windowClosed": bool(window_closed),
        }

    # ------------------------------------------------ close_window_tabs işi
    def _op_close_window_tabs(self, hwnd: Any) -> dict:
        info = _window_info(hwnd)
        if info is None:
            res = self._bulk_result(
                hwnd if isinstance(hwnd, int) else 0,
                [],
                [],
                False,
                NOT_FOUND_WINDOW_ERROR,
                NOT_FOUND_WINDOW_ERROR,
            )
            res["ok"] = False
            res["code"] = "not_found_window"
            return res
        h = info["hwnd"]
        pid = info["pid"]
        browser_name = info["browserName"]

        uia_ok, uia_err = self._uia_status()
        if not uia_ok:
            res = self._bulk_result(
                h, [], [], False, uia_err, uia_err
            )
            res["ok"] = False
            res["code"] = "not_accessible"
            return res

        try:
            root, entries = self._read_tabs_detailed(h)
        except Exception as exc:
            err = f"Tarayıcı sekmeleri okunamadı: {_exc_text(exc)}"
            res = self._bulk_result(h, [], [], False, err, err)
            res["ok"] = False
            res["code"] = "not_accessible"
            return res
        if not entries:
            err = "Bu pencerede UI Automation ile erişilebilir sekme bulunamadı."
            res = self._bulk_result(h, [], [], False, err, err)
            res["ok"] = False
            res["code"] = "not_accessible"
            return res

        detected = _public_titles(entries)
        n = len(detected)
        remaining: list[str] = list(detected)
        window_closed = False
        error: Optional[str] = None
        stop = False

        max_rounds = n + 4
        for _round in range(max_rounds):
            if not _window_alive(h, pid):
                window_closed = True
                remaining = []
                break
            try:
                root, entries = self._read_tabs_detailed(h)
            except Exception as exc:
                if not _window_alive(h, pid):
                    window_closed = True
                    remaining = []
                    break
                error = f"Tarayıcı sekmeleri okunamadı: {_exc_text(exc)}"
                break
            if not entries:
                if not _window_alive(h, pid):
                    window_closed = True
                    remaining = []
                else:
                    error = "Pencere içindeki sekmeler artık okunamıyor."
                break

            tabs = _public_tabs(entries)
            remaining = [t["title"] for t in tabs]
            round_closed = False

            for attempt in (0, 1):
                if attempt == 1:
                    if not _window_alive(h, pid):
                        window_closed = True
                        remaining = []
                        round_closed = True
                        break
                    time.sleep(0.2)
                    try:
                        root, entries = self._read_tabs_detailed(h)
                    except Exception as exc:
                        if not _window_alive(h, pid):
                            window_closed = True
                            remaining = []
                            round_closed = True
                            break
                        error = f"Tarayıcı sekmeleri okunamadı: {_exc_text(exc)}"
                        stop = True
                        break
                    if not entries:
                        if not _window_alive(h, pid):
                            window_closed = True
                            remaining = []
                            round_closed = True
                        else:
                            error = "Pencere içindeki sekmeler artık okunamıyor."
                            stop = True
                        break
                    tabs = _public_tabs(entries)
                    remaining = [t["title"] for t in tabs]

                # Hedef: son sekme
                target_index = len(entries) - 1
                target_title = tabs[target_index]["title"]
                target_ctrl = entries[target_index]["control"]
                baseline = len(entries)

                if not _bring_to_front(h, root):
                    error = ACTIVATION_ERROR
                    stop = True
                    break
                _select_tab_control(target_ctrl)
                time.sleep(0.2)
                # Ön planı tekrar doğrula; odak kaymışsa tuş göndermeden önce
                # pencereyi yeniden öne getirmeyi dene, olmazsa güvenli şekilde dur.
                if not _ensure_foreground(h, root, 2):
                    error = ACTIVATION_ERROR
                    stop = True
                    break
                if not _send_ctrl_w():
                    error = "Ctrl+W tuşu gönderilemedi; sekmeler kapatılamadı."
                    stop = True
                    break

                changed, rem_titles, wclosed, last_tabs = self._wait_for_tab_change(
                    h, pid, baseline, target_title, tabs, 2.0
                )
                if changed:
                    if wclosed:
                        window_closed = True
                        remaining = []
                    else:
                        remaining = rem_titles
                    round_closed = True
                    break
                remaining = rem_titles
                if attempt == 0:
                    time.sleep(0.15)
                    continue
                # İkinci deneme de değişiklik yaratmadı: döngüyü kır.
                error = CLOSE_FAILED_ERROR
                stop = True
                break

            if window_closed or stop:
                break
            if not round_closed:
                if error is None:
                    error = CLOSE_FAILED_ERROR
                break

        # Son durumu tazele
        if not window_closed:
            if not _window_alive(h, pid):
                window_closed = True
                remaining = []
            else:
                try:
                    final_tabs = self._read_tabs(h)
                    if final_tabs:
                        remaining = [t["title"] for t in final_tabs]
                except Exception:
                    pass

        if window_closed:
            remaining = []

        remaining_count = len(remaining)
        ok = bool(window_closed or remaining_count == 0)
        if ok:
            error = None
            if window_closed:
                message = (
                    f"{browser_name} penceresindeki {n} sekmenin tamamı kapatıldı "
                    "(pencere kapandı)."
                )
                closed = n
            else:
                message = (
                    f"{browser_name} penceresindeki {n} sekmenin tamamı kapatıldı."
                )
                closed = n
        else:
            closed = max(0, min(n, n - remaining_count))
            if error is None:
                error = "Sekmelerin tamamı kapatılamadı."
            message = (
                f"{browser_name} penceresindeki {n} sekmenden {closed} tanesi "
                f"kapatıldı; {remaining_count} sekme kaldı."
            )

        res = self._bulk_result(h, detected, remaining, window_closed, error, message)
        res["ok"] = ok
        res["closedCount"] = closed
        return res
