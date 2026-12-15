"""EFKPulse Windows masaüstü bildirimleri (harici paket kullanmadan).

``Shell_NotifyIconW`` ile tepsi balonu (balloon/toast) gösterir. Bildirim
daemon bir iş parçacığında yürütülür; fonksiyon hemen döner. Windows dışındaki
sistemlerde veya hata durumlarında istisna fırlatmaz.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

DEFAULT_TITLE = "EFKPulse"
DEFAULT_MESSAGE = "EFKPulse'dan yeni bir bildirim var."

TITLE_LIMIT = 63  # szInfoTitle: 64 wchar (son karakter null)
MESSAGE_LIMIT = 255  # szInfo: 256 wchar (son karakter null)
TIP_LIMIT = 127  # szTip: 128 wchar

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002

_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_NIF_INFO = 0x00000010

_NIIF_INFO = 0x00000001
_NIIF_WARNING = 0x00000002
_NIIF_ERROR = 0x00000003

_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x00000010
_LR_DEFAULTSIZE = 0x00000040
_IDI_APPLICATION = 32512

_WM_APP = 0x8000
_CALLBACK_MESSAGE = _WM_APP + 1

_BALLOON_DISPLAY_SECONDS = 7.0


# ---------------------------------------------------------------------------
# Win32 yapıları (64-bit hizalama ctypes tarafından uygulanır)
# ---------------------------------------------------------------------------


class _GUID(ctypes.Structure):
    """Win32 GUID yapısı."""

    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    """Win32 NOTIFYICONDATAW yapısı (Vista+ / Unicode)."""

    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint32),
        ("uFlags", ctypes.c_uint32),
        ("uCallbackMessage", ctypes.c_uint32),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint32),
        ("dwStateMask", ctypes.c_uint32),
        ("szInfo", ctypes.c_wchar * 256),
        # uTimeout ile uVersion aynı bellek alanını paylaşan bir union'dır.
        ("uVersion", ctypes.c_uint32),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint32),
        ("guidItem", _GUID),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


# ---------------------------------------------------------------------------
# Metin temizleme yardımcıları
# ---------------------------------------------------------------------------


def _strip_controls(text: str) -> str:
    """Kontrol karakterlerini temizler; satır sonu ve sekmeyi korur."""
    return "".join(
        ch for ch in text if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127)
    )


def sanitize_title(title: Any, default: str = DEFAULT_TITLE) -> str:
    """Bildirim başlığını temizler: boşsa varsayılanı kullanır, 63 karaktere sığdırır."""
    try:
        raw = "" if title is None else str(title)
        cleaned = " ".join(_strip_controls(raw).split())
        if not cleaned:
            cleaned = default
        return cleaned[:TITLE_LIMIT].strip() or default
    except Exception:
        return default[:TITLE_LIMIT]


def sanitize_message(message: Any, default: str = DEFAULT_MESSAGE) -> str:
    """Bildirim metnini temizler: boşsa varsayılanı kullanır, 255 karaktere sığdırır."""
    try:
        raw = "" if message is None else str(message)
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = _strip_controls(raw)
        # Satır sonlarını düzenle: satır başı/sonu boşlukları at, boş satırları sadeleştir.
        lines = [line.strip() for line in cleaned.split("\n")]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        cleaned = "\n".join(lines)
        if not cleaned:
            cleaned = default
        return cleaned[:MESSAGE_LIMIT].strip() or default[:MESSAGE_LIMIT]
    except Exception:
        return default[:MESSAGE_LIMIT]


def _info_flags(kind: str) -> int:
    """Bildirim türünü Win32 ``dwInfoFlags`` değerine çevirir."""
    normalized = str(kind or "info").strip().lower()
    if normalized == "warning":
        return _NIIF_WARNING
    if normalized == "error":
        return _NIIF_ERROR
    return _NIIF_INFO


def _resolve_icon_path() -> str | None:
    """Bildirimde kullanılacak ``assets/efkpulse.ico`` dosyasını bulur."""
    candidates: list[Path] = []
    try:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "efkpulse.ico")
    except Exception:
        pass
    try:
        candidates.append(Path(__file__).resolve().parent.parent / "assets" / "efkpulse.ico")
    except Exception:
        pass
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


# ---------------------------------------------------------------------------
# Tepsi balonu (daemon iş parçacığı)
# ---------------------------------------------------------------------------


def _balloon_worker(title: str, message: str, info_flags: int, icon_path: str | None) -> None:
    """Tepsi balonunu gösterir, 7 saniye bekletir ve tüm handle'ları temizler."""
    user32: Any = None
    shell32: Any = None
    kernel32: Any = None
    hwnd: int | None = None
    hicon: int | None = None
    icon_owned = False
    nid: _NOTIFYICONDATAW | None = None
    added = False

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        user32.DestroyIcon.restype = ctypes.c_int
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadIconW.restype = ctypes.c_void_p

        shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint32, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = ctypes.c_int

        # 1) Gizli, mesaj kuyruğu olan bir pencere oluştur.
        hinstance = kernel32.GetModuleHandleW(None)
        hwnd = user32.CreateWindowExW(
            0, "STATIC", "EFKPulse", 0, 0, 0, 0, 0, None, None, hinstance, None
        )
        if not hwnd:
            return

        # 2) İkonu yükle: önce uygulama ikonu, olmazsa sistem varsayılanı.
        if icon_path:
            try:
                loaded = user32.LoadImageW(
                    None,
                    icon_path,
                    _IMAGE_ICON,
                    0,
                    0,
                    _LR_LOADFROMFILE | _LR_DEFAULTSIZE,
                )
                if loaded:
                    hicon = int(loaded)
                    icon_owned = True  # LoadImage ile yüklenen ikon bize aittir.
            except Exception:
                hicon = None
                icon_owned = False
        if not hicon:
            try:
                shared = user32.LoadIconW(None, ctypes.c_void_p(_IDI_APPLICATION))
                if shared:
                    hicon = int(shared)
                    icon_owned = False  # Paylaşılan sistem ikonu DestroyIcon ile silinmez.
            except Exception:
                hicon = None

        # 3) Tepsi ikonunu ekle.
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = _NIF_MESSAGE | _NIF_TIP | (_NIF_ICON if hicon else 0)
        nid.uCallbackMessage = _CALLBACK_MESSAGE
        nid.hIcon = hicon or 0
        nid.szTip = "EFKPulse"[:TIP_LIMIT]
        if not shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)):
            return
        added = True

        # 4) Balon bildirimini göster.
        nid.uFlags = _NIF_INFO
        nid.uVersion = 7000  # uTimeout = 7000 ms
        nid.szInfoTitle = title[:TITLE_LIMIT]
        nid.szInfo = message[:MESSAGE_LIMIT]
        nid.dwInfoFlags = info_flags
        try:
            shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

        # 5) Balon görünür kaldığı sürece ikonu tepside tut.
        time.sleep(_BALLOON_DISPLAY_SECONDS)
    except Exception:
        # Bildirim hatası uygulamayı veya iş parçacığını asla düşürmez.
        pass
    finally:
        try:
            if added and shell32 is not None and nid is not None:
                nid.uFlags = 0
                shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
        try:
            if hicon and icon_owned and user32 is not None:
                user32.DestroyIcon(hicon)
        except Exception:
            pass
        try:
            if hwnd and user32 is not None:
                user32.DestroyWindow(hwnd)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Genel API
# ---------------------------------------------------------------------------


def send_desktop_notification(title: str, message: str, kind: str = "info") -> dict[str, Any]:
    """Windows masaüstü bildirimi gönderir (engellemeyen, balon yöntemi).

    Dönüş: ``{"ok": bool, "method": "balloon"|"none", "error": str|None}``
    """
    try:
        clean_title = sanitize_title(title)
        clean_message = sanitize_message(message)
        flags = _info_flags(kind)
        if os.name != "nt":
            return {
                "ok": False,
                "method": "none",
                "error": "Masaüstü bildirimleri yalnızca Windows'ta kullanılabilir.",
            }
        icon_path = _resolve_icon_path()
        worker = threading.Thread(
            target=_balloon_worker,
            args=(clean_title, clean_message, flags, icon_path),
            name="EFKPulse-Notify",
            daemon=True,
        )
        worker.start()
        return {"ok": True, "method": "balloon", "error": None}
    except Exception as exc:
        return {"ok": False, "method": "none", "error": str(exc)}


__all__ = [
    "send_desktop_notification",
    "sanitize_title",
    "sanitize_message",
    "DEFAULT_TITLE",
    "DEFAULT_MESSAGE",
]
