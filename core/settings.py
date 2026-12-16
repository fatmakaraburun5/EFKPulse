"""EFKPulse kullanıcı ayarları deposu.

Ayarlar ``data_dir/settings.json`` dosyasında tutulur. Tüm yazma işlemleri
geçici dosya + ``os.replace`` ile atomiktir; disk hatası olsa bile uygulama
bellekteki ayarlarla çalışmaya devam eder (istisna fırlatılmaz).
"""
from __future__ import annotations

import copy
import json
import math
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Varsayılanlar ve sınırlar
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "blush",  # "blush" | "nude" | "sage" | "slate"
    "last_light_theme": "blush",  # "blush" | "nude" | "sage"
    "thresholds": {
        "cpuTemp": 85,
        "gpuTemp": 85,
        "diskTemp": 60,
        "ram": 85,
        "diskFullness": 90,
        "diskBusy": 85,
        "cpuLoad": 90,
    },
    "notifications_enabled": True,
    "window": {"x": None, "y": None, "width": 1440, "height": 900},
    "overlay_enabled": True,   # arka plan / oyun modu overlay widget'ı görünür mü
    "overlay_topmost": True,   # overlay her zaman üstte (Always on Top)
    "overlay_opacity": 80,
    "test_history": [],
    "last_restart_app": "",
}

THEMES: tuple[str, ...] = ("blush", "nude", "sage", "slate")
OVERLAY_OPACITY_RANGE = (20, 90)


def _clamp_opacity(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    low, high = OVERLAY_OPACITY_RANGE
    return int(max(low, min(high, round(value))))
LIGHT_THEMES: tuple[str, ...] = ("blush", "nude", "sage")

# Eşikler için makul aralıklar (alt, üst).
THRESHOLD_RANGES: dict[str, tuple[float, float]] = {
    "cpuTemp": (50, 110),
    "gpuTemp": (50, 110),
    "diskTemp": (30, 100),
    "ram": (40, 99),
    "diskFullness": (40, 99),
    "diskBusy": (30, 100),
    "cpuLoad": (30, 100),
}

# Pencere boyutu sınırları (alt, üst).
WINDOW_SIZE_RANGES: dict[str, tuple[int, int]] = {
    "width": (900, 5000),
    "height": (600, 3500),
}

HISTORY_LIMIT = 10
LAST_RESTART_APP_LIMIT = 200


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------


def _copy(value: Any) -> Any:
    """Derin kopya; beklenmedik durumlarda JSON turuyla güvenli kopya üretir."""
    try:
        return copy.deepcopy(value)
    except Exception:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _is_number(value: Any) -> bool:
    """bool hariç sonlu int/float mı?"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return True


def _clamp_threshold(value: Any, low: float, high: float) -> int | float | None:
    """Eşik değerini aralığa kırpar; geçersiz değerde None döner."""
    if not _is_number(value):
        return None
    clamped = max(low, min(high, value))
    if isinstance(value, int):
        return int(clamped)
    return float(clamped)


def _clamp_window_size(value: Any, low: int, high: int) -> int | None:
    """Pencere genişlik/yüksekliğini tam sayıya çevirip sınırlara kırpar."""
    if not _is_number(value):
        return None
    try:
        number = int(round(float(value)))
    except (ValueError, OverflowError):
        return None
    return max(low, min(high, number))


def _coerce_bool(value: Any) -> bool | None:
    """Yalnızca bool veya 0/1 değerlerini bool'a çevirir."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def _sanitize_history(raw: Any) -> list[dict[str, Any]]:
    """Geçmiş listesini yalnızca sözlük kayıtlarla ve en fazla 10 öğeyle sınırlar."""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            result.append(_copy(item))
            if len(result) >= HISTORY_LIMIT:
                break
    return result


def _sanitize(raw: Any) -> dict[str, Any]:
    """Ham ayar verisini varsayılanlarla derin birleştirir ve doğrular."""
    result: dict[str, Any] = _copy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return result

    theme = raw.get("theme")
    if isinstance(theme, str) and theme in THEMES:
        result["theme"] = theme

    last_light = raw.get("last_light_theme")
    if isinstance(last_light, str) and last_light in LIGHT_THEMES:
        result["last_light_theme"] = last_light

    thresholds_raw = raw.get("thresholds")
    if isinstance(thresholds_raw, dict):
        for key, (low, high) in THRESHOLD_RANGES.items():
            if key not in thresholds_raw:
                continue
            value = _clamp_threshold(thresholds_raw[key], low, high)
            if value is not None:
                result["thresholds"][key] = value

    if "notifications_enabled" in raw:
        enabled = _coerce_bool(raw["notifications_enabled"])
        if enabled is not None:
            result["notifications_enabled"] = enabled

    for key in ("overlay_enabled", "overlay_topmost"):
        if key in raw:
            flag = _coerce_bool(raw[key])
            if flag is not None:
                result[key] = flag

    if "overlay_opacity" in raw:
        opacity = _clamp_opacity(raw["overlay_opacity"])
        if opacity is not None:
            result["overlay_opacity"] = opacity

    window_raw = raw.get("window")
    if isinstance(window_raw, dict):
        for key in ("x", "y"):
            if key not in window_raw:
                continue
            value = window_raw[key]
            if value is None:
                result["window"][key] = None
            elif isinstance(value, int) and not isinstance(value, bool):
                result["window"][key] = int(value)
        for key, (low, high) in WINDOW_SIZE_RANGES.items():
            if key not in window_raw:
                continue
            value = _clamp_window_size(window_raw[key], low, high)
            if value is not None:
                result["window"][key] = value

    last_app = raw.get("last_restart_app")
    if isinstance(last_app, str):
        result["last_restart_app"] = last_app[:LAST_RESTART_APP_LIMIT]

    if "test_history" in raw:
        result["test_history"] = _sanitize_history(raw["test_history"])

    return result


def _iso_now() -> str:
    """Yerel saat dilimini içeren ISO8601 zaman damgası."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# SettingsStore
# ---------------------------------------------------------------------------


class SettingsStore:
    """Ayarları ve test geçmişini yöneten iş parçacığı güvenli depo."""

    def __init__(self, data_dir: Path | str) -> None:
        self._dir = Path(data_dir)
        self._lock = threading.RLock()
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            # Klasör oluşturulamazsa bellekteki varsayılanlarla devam edilir.
            pass
        self._path = self._dir / "settings.json"
        self._history_path = self._dir / "test_history.json"
        self._data: dict[str, Any] = _copy(DEFAULT_SETTINGS)
        self.load()

    # ------------------------------------------------------------------ özellikler
    @property
    def path(self) -> Path:
        """settings.json dosyasının yolu."""
        return self._path

    @property
    def history_path(self) -> Path:
        """test_history.json dosyasının yolu."""
        return self._history_path

    # ------------------------------------------------------------------ okuma
    def _read_json(self, path: Path) -> Any:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return None
        except Exception:
            # Bozuk JSON, izin hatası vb. durumlarda None döner.
            return None

    def load(self) -> dict[str, Any]:
        """Ayarları diskten okur, varsayılanlarla birleştirir ve kopyasını döndürür."""
        with self._lock:
            raw = self._read_json(self._path)
            data = _sanitize(raw)
            # settings.json'da geçmiş yoksa ayrı geçmiş dosyasına bak.
            if not isinstance(raw, dict) or "test_history" not in raw:
                if not data["test_history"]:
                    backup = self._read_json(self._history_path)
                    if isinstance(backup, list):
                        data["test_history"] = _sanitize_history(backup)
            self._data = data
            return _copy(self._data)

    # ------------------------------------------------------------------ yazma
    def _write_json(self, path: Path, payload: Any) -> None:
        """Atomik JSON yazımı: aynı klasörde geçici dosya + os.replace."""
        tmp_path: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_name(
                f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.replace(tmp_path, path)
            tmp_path = None
        except Exception:
            # Disk hatası uygulamayı düşürmez; bellekteki ayar geçerli kalır.
            pass
        finally:
            if tmp_path is not None:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass

    def _save_locked(self) -> None:
        """Kilit altında çağrılır: ayarları ve geçmişi diske yazar."""
        try:
            payload = _copy(self._data)
            payload["test_history"] = _copy(self._data.get("test_history", []))
            self._write_json(self._path, payload)
            self._write_json(self._history_path, _copy(self._data.get("test_history", [])))
        except Exception:
            pass

    # ------------------------------------------------------------------ güncelleme
    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Yalnızca bilinen anahtarları işler, kaydeder ve güncel ayarı döndürür."""
        with self._lock:
            if isinstance(patch, dict):
                try:
                    self._apply_patch_locked(patch)
                except Exception:
                    # Beklenmeyen bir alan hatası diğer geçerli alanları etkilemez.
                    pass
            self._save_locked()
            return _copy(self._data)

    def _apply_patch_locked(self, patch: dict[str, Any]) -> None:
        data = self._data

        # Tema
        theme = patch.get("theme")
        if isinstance(theme, str) and theme in THEMES:
            data["theme"] = theme

        last_light = patch.get("last_light_theme")
        if isinstance(last_light, str) and last_light in LIGHT_THEMES:
            data["last_light_theme"] = last_light

        # Eşikler: yalnızca bilinen anahtarlar, aralığa kırpılarak.
        thresholds = patch.get("thresholds")
        if isinstance(thresholds, dict):
            for key, (low, high) in THRESHOLD_RANGES.items():
                if key not in thresholds:
                    continue
                value = _clamp_threshold(thresholds[key], low, high)
                if value is not None:
                    data["thresholds"][key] = value

        # Bildirimler
        if "notifications_enabled" in patch:
            enabled = _coerce_bool(patch["notifications_enabled"])
            if enabled is not None:
                data["notifications_enabled"] = enabled

        # Arka plan / oyun modu overlay widget'ı
        for key in ("overlay_enabled", "overlay_topmost"):
            if key in patch:
                flag = _coerce_bool(patch[key])
                if flag is not None:
                    data[key] = flag

        # Pencere konumu ve boyutu
        if "overlay_opacity" in patch:
            opacity = _clamp_opacity(patch["overlay_opacity"])
            if opacity is not None:
                data["overlay_opacity"] = opacity

        window = patch.get("window")
        if isinstance(window, dict):
            current = data["window"]
            for key in ("x", "y"):
                if key not in window:
                    continue
                value = window[key]
                if value is None:
                    current[key] = None
                elif isinstance(value, int) and not isinstance(value, bool):
                    current[key] = int(value)
            for key, (low, high) in WINDOW_SIZE_RANGES.items():
                if key not in window:
                    continue
                value = _clamp_window_size(window[key], low, high)
                if value is not None:
                    current[key] = value

        # Son yeniden başlatılan uygulama
        if "last_restart_app" in patch:
            last_app = patch["last_restart_app"]
            if isinstance(last_app, str):
                data["last_restart_app"] = last_app[:LAST_RESTART_APP_LIMIT]

        # Not: test_history yalnızca append_history/reset_history ile değişir;
        # patch içinde gelirse yok sayılır.

    # ------------------------------------------------------------------ geçmiş
    def append_history(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        """Geçmişe yeni kayıt ekler (en başa), en fazla 10 kayıt tutar."""
        with self._lock:
            try:
                record: dict[str, Any] = _copy(entry) if isinstance(entry, dict) else {}
                record["ts"] = _iso_now()
                record["id"] = uuid.uuid4().hex[:12]
                history = [record] + _sanitize_history(self._data.get("test_history", []))
                self._data["test_history"] = history[:HISTORY_LIMIT]
            except Exception:
                # Kayıt eklenemezse mevcut geçmiş korunur.
                pass
            self._save_locked()
            return _copy(self._data.get("test_history", []))

    def reset_history(self) -> list[dict[str, Any]]:
        """Test geçmişini temizler ve diske kaydeder."""
        with self._lock:
            self._data["test_history"] = []
            self._save_locked()
            return []

    def history(self) -> list[dict[str, Any]]:
        """Bellekteki test geçmişinin kopyasını döndürür."""
        with self._lock:
            return _copy(self._data.get("test_history", []))


__all__ = [
    "DEFAULT_SETTINGS",
    "THEMES",
    "LIGHT_THEMES",
    "THRESHOLD_RANGES",
    "HISTORY_LIMIT",
    "SettingsStore",
]
