"""Windows çalıştırılabilir dosyalarından simge çıkarımı (pywin32 olmadan).

Yalnızca ``ctypes`` ve Pillow kullanır: ``shell32.ExtractIconExW`` ile ikon
alınır, ``user32.GetIconInfo`` ile renk/maske bitmap'leri bulunur,
``gdi32.GetDIBits`` ile 32-bit BGRA verisine çevrilir ve PNG data URI olarak
döndürülür. Tüm Win32 handle'ları ``finally`` bloğunda serbest bırakılır.
Windows dışındaki sistemlerde veya hatalı yollarda ``None`` döner.
"""
from __future__ import annotations

import base64
import ctypes
import io
import os
import threading
from collections import OrderedDict
from typing import Any

try:  # Pillow projede mevcut; yoksa modül yine de içe aktarılabilir olsun.
    from PIL import Image
except Exception:  # pragma: no cover - Pillow yoksa
    Image = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Win32 sabitleri
# ---------------------------------------------------------------------------

_DIB_RGB_COLORS = 0
_BI_RGB = 0
_ICON_MAX_DIMENSION = 1024


# ---------------------------------------------------------------------------
# Win32 yapıları (64-bit hizalama ctypes tarafından doğal olarak uygulanır)
# ---------------------------------------------------------------------------


class _ICONINFO(ctypes.Structure):
    """Win32 ICONINFO yapısı."""

    _fields_ = [
        ("fIcon", ctypes.c_int32),
        ("xHotspot", ctypes.c_uint32),
        ("yHotspot", ctypes.c_uint32),
        ("hbmMask", ctypes.c_void_p),
        ("hbmColor", ctypes.c_void_p),
    ]


class _BITMAP(ctypes.Structure):
    """Win32 BITMAP yapısı (GetObjectW ile boyut okumak için)."""

    _fields_ = [
        ("bmType", ctypes.c_int32),
        ("bmWidth", ctypes.c_int32),
        ("bmHeight", ctypes.c_int32),
        ("bmWidthBytes", ctypes.c_int32),
        ("bmPlanes", ctypes.c_uint16),
        ("bmBitsPixel", ctypes.c_uint16),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    """Win32 BITMAPINFOHEADER yapısı (BITMAPINFO'nun baş kısmı)."""

    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


# ---------------------------------------------------------------------------
# Win32 API yükleme
# ---------------------------------------------------------------------------


def _load_apis() -> tuple[Any, Any, Any] | None:
    """shell32, user32 ve gdi32 fonksiyonlarını imzalarıyla birlikte yükler."""
    if os.name != "nt":
        return None
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        shell32.ExtractIconExW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_uint,
        ]
        shell32.ExtractIconExW.restype = ctypes.c_uint

        user32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ICONINFO)]
        user32.GetIconInfo.restype = ctypes.c_int
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        user32.DestroyIcon.restype = ctypes.c_int
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.ReleaseDC.restype = ctypes.c_int

        gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        gdi32.GetObjectW.restype = ctypes.c_int
        gdi32.GetDIBits.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = ctypes.c_int

        return shell32, user32, gdi32
    except Exception:
        return None


def _read_bitmap_bgra(gdi32: Any, hdc: Any, hbitmap: int, width: int, height: int) -> bytes | None:
    """Bir GDI bitmap'ini üst-sol kökenli 32-bit BGRA baytlarına çevirir."""
    byte_count = width * height * 4
    if byte_count <= 0:
        return None
    # Önce üstten alta (negatif biHeight) dene; olmazsa alttan üste okuyup çevir.
    for top_down in (True, False):
        try:
            header = _BITMAPINFOHEADER()
            header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            header.biWidth = width
            header.biHeight = -height if top_down else height
            header.biPlanes = 1
            header.biBitCount = 32
            header.biCompression = _BI_RGB
            header.biSizeImage = byte_count
            buffer = ctypes.create_string_buffer(byte_count)
            lines = int(
                gdi32.GetDIBits(
                    hdc,
                    hbitmap,
                    0,
                    height,
                    buffer,
                    ctypes.byref(header),
                    _DIB_RGB_COLORS,
                )
            )
            if lines != height:
                continue
            raw = buffer.raw[:byte_count]
            if top_down:
                return raw
            stride = width * 4
            return b"".join(
                raw[row * stride : (row + 1) * stride] for row in range(height - 1, -1, -1)
            )
        except Exception:
            continue
    return None


def _alpha_from_mask(gdi32: Any, hdc: Any, hbm_mask: int | None, width: int, height: int) -> bytes | None:
    """32-bit alfası olmayan eski ikonlarda AND maskesinden alfa üretir."""
    try:
        if not hbm_mask:
            return None
        bmp = _BITMAP()
        if not gdi32.GetObjectW(hbm_mask, ctypes.sizeof(bmp), ctypes.byref(bmp)):
            return None
        mask_width = int(bmp.bmWidth)
        mask_height = abs(int(bmp.bmHeight))
        if mask_width != width or mask_height != height:
            # Monokrom (çift yükseklikli) veya uyumsuz maskeler için güvenli çıkış.
            return None
        data = _read_bitmap_bgra(gdi32, hdc, hbm_mask, width, height)
        if data is None or len(data) < width * height * 4:
            return None
        alpha = bytearray(width * height)
        for index in range(width * height):
            # AND maskesinde beyaz (1) = şeffaf, siyah (0) = opak.
            alpha[index] = 0 if data[index * 4] > 127 else 255
        return bytes(alpha)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Genel API
# ---------------------------------------------------------------------------


def extract_icon_data_uri(exe_path: str | None, size: int = 32) -> str | None:
    """Bir exe dosyasının büyük ikonunu ``size x size`` PNG data URI olarak döndürür."""
    if os.name != "nt" or not isinstance(exe_path, str) or not exe_path.strip():
        return None
    if Image is None:
        return None

    # Handle'lar
    hi_large = ctypes.c_void_p()
    hi_small = ctypes.c_void_p()
    hicon: int | None = None
    hbm_color: int | None = None
    hbm_mask: int | None = None
    hdc: int | None = None
    shell32: Any = None
    user32: Any = None
    gdi32: Any = None

    try:
        try:
            path = os.path.abspath(os.path.expanduser(exe_path.strip()))
        except Exception:
            return None
        if not os.path.isfile(path):
            return None

        try:
            target_size = max(8, min(256, int(size)))
        except Exception:
            target_size = 32

        apis = _load_apis()
        if apis is None:
            return None
        shell32, user32, gdi32 = apis

        # 1) Sistemin büyük ikonunu çıkar.
        extracted = int(
            shell32.ExtractIconExW(path, 0, ctypes.byref(hi_large), ctypes.byref(hi_small), 1)
        )
        if hi_small.value:
            try:
                user32.DestroyIcon(hi_small)
            except Exception:
                pass
            hi_small = ctypes.c_void_p()
        if extracted <= 0 or not hi_large.value:
            return None
        hicon = int(hi_large.value)

        # 2) Renk ve maske bitmap'lerine ulaş.
        icon_info = _ICONINFO()
        if not user32.GetIconInfo(hicon, ctypes.byref(icon_info)):
            return None
        hbm_color = int(icon_info.hbmColor) if icon_info.hbmColor else None
        hbm_mask = int(icon_info.hbmMask) if icon_info.hbmMask else None
        if not hbm_color:
            # Monokrom ikonlar burada desteklenmez; güvenli biçimde vazgeç.
            return None

        # 3) Bitmap boyutlarını öğren.
        bmp = _BITMAP()
        if not gdi32.GetObjectW(hbm_color, ctypes.sizeof(bmp), ctypes.byref(bmp)):
            return None
        width = int(bmp.bmWidth)
        height = abs(int(bmp.bmHeight))
        if width <= 0 or height <= 0:
            return None
        if width > _ICON_MAX_DIMENSION or height > _ICON_MAX_DIMENSION:
            return None

        # 4) 32-bit BGRA pikselleri oku.
        hdc = user32.GetDC(None)
        if not hdc:
            return None
        pixels = _read_bitmap_bgra(gdi32, hdc, hbm_color, width, height)
        if pixels is None:
            return None

        image = Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).copy()

        # 5) Alfa tamamen sıfırsa maskeden üret; o da olmazsa opak kabul et.
        alpha_channel = image.getchannel("A")
        if alpha_channel.getextrema()[1] == 0:
            mask_alpha = _alpha_from_mask(gdi32, hdc, hbm_mask, width, height)
            if mask_alpha is not None:
                image.putalpha(Image.frombytes("L", (width, height), mask_alpha))
            else:
                image.putalpha(255)

        # 6) İstenen boyuta küçült ve PNG olarak kodla.
        if image.size != (target_size, target_size):
            resampling = getattr(Image, "Resampling", Image)
            image = image.resize((target_size, target_size), resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, format="PNG")
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
        return "data:image/png;base64," + encoded
    except Exception:
        return None
    finally:
        # Oluşturulmuş tüm GDI/USER handle'larını temizle.
        if gdi32 is not None:
            for handle in (hbm_color, hbm_mask):
                if handle:
                    try:
                        gdi32.DeleteObject(handle)
                    except Exception:
                        pass
        if user32 is not None:
            if hdc:
                try:
                    user32.ReleaseDC(None, hdc)
                except Exception:
                    pass
            # hicon normalde hi_large ile aynıdır; yine de her iki handle'ı ayrı ayrı
            # güvenceye al (erken dönüşlerde hi_large hicon'a atanmamış olabilir).
            destroyed: set[int] = set()
            for handle in (hicon, int(hi_large.value) if hi_large.value else None):
                if handle and handle not in destroyed:
                    try:
                        user32.DestroyIcon(handle)
                        destroyed.add(handle)
                    except Exception:
                        pass
            if hi_small.value and int(hi_small.value) not in destroyed:
                try:
                    user32.DestroyIcon(hi_small)
                except Exception:
                    pass


class IconProvider:
    """Exe yollarına göre ikon data URI'lerini önbelleğe alan sağlayıcı.

    Başarısız çıkarımlar da ``None`` olarak önbelleğe alınır; böylece aynı
    bozuk/erişilemeyen yol için disk ve GDI işlemleri tekrarlanmaz.
    """

    def __init__(self, size: int = 32, max_entries: int = 512) -> None:
        self._size = size
        self._max_entries = max(16, int(max_entries))
        self._cache: OrderedDict[str, str | None] = OrderedDict()
        self._lock = threading.RLock()

    @staticmethod
    def _make_key(exe_path: str) -> str:
        try:
            return os.path.normcase(os.path.normpath(os.path.abspath(exe_path)))
        except Exception:
            return exe_path

    def get(self, exe_path: str | None) -> str | None:
        """Exe ikonunu data URI olarak döndürür; geçersiz yolda ``None``."""
        if not isinstance(exe_path, str) or not exe_path.strip():
            return None
        key = self._make_key(exe_path.strip())
        with self._lock:
            if key in self._cache:
                # LRU: erişilen kaydı sona taşı.
                self._cache.move_to_end(key)
                return self._cache[key]
        # Çıkarım kilidin dışında yapılır; yavaş disk/GDI işlemleri diğer
        # yolların önbellek okumasını bloklamaz.
        data_uri = extract_icon_data_uri(exe_path, self._size)
        with self._lock:
            self._cache[key] = data_uri
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_entries:
                self._cache.popitem(last=False)
        return data_uri

    def clear(self) -> None:
        """Önbelleği temizler."""
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)


__all__ = ["IconProvider", "extract_icon_data_uri"]
