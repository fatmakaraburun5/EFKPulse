"""EFKPulse akıllı öneri motoru.

Sistem anlık görüntüsü, süreç grupları ve temizlik taramasını yorumlayarak en
fazla 5 adet öncelikli, eyleme dönüştürülebilir Türkçe öneri üretir.
Öneriler yalnızca ``safety == "safe"`` süreç grupları için sonlandırma aksiyonu
içerir; korumalı veya dikkat gerektiren gruplara asla dokunmaz.
"""
from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .settings import DEFAULT_SETTINGS

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

SEVERITY_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2, "info": 3}

# Varsayılan eşikler (settings modülündeki varsayılanlarla aynı).
_DEFAULT_THRESHOLDS: dict[str, float] = {
    key: float(value) for key, value in DEFAULT_SETTINGS["thresholds"].items()
}

# Önbellek/geçici temizlik önerisine dahil edilebilecek güvenli kategoriler.
SAFE_CLEAN_IDS: tuple[str, ...] = (
    "user_temp",
    "windows_temp",
    "prefetch",
    "browser_cache",
    "gpu_shader_cache",
    "thumbnail_cache",
    "crash_dumps",
    "windows_logs",
    "update_cache",
    "app_caches",
)

MIB = 1024 * 1024
GIB = 1024 * 1024 * 1024

IDLE_MIN_MS = 10 * 60 * 1000  # 10 dakika
IDLE_RAM_MIN_BYTES = 250 * MIB
CACHE_CLEAN_MIN_BYTES = 250 * MIB
RECYCLE_MIN_BYTES = 100 * MIB
DISK_FREE_MIN_BYTES = 10 * GIB
MAX_RECOMMENDATIONS = 5

# Öneri kimliklerinde kullanılacak güvenli karakterler dışındakiler tiresi çevrilir.
_SLUG_RE = re.compile(r"[^0-9a-zçğıöşü]+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ---------------------------------------------------------------------------


def _to_float(value: Any, default: float = 0.0) -> float:
    """Değeri sonlu float'a çevirir; olmuyorsa varsayılanı döndürür."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _to_int(value: Any, default: int = 0) -> int:
    """Değeri tam sayıya çevirir; olmuyorsa varsayılanı döndürür."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _slug(text: Any, max_len: int = 48) -> str:
    """Kimliklerde kullanılmak üzere metni sadeleştirir."""
    try:
        cleaned = _SLUG_RE.sub("-", str(text).strip().lower()).strip("-")
        while "--" in cleaned:
            cleaned = cleaned.replace("--", "-")
        return cleaned[:max_len] or "item"
    except Exception:
        return "item"


def _format_bytes(num: Any) -> str:
    """Bayt değerini '1,4 GB', '420 MB', '12 GB' biçiminde formatlar."""
    value = _to_float(num, 0.0)
    if value < 0:
        value = 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while value >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return f"{int(round(value))} B"
    if value >= 10.0:
        return f"{int(round(value))} {units[index]}"
    text = f"{value:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text.replace('.', ',')} {units[index]}"


def _format_duration(elapsed_ms: Any) -> str:
    """Milisaniyeyi '28 dk', '2 sa', '2 sa 15 dk' biçiminde formatlar."""
    ms = max(0.0, _to_float(elapsed_ms, 0.0))
    minutes = int(ms // 60000.0)
    if minutes < 60:
        return f"{minutes} dk"
    hours, remainder = divmod(minutes, 60)
    if remainder == 0:
        return f"{hours} sa"
    return f"{hours} sa {remainder} dk"


def _format_threshold(value: Any) -> str:
    """Eşik değerini gereksiz ondalık olmadan metne çevirir (85, 72,5)."""
    number = _to_float(value, 0.0)
    if number.is_integer():
        return str(int(number))
    return f"{number:.1f}".replace(".", ",")


def _severity_rank(severity: Any) -> int:
    return SEVERITY_ORDER.get(str(severity), len(SEVERITY_ORDER))


# ---------------------------------------------------------------------------
# Süreç grubu yardımcıları
# ---------------------------------------------------------------------------


def _safe_group_pids(group: dict[str, Any]) -> list[int]:
    """Gruptaki geçerli, tekrarsız pid listesini döndürür."""
    raw = group.get("pids")
    if not isinstance(raw, (list, tuple)):
        return []
    result: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            continue
        try:
            pid = int(item)
        except (TypeError, ValueError, OverflowError):
            continue
        if pid > 0 and pid not in result:
            result.append(pid)
    return result


def _group_key(group: dict[str, Any], pids: list[int]) -> str:
    """Bir süreç grubunu tekilleştirmek için kararlı anahtar üretir."""
    key = group.get("key")
    if isinstance(key, str) and key.strip():
        return key.strip()
    name = str(group.get("processName") or group.get("name") or "process").strip() or "process"
    leader = _to_int(group.get("leaderPid"), 0)
    if leader <= 0 and pids:
        leader = pids[0]
    return f"{name}:{leader}"


def _display_name(group: dict[str, Any]) -> str:
    """Grup için kullanıcıya gösterilecek adı döndürür."""
    name = str(group.get("name") or group.get("processName") or "").strip()
    return name or "Uygulama"


def _kill_action(group: dict[str, Any], pids: list[int]) -> dict[str, Any]:
    """Sonlandırma aksiyonu sözlüğünü üretir."""
    leader = _to_int(group.get("leaderPid"), 0)
    if leader <= 0:
        leader = pids[0] if pids else 0
    process_name = str(group.get("processName") or group.get("name") or "").strip()
    return {
        "kind": "kill",
        "pids": list(pids),
        "pid": leader,
        "name": process_name,
        "force": False,
        "label": _display_name(group),
        "memoryBytes": max(0, _to_int(group.get("memoryBytes"), 0)),
    }


# ---------------------------------------------------------------------------
# Dahili bağlam
# ---------------------------------------------------------------------------


@dataclass
class _Context:
    """Tek bir ``build`` çağrısı boyunca paylaşılan hesaplanmış veriler."""

    snapshot: dict[str, Any]
    scan: dict[str, Any]
    thresholds: dict[str, float]
    # (grup, pid listesi, grup anahtarı, cpu yüzdesi)
    safe_groups: list[tuple[dict[str, Any], list[int], str, float]] = field(default_factory=list)
    now_ms: float = 0.0
    used: set[str] = field(default_factory=set)

    def threshold(self, key: str) -> float:
        return self.thresholds.get(key, _DEFAULT_THRESHOLDS.get(key, 0.0))


# ---------------------------------------------------------------------------
# RecommendationEngine
# ---------------------------------------------------------------------------


class RecommendationEngine:
    """Sistem durumuna göre öncelikli öneriler üreten motor."""

    def __init__(
        self,
        cleaner: Any,
        settings_store: Any = None,
        startup_manager: Any = None,
        cache_ttl: float = 10.0,
    ) -> None:
        self.cleaner = cleaner
        self.settings_store = settings_store
        self.startup_manager = startup_manager
        ttl = _to_float(cache_ttl, 10.0)
        self.cache_ttl = max(0.0, ttl)
        self._lock = threading.RLock()
        self._scan_cache: dict[str, Any] | None = None
        self._scan_cache_time = 0.0

    # ------------------------------------------------------------------ ayarlar
    def _thresholds(self) -> dict[str, float]:
        """Ayarlardaki eşikleri varsayılanlarla birleştirerek döndürür."""
        result = dict(_DEFAULT_THRESHOLDS)
        if self.settings_store is None:
            return result
        try:
            loaded = self.settings_store.load()
            raw = loaded.get("thresholds") if isinstance(loaded, dict) else None
            if isinstance(raw, dict):
                for key in result:
                    if key not in raw:
                        continue
                    value = raw[key]
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        continue
                    if not math.isfinite(float(value)):
                        continue
                    result[key] = float(value)
        except Exception:
            # Ayar deposu okunamazsa varsayılan eşiklerle devam et.
            pass
        return result

    # ------------------------------------------------------------------ tarama önbelleği
    def _get_scan(self, scan: dict[str, Any] | None, force: bool) -> dict[str, Any]:
        """Temizlik taramasını TTL boyunca önbellekten veya temizleyiciden alır."""
        if scan is not None:
            return scan if isinstance(scan, dict) else {}
        with self._lock:
            if force:
                self._scan_cache = None
            cached = self._scan_cache
            if cached is not None and (time.monotonic() - self._scan_cache_time) < self.cache_ttl:
                return cached
        fresh: dict[str, Any]
        try:
            result = self.cleaner.scan(None)
            fresh = dict(result) if isinstance(result, dict) else {"categories": []}
        except Exception:
            # Tarama başarısız olsa bile diğer öneriler üretilmeye devam eder.
            fresh = {"categories": []}
        if not isinstance(fresh.get("categories"), list):
            fresh["categories"] = []
        with self._lock:
            self._scan_cache = fresh
            self._scan_cache_time = time.monotonic()
        return fresh

    def invalidate(self) -> None:
        """Önbellekteki tarama sonucunu geçersiz kılar (ör. temizlikten sonra)."""
        try:
            with self._lock:
                self._scan_cache = None
                self._scan_cache_time = 0.0
        except Exception:
            pass

    @staticmethod
    def _categories(scan: dict[str, Any]) -> list[dict[str, Any]]:
        raw = scan.get("categories") if isinstance(scan, dict) else None
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, dict)]

    def _cleanable_categories(self, scan: dict[str, Any]) -> list[tuple[str, int]]:
        """Güvenli ve mevcut önbellek/geçici kategorilerini (id, bayt) olarak döndürür."""
        by_id: dict[str, dict[str, Any]] = {}
        for category in self._categories(scan):
            category_id = category.get("id")
            if isinstance(category_id, str) and category_id not in by_id:
                by_id[category_id] = category
        result: list[tuple[str, int]] = []
        for category_id in SAFE_CLEAN_IDS:
            category = by_id.get(category_id)
            if category is None or not bool(category.get("available")):
                continue
            size = max(0, _to_int(category.get("bytes"), 0))
            if size > 0:
                result.append((category_id, size))
        return result

    # ------------------------------------------------------------------ grup seçimi
    @staticmethod
    def _available_groups(ctx: _Context) -> list[tuple[dict[str, Any], list[int], str, float]]:
        """Henüz önerilmemiş safe grupları döndürür."""
        return [item for item in ctx.safe_groups if item[2] not in ctx.used]

    def _highest_cpu_group(
        self, ctx: _Context, min_cpu: float = 0.0, require_positive: bool = False
    ) -> tuple[dict[str, Any], list[int], str, float] | None:
        candidates = [
            item
            for item in self._available_groups(ctx)
            if item[3] >= min_cpu and (not require_positive or item[3] > 0.0)
        ]
        if not candidates:
            return None
        # sorted kararlıdır: eşitlikte önce gelen grup korunur.
        candidates.sort(key=lambda item: item[3], reverse=True)
        return candidates[0]

    def _heaviest_memory_group(
        self, ctx: _Context
    ) -> tuple[dict[str, Any], list[int], str, float] | None:
        candidates = [
            item
            for item in self._available_groups(ctx)
            if _to_int(item[0].get("memoryBytes"), 0) > 0
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: _to_int(item[0].get("memoryBytes"), 0), reverse=True)
        return candidates[0]

    # ------------------------------------------------------------------ 1) Termal
    def _thermal_threshold(self, ctx: _Context, label: str) -> float:
        lower = label.lower()
        if "gpu" in lower:
            key = "gpuTemp"
        elif "disk" in lower:
            key = "diskTemp"
        elif "cpu" in lower:
            key = "cpuTemp"
        else:
            # Sıcaklık türü bilinmiyorsa işlemci eşiği esas alınır.
            key = "cpuTemp"
        return ctx.threshold(key)

    def _thermal_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        thermal = ctx.snapshot.get("thermal")
        if not isinstance(thermal, list):
            return []
        hottest: dict[str, Any] | None = None
        hottest_value = 0.0
        for item in thermal:
            if not isinstance(item, dict):
                continue
            value = _to_float(item.get("value"), 0.0)
            if value <= 0.0:
                continue
            if hottest is None or value > hottest_value:
                hottest, hottest_value = item, value
        if hottest is None:
            return []

        label = str(hottest.get("label") or "Sensör").strip() or "Sensör"
        threshold = self._thermal_threshold(ctx, label)
        if hottest_value <= threshold:
            return []

        # Eşiği aşan sıcaklık her zaman yüksek önemdedir.
        severity = "high"
        title = f"{label}: {hottest_value:.0f} °C (eşik {_format_threshold(threshold)} °C)"
        target = self._highest_cpu_group(ctx, require_positive=True)
        if target is not None:
            group, pids, key, _cpu = target
            ctx.used.add(key)
            name = _display_name(group)
            description = (
                f"{label} sıcaklığı {_format_threshold(threshold)} °C eşiğini aştı. "
                f"Sıcaklığı düşürmek için en çok CPU kullanan '{name}' uygulamasını "
                "kapatabilirsiniz. Kaydedilmemiş veriler kaybolabilir."
            )
            return [
                {
                    "id": f"thermal-{_slug(label)}",
                    "severity": severity,
                    "icon": "thermometer",
                    "title": title,
                    "description": description,
                    "actionLabel": "Görevi Sonlandır",
                    "action": _kill_action(group, pids),
                }
            ]
        return [
            {
                "id": f"thermal-{_slug(label)}",
                "severity": severity,
                "icon": "thermometer",
                "title": title,
                "description": (
                    f"{label} sıcaklığı {_format_threshold(threshold)} °C eşiğini aştı. "
                    "Kapatılabilecek uygun bir uygulama bulunamadı; sistemin soğuması için "
                    "performans sekmesinden yükü inceleyin."
                ),
                "actionLabel": "Performansı Aç",
                "action": {"kind": "navigate", "page": "performance"},
            }
        ]

    # ------------------------------------------------------------------ 2) Boşta ağır uygulamalar
    def _idle_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        candidates: list[tuple[int, float, dict[str, Any], list[int], str]] = []
        for group, pids, key, _cpu in self._available_groups(ctx):
            last_active = group.get("lastActiveAt")
            if isinstance(last_active, bool) or not isinstance(last_active, (int, float)):
                continue
            last_ms = _to_float(last_active, -1.0)
            if last_ms <= 0.0:
                continue
            idle_ms = ctx.now_ms - last_ms
            if idle_ms < IDLE_MIN_MS:
                continue
            memory_bytes = max(0, _to_int(group.get("memoryBytes"), 0))
            if memory_bytes < IDLE_RAM_MIN_BYTES:
                continue
            candidates.append((memory_bytes, idle_ms, group, pids, key))
        # En çok bellek tüketen boşta uygulama önce gelir.
        candidates.sort(key=lambda item: (-item[0], -item[1]))

        recommendations: list[dict[str, Any]] = []
        for memory_bytes, idle_ms, group, pids, key in candidates:
            ctx.used.add(key)
            name = _display_name(group)
            duration = _format_duration(idle_ms)
            memory_text = _format_bytes(memory_bytes)
            if memory_bytes >= GIB:
                severity = "high"
            elif memory_bytes >= 500 * MIB:
                severity = "medium"
            else:
                severity = "low"
            recommendations.append(
                {
                    "id": f"idle-{_slug(key)}",
                    "severity": severity,
                    "icon": "power",
                    "title": f"{name} {duration}'dır aktif değil ve {memory_text} RAM tüketiyor",
                    "description": (
                        f"'{name}' {duration} boyunca kullanılmadığı halde {memory_text} RAM tutuyor. "
                        "Görevi sonlandırmak bu belleği serbest bırakır; "
                        "kaydedilmemiş veriler kaybolabilir."
                    ),
                    "actionLabel": "Görevi Sonlandır",
                    "action": _kill_action(group, pids),
                }
            )
        return recommendations

    # ------------------------------------------------------------------ 3) Yüksek RAM
    def _ram_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        memory = ctx.snapshot.get("memory")
        if not isinstance(memory, dict):
            return []
        ram_percent = _to_float(memory.get("percent"), 0.0)
        ram_threshold = ctx.threshold("ram")
        if ram_percent < ram_threshold - 5.0:
            return []
        target = self._heaviest_memory_group(ctx)
        if target is None:
            return []
        group, pids, key, _cpu = target
        ctx.used.add(key)
        name = _display_name(group)
        memory_bytes = max(0, _to_int(group.get("memoryBytes"), 0))
        memory_text = _format_bytes(memory_bytes)
        severity = "high" if ram_percent >= ram_threshold else "medium"
        return [
            {
                "id": f"ram-{_slug(key)}",
                "severity": severity,
                "icon": "power",
                "title": f"RAM %{ram_percent:.0f} seviyesinde — en ağır uygulamayı kapat",
                "description": (
                    f"'{name}' şu anda {memory_text} RAM tüketiyor; sistem belleği "
                    f"%{ram_percent:.0f} dolulukta. Görevi sonlandırmak belleği rahatlatır; "
                    "kaydedilmemiş veriler kaybolabilir."
                ),
                "actionLabel": "Görevi Sonlandır",
                "action": _kill_action(group, pids),
            }
        ]

    # ------------------------------------------------------------------ 4) Yüksek CPU
    def _cpu_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        cpu = ctx.snapshot.get("cpu")
        if not isinstance(cpu, dict):
            return []
        cpu_percent = _to_float(cpu.get("percent"), 0.0)
        cpu_load = ctx.threshold("cpuLoad")
        trigger = max(60.0, cpu_load - 15.0)
        if cpu_percent < trigger:
            return []
        target = self._highest_cpu_group(ctx, min_cpu=10.0)
        if target is None:
            return []
        group, pids, key, group_cpu = target
        ctx.used.add(key)
        name = _display_name(group)
        cpu_text = f"{group_cpu:.0f}"
        severity = "high" if cpu_percent >= cpu_load else "medium"
        return [
            {
                "id": f"cpu-{_slug(key)}",
                "severity": severity,
                "icon": "rocket",
                "title": f"{name} CPU'yu %{cpu_text} kullanıyor",
                "description": (
                    f"'{name}' şu anda işlemcinin %{cpu_text}'ini kullanıyor "
                    f"(toplam CPU yükü %{cpu_percent:.0f}). Görevi sonlandırmak sistemi "
                    "rahatlatır; kaydedilmemiş veriler kaybolabilir."
                ),
                "actionLabel": "Görevi Sonlandır",
                "action": _kill_action(group, pids),
            }
        ]

    # ------------------------------------------------------------------ 5) Önbellek / geçici dosyalar
    def _cache_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        cleanable = self._cleanable_categories(ctx.scan)
        total = sum(size for _cid, size in cleanable)
        if total < CACHE_CLEAN_MIN_BYTES:
            return []
        category_ids = [cid for cid, size in cleanable if size > 0]
        if total >= 4 * GIB:
            severity = "high"
        elif total >= GIB:
            severity = "medium"
        else:
            severity = "low"
        size_text = _format_bytes(total)
        return [
            {
                "id": "cache-cleanup",
                "severity": severity,
                "icon": "sparkles",
                "title": f"Geçici ve önbellek dosyaları {size_text} yer kaplıyor",
                "description": (
                    f"{len(category_ids)} güvenli kategoride toplam {size_text} önbellek ve "
                    "geçici dosya birikmiş. Temizlemek disk alanını serbest bırakır; "
                    "kişisel dosyalarınıza dokunulmaz."
                ),
                "actionLabel": "Önbelleği Temizle",
                "action": {
                    "kind": "clean",
                    "categoryIds": category_ids,
                    "label": "Önbellek ve geçici dosyalar",
                    "bytes": total,
                },
            }
        ]

    # ------------------------------------------------------------------ 6) Geri Dönüşüm Kutusu
    def _recycle_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        recycle: dict[str, Any] | None = None
        for category in self._categories(ctx.scan):
            if category.get("id") == "recycle_bin":
                recycle = category
                break
        if recycle is None or not bool(recycle.get("available")):
            return []
        size = max(0, _to_int(recycle.get("bytes"), 0))
        if size < RECYCLE_MIN_BYTES:
            return []
        size_text = _format_bytes(size)
        severity = "medium" if size >= GIB else "low"
        return [
            {
                "id": "recycle-bin",
                "severity": severity,
                "icon": "trash",
                "title": f"Geri Dönüşüm Kutusu {size_text} yer kaplıyor",
                "description": (
                    f"Geri Dönüşüm Kutusu'ndaki dosyalar {size_text} disk alanı tutuyor. "
                    "Boşaltmak bu alanı geri kazandırır; ancak bu işlem geri alınamaz, "
                    "önemli dosyaları kalıcı olarak silmeden önce kontrol edin."
                ),
                "actionLabel": "Geri Dönüşüm Kutusu'nu Boşalt",
                "action": {
                    "kind": "clean",
                    "categoryIds": ["recycle_bin"],
                    "label": "Geri Dönüşüm Kutusu",
                    "bytes": size,
                },
            }
        ]

    # ------------------------------------------------------------------ 7) Disk doluluğu
    def _disk_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        disks = ctx.snapshot.get("disks")
        if not isinstance(disks, list):
            return []
        fullness_threshold = ctx.threshold("diskFullness")
        worst: dict[str, Any] | None = None
        worst_percent = 0.0
        worst_free = 0.0
        for disk in disks:
            if not isinstance(disk, dict):
                continue
            total = _to_float(disk.get("total"), 0.0)
            if total <= 0.0:
                continue
            percent = _to_float(disk.get("percent"), 0.0)
            raw_free = disk.get("free")
            if raw_free is None:
                if percent <= 0.0:
                    # Ne boş alan ne doluluk yüzdesi var: kayıt değerlendirilemez.
                    continue
                # Boş alan verilmemişse toplam ve doluluk yüzdesinden türet.
                bounded = max(0.0, min(100.0, percent))
                free = max(0.0, total * (1.0 - bounded / 100.0))
            else:
                free = max(0.0, _to_float(raw_free, 0.0))
            if percent <= 0.0:
                percent = max(0.0, min(100.0, (total - free) / total * 100.0))
            if percent < fullness_threshold and free >= DISK_FREE_MIN_BYTES:
                continue
            if worst is None or percent > worst_percent or (
                percent == worst_percent and free < worst_free
            ):
                worst, worst_percent, worst_free = disk, percent, free
        if worst is None:
            return []

        device = str(worst.get("device") or worst.get("mountpoint") or "Disk").strip()
        device = device.rstrip("\\/") or "Disk"
        free_text = _format_bytes(worst_free)
        severity = "high" if worst_percent >= fullness_threshold else "medium"

        cleanable = self._cleanable_categories(ctx.scan)
        if cleanable:
            category_ids = [cid for cid, size in cleanable if size > 0]
            cleanable_bytes = sum(size for _cid, size in cleanable)
            action: dict[str, Any] = {
                "kind": "clean",
                "categoryIds": category_ids,
                "label": "Disk temizliği",
                "bytes": cleanable_bytes,
            }
            action_label = "Yer Aç"
            description = (
                f"{device} diskinde yalnızca {free_text} boş alan kaldı. Güvenli önbellek ve "
                f"geçici dosyaları temizleyerek {_format_bytes(cleanable_bytes)} alan açabilirsiniz."
            )
        else:
            action = {"kind": "navigate", "page": "cleaner"}
            action_label = "Temizleyiciyi Aç"
            description = (
                f"{device} diskinde yalnızca {free_text} boş alan kaldı. Temizleyiciyi açarak "
                "hangi dosyaların kaldırılabileceğini inceleyin."
            )
        return [
            {
                "id": f"disk-{_slug(device)}",
                "severity": severity,
                "icon": "hard-drive",
                "title": f"{device} diski %{worst_percent:.0f} dolu ({free_text} boş)",
                "description": description,
                "actionLabel": action_label,
                "action": action,
            }
        ]

    # ------------------------------------------------------------------ 8) Başlangıç uygulamaları
    def _startup_recommendations(self, ctx: _Context) -> list[dict[str, Any]]:
        if self.startup_manager is None:
            return []
        try:
            listed = self.startup_manager.list_items()
        except Exception:
            return []
        if isinstance(listed, dict):
            items = listed.get("items") or []
        elif isinstance(listed, list):
            items = listed
        else:
            items = []
        if not isinstance(items, list):
            return []
        high_impact = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("enabled") is True and str(item.get("impact") or "").strip().lower() == "high":
                high_impact += 1
        if high_impact < 4:
            return []
        severity = "high" if high_impact >= 8 else "medium"
        return [
            {
                "id": "startup-high-impact",
                "severity": severity,
                "icon": "rocket",
                "title": f"Başlangıçta {high_impact} yüksek etkili uygulama otomatik açılıyor",
                "description": (
                    "Bu uygulamalar bilgisayar her açıldığında otomatik başlıyor; açılış süresini "
                    "uzatıp kaynak tüketiyor. Kullanmadıklarınızı başlangıçtan devre dışı bırakabilirsiniz."
                ),
                "actionLabel": "Başlangıcı Yönet",
                "action": {"kind": "navigate", "page": "startup"},
            }
        ]

    # ------------------------------------------------------------------ 9) DNS (düşük öncelikli yedek)
    @staticmethod
    def _dns_recommendation() -> dict[str, Any]:
        return {
            "id": "dns-flush",
            "severity": "low",
            "icon": "globe",
            "title": "DNS önbelleğini yenile",
            "description": (
                "İnternet siteleri yavaş açılıyorsa veya bağlantı sorunları yaşıyorsanız "
                "DNS önbelleğini yenilemek sorunu çözebilir. İşlem yalnızca birkaç saniye sürer."
            ),
            "actionLabel": "DNS Önbelleğini Yenile",
            "action": {"kind": "flush_dns"},
        }

    # ------------------------------------------------------------------ genel API
    def build(
        self,
        snapshot: dict[str, Any],
        groups: list[dict[str, Any]],
        scan: dict[str, Any] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Anlık görüntü ve gruplara göre en fazla 5 öneri döndürür."""
        try:
            snapshot_data = snapshot if isinstance(snapshot, dict) else {}
            raw_groups = groups if isinstance(groups, (list, tuple)) else []
            scan_data = self._get_scan(scan, force)
            thresholds = self._thresholds()

            safe_groups: list[tuple[dict[str, Any], list[int], str, float]] = []
            for group in raw_groups:
                if not isinstance(group, dict):
                    continue
                # Yalnızca güvenli gruplar sonlandırma önerisine konu olabilir.
                if group.get("safety") != "safe":
                    continue
                pids = _safe_group_pids(group)
                if not pids:
                    continue
                key = _group_key(group, pids)
                cpu = _to_float(group.get("cpu"), 0.0)
                safe_groups.append((group, pids, key, cpu))

            ctx = _Context(
                snapshot=snapshot_data,
                scan=scan_data if isinstance(scan_data, dict) else {},
                thresholds=thresholds,
                safe_groups=safe_groups,
                now_ms=time.time() * 1000.0,
                used=set(),
            )

            recommendations: list[dict[str, Any]] = []
            generators = (
                self._thermal_recommendations,
                self._idle_recommendations,
                self._ram_recommendations,
                self._cpu_recommendations,
                self._cache_recommendations,
                self._recycle_recommendations,
                self._disk_recommendations,
                self._startup_recommendations,
            )
            for generator in generators:
                try:
                    recommendations.extend(generator(ctx))
                except Exception:
                    # Tek bir öneri üreticisindeki hata diğerlerini engellemez.
                    continue

            # Önem sırasına göre (kararlı) sırala ve en fazla 5 kayıt tut.
            recommendations.sort(key=lambda item: _severity_rank(item.get("severity")))
            recommendations = recommendations[:MAX_RECOMMENDATIONS]

            # Yer kaldıysa düşük öncelikli DNS önerisini en sona ekle.
            if len(recommendations) < MAX_RECOMMENDATIONS:
                recommendations.append(self._dns_recommendation())
            return recommendations
        except Exception:
            return [self._dns_recommendation()]


__all__ = [
    "RecommendationEngine",
    "SAFE_CLEAN_IDS",
    "SEVERITY_ORDER",
    "MAX_RECOMMENDATIONS",
]
