"""EFKPulse bakım araçları: tarayıcı önbellek dökümü, DNS ve ağ yenileme.

- ``browser_cache_breakdown``: yalnızca ``Cache`` ve ``Code Cache`` klasörlerini
  salt okunur biçimde ölçer; symlink/junction/reparse noktaları izlenmez.
- ``flush_dns``: ``ipconfig /flushdns`` komutunu gizli pencerede çalıştırır.
- ``renew_network``: yönetici yetkisi varsa ``ipconfig /renew`` çalıştırır.

Windows dışındaki sistemlerde hiçbir fonksiyon çökmez.
"""
from __future__ import annotations

import os
import stat
import subprocess
from dataclasses import dataclass
from typing import Any

from .util import is_admin

IS_WINDOWS = os.name == "nt"

# Windows yeniden ayrıştırma noktası özniteliği.
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

# Önbellek gezintisinde izin verilen en fazla klasör derinliği.
MAX_DEPTH = 12

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


# ---------------------------------------------------------------------------
# Ortam yolları
# ---------------------------------------------------------------------------


def _local_appdata() -> str:
    return os.environ.get("LOCALAPPDATA") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "AppData", "Local"
    )


def _roaming_appdata() -> str:
    return os.environ.get("APPDATA") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "AppData", "Roaming"
    )


# ---------------------------------------------------------------------------
# Güvenli boyut hesaplama
# ---------------------------------------------------------------------------


def _is_reparse_stat(st: os.stat_result) -> bool:
    """stat sonucu symlink/junction/reparse point mi?"""
    try:
        if stat.S_ISLNK(st.st_mode):
            return True
        attributes = getattr(st, "st_file_attributes", 0)
        if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            return True
        # Python 3.12+ Windows'ta st_reparse_tag bulunur; 0 ise normal öğedir.
        if getattr(st, "st_reparse_tag", 0):
            return True
    except Exception:
        return True
    return False


def _is_real_dir(path: str) -> bool:
    """Yolun gerçek bir klasör (bağlantı olmayan) olup olmadığını söyler."""
    try:
        st = os.lstat(path)
        if _is_reparse_stat(st):
            return False
        return stat.S_ISDIR(st.st_mode)
    except (OSError, ValueError):
        return False


def _dir_size(path: str, max_depth: int = MAX_DEPTH) -> int:
    """Bir klasörün altındaki düzenli dosyaların toplam baytını hesaplar.

    ``os.scandir`` kullanır; symlink, junction ve diğer reparse noktalarını
    izlemez; izin hatalarını sessizce atlar; ``max_depth`` seviyesinden fazla
    aşağı inmez.
    """
    if not _is_real_dir(path):
        return 0
    total = 0
    stack: list[tuple[str, int]] = [(path, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        # Silinmiş veya erişilemeyen öğe: sessizce atla.
                        continue
                    if _is_reparse_stat(st):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth:
                                stack.append((entry.path, depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            total += int(st.st_size)
                    except OSError:
                        continue
        except (PermissionError, OSError, ValueError):
            # Açılamayan klasör: sessizce atla, kalanlarla devam et.
            continue
    return total


def _safe_subdirs(parent: str) -> list[tuple[str, str]]:
    """Doğrudan alt klasörleri (ad, tam yol) çiftleri olarak döndürür.

    Bağlantılar atlanır; okuma hatası durumunda boş liste döner.
    """
    result: list[tuple[str, str]] = []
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
                result.append((entry.name, entry.path))
    except (PermissionError, OSError, ValueError):
        return []
    result.sort(key=lambda item: item[0].lower())
    return result


def _is_profile_dir_name(name: str) -> bool:
    """Chromium profil klasörü adı ``Default`` veya ``Profile *`` mı?"""
    lower = name.strip().lower()
    return lower == "default" or lower.startswith("profile ")


# ---------------------------------------------------------------------------
# Tarayıcı tanımları (sabit sıra)
# ---------------------------------------------------------------------------

# Sabit sıra: Chrome, Edge, Brave, Firefox, Opera, Opera GX, Vivaldi, Yandex.
_BROWSER_ORDER: tuple[str, ...] = (
    "chrome",
    "edge",
    "brave",
    "firefox",
    "opera",
    "opera_gx",
    "vivaldi",
    "yandex",
)

# Chromium tabanlı tarayıcılar: id -> (görünen ad, LOCALAPPDATA altındaki User Data yolu)
_CHROMIUM_BROWSERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "chrome": ("Google Chrome", ("Google", "Chrome", "User Data")),
    "edge": ("Microsoft Edge", ("Microsoft", "Edge", "User Data")),
    "brave": ("Brave", ("BraveSoftware", "Brave-Browser", "User Data")),
    "vivaldi": ("Vivaldi", ("Vivaldi", "User Data")),
    "yandex": ("Yandex", ("Yandex", "YandexBrowser", "User Data")),
}

# Opera varyantları: id -> (görünen ad, APPDATA altındaki profil klasörü)
_OPERA_BROWSERS: dict[str, tuple[str, str]] = {
    "opera": ("Opera", "Opera Stable"),
    "opera_gx": ("Opera GX", "Opera GX Stable"),
}


@dataclass(frozen=True)
class _BrowserSpec:
    """Tek bir tarayıcı girişinin türü ve kök yolu."""

    browser_id: str
    name: str
    kind: str  # "chromium" | "firefox" | "opera"
    root: str


def _browser_specs() -> list[_BrowserSpec]:
    """Sabit sıradaki tarayıcı tanımlarını ortam değişkenlerine göre üretir."""
    local = _local_appdata()
    roaming = _roaming_appdata()
    specs: list[_BrowserSpec] = []
    for browser_id in _BROWSER_ORDER:
        if browser_id in _CHROMIUM_BROWSERS:
            name, parts = _CHROMIUM_BROWSERS[browser_id]
            specs.append(_BrowserSpec(browser_id, name, "chromium", os.path.join(local, *parts)))
        elif browser_id == "firefox":
            specs.append(
                _BrowserSpec(
                    "firefox",
                    "Mozilla Firefox",
                    "firefox",
                    os.path.join(local, "Mozilla", "Firefox"),
                )
            )
        elif browser_id in _OPERA_BROWSERS:
            name, folder = _OPERA_BROWSERS[browser_id]
            specs.append(
                _BrowserSpec(
                    browser_id,
                    name,
                    "opera",
                    os.path.join(roaming, "Opera Software", folder),
                )
            )
    return specs


def _browser_entry(
    browser_id: str,
    name: str,
    root: str,
    cache_bytes: int,
    code_cache_bytes: int,
    profiles: int,
) -> dict[str, Any]:
    """Dönüş sözleşmesine uygun tarayıcı kaydı üretir."""
    return {
        "id": browser_id,
        "name": name,
        "cacheBytes": int(cache_bytes),
        "codeCacheBytes": int(code_cache_bytes),
        "totalBytes": int(cache_bytes) + int(code_cache_bytes),
        "profiles": int(profiles),
        "path": root,
    }


def _chromium_breakdown(spec: _BrowserSpec) -> dict[str, Any] | None:
    """Chromium tabanlı bir tarayıcının Cache / Code Cache boyutlarını ölçer."""
    if not _is_real_dir(spec.root):
        return None
    cache_total = 0
    code_total = 0
    profile_count = 0
    for name, profile_path in _safe_subdirs(spec.root):
        if not _is_profile_dir_name(name):
            continue
        profile_count += 1
        cache_total += _dir_size(os.path.join(profile_path, "Cache"))
        code_total += _dir_size(os.path.join(profile_path, "Code Cache"))
    return _browser_entry(spec.browser_id, spec.name, spec.root, cache_total, code_total, profile_count)


def _opera_breakdown(spec: _BrowserSpec) -> dict[str, Any] | None:
    """Opera / Opera GX profil klasöründeki Cache ve Code Cache boyutları."""
    if not _is_real_dir(spec.root):
        return None
    cache_total = _dir_size(os.path.join(spec.root, "Cache"))
    code_total = _dir_size(os.path.join(spec.root, "Code Cache"))
    return _browser_entry(spec.browser_id, spec.name, spec.root, cache_total, code_total, 1)


def _firefox_breakdown(spec: _BrowserSpec) -> dict[str, Any] | None:
    """Firefox profillerindeki yalnızca ``cache2`` klasörlerini ölçer."""
    if not _is_real_dir(spec.root):
        return None
    profiles_dir = os.path.join(spec.root, "Profiles")
    cache_total = 0
    profile_count = 0
    for _name, profile_path in _safe_subdirs(profiles_dir):
        profile_count += 1
        cache_total += _dir_size(os.path.join(profile_path, "cache2"))
    # Firefox'ta ayrı bir kod önbelleği klasörü ölçülmez.
    return _browser_entry(spec.browser_id, spec.name, spec.root, cache_total, 0, profile_count)


def browser_cache_breakdown() -> list[dict[str, Any]]:
    """Kurulu tarayıcıların yalnızca önbellek klasörü boyutlarını döndürür.

    Yalnızca kök klasörü mevcut olan tarayıcılar, sabit sırayla listelenir.
    Hiçbiri yoksa boş liste döner.
    """
    result: list[dict[str, Any]] = []
    try:
        specs = _browser_specs()
    except Exception:
        return result
    for spec in specs:
        try:
            if spec.kind == "chromium":
                entry = _chromium_breakdown(spec)
            elif spec.kind == "firefox":
                entry = _firefox_breakdown(spec)
            else:
                entry = _opera_breakdown(spec)
        except Exception:
            # Tek tarayıcıdaki beklenmeyen hata diğerlerini engellemez.
            entry = None
        if entry is not None:
            result.append(entry)
    return result


# ---------------------------------------------------------------------------
# Komut çalıştırma yardımcıları
# ---------------------------------------------------------------------------


def _decode_console(data: bytes) -> str:
    """Konsol çıktısını (Türkçe Windows OEM kod sayfası dahil) metne çevirir."""
    if not data:
        return ""
    for encoding in ("utf-8", "oem", "cp1254", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _system_exe(name: str) -> str:
    """System32 altındaki tam exe yolunu döndürür (yoksa adın kendisini)."""
    system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    candidate = os.path.join(system_root, "System32", name)
    try:
        if os.path.isfile(candidate):
            return candidate
    except OSError:
        pass
    return name


def _run_ipconfig(arguments: list[str], timeout: float) -> tuple[int, str, str, bool]:
    """ipconfig komutunu gizli pencerede çalıştırır.

    Dönüş: (çıkış kodu, stdout, stderr, zaman_aşımı_mı)
    """
    exe = _system_exe("ipconfig.exe")
    cmd = [exe, *arguments]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW if IS_WINDOWS else 0,
            stdin=subprocess.DEVNULL,
        )
        stdout = _decode_console(proc.stdout or b"").strip()
        stderr = _decode_console(proc.stderr or b"").strip()
        return int(proc.returncode), stdout, stderr, False
    except subprocess.TimeoutExpired:
        return 1, "", "", True
    except FileNotFoundError:
        return 1, "", "ipconfig.exe bulunamadı", False
    except PermissionError:
        return 1, "", "ipconfig.exe çalıştırma izni reddedildi", False
    except Exception as exc:
        return 1, "", str(exc), False


def _combine_output(stdout: str, stderr: str) -> str:
    """stdout ve stderr'i tek anlamlı metinde birleştirir."""
    parts = [part for part in (stdout, stderr) if part]
    return "\n".join(parts).strip()


# ---------------------------------------------------------------------------
# Genel API
# ---------------------------------------------------------------------------


def flush_dns() -> dict[str, Any]:
    """Windows DNS çözümleyici önbelleğini temizler."""
    if not IS_WINDOWS:
        return {
            "ok": False,
            "message": "DNS önbelleği yalnızca Windows'ta temizlenebilir.",
            "output": "",
        }
    try:
        code, stdout, stderr, timed_out = _run_ipconfig(["/flushdns"], timeout=15.0)
        output = _combine_output(stdout, stderr)
        if timed_out:
            return {
                "ok": False,
                "message": "DNS önbelleği temizlenirken zaman aşımı oluştu.",
                "output": output,
            }
        if code == 0:
            return {
                "ok": True,
                "message": "DNS önbelleği başarıyla temizlendi.",
                "output": output,
            }
        lowered = output.lower()
        elevation_hint = any(
            token in lowered
            for token in ("yükseltme", "yönetici", "elevation", "requires elevation", "access is denied", "erişim reddedildi")
        )
        if elevation_hint:
            message = (
                "DNS önbelleğini temizlemek için yönetici yetkisi gerekiyor. "
                "EFKPulse'u yönetici olarak yeniden başlatın."
            )
        else:
            message = "DNS önbelleği temizlenemedi. Lütfen tekrar deneyin."
        return {"ok": False, "message": message, "output": output}
    except Exception as exc:  # pragma: no cover - savunma katmanı
        return {
            "ok": False,
            "message": f"DNS önbelleği temizlenirken beklenmeyen hata oluştu: {exc}",
            "output": "",
        }


def renew_network() -> dict[str, Any]:
    """Ağ adaptörünün IP yapılandırmasını yeniler (yönetici yetkisi gerekir)."""
    if not IS_WINDOWS:
        return {
            "ok": False,
            "needsAdmin": False,
            "message": "Ağ adaptörü yenileme yalnızca Windows'ta kullanılabilir.",
            "output": "",
        }
    try:
        admin = is_admin()
    except Exception:
        admin = False
    if not admin:
        # Ağ adaptörüne dokunmadan yetki gereksinimini bildir.
        return {
            "ok": False,
            "needsAdmin": True,
            "message": (
                "Ağ adaptörünü yenilemek için yönetici yetkisi gerekiyor. "
                "EFKPulse'u yönetici olarak yeniden başlatın."
            ),
        }
    try:
        code, stdout, stderr, timed_out = _run_ipconfig(["/renew"], timeout=45.0)
        output = _combine_output(stdout, stderr)
        if timed_out:
            return {
                "ok": False,
                "needsAdmin": False,
                "message": "Ağ adaptörü yenilenirken zaman aşımı oluştu.",
                "output": output,
            }
        if code == 0:
            return {
                "ok": True,
                "needsAdmin": False,
                "message": "Ağ adaptörü başarıyla yenilendi.",
                "output": output,
            }
        return {
            "ok": False,
            "needsAdmin": False,
            "message": "Ağ adaptörü yenilenemedi. Bağlantınızı kontrol edip tekrar deneyin.",
            "output": output,
        }
    except Exception as exc:  # pragma: no cover - savunma katmanı
        return {
            "ok": False,
            "needsAdmin": False,
            "message": f"Ağ adaptörü yenilenirken beklenmeyen hata oluştu: {exc}",
            "output": "",
        }


__all__ = ["browser_cache_breakdown", "flush_dns", "renew_network", "MAX_DEPTH"]
