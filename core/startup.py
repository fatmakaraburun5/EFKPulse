"""Windows başlangıç öğeleri yöneticisi.

Kayıt defteri ``Run`` anahtarları (HKCU, HKLM 64/32-bit) ve kullanıcı/ortak
Başlangıç klasörlerini listeler. Öğeler silinmeden devre dışı bırakılır:
kayıt defteri öğeleri EFKPulse yedek anahtarına taşınır, klasör öğeleri
EFKPulse yedek klasörüne alınır. Böylece her işlem geri alınabilir.
"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from .util import is_admin

log = logging.getLogger("efkpulse.startup")

try:
    import winreg
except ImportError:  # pragma: no cover - Windows dışı
    winreg = None  # type: ignore

_KEY_READ = winreg.KEY_READ if winreg else 0
_KEY_SET = winreg.KEY_SET_VALUE if winreg else 0
_WOW64_64 = getattr(winreg, "KEY_WOW64_64KEY", 0) if winreg else 0

_REG_SOURCES: dict[str, dict[str, Any]] = {
    "hkcu_run": {
        "hive": "HKCU",
        "path": r"Software\Microsoft\Windows\CurrentVersion\Run",
        "label": "Kullanıcı Kayıt Defteri (HKCU)",
        "short": "HKCU Run",
        "requires_admin": False,
    },
    "hklm_run": {
        "hive": "HKLM",
        "path": r"Software\Microsoft\Windows\CurrentVersion\Run",
        "label": "Sistem Kayıt Defteri (HKLM 64-bit)",
        "short": "HKLM Run",
        "requires_admin": True,
    },
    "hklm_run32": {
        "hive": "HKLM",
        "path": r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
        "label": "Sistem Kayıt Defteri (HKLM 32-bit)",
        "short": "HKLM Run (32-bit)",
        "requires_admin": True,
    },
}

_BACKUP_REG_BASE = r"Software\EFKPulse\DisabledStartup\Registry"

_PROTECTED_NAMES = {"securityhealth", "windowsdefender", "windows security notification icon"}

_HIGH_IMPACT = (
    "steam", "discord", "spotify", "teams", "onedrive", "edge", "chrome", "brave", "opera", "epic",
    "battle.net", "skype", "zoom", "anydesk", "teamviewer", "adobe", "creative cloud", "dropbox",
    "docker", "vpn", "droidcam", "wallpaper", "xbox", "game", "utorrent", "qbit",
)
_MEDIUM_IMPACT = (
    "update", "helper", "tray", "launcher", "assistant", "driver", "audio", "rgb", "armoury", "aura",
    "icue", "razer", "logitech", "nvidia", "amd", "intel", "realtek", "security", "defender", "msi",
    "control center", "quick", "sync", "backup", "cloud", "messenger", "whatsapp", "telegram",
)


def _impact(name: str, command: str) -> tuple[str, str]:
    text = f"{name} {command}".lower()
    if any(token in text for token in _HIGH_IMPACT):
        return "high", "Yüksek"
    if any(token in text for token in _MEDIUM_IMPACT):
        return "medium", "Orta"
    return "low", "Düşük"


def _encode(value: str) -> str:
    return quote(value, safe="")


def _decode(value: str) -> str:
    return unquote(value)


def _startup_folder(scope: str) -> Path:
    if scope == "common":
        base = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _disabled_folder() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return base / "EFKPulse" / "DisabledStartup" / "Folder"


def _open_hive(hive_name: str, access: int, view: int = _WOW64_64):
    hive = winreg.HKEY_CURRENT_USER if hive_name == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    return winreg.OpenKey(hive, "", 0, access | view)


class StartupManager:
    def __init__(self) -> None:
        self._backup_dir = _disabled_folder()

    # --------------------------------------------------------------- listeleme
    def _reg_items(self, admin: bool) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if winreg is None:
            return items
        for source, info in _REG_SOURCES.items():
            editable_by_perm = admin or not info["requires_admin"]
            # Etkin öğeler
            try:
                with _open_hive(info["hive"], _KEY_READ) as hive_key:
                    with winreg.OpenKey(hive_key, info["path"], 0, _KEY_READ) as key:
                        index = 0
                        while True:
                            try:
                                name, data, reg_type = winreg.EnumValue(key, index)
                            except OSError:
                                break
                            index += 1
                            if not name:
                                continue
                            impact, impact_label = _impact(name, str(data))
                            protected = name.strip().lower() in _PROTECTED_NAMES
                            items.append(
                                {
                                    "id": f"reg|{source}|{_encode(name)}",
                                    "name": name,
                                    "command": str(data),
                                    "source": info["label"],
                                    "sourceShort": info["short"],
                                    "location": f"{info['hive']}\\{info['path']}",
                                    "enabled": True,
                                    "editable": editable_by_perm and not protected,
                                    "protected": protected,
                                    "requiresAdmin": bool(info["requires_admin"]),
                                    "kind": "registry",
                                    "impact": impact,
                                    "impactLabel": impact_label,
                                    "note": "Windows güvenlik bileşeni" if protected else None,
                                }
                            )
            except FileNotFoundError:
                pass
            except PermissionError:
                log.debug("Başlangıç kayıt anahtarına erişilemedi: %s", source)
            except OSError as exc:
                log.debug("Başlangıç kayıt anahtarı okunamadı (%s): %s", source, exc)

            # EFKPulse tarafından devre dışı bırakılan öğeler
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{_BACKUP_REG_BASE}\\{source}", 0, _KEY_READ) as bkey:
                    names: list[tuple[str, Any, int]] = []
                    index = 0
                    while True:
                        try:
                            value_name, data, reg_type = winreg.EnumValue(bkey, index)
                        except OSError:
                            break
                        index += 1
                        if not value_name.startswith("@type|"):
                            names.append((value_name, data, reg_type))
                    for value_name, data, _reg_type in names:
                        try:
                            type_value, _ = winreg.QueryValueEx(bkey, f"@type|{value_name}")
                            original_type = int(type_value)
                        except OSError:
                            original_type = winreg.REG_SZ
                        original_name = _decode(value_name)
                        command = str(data)
                        impact, impact_label = _impact(original_name, command)
                        items.append(
                            {
                                "id": f"reg-off|{source}|{value_name}",
                                "name": original_name,
                                "command": command,
                                "source": info["label"],
                                "sourceShort": info["short"],
                                "location": f"{info['hive']}\\{info['path']}",
                                "enabled": False,
                                "editable": editable_by_perm,
                                "protected": False,
                                "requiresAdmin": bool(info["requires_admin"]),
                                "kind": "registry",
                                "impact": impact,
                                "impactLabel": impact_label,
                                "note": "EFKPulse tarafından devre dışı bırakıldı",
                                "regType": original_type,
                            }
                        )
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return items

    def _folder_items(self, admin: bool) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        scopes = {
            "user": ("Kullanıcı Başlangıç Klasörü", False),
            "common": ("Ortak Başlangıç Klasörü", True),
        }
        for scope, (label, requires_admin) in scopes.items():
            folder = _startup_folder(scope)
            if folder.is_dir():
                try:
                    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                        try:
                            if not entry.is_file() or entry.name.lower() == "desktop.ini":
                                continue
                        except OSError:
                            continue
                        impact, impact_label = _impact(entry.stem, str(entry))
                        items.append(
                            {
                                "id": f"folder|{scope}|{_encode(entry.name)}",
                                "name": entry.stem,
                                "command": str(entry),
                                "source": label,
                                "sourceShort": "Başlangıç Klasörü",
                                "location": str(folder),
                                "enabled": True,
                                "editable": (admin or not requires_admin),
                                "protected": False,
                                "requiresAdmin": requires_admin,
                                "kind": "folder",
                                "impact": impact,
                                "impactLabel": impact_label,
                                "note": None,
                            }
                        )
                except OSError as exc:
                    log.debug("Başlangıç klasörü okunamadı (%s): %s", scope, exc)

        # Devre dışı klasör öğeleri
        folder = self._backup_dir
        if folder.is_dir():
            try:
                for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                    try:
                        if not entry.is_file():
                            continue
                    except OSError:
                        continue
                    raw = entry.name
                    if raw.startswith("user__"):
                        scope, encoded = "user", raw[len("user__"):]
                    elif raw.startswith("common__"):
                        scope, encoded = "common", raw[len("common__"):]
                    else:
                        continue
                    label, requires_admin = scopes[scope]
                    filename = _decode(encoded)
                    original = _startup_folder(scope) / filename
                    impact, impact_label = _impact(Path(filename).stem, str(original))
                    items.append(
                        {
                            "id": f"folder-off|{scope}|{encoded}",
                            "name": Path(filename).stem,
                            "command": str(original),
                            "source": label,
                            "sourceShort": "Başlangıç Klasörü",
                            "location": str(_startup_folder(scope)),
                            "enabled": False,
                            "editable": (admin or not requires_admin),
                            "protected": False,
                            "requiresAdmin": requires_admin,
                            "kind": "folder",
                            "impact": impact,
                            "impactLabel": impact_label,
                            "note": "EFKPulse tarafından devre dışı bırakıldı",
                        }
                    )
            except OSError as exc:
                log.debug("EFKPulse yedek klasörü okunamadı: %s", exc)
        return items

    def list_items(self) -> dict[str, Any]:
        admin = is_admin()
        items = self._reg_items(admin) + self._folder_items(admin)
        items.sort(key=lambda it: (not it["enabled"], -{"high": 3, "medium": 2, "low": 1}.get(it["impact"], 0), it["name"].lower()))
        return {
            "items": items,
            "admin": admin,
            "counts": {
                "total": len(items),
                "enabled": sum(1 for it in items if it["enabled"]),
                "disabled": sum(1 for it in items if not it["enabled"]),
                "editable": sum(1 for it in items if it["editable"]),
            },
        }

    # --------------------------------------------------------------- değiştirme
    def _disable_registry(self, source: str, encoded: str) -> dict[str, Any]:
        info = _REG_SOURCES[source]
        admin = is_admin()
        if info["requires_admin"] and not admin:
            return {"ok": False, "error": "Sistem başlangıç öğelerini değiştirmek için EFKPulse'u yönetici olarak çalıştırın."}
        name = _decode(encoded)
        if name.strip().lower() in _PROTECTED_NAMES:
            return {"ok": False, "error": "Bu öğe Windows güvenlik bileşenine ait; devre dışı bırakılamaz."}
        try:
            with _open_hive(info["hive"], _KEY_READ | _KEY_SET) as hive_key:
                with winreg.OpenKey(hive_key, info["path"], 0, _KEY_READ | _KEY_SET) as key:
                    data, reg_type = winreg.QueryValueEx(key, name)
            # Yedeğe taşı, sonra etkin değeri sil.
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, f"{_BACKUP_REG_BASE}\\{source}", 0, _KEY_SET) as bkey:
                winreg.SetValueEx(bkey, encoded, 0, reg_type if reg_type in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else winreg.REG_SZ, str(data))
                winreg.SetValueEx(bkey, f"@type|{encoded}", 0, winreg.REG_DWORD, int(reg_type))
            with _open_hive(info["hive"], _KEY_READ | _KEY_SET) as hive_key:
                with winreg.OpenKey(hive_key, info["path"], 0, _KEY_READ | _KEY_SET) as key:
                    winreg.DeleteValue(key, name)
            return {"ok": True, "message": f"'{name}' başlangıçtan devre dışı bırakıldı."}
        except FileNotFoundError:
            return {"ok": False, "error": "Öğe bulunamadı; liste yenilenmiş olabilir."}
        except PermissionError:
            return {"ok": False, "error": "Erişim reddedildi. Yönetici yetkisi gerekiyor."}
        except OSError as exc:
            return {"ok": False, "error": f"Kayıt defteri işlemi başarısız: {exc}"}

    def _enable_registry(self, source: str, encoded: str) -> dict[str, Any]:
        info = _REG_SOURCES[source]
        if info["requires_admin"] and not is_admin():
            return {"ok": False, "error": "Sistem başlangıç öğelerini değiştirmek için EFKPulse'u yönetici olarak çalıştırın."}
        name = _decode(encoded)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{_BACKUP_REG_BASE}\\{source}", 0, _KEY_READ | _KEY_SET) as bkey:
                data, _ = winreg.QueryValueEx(bkey, encoded)
                try:
                    type_value, _ = winreg.QueryValueEx(bkey, f"@type|{encoded}")
                    reg_type = int(type_value)
                except OSError:
                    reg_type = winreg.REG_SZ
                if reg_type not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    reg_type = winreg.REG_SZ
                with _open_hive(info["hive"], _KEY_SET) as hive_key:
                    with winreg.CreateKeyEx(hive_key, info["path"], 0, _KEY_SET) as key:
                        winreg.SetValueEx(key, name, 0, reg_type, str(data))
                winreg.DeleteValue(bkey, encoded)
                try:
                    winreg.DeleteValue(bkey, f"@type|{encoded}")
                except OSError:
                    pass
            return {"ok": True, "message": f"'{name}' başlangıçta yeniden etkinleştirildi."}
        except FileNotFoundError:
            return {"ok": False, "error": "Yedek kayıt bulunamadı; öğe zaten etkin olabilir."}
        except PermissionError:
            return {"ok": False, "error": "Erişim reddedildi. Yönetici yetkisi gerekiyor."}
        except OSError as exc:
            return {"ok": False, "error": f"Kayıt defteri işlemi başarısız: {exc}"}

    def _disable_folder(self, scope: str, encoded: str) -> dict[str, Any]:
        if scope == "common" and not is_admin():
            return {"ok": False, "error": "Ortak başlangıç klasörünü değiştirmek için yönetici yetkisi gerekiyor."}
        source = _startup_folder(scope)
        filename = _decode(encoded)
        src = source / filename
        if not src.is_file():
            return {"ok": False, "error": "Başlangıç öğesi bulunamadı; liste yenilenmiş olabilir."}
        try:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
            dst = self._backup_dir / f"{scope}__{_encode(filename)}"
            if dst.exists():
                return {"ok": False, "error": "Bu öğenin devre dışı kopyası zaten mevcut."}
            shutil.move(str(src), str(dst))
            return {"ok": True, "message": f"'{Path(filename).stem}' başlangıçtan devre dışı bırakıldı."}
        except PermissionError:
            return {"ok": False, "error": "Erişim reddedildi. Yönetici yetkisi gerekiyor."}
        except OSError as exc:
            return {"ok": False, "error": f"Dosya taşınamadı: {exc}"}

    def _enable_folder(self, scope: str, encoded: str) -> dict[str, Any]:
        if scope == "common" and not is_admin():
            return {"ok": False, "error": "Ortak başlangıç klasörünü değiştirmek için yönetici yetkisi gerekiyor."}
        filename = _decode(encoded)
        src = self._backup_dir / f"{scope}__{encoded}"
        if not src.is_file():
            return {"ok": False, "error": "Yedek başlangıç öğesi bulunamadı."}
        dest_dir = _startup_folder(scope)
        dst = dest_dir / filename
        if dst.exists():
            return {"ok": False, "error": "Başlangıç klasöründe aynı adlı bir öğe zaten var."}
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            return {"ok": True, "message": f"'{Path(filename).stem}' başlangıçta yeniden etkinleştirildi."}
        except PermissionError:
            return {"ok": False, "error": "Erişim reddedildi. Yönetici yetkisi gerekiyor."}
        except OSError as exc:
            return {"ok": False, "error": f"Dosya taşınamadı: {exc}"}

    def toggle(self, item_id: str, enable: bool) -> dict[str, Any]:
        """``enable=True`` devre dışı bir öğeyi etkinleştirir; ``enable=False`` etkin öğeyi devre dışı bırakır."""
        if winreg is None:
            return {"ok": False, "error": "Başlangıç yönetimi yalnızca Windows'ta kullanılabilir."}
        try:
            parts = str(item_id).split("|")
            prefix = parts[0]
            if len(parts) != 3:
                return {"ok": False, "error": "Geçersiz başlangıç öğesi kimliği."}
            kind, scope, encoded = prefix, parts[1], parts[2]
            if kind == "reg":
                if scope not in _REG_SOURCES:
                    return {"ok": False, "error": "Geçersiz kayıt defteri kaynağı."}
                if enable:
                    return {"ok": True, "message": "Öğe zaten etkin."}
                return self._disable_registry(scope, encoded)
            if kind == "reg-off":
                if scope not in _REG_SOURCES:
                    return {"ok": False, "error": "Geçersiz kayıt defteri kaynağı."}
                if not enable:
                    return {"ok": True, "message": "Öğe zaten devre dışı."}
                return self._enable_registry(scope, encoded)
            if kind == "folder":
                if scope not in ("user", "common"):
                    return {"ok": False, "error": "Geçersiz başlangıç klasörü."}
                if enable:
                    return {"ok": True, "message": "Öğe zaten etkin."}
                return self._disable_folder(scope, encoded)
            if kind == "folder-off":
                if scope not in ("user", "common"):
                    return {"ok": False, "error": "Geçersiz başlangıç klasörü."}
                if not enable:
                    return {"ok": True, "message": "Öğe zaten devre dışı."}
                return self._enable_folder(scope, encoded)
            return {"ok": False, "error": "Bilinmeyen başlangıç öğesi türü."}
        except Exception as exc:
            log.exception("Başlangıç öğesi değiştirilemedi: %s", exc)
            return {"ok": False, "error": f"İşlem başarısız: {exc}"}
