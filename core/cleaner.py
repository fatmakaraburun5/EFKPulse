"""EFKPulse güvenli dosya temizleyici.

Bu modül, bilinen geçici dosya ve önbellek konumlarını tarar ve yalnızca
güvenli olduğu doğrulanan dosyaları siler.

Temel güvenlik kuralları:
- Yalnızca dosyalar silinir; kök dizinler ve alt dizinler silinmez.
- Her silme öncesi hedefin izin verilen kökün altında kaldığı ``realpath`` ve
  ``commonpath`` ile yeniden doğrulanır.
- Symlink, junction ve diğer yeniden ayrıştırma noktaları (reparse point)
  izlenmez; bu girdiler atlanır.
- Kilitli veya izin reddedilen dosyalar işlemi durdurmaz; atlanır ve sayılır.
"""

from __future__ import annotations

import ctypes
import math
import os
import stat
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

# ---------------------------------------------------------------------------
# Güvenlik ve performans sınırları
# ---------------------------------------------------------------------------

# Kök dizinden itibaren izin verilen en fazla dosya derinliği.
MAX_DEPTH = 12
# Tek bir tarama/temizleme çağrısında incelenecek en fazla dosya sayısı.
MAX_FILES = 500_000

# Windows yeniden ayrıştırma noktası özniteliği (stat modülünde yoksa yedek).
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

# Geri Dönüşüm Kutusu bayrakları: onay sorma, ilerleme penceresi gösterme, ses çalma.
_SHERB_NOCONFIRMATION = 0x00000001
_SHERB_NOPROGRESSUI = 0x00000002
_SHERB_NOSOUND = 0x00000004
_SHERB_FLAGS = _SHERB_NOCONFIRMATION | _SHERB_NOPROGRESSUI | _SHERB_NOSOUND

_Mode = Literal["scan", "dry_run", "clean"]


# ---------------------------------------------------------------------------
# Kategori tanımları
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CategoryDef:
    """Bir temizlik kategorisinin değişmeyen tanımı."""

    id: str
    name: str
    description: str
    risk: str
    requires_admin: bool
    default_min_age_hours: float


_CATEGORY_DEFS: tuple[_CategoryDef, ...] = (
    _CategoryDef(
        id="user_temp",
        name="Kullanıcı Geçici Dosyaları",
        description=r"%TEMP% ve %LOCALAPPDATA%\Temp içindeki eski geçici dosyalar.",
        risk="low",
        requires_admin=False,
        default_min_age_hours=12.0,
    ),
    _CategoryDef(
        id="windows_temp",
        name="Windows Geçici Dosyaları",
        description=r"C:\Windows\Temp içindeki geçici dosyalar; erişilemeyen öğeler atlanır.",
        risk="low",
        requires_admin=True,
        default_min_age_hours=12.0,
    ),
    _CategoryDef(
        id="prefetch",
        name="Prefetch Önyükleme Önbelleği",
        description=r"C:\Windows\Prefetch içindeki 24 saatten eski .pf dosyaları; güncel önyükleme kayıtları korunur.",
        risk="low",
        requires_admin=True,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="browser_cache",
        name="Tarayıcı Önbellekleri",
        description=(
            "Edge, Chrome, Brave, Opera ve Firefox önbellek klasörleri "
            "(çerez, geçmiş, yer imi ve oturum verileri hariç)."
        ),
        risk="medium",
        requires_admin=False,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="gpu_shader_cache",
        name="GPU Gölgelendirici Önbelleği",
        description="DirectX, NVIDIA, AMD ve Intel gölgelendirici önbellekleri.",
        risk="low",
        requires_admin=False,
        default_min_age_hours=0.0,
    ),
    _CategoryDef(
        id="thumbnail_cache",
        name="Küçük Resim Önbelleği",
        description=r"Windows Gezgin küçük resim ve simge önbelleği (thumbcache_*.db, iconcache_*.db).",
        risk="low",
        requires_admin=False,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="crash_dumps",
        name="Çökme Dökümleri",
        description=r"Uygulama çökme dökümleri (%LOCALAPPDATA%\CrashDumps) ve Windows Minidump dosyaları.",
        risk="low",
        requires_admin=True,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="windows_logs",
        name="Windows Sistem Günlükleri",
        description=r"C:\Windows\Logs altındaki .log, .etl ve .cab dosyaları.",
        risk="low",
        requires_admin=True,
        default_min_age_hours=72.0,
    ),
    _CategoryDef(
        id="update_cache",
        name="Windows Güncelleme Önbelleği",
        description=r"C:\Windows\SoftwareDistribution\Download içindeki güncelleme dosyaları.",
        risk="medium",
        requires_admin=True,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="app_caches",
        name="Uygulama Önbellekleri",
        description="Discord, Spotify, Microsoft Teams ve Slack önbellek klasörleri.",
        risk="low",
        requires_admin=False,
        default_min_age_hours=24.0,
    ),
    _CategoryDef(
        id="recycle_bin",
        name="Geri Dönüşüm Kutusu",
        description=(
            "Geri Dönüşüm Kutusu'ndaki tüm öğeler; yalnızca bu kategori seçildiğinde "
            "Windows kabuk API'si ile boşaltılır (yaş filtresi uygulanmaz)."
        ),
        risk="medium",
        requires_admin=False,
        default_min_age_hours=0.0,
    ),
)

_CATEGORY_MAP: dict[str, _CategoryDef] = {cat.id: cat for cat in _CATEGORY_DEFS}

# Dışarıya açık kategori bilgileri. Her çağrıda kopyalanarak döndürülür.
CATEGORIES: list[dict[str, object]] = [
    {
        "id": cat.id,
        "name": cat.name,
        "description": cat.description,
        "risk": cat.risk,
        "requires_admin": cat.requires_admin,
        "default_min_age_hours": cat.default_min_age_hours,
    }
    for cat in _CATEGORY_DEFS
]


# ---------------------------------------------------------------------------
# Dosya tarama kuralları
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Rules:
    """Bir kategori için dosya seçim kuralları."""

    recursive: bool = True
    extensions: frozenset[str] | None = None
    name_filter: Callable[[str], bool] | None = None


def _is_thumbnail_name(name: str) -> bool:
    """Yalnızca Explorer'ın thumbcache_*.db ve iconcache_*.db dosyalarını seçer."""
    lower = name.lower()
    return lower.endswith(".db") and (
        lower.startswith("thumbcache_") or lower.startswith("iconcache_")
    )


_DEFAULT_RULES = _Rules()
_RULES: dict[str, _Rules] = {
    # Explorer klasöründe yalnızca doğrudan bu isim desenine uyan dosyalar.
    "thumbnail_cache": _Rules(
        recursive=False,
        name_filter=_is_thumbnail_name,
    ),
    # Sistem günlüklerinde yalnızca dosya bazlı ve uzantısı uygun olanlar.
    "windows_logs": _Rules(
        recursive=True,
        extensions=frozenset({".log", ".etl", ".cab"}),
    ),
    # Prefetch: yalnızca üst düzey .pf dosyaları; ReadyBoot gibi alt klasörlere girilmez.
    "prefetch": _Rules(
        recursive=False,
        extensions=frozenset({".pf"}),
    ),
}


# ---------------------------------------------------------------------------
# Varsayılan kök dizinler
# ---------------------------------------------------------------------------


def _local_appdata() -> str:
    return os.environ.get("LOCALAPPDATA") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "AppData", "Local"
    )


def _appdata() -> str:
    return os.environ.get("APPDATA") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "AppData", "Roaming"
    )


def _windows_dir() -> str | None:
    """Windows dizinini döndürür; Windows dışı ortamlarda None."""
    if os.name != "nt":
        return None
    return os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"


def _windows_subpath(*parts: str) -> list[str]:
    windows = _windows_dir()
    if not windows:
        return []
    return [os.path.join(windows, *parts)]


def _roots_user_temp() -> list[str]:
    roots: list[str] = []
    for variable in ("TEMP", "TMP"):
        value = os.environ.get(variable)
        if value:
            roots.append(value)
    roots.append(os.path.join(_local_appdata(), "Temp"))
    return roots


def _roots_windows_temp() -> list[str]:
    return _windows_subpath("Temp")


def _roots_prefetch() -> list[str]:
    """Windows Prefetch klasörü (yalnızca üst düzey .pf dosyaları taranır)."""
    return _windows_subpath("Prefetch")


def _roots_gpu_shader_cache() -> list[str]:
    local = _local_appdata()
    return [
        os.path.join(local, "D3DSCache"),
        os.path.join(local, "NVIDIA", "DXCache"),
        os.path.join(local, "AMD", "DxcCache"),
        os.path.join(local, "Intel", "ShaderCache"),
    ]


def _roots_thumbnail_cache() -> list[str]:
    # Bu kök bir dosya deseni köküdür; yalnızca thumbcache_*.db / iconcache_*.db seçilir.
    return [os.path.join(_local_appdata(), "Microsoft", "Windows", "Explorer")]


def _roots_crash_dumps() -> list[str]:
    return [os.path.join(_local_appdata(), "CrashDumps")] + _windows_subpath("Minidump")


def _roots_windows_logs() -> list[str]:
    return _windows_subpath("Logs")


def _roots_update_cache() -> list[str]:
    return _windows_subpath("SoftwareDistribution", "Download")


# Chromium tabanlı tarayıcılarda izin verilen önbellek klasörü adları.
_CHROMIUM_CACHE_DIRS: tuple[str, ...] = ("Cache", "Code Cache", "GPUCache")


def _safe_subdirectories(parent: str) -> list[str]:
    """Bir üst klasörün doğrudan alt klasörlerini (reparse noktaları hariç) döndürür."""
    result: list[str] = []
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if _is_reparse_stat(st):
                        continue
                except OSError:
                    continue
                result.append(entry.path)
    except OSError:
        # Profil kökü yoksa veya okunamıyorsa sessizce boş liste.
        pass
    return result


def _roots_browser_cache() -> list[str]:
    """Tarayıcı önbellek köklerini yalnızca bilinen önbellek klasörlerinden üretir.

    Profil kökleri, Cookies, Login Data, History, Bookmarks, Local Storage gibi
    klasörler hiçbir zaman kök olarak eklenmez. Firefox'ta yalnızca ``cache2``
    klasörü kullanılır.
    """
    local = _local_appdata()
    roots: list[str] = []

    # Chromium tabanlı tarayıcılar: User Data\{Default, Profile *}\{Cache, Code Cache, GPUCache}
    chromium_bases = (
        os.path.join(local, "Microsoft", "Edge", "User Data"),
        os.path.join(local, "Google", "Chrome", "User Data"),
        os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data"),
    )
    for base in chromium_bases:
        for profile in _safe_subdirectories(base):
            profile_name = os.path.basename(profile).lower()
            if profile_name == "default" or profile_name.startswith("profile "):
                for cache_name in _CHROMIUM_CACHE_DIRS:
                    roots.append(os.path.join(profile, cache_name))

    # Opera: Opera Stable ve Opera GX Stable profil köklerinin altındaki önbellekler.
    opera_base = os.path.join(local, "Opera Software")
    for opera_profile in ("Opera Stable", "Opera GX Stable"):
        for cache_name in _CHROMIUM_CACHE_DIRS:
            roots.append(os.path.join(opera_base, opera_profile, cache_name))

    # Firefox: yalnızca cache2; diğer profil klasörlerine (startupCache vb.) dokunulmaz.
    firefox_profiles = os.path.join(local, "Mozilla", "Firefox", "Profiles")
    for profile in _safe_subdirectories(firefox_profiles):
        roots.append(os.path.join(profile, "cache2"))

    return roots


def _roots_app_caches() -> list[str]:
    """Bilinen uygulamaların yalnızca önbellek/veri klasörlerini döndürür."""
    local = _local_appdata()
    roaming = _appdata()
    roots: list[str] = []

    def add_cache_dirs(base: str, names: Iterable[str] = _CHROMIUM_CACHE_DIRS) -> None:
        for name in names:
            roots.append(os.path.join(base, name))

    # Discord (Electron)
    add_cache_dirs(os.path.join(roaming, "discord"))
    add_cache_dirs(os.path.join(local, "Discord"))

    # Spotify
    add_cache_dirs(os.path.join(local, "Spotify"), ("Cache", "Data"))

    # Microsoft Teams (klasik Electron istemcisi)
    add_cache_dirs(os.path.join(roaming, "Microsoft", "Teams"))
    add_cache_dirs(os.path.join(local, "Microsoft", "Teams"))

    # Microsoft Teams (yeni MSIX istemcisi ve WebView2 alt klasörü)
    teams_new = os.path.join(
        local, "Packages", "MSTeams_8wekyb3d8bbwe", "LocalCache", "Microsoft", "MSTeams"
    )
    add_cache_dirs(teams_new)
    add_cache_dirs(os.path.join(teams_new, "EBWebView", "Default"))

    # Paket dışı yeni Teams kurulumlarında kullanılabilen WebView2 konumu
    teams_local = os.path.join(local, "Microsoft", "Teams")
    add_cache_dirs(os.path.join(teams_local, "EBWebView", "Default"))

    # Slack (Electron)
    add_cache_dirs(os.path.join(roaming, "Slack"))

    return roots


_ROOT_PROVIDERS: dict[str, Callable[[], list[str]]] = {
    "user_temp": _roots_user_temp,
    "windows_temp": _roots_windows_temp,
    "prefetch": _roots_prefetch,
    "browser_cache": _roots_browser_cache,
    "gpu_shader_cache": _roots_gpu_shader_cache,
    "thumbnail_cache": _roots_thumbnail_cache,
    "crash_dumps": _roots_crash_dumps,
    "windows_logs": _roots_windows_logs,
    "update_cache": _roots_update_cache,
    "app_caches": _roots_app_caches,
}


# ---------------------------------------------------------------------------
# Geri Dönüşüm Kutusu (Windows kabuk API'leri)
# ---------------------------------------------------------------------------


class _ShQueryRbInfo(ctypes.Structure):
    """Win32 SHQUERYRBINFO yapısı."""

    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


_shell32: ctypes.WinDLL | None = None


def _get_shell32() -> ctypes.WinDLL | None:
    """shell32 fonksiyonlarını bir kez yükler ve imzalarını tanımlar."""
    global _shell32
    if os.name != "nt":
        return None
    if _shell32 is not None:
        return _shell32
    try:
        library = ctypes.WinDLL("shell32", use_last_error=True)
        library.SHQueryRecycleBinW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.POINTER(_ShQueryRbInfo),
        ]
        library.SHQueryRecycleBinW.restype = ctypes.c_long
        library.SHEmptyRecycleBinW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
        ]
        library.SHEmptyRecycleBinW.restype = ctypes.c_long
        _shell32 = library
    except Exception:
        _shell32 = None
    return _shell32


def _co_initialize() -> bool:
    """Kabuk API'leri için COM'i başlatır; başarılıysa eşleşen uninit gerekir."""
    if os.name != "nt":
        return False
    try:
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_long
        # COINIT_APARTMENTTHREADED = 0x2; S_OK (0) ve S_FALSE (1) başarılıdır.
        result = int(ole32.CoInitializeEx(None, 0x2))
        return result in (0, 1)
    except Exception:
        return False


def _co_uninitialize() -> None:
    try:
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        ole32.CoUninitialize()
    except Exception:
        pass


def _format_hresult(value: int) -> str:
    return f"0x{value & 0xFFFFFFFF:08X}"


def _query_recycle_bin() -> tuple[bool, int, int, str | None]:
    """Geri Dönüşüm Kutusu toplam boyutunu (bayt) ve öğe sayısını döndürür.

    Dönüş: (başarılı, boyut, öğe_sayısı, hata_mesajı)
    """
    if os.name != "nt":
        return False, 0, 0, "Geri Dönüşüm Kutusu yalnızca Windows'ta kullanılabilir"
    shell32 = _get_shell32()
    if shell32 is None:
        return False, 0, 0, "Geri Dönüşüm Kutusu API'si kullanılamıyor"

    info = _ShQueryRbInfo()
    info.cbSize = ctypes.sizeof(_ShQueryRbInfo)
    com_initialized = _co_initialize()
    try:
        # pszRootPath = NULL: tüm sürücülerdeki Geri Dönüşüm Kutuları.
        result = int(shell32.SHQueryRecycleBinW(None, ctypes.byref(info)))
    except Exception:
        return False, 0, 0, "Geri Dönüşüm Kutusu sorgulanırken hata oluştu"
    finally:
        if com_initialized:
            _co_uninitialize()

    if result < 0:
        return (
            False,
            0,
            0,
            f"Geri Dönüşüm Kutusu sorgulanamadı (HRESULT {_format_hresult(result)})",
        )
    return True, max(0, int(info.i64Size)), max(0, int(info.i64NumItems)), None


def _empty_recycle_bin() -> tuple[bool, str | None]:
    """Geri Dönüşüm Kutusu'nu onay/progress/ses olmadan boşaltır."""
    if os.name != "nt":
        return False, "Geri Dönüşüm Kutusu yalnızca Windows'ta kullanılabilir"
    shell32 = _get_shell32()
    if shell32 is None:
        return False, "Geri Dönüşüm Kutusu API'si kullanılamıyor"

    com_initialized = _co_initialize()
    try:
        # hwnd = NULL, pszRootPath = NULL: tüm sürücülerdeki Geri Dönüşüm Kutuları.
        result = int(shell32.SHEmptyRecycleBinW(None, None, _SHERB_FLAGS))
    except Exception:
        return False, "Geri Dönüşüm Kutusu boşaltılırken hata oluştu"
    finally:
        if com_initialized:
            _co_uninitialize()

    if result < 0:
        return (
            False,
            f"Geri Dönüşüm Kutusu boşaltılamadı (HRESULT {_format_hresult(result)})",
        )
    return True, None


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------


def _is_reparse_stat(st: os.stat_result) -> bool:
    """stat sonucunun symlink/junction/reparse point olup olmadığını söyler."""
    if stat.S_ISLNK(st.st_mode):
        return True
    attributes = getattr(st, "st_file_attributes", 0)
    return bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _normalize_roots(raw_roots: Iterable[str | os.PathLike[str]]) -> list[str]:
    """Kök yollarını mutlak yola çevirir ve büyük/küçük harf duyarsız tekilleştirir."""
    roots: list[str] = []
    seen: set[str] = set()
    for raw in raw_roots:
        if raw is None:
            continue
        try:
            text = os.fspath(raw)
        except TypeError:
            continue
        if isinstance(text, bytes):
            text = os.fsdecode(text)
        if not text:
            continue
        try:
            path = os.path.abspath(os.path.expandvars(os.path.expanduser(text)))
            key = os.path.normcase(path)
        except (OSError, ValueError):
            continue
        if key in seen:
            continue
        seen.add(key)
        roots.append(path)
    return roots


def _resolve_min_age(category: _CategoryDef, override: float | None) -> float:
    """Kategori için geçerli minimum yaşı (saat) belirler.

    ``override`` verilmişse kategori varsayılanını ezer. Sıfır veya negatif değer
    yaş kontrolünün tamamen kapatıldığı anlamına gelir.
    """
    raw = category.default_min_age_hours if override is None else override
    try:
        age = float(raw)
    except (TypeError, ValueError):
        age = float(category.default_min_age_hours)
    if not math.isfinite(age) or age <= 0.0:
        return 0.0
    return age


def _is_within_allowed_roots(path: str, allowed_real_roots: list[str]) -> bool:
    """Hedefin gerçek yolu izin verilen köklerden birinin altında mı?

    Kökün kendisi geçerli hedef sayılmaz. ``commonpath`` ile kardeş dizinlerdeki
    önek benzerliği (ör. ``C:\\Temp`` ve ``C:\\Temp2``) yanlış eşleşme üretmez.
    """
    try:
        target = os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return False
    for root in allowed_real_roots:
        try:
            if target != root and os.path.commonpath((root, target)) == root:
                return True
        except ValueError:
            # Farklı sürücüler ortak yol üretmez.
            continue
    return False


def _is_admin() -> bool:
    """Sürecin yönetici yetkisiyle çalışıp çalışmadığını döndürür."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _elapsed_ms(started_at: float) -> int:
    return max(0, int(round((time.perf_counter() - started_at) * 1000.0)))


@dataclass
class _Outcome:
    """Bir kategori işleminin sonucu."""

    available: bool = False
    bytes: int = 0
    files: int = 0
    skipped: int = 0
    errors: int = 0
    error: str | None = None


@dataclass
class _ScanContext:
    """Tek bir tarama/temizleme çağrısı boyunca paylaşılan sayaçlar."""

    max_files: int = MAX_FILES
    examined_files: int = 0
    exhausted: bool = False


# ---------------------------------------------------------------------------
# SafeCleaner
# ---------------------------------------------------------------------------


class SafeCleaner:
    """Güvenli tarama ve temizleme işlemlerini yürüten sınıf.

    ``extra_roots`` verilen kategoriler için varsayılan kökleri tamamen değiştirir
    (test edilebilirlik ve izolasyon için). Örneğin::

        cleaner = SafeCleaner(extra_roots={"user_temp": [Path(tmp_dir)]})

    Geri Dönüşüm Kutusu dosya yolu tabanlı olmadığından bu sınıfla override
    edilemez; her zaman Windows kabuk API'si kullanılır.
    """

    def __init__(
        self,
        extra_roots: Mapping[str, Iterable[str | os.PathLike[str]]] | None = None,
    ) -> None:
        self._extra_roots: dict[str, list[str]] = {}
        if extra_roots:
            for category_id, roots in extra_roots.items():
                if category_id not in _CATEGORY_MAP or category_id == "recycle_bin":
                    # Bilinmeyen kimlikler ve özel Geri Dönüşüm Kutusu override edilmez.
                    continue
                if roots is None:
                    raw_roots: list[str | os.PathLike[str]] = []
                elif isinstance(roots, (str, os.PathLike)):
                    raw_roots = [roots]
                else:
                    raw_roots = list(roots)
                # Anahtarın bulunması varsayılan köklerin kullanılmayacağı anlamına gelir.
                self._extra_roots[category_id] = _normalize_roots(raw_roots)
        # Aynı anda birden fazla temizleme çağrısının dosyalara karışmasını engelle.
        self._clean_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Genel API
    # ------------------------------------------------------------------

    def list_categories(self) -> list[dict]:
        """Kategorilerin meta bilgilerini ve anlık kullanılabilirliğini döndürür."""
        result: list[dict] = []
        for category in _CATEGORY_DEFS:
            result.append(
                {
                    "id": category.id,
                    "name": category.name,
                    "description": category.description,
                    "risk": category.risk,
                    "requires_admin": category.requires_admin,
                    "available": self._probe_available(category.id),
                }
            )
        return result

    def scan(
        self,
        category_ids: list[str] | None = None,
        min_age_hours: float | None = None,
    ) -> dict:
        """Kategorileri silme yapmadan tarar ve temizlenebilir boyutu raporlar."""
        started = time.perf_counter()
        selected = self._select_categories(category_ids)
        now = time.time()
        context = _ScanContext()
        admin = _is_admin()

        categories_out: list[dict] = []
        total_bytes = 0
        total_files = 0

        for category in selected:
            min_age = _resolve_min_age(category, min_age_hours)
            outcome = self._run_category(category, min_age, "scan", now, context)
            if not outcome.available:
                outcome.bytes = 0
                outcome.files = 0
            total_bytes += outcome.bytes
            total_files += outcome.files
            categories_out.append(
                {
                    "id": category.id,
                    "name": category.name,
                    "description": category.description,
                    "risk": category.risk,
                    "requires_admin": category.requires_admin,
                    "available": outcome.available,
                    "bytes": outcome.bytes,
                    "files": outcome.files,
                    "skipped": outcome.skipped,
                    "error": outcome.error,
                }
            )

        return {
            "categories": categories_out,
            "total_bytes": total_bytes,
            "total_files": total_files,
            "admin": admin,
            "scanned_at": _iso_now(),
            "duration_ms": _elapsed_ms(started),
        }

    def clean(
        self,
        category_ids: list[str] | None = None,
        min_age_hours: float | None = None,
        dry_run: bool = False,
    ) -> dict:
        """Seçilen kategorilerdeki uygun dosyaları siler.

        ``dry_run=True`` olduğunda hiçbir dosya silinmez; yalnızca silinecek
        dosyaların boyutu/adedi raporlanır. Geri Dönüşüm Kutusu seçiliyse ve
        ``dry_run`` kapalıysa yalnızca ``SHEmptyRecycleBinW`` çağrılır.
        """
        started = time.perf_counter()
        dry = bool(dry_run)
        mode: _Mode = "dry_run" if dry else "clean"

        with self._clean_lock:
            selected = self._select_categories(category_ids)
            now = time.time()
            context = _ScanContext()
            admin = _is_admin()

            per_category: list[dict] = []
            total_bytes = 0
            total_files = 0
            total_skipped = 0
            total_errors = 0

            for category in selected:
                min_age = _resolve_min_age(category, min_age_hours)
                outcome = self._run_category(category, min_age, mode, now, context)
                per_category.append(
                    {
                        "id": category.id,
                        "name": category.name,
                        "bytes": outcome.bytes,
                        "files": outcome.files,
                        "skipped": outcome.skipped,
                        "errors": outcome.errors,
                        "error": outcome.error,
                    }
                )
                total_bytes += outcome.bytes
                total_files += outcome.files
                total_skipped += outcome.skipped
                total_errors += outcome.errors

            return {
                "freed_bytes": total_bytes,
                "deleted_files": total_files,
                "skipped": total_skipped,
                "errors": total_errors,
                "per_category": per_category,
                "dry_run": dry,
                "duration_ms": _elapsed_ms(started),
                "admin": admin,
                "finished_at": _iso_now(),
            }

    # ------------------------------------------------------------------
    # Kategori seçimi ve kök yönetimi
    # ------------------------------------------------------------------

    @staticmethod
    def _select_categories(category_ids: list[str] | None) -> list[_CategoryDef]:
        """Bilinmeyenleri yok sayarak, tekrarsız kategori listesi üretir."""
        if category_ids is None:
            return list(_CATEGORY_DEFS)
        if isinstance(category_ids, str):
            category_ids = [category_ids]
        selected: list[_CategoryDef] = []
        seen: set[str] = set()
        for raw_id in category_ids:
            if not isinstance(raw_id, str) or raw_id in seen:
                continue
            category = _CATEGORY_MAP.get(raw_id)
            if category is None:
                continue
            seen.add(raw_id)
            selected.append(category)
        return selected

    def _roots_for(self, category_id: str) -> list[str]:
        """Kategori için kullanılacak kökleri döndürür (override varsa yalnızca onlar)."""
        if category_id in self._extra_roots:
            return list(self._extra_roots[category_id])
        provider = _ROOT_PROVIDERS.get(category_id)
        if provider is None:
            return []
        try:
            return _normalize_roots(provider())
        except Exception:
            return []

    def _probe_available(self, category_id: str) -> bool:
        """Kategori için en az bir kökün erişilebilir olduğunu hafifçe kontrol eder."""
        if category_id == "recycle_bin":
            ok, _, _, _ = _query_recycle_bin()
            return ok
        for root in self._roots_for(category_id):
            try:
                st = os.lstat(root)
            except OSError:
                continue
            if _is_reparse_stat(st) or not stat.S_ISDIR(st.st_mode):
                continue
            try:
                with os.scandir(root):
                    return True
            except OSError:
                continue
        return False

    def _run_category(
        self,
        category: _CategoryDef,
        min_age_hours: float,
        mode: _Mode,
        now: float,
        context: _ScanContext,
    ) -> _Outcome:
        """Bir kategoriyi işler; beklenmeyen hatalar tüm işlemi düşürmez."""
        try:
            if category.id == "recycle_bin":
                return self._process_recycle_bin(mode)
            return self._process_file_category(
                category, min_age_hours, mode, now, context
            )
        except Exception as exc:  # pragma: no cover - savunma katmanı
            return _Outcome(
                available=False,
                errors=1 if mode == "clean" else 0,
                error=f"Beklenmeyen hata: {type(exc).__name__}",
            )

    # ------------------------------------------------------------------
    # Dosya tabanlı kategoriler
    # ------------------------------------------------------------------

    def _process_file_category(
        self,
        category: _CategoryDef,
        min_age_hours: float,
        mode: _Mode,
        now: float,
        context: _ScanContext,
    ) -> _Outcome:
        roots = self._roots_for(category.id)
        outcome = _Outcome()
        if not roots:
            outcome.error = "Kullanılabilir dizin bulunamadı"
            return outcome

        cutoff = (
            None
            if min_age_hours <= 0.0
            else now - min_age_hours * 3600.0
        )
        rules = _RULES.get(category.id, _DEFAULT_RULES)

        opened_any = False
        denied_any = False
        failed_any = False
        reparse_any = False

        for root in roots:
            status = self._walk_root(root, rules, cutoff, mode, outcome, context)
            if status == "opened":
                opened_any = True
            elif status == "denied":
                denied_any = True
                outcome.skipped += 1
            elif status == "failed":
                failed_any = True
                outcome.skipped += 1
            elif status == "reparse":
                reparse_any = True
                outcome.skipped += 1
            # "missing": kök yoksa sessizce atlanır.
            if context.exhausted:
                break

        if opened_any:
            outcome.available = True
            outcome.error = None
        else:
            outcome.available = False
            outcome.bytes = 0
            outcome.files = 0
            if denied_any:
                outcome.error = "Erişim reddedildi"
            elif failed_any:
                outcome.error = "Kök dizin açılamadı"
            elif reparse_any:
                outcome.error = "Kök dizin yeniden ayrıştırma noktası; güvenlik için izlenmedi"
            else:
                outcome.error = "Kullanılabilir dizin bulunamadı"
            if mode == "clean" and (denied_any or failed_any):
                outcome.errors += 1

        return outcome

    def _walk_root(
        self,
        root: str,
        rules: _Rules,
        cutoff: float | None,
        mode: _Mode,
        outcome: _Outcome,
        context: _ScanContext,
    ) -> str:
        """Kök dizini doğrular ve taramayı başlatır.

        Dönüş: ``opened``, ``denied``, ``failed``, ``reparse`` veya ``missing``.
        """
        try:
            st = os.lstat(root)
        except FileNotFoundError:
            return "missing"
        except PermissionError:
            return "denied"
        except OSError:
            return "failed"

        # Kökün kendisi bir bağlantıysa izlenmez; aksi halde kök dışına çıkılabilir.
        if _is_reparse_stat(st):
            return "reparse"
        if not stat.S_ISDIR(st.st_mode):
            return "missing"

        try:
            # Kök doğrulandıktan sonra gerçek yolu izin verilen tek kök olur.
            root_real = os.path.normcase(os.path.realpath(root))
        except (OSError, ValueError):
            return "failed"

        return self._walk_directory(
            root,
            dir_depth=0,
            is_root=True,
            rules=rules,
            cutoff=cutoff,
            mode=mode,
            allowed_real_roots=[root_real],
            outcome=outcome,
            context=context,
        )

    def _walk_directory(
        self,
        path: str,
        dir_depth: int,
        is_root: bool,
        rules: _Rules,
        cutoff: float | None,
        mode: _Mode,
        allowed_real_roots: list[str],
        outcome: _Outcome,
        context: _ScanContext,
    ) -> str:
        """Bir dizini özyinelemeli tarar; yalnızca güvenli dosyaları işler.

        ``dir_depth`` kök için 0'dır. Dosyalar en fazla ``MAX_DEPTH`` seviye
        derinlikte işlenir; daha derin alt klasörlere inilmez.
        """
        opened = False
        try:
            with os.scandir(path) as entries:
                opened = True
                for entry in entries:
                    if context.exhausted:
                        break
                    try:
                        if entry.is_symlink():
                            outcome.skipped += 1
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        outcome.skipped += 1
                        continue

                    # Junction ve diğer reparse noktaları: ne dosya ne klasör olarak işlenir.
                    if _is_reparse_stat(st):
                        outcome.skipped += 1
                        continue

                    if stat.S_ISDIR(st.st_mode):
                        if not rules.recursive:
                            continue
                        next_depth = dir_depth + 1
                        if next_depth < MAX_DEPTH:
                            self._walk_directory(
                                entry.path,
                                next_depth,
                                False,
                                rules,
                                cutoff,
                                mode,
                                allowed_real_roots,
                                outcome,
                                context,
                            )
                            if context.exhausted:
                                break
                        else:
                            # Derinlik sınırı: daha aşağı inme, atlanmış say.
                            outcome.skipped += 1
                        continue

                    if not stat.S_ISREG(st.st_mode):
                        continue

                    # Toplam dosya sayısı güvenlik sınırı (tüm çağrı genelinde).
                    if context.examined_files >= context.max_files:
                        context.exhausted = True
                        break
                    context.examined_files += 1

                    if rules.extensions is not None:
                        extension = os.path.splitext(entry.name)[1].lower()
                        if extension not in rules.extensions:
                            continue
                    if rules.name_filter is not None and not rules.name_filter(entry.name):
                        continue

                    self._handle_file(
                        entry.path,
                        st,
                        cutoff,
                        mode,
                        allowed_real_roots,
                        outcome,
                    )
        except PermissionError:
            if is_root and not opened:
                return "denied"
            if not is_root:
                # Erişilemeyen alt klasör sessizce atlanır.
                outcome.skipped += 1
        except OSError:
            if is_root and not opened:
                return "failed"
            if not is_root:
                outcome.skipped += 1

        if is_root:
            return "opened" if opened else "failed"
        return "opened"

    def _handle_file(
        self,
        path: str,
        st: os.stat_result,
        cutoff: float | None,
        mode: _Mode,
        allowed_real_roots: list[str],
        outcome: _Outcome,
    ) -> None:
        """Aday dosyayı yaş ve güvenlik kurallarına göre işler/siler."""
        # Yaş kontrolü: mtime kesme değerinden küçükse (daha eskiyse) uygundur.
        if cutoff is not None and st.st_mtime >= cutoff:
            outcome.skipped += 1
            return

        if mode in ("scan", "dry_run"):
            outcome.bytes += int(st.st_size)
            outcome.files += 1
            return

        # --- Gerçek silme yolu ---
        # 1) Silme öncesi hedefin izin verilen kökün altında olduğunu doğrula.
        if not _is_within_allowed_roots(path, allowed_real_roots):
            outcome.skipped += 1
            outcome.errors += 1
            return

        # 2) TOCTOU'a karşı dosyayı silmeden hemen önce taze lstat ile tekrar kontrol et.
        try:
            fresh = os.lstat(path)
        except OSError:
            outcome.skipped += 1
            outcome.errors += 1
            return

        if _is_reparse_stat(fresh) or not stat.S_ISREG(fresh.st_mode):
            outcome.skipped += 1
            return
        if cutoff is not None and fresh.st_mtime >= cutoff:
            outcome.skipped += 1
            return
        if not _is_within_allowed_roots(path, allowed_real_roots):
            outcome.skipped += 1
            outcome.errors += 1
            return

        # 3) Yalnızca dosyayı sil; dizinlere asla dokunma.
        try:
            os.unlink(path)
        except OSError:
            # PermissionError dahil tüm dosya hataları: akış devam eder.
            outcome.skipped += 1
            outcome.errors += 1
            return

        outcome.bytes += int(fresh.st_size)
        outcome.files += 1

    # ------------------------------------------------------------------
    # Geri Dönüşüm Kutusu
    # ------------------------------------------------------------------

    def _process_recycle_bin(self, mode: _Mode) -> _Outcome:
        """Geri Dönüşüm Kutusu'nu sorgular; yalnızca gerçek clean'de boşaltır."""
        ok, size, items, error = _query_recycle_bin()
        if not ok:
            return _Outcome(
                available=False,
                errors=1 if mode == "clean" else 0,
                error=error or "Geri Dönüşüm Kutusu kullanılamıyor",
            )

        outcome = _Outcome(available=True, bytes=size, files=items)
        if mode != "clean":
            # scan ve dry_run: yalnızca mevcut boyut/öğe sayısı raporlanır.
            return outcome

        if size == 0 and items == 0:
            return outcome

        emptied, empty_error = _empty_recycle_bin()
        if not emptied:
            outcome.bytes = 0
            outcome.files = 0
            outcome.errors += 1
            outcome.error = empty_error or "Geri Dönüşüm Kutusu boşaltılamadı"
            return outcome

        # Boşaltma sonrası gerçekten serbest kalan miktarı ölç.
        after_ok, size_after, items_after, _ = _query_recycle_bin()
        if after_ok:
            outcome.bytes = max(0, size - size_after)
            outcome.files = max(0, items - items_after)
        # after sorgusu başarısız olursa API'nin başarılı boşaltma sonucu esas alınır.
        return outcome


__all__ = ["SafeCleaner", "CATEGORIES"]
