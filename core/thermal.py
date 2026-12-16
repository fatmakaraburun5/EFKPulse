"""Çok katmanlı sıcaklık sensörü okuyucu.

Sıcaklık sensörleri donanıma ve yüklü sürücülere göre değişir. Bu modül
sırasıyla şu katmanları dener:

1. ``psutil.sensors_temperatures()`` (varsa; Windows'ta genellikle yoktur)
2. Windows WMI/CIM: ``MSAcpi_ThermalZoneTemperature`` ve
   ``Win32_PerfFormattedData_Counters_ThermalZoneInformation``
3. ``root\\LibreHardwareMonitor`` / ``root\\OpenHardwareMonitor`` WMI
   ad alanlarındaki ``Sensor`` sınıfı (``SensorType='Temperature'``)
4. Tek PowerShell çağrısında tüm katmanları yeniden deneyen yedek sorgu
5. ``nvidia-smi`` (GPU sıcaklığı, başka GPU sensörü yoksa)

Windows katmanları (2-4) tek bir penceresiz PowerShell/CIM çağrısında
birleştirilir; böylece her saniye yeni bir PowerShell süreci başlatılmaz.
Sonuçlar kısa süreli (5 sn) önbelleğe alınır, başarısız katmanlar 60 sn
boyunca yeniden denenmez.

Gerçek sensör bulunamazsa :func:`build_estimated_thermal` ile sistem yüküne
dayalı, açıkça "Tahmini Yük Isısı" olarak etiketlenmiş bir değer üretilir.
Bu sentetik kayıt gerçek sensör listesine asla karıştırılmaz.
"""
from __future__ import annotations

import copy
import logging
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from .util import (
    IS_WINDOWS,
    as_list,
    clamp,
    parse_ps_json,
    run_hidden,
    run_ps,
)

log = logging.getLogger("efkpulse.thermal")

ESTIMATED_LABEL = "Tahmini Yük Isısı"
ESTIMATED_SOURCE = "Yük Tahmini"

MIN_VALID_TEMP = 0.0
MAX_VALID_TEMP = 150.0
VALID_KINDS = ("cpu", "gpu", "disk", "other")

# Windows CIM sorguları: ACPI termal bölgeleri, termal bölge performans
# sayaçları ve Libre/OpenHardwareMonitor sensörlerini tek PowerShell
# sürecinde, her bölüm kendi try/catch'i içinde dener.
_CIM_PS = r"""
$out = @()
try {
  $zones = @(Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Select-Object InstanceName,CurrentTemperature);
  foreach ($z in $zones) {
    $out += [pscustomobject]@{ Type = 'MSAcpi'; InstanceName = [string]$z.InstanceName; CurrentTemperature = $z.CurrentTemperature };
  }
} catch {}
try {
  $perf = @(Get-CimInstance -Namespace root/cimv2 -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop | Select-Object Name,InstanceName,Temperature,HighPrecisionTemperature);
  foreach ($p in $perf) {
    $nm = [string]$p.Name;
    if ([string]::IsNullOrWhiteSpace($nm)) { $nm = [string]$p.InstanceName }
    $out += [pscustomobject]@{ Type = 'ThermalZone'; InstanceName = $nm; Temperature = $p.Temperature; HighPrecisionTemperature = $p.HighPrecisionTemperature };
  }
} catch {}
foreach ($ns in @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')) {
  try {
    $src = 'OpenHardwareMonitor';
    if ($ns -like '*Libre*') { $src = 'LibreHardwareMonitor' }
    $sensors = @(Get-CimInstance -Namespace $ns -ClassName Sensor -Filter "SensorType='Temperature'" -ErrorAction Stop);
    foreach ($s in $sensors) {
      $out += [pscustomobject]@{ Type = 'Monitor'; Source = $src; Name = [string]$s.Name; Identifier = [string]$s.Identifier; Value = $s.Value; SensorType = [string]$s.SensorType };
    }
  } catch {}
}
if ($out.Count -gt 0) { ConvertTo-Json -InputObject @($out) -Depth 3 -Compress }
"""

# Yedek PowerShell sorgusu: CIM filtresi/çağrısı başarısız olursa aynı
# katmanları Get-WmiObject dahil daha toleranslı biçimde yeniden dener.
_FALLBACK_PS = r"""
$out = @()
try {
  $zones = @(Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Select-Object InstanceName,CurrentTemperature);
  foreach ($z in $zones) {
    $out += [pscustomobject]@{ Type = 'MSAcpi'; InstanceName = [string]$z.InstanceName; CurrentTemperature = $z.CurrentTemperature };
  }
} catch {}
try {
  $perf = @(Get-CimInstance -Namespace root/cimv2 -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop | Select-Object Name,InstanceName,Temperature,HighPrecisionTemperature);
  foreach ($p in $perf) {
    $nm = [string]$p.Name;
    if ([string]::IsNullOrWhiteSpace($nm)) { $nm = [string]$p.InstanceName }
    $out += [pscustomobject]@{ Type = 'ThermalZone'; InstanceName = $nm; Temperature = $p.Temperature; HighPrecisionTemperature = $p.HighPrecisionTemperature };
  }
} catch {}
foreach ($ns in @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')) {
  $src = 'OpenHardwareMonitor';
  if ($ns -like '*Libre*') { $src = 'LibreHardwareMonitor' }
  $sensors = @();
  try {
    $sensors = @(Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop | Where-Object { [string]$_.SensorType -eq 'Temperature' });
  } catch {
    try {
      $sensors = @(Get-WmiObject -Namespace $ns -Class Sensor -ErrorAction Stop | Where-Object { [string]$_.SensorType -eq 'Temperature' });
    } catch {}
  }
  foreach ($s in $sensors) {
    $out += [pscustomobject]@{ Type = 'Monitor'; Source = $src; Name = [string]$s.Name; Identifier = [string]$s.Identifier; Value = $s.Value; SensorType = [string]$s.SensorType };
  }
}
if ($out.Count -gt 0) { ConvertTo-Json -InputObject @($out) -Depth 3 -Compress }
"""


# ---------------------------------------------------------------------- yardımcılar
def _to_float(value: Any) -> float | None:
    """Sayı veya sayısal metni sonlu float'a çevirir; olmazsa None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            result = float(value)
        else:
            text = str(value).strip()
            if not text:
                return None
            if "," in text and "." not in text:
                text = text.replace(",", ".")
            result = float(text)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def is_valid_temperature(value: Any) -> bool:
    """0 < sıcaklık <= 150 °C aralığındaki sonlu değerleri geçerli sayar."""
    number = _to_float(value)
    return number is not None and MIN_VALID_TEMP < number <= MAX_VALID_TEMP


def valid_temperature(value: Any) -> float | None:
    """Geçerli sıcaklığı 2 ondalık basamakla döndürür; geçersizse None."""
    number = _to_float(value)
    if number is None or not (MIN_VALID_TEMP < number <= MAX_VALID_TEMP):
        return None
    return round(number, 2)


def kelvin_tenths_to_celsius(raw: Any) -> float | None:
    """MSAcpi ``CurrentTemperature`` değerini (Kelvin*10) °C'ye çevirir.

    Örnek: 2981 -> 24.95 °C. Sonuç 0..150 aralığı dışındaysa None döner.
    """
    number = _to_float(raw)
    if number is None or number <= 0:
        return None
    celsius = number / 10.0 - 273.15
    if not (MIN_VALID_TEMP < celsius <= MAX_VALID_TEMP):
        return None
    return round(celsius, 2)


def thermal_zone_counter_to_celsius(temperature: Any = None, high_precision: Any = None) -> float | None:
    """``Win32_PerfFormattedData_Counters_ThermalZoneInformation`` değerini °C'ye çevirir.

    ``HighPrecisionTemperature`` Kelvin*10, ``Temperature`` ise Kelvin cinsindendir
    (bazı sistemlerde iki alan da Kelvin*10 olabilir). Geçersiz aralıktaki
    değerler None döndürür.
    """
    hp = _to_float(high_precision)
    if hp is not None and hp > 0:
        if hp > 1000:
            celsius = hp / 10.0 - 273.15
        else:
            celsius = hp - 273.15
        if MIN_VALID_TEMP < celsius <= MAX_VALID_TEMP:
            return round(celsius, 2)
    raw = _to_float(temperature)
    if raw is not None and raw > 0:
        if raw > 1000:
            celsius = raw / 10.0 - 273.15
        else:
            celsius = raw - 273.15
        if MIN_VALID_TEMP < celsius <= MAX_VALID_TEMP:
            return round(celsius, 2)
    return None


def classify_sensor_kind(label: Any) -> str:
    """Etiketten sensör türünü (cpu/gpu/disk/other) çıkarır."""
    low = str(label or "").casefold()
    if any(key in low for key in ("tahmini", "yük ısısı", "yuk isisi", "estimated")):
        return "cpu"
    if any(key in low for key in ("gpu", "radeon", "nvidia", "geforce", "graphics", "amdgpu", "video")):
        return "gpu"
    if any(key in low for key in ("disk", "nvme", "ssd", "hdd", "drive", "storage", "hard disk")):
        return "disk"
    if any(
        key in low
        for key in (
            "cpu",
            "package",
            "core",
            "tctl",
            "tdie",
            "k10temp",
            "ryzen",
            "intel",
            "processor",
            "amdcpu",
        )
    ):
        return "cpu"
    return "other"


_ACPI_ZONE_HINTS = ("thermal zone", "thermalzone", "termal bölge", "acpi zone", "acpi termal")
_ACPI_ZONE_CODE_RE = re.compile(r"(?:(?:tz)?(?:tz|thm)|thrm|tmp)\d+")
_GENERIC_GPU_PARTS = {
    "gpu", "gpu core", "gpu hot spot", "gpu hotspot", "gpu memory", "gpu vram",
    "core", "hot spot", "hotspot", "video", "graphics", "radeon", "nvidia", "geforce", "amd", "intel",
}
_GENERIC_DISK_PARTS = {
    "disk", "nvme", "ssd", "hdd", "drive", "storage", "hard disk", "depolama",
    "depolama diski", "disk sıcaklığı", "sıcaklık", "temperature",
}
_GENERIC_RAM_PARTS = {"memory", "ram", "bellek", "sistem belleği", "physical memory", "memory temperature"}


def _is_acpi_zone_label(label: Any) -> bool:
    """``TZ.TZ01``, ``TZ.THM0``, ``TZ00`` gibi ham ACPI termal bölge adlarını tanır."""
    text = str(label or "").strip().casefold()
    if not text:
        return False
    if any(hint in text for hint in _ACPI_ZONE_HINTS):
        return True
    compact = re.sub(r"[\s._\-\\/]+", "", text)
    return bool(_ACPI_ZONE_CODE_RE.fullmatch(compact))


def friendly_sensor_info(
    label: Any,
    kind: Any = "other",
    source: Any = "",
    estimated: bool = False,
) -> dict[str, Any]:
    """Ham sensör etiketini kullanıcıya gösterilecek anlaşılır Türkçe bilgiye çevirir.

    Dönen sözlük: ``name`` (kart başlığı), ``component`` (bileşen adı),
    ``detail`` (neyin sıcaklığı olduğunu açıklayan kısa metin), ``kind``
    (cpu/gpu/disk/other) ve ACPI termal bölgesi ise ``acpiZone`` içerir.
    Ham ``label`` alanı değiştirilmez; böylece teknik kimlik korunur.
    """
    raw = str(label or "").strip() or "Sıcaklık Sensörü"
    low = raw.casefold()
    src_low = str(source or "").strip().casefold()
    raw_kind = str(kind or "other").strip().casefold()
    if raw_kind not in VALID_KINDS:
        raw_kind = "other"

    if estimated or "tahmini" in low or "estimated" in low:
        return {
            "name": "İşlemci (CPU) · Tahmini Yük Isısı",
            "component": "İşlemci (CPU)",
            "detail": "Gerçek sensör okunamadı; sistem yükünden hesaplanan tahmini değer",
            "kind": "cpu",
        }

    if _is_acpi_zone_label(raw):
        return {
            "name": "İşlemci (CPU) Termal Bölgesi",
            "component": "İşlemci (CPU)",
            "detail": "Anakart üzerindeki ACPI termal bölgesi · işlemci/sistem çevresi",
            "kind": "cpu",
            "acpiZone": True,
        }

    gpu_like = raw_kind == "gpu" or any(
        token in low for token in ("gpu", "radeon", "nvidia", "geforce", "graphics", "amdgpu", "ekran kartı")
    )
    if gpu_like:
        base = re.sub(r"\s*\((?:gpu|ekran kartı)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
        base_low = base.casefold()
        if not base_low or base_low in _GENERIC_GPU_PARTS:
            base = ""
        if "hot spot" in low or "hotspot" in low:
            part, detail = "Sıcak Nokta", "Ekran kartı sıcak nokta sıcaklığı"
        elif "memory" in low or "vram" in low:
            part, detail = "Bellek (VRAM)", "Ekran kartı bellek sıcaklığı"
        elif "core" in low:
            part, detail = "Çekirdek", "Ekran kartı çekirdek sıcaklığı"
        else:
            part, detail = "", "Ekran kartı sıcaklığı"
        pieces = ["Ekran Kartı (GPU)"]
        if base:
            pieces.append(base)
        if part and part.casefold() not in base_low:
            pieces.append(part)
        if "nvidia" in src_low:
            detail = f"{detail} · NVIDIA sürücüsü"
        return {
            "name": " · ".join(pieces),
            "component": "Ekran Kartı (GPU)",
            "detail": detail,
            "kind": "gpu",
        }

    disk_like = raw_kind == "disk" or any(
        token in low for token in ("disk", "nvme", "ssd", "hdd", "drive", "storage", "depolama", "hard disk")
    )
    if disk_like:
        model = re.sub(r"\s*\((?:disk|depolama|ssd|hdd|storage)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
        if not model or model.casefold() in _GENERIC_DISK_PARTS:
            model = ""
        name = "Depolama Diski (SSD/HDD)" if not model else f"Depolama Diski · {model}"
        return {
            "name": name,
            "component": "Depolama Diski",
            "detail": "SSD/HDD depolama diski sıcaklığı",
            "kind": "disk",
        }

    if re.search(r"\b(ram|memory|dimm|bellek)\b", low):
        name = "Bellek (RAM)" if low in _GENERIC_RAM_PARTS else f"Bellek (RAM) · {raw}"
        return {
            "name": name,
            "component": "Bellek (RAM)",
            "detail": "Bellek (RAM) sıcaklığı",
            "kind": raw_kind,
        }

    if any(token in low for token in ("motherboard", "mainboard", "anakart", "chipset", "pch", "system board", "sistem kartı")) or low in ("system", "sistem"):
        if low in ("system", "sistem"):
            name = "Anakart / Sistem"
        elif "anakart" in low:
            name = raw
        else:
            name = f"Anakart · {raw}"
        return {
            "name": name,
            "component": "Anakart",
            "detail": "Anakart üzerindeki sıcaklık sensörü",
            "kind": "other",
        }

    cpu_like = raw_kind == "cpu" or any(
        token in low
        for token in ("cpu", "processor", "package", "core", "tctl", "tdie", "k10temp", "ryzen", "intel", "amdcpu", "işlemci")
    )
    if cpu_like:
        detail = "İşlemci sıcaklığı"
        if "package" in low:
            match = re.search(r"(?:package(?:\s*id)?|paket)\s*#?\s*(\d+)", low)
            part = f"Paket {match.group(1)}" if match else "Paket"
            name = f"İşlemci (CPU) · {part}"
            detail = "İşlemci paket (CPU Package) sıcaklığı"
        elif "tctl" in low or "tdie" in low:
            name = "İşlemci (CPU) · Tctl/Tdie"
            detail = "AMD işlemci çekirdek sıcaklığı (Tctl/Tdie)"
        else:
            match = re.search(r"\bcore\s*#?\s*(\d+)", low)
            if match:
                name = f"İşlemci (CPU) · Çekirdek {match.group(1)}"
                detail = "İşlemci çekirdeği sıcaklığı"
            elif low in ("cpu", "processor", "i̇şlemci", "işlemci", "cpu temperature", "işlemci sıcaklığı"):
                name = "İşlemci (CPU)"
            elif "işlemci" in low:
                name = raw
            else:
                name = f"İşlemci (CPU) · {raw}"
        if "coretemp" in low:
            detail = f"{detail} · coretemp"
        elif "k10temp" in low:
            detail = f"{detail} · k10temp"
        return {
            "name": name,
            "component": "İşlemci (CPU)",
            "detail": detail,
            "kind": "cpu",
        }

    if low in ("sistem sensörü", "sistem / anakart", "anakart / sistem"):
        name = raw
    else:
        name = f"Sistem Sensörü · {raw}"
    return {
        "name": name,
        "component": "Sistem / Diğer",
        "detail": "Sistem / anakart sıcaklık sensörü",
        "kind": raw_kind,
    }


def _normalize_sensor(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    label = str(item.get("label") or item.get("Label") or "").strip()
    if not label:
        return None
    value = valid_temperature(item.get("value") if "value" in item else item.get("Value"))
    if value is None:
        return None
    source = str(item.get("source") or item.get("Source") or "Sensör").strip() or "Sensör"
    kind = str(item.get("kind") or item.get("Kind") or "").strip().casefold()
    if kind not in VALID_KINDS:
        kind = classify_sensor_kind(label)
    sensor: dict[str, Any] = {"label": label, "value": value, "source": source, "kind": kind}
    if item.get("estimated") is True:
        sensor["estimated"] = True
    return sensor


def dedupe_sensors(items: Any) -> list[dict[str, Any]]:
    """Geçersiz değerleri eler, aynı etikete sahip (büyük/küçük harf duyarsız) tekrarları birleştirir."""
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in as_list(items):
        sensor = _normalize_sensor(item)
        if sensor is None:
            continue
        key = sensor["label"].casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(sensor)

    acpi_total = sum(1 for s in result if not s.get("estimated") and _is_acpi_zone_label(s["label"]))
    acpi_index = 0
    for sensor in result:
        meta = friendly_sensor_info(
            sensor["label"],
            sensor.get("kind"),
            sensor.get("source"),
            estimated=bool(sensor.get("estimated")),
        )
        if meta.pop("acpiZone", False):
            acpi_index += 1
            if acpi_total > 1:
                meta["name"] = f"{meta['name']} {acpi_index}"
        sensor["name"] = meta["name"]
        sensor["component"] = meta["component"]
        sensor["detail"] = meta["detail"]
        meta_kind = meta.get("kind")
        if meta_kind in VALID_KINDS:
            sensor["kind"] = meta_kind
    return result


# ---------------------------------------------------------------------- tahmini yedek
def estimate_thermal_value(
    cpu_percent: Any = 0.0,
    memory_percent: Any = 0.0,
    disk_busy: Any = None,
    disk_percent: Any = 0.0,
) -> float:
    """Sistem yüküne dayalı tahmini sıcaklık (°C, 35..85 arası).

    Formül: 38 + cpu*0.32 + ram*0.08 + disk*0.05. Disk meşguliyeti (busy)
    biliniyorsa o, yoksa disk doluluk yüzdesi kullanılır.
    """
    cpu = clamp(_to_float(cpu_percent) or 0.0, 0.0, 100.0)
    memory = clamp(_to_float(memory_percent) or 0.0, 0.0, 100.0)
    if disk_busy is not None:
        disk_load = clamp(_to_float(disk_busy) or 0.0, 0.0, 100.0)
    else:
        disk_load = clamp(_to_float(disk_percent) or 0.0, 0.0, 100.0)
    value = 38.0 + cpu * 0.32 + memory * 0.08 + disk_load * 0.05
    return round(clamp(value, 35.0, 85.0), 1)


def build_estimated_thermal(
    cpu_percent: Any = 0.0,
    memory_percent: Any = 0.0,
    disk_busy: Any = None,
    disk_percent: Any = 0.0,
) -> dict[str, Any]:
    """Gerçek sensör yokken kullanılacak, açıkça işaretli tahmini kayıt."""
    return {
        "label": ESTIMATED_LABEL,
        "value": estimate_thermal_value(
            cpu_percent,
            memory_percent,
            disk_busy=disk_busy,
            disk_percent=disk_percent,
        ),
        "source": ESTIMATED_SOURCE,
        "estimated": True,
        "kind": "cpu",
    }


def ensure_thermal_sensors(
    sensors: Any,
    cpu_percent: Any = 0.0,
    memory_percent: Any = 0.0,
    disk_busy: Any = None,
    disk_percent: Any = 0.0,
) -> list[dict[str, Any]]:
    """Gerçek sensör varsa onları (tahmini kayıt eklemeden) döndürür; yoksa tek tahmini kayıt üretir."""
    real = dedupe_sensors([item for item in as_list(sensors) if not (isinstance(item, dict) and item.get("estimated"))])
    if real:
        return real
    return [
        build_estimated_thermal(
            cpu_percent,
            memory_percent,
            disk_busy=disk_busy,
            disk_percent=disk_percent,
        )
    ]


# ---------------------------------------------------------------------- ayrıştırıcılar
def parse_psutil_temps(data: Any = None) -> list[dict[str, Any]]:
    """``psutil.sensors_temperatures()`` çıktısını ortak sensör biçimine çevirir."""
    if data is None:
        return []
    sensors: list[dict[str, Any]] = []
    try:
        chips = data.items() if isinstance(data, dict) else []
    except Exception:
        return []
    for chip_name, entries in chips:
        chip = str(chip_name or "").strip()
        for entry in as_list(entries):
            try:
                current = getattr(entry, "current", None)
                if current is None and isinstance(entry, dict):
                    current = entry.get("current", entry.get("value"))
                value = valid_temperature(current)
                if value is None:
                    continue
                label = getattr(entry, "label", None)
                if label is None and isinstance(entry, dict):
                    label = entry.get("label")
                label_text = str(label or "").strip()
                if not label_text:
                    label_text = chip or "Sıcaklık Sensörü"
                elif chip and chip.casefold() not in label_text.casefold():
                    label_text = f"{label_text} ({chip})"
                sensors.append(
                    {
                        "label": label_text,
                        "value": value,
                        "source": "psutil",
                        "kind": classify_sensor_kind(f"{label_text} {chip}"),
                    }
                )
            except Exception:
                continue
    return sensors


def _first_value(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in item and item.get(key) is not None:
            return item.get(key)
    return None


def parse_acpi_zones(payload: Any, source: str = "ACPI WMI") -> list[dict[str, Any]]:
    """MSAcpi termal bölge kayıtlarını (Kelvin*10) sensör listesine çevirir."""
    sensors: list[dict[str, Any]] = []
    for index, item in enumerate(as_list(payload)):
        try:
            if not isinstance(item, dict):
                continue
            raw = _first_value(item, "CurrentTemperature", "currentTemperature", "Raw", "raw")
            if raw is not None:
                value = kelvin_tenths_to_celsius(raw)
            else:
                # Önceden °C'ye çevrilmiş genel biçim
                value = valid_temperature(_first_value(item, "Value", "value"))
            if value is None:
                continue
            name = str(_first_value(item, "InstanceName", "instanceName", "Name", "Label") or "").strip()
            short = name.replace("/", "\\").split("\\")[-1].replace("_", " ").strip()
            label = short or "ACPI Termal Bölge"
            sensors.append(
                {
                    "label": label,
                    "value": value,
                    "source": source,
                    "kind": classify_sensor_kind(label),
                }
            )
        except Exception:
            continue
    return sensors


def parse_thermal_zone_counters(payload: Any, source: str = "ACPI WMI") -> list[dict[str, Any]]:
    """``ThermalZoneInformation`` performans sayacı kayıtlarını °C'ye çevirir."""
    sensors: list[dict[str, Any]] = []
    for item in as_list(payload):
        try:
            if not isinstance(item, dict):
                continue
            value = thermal_zone_counter_to_celsius(
                _first_value(item, "Temperature", "temperature"),
                _first_value(item, "HighPrecisionTemperature", "highPrecisionTemperature"),
            )
            if value is None:
                continue
            name = str(_first_value(item, "InstanceName", "instanceName", "Name", "Label") or "").strip()
            short = name.replace("/", "\\").split("\\")[-1].replace("_", " ").strip()
            label = short or "ACPI Termal Bölge"
            sensors.append(
                {
                    "label": label,
                    "value": value,
                    "source": source,
                    "kind": classify_sensor_kind(label),
                }
            )
        except Exception:
            continue
    return sensors


def parse_lhm_sensors(payload: Any, source: str | None = None) -> list[dict[str, Any]]:
    """Libre/OpenHardwareMonitor ``Sensor`` kayıtlarını sensör listesine çevirir."""
    sensors: list[dict[str, Any]] = []
    for index, item in enumerate(as_list(payload)):
        try:
            if not isinstance(item, dict):
                continue
            sensor_type = str(_first_value(item, "SensorType", "sensorType") or "").strip()
            if sensor_type and sensor_type.casefold() != "temperature":
                continue
            raw_value = _first_value(item, "Value", "value", "CurrentValue")
            value = valid_temperature(raw_value)
            if value is None:
                continue
            name = str(_first_value(item, "Name", "name", "Label", "label") or "").strip()
            identifier = str(_first_value(item, "Identifier", "identifier") or "").strip()
            label = name or identifier or f"Termal Sensör {index + 1}"
            src = source or str(_first_value(item, "Source", "source") or "").strip()
            if not src:
                hint = f"{identifier} {_first_value(item, 'Namespace', 'namespace') or ''}".casefold()
                if "libre" in hint:
                    src = "LibreHardwareMonitor"
                elif "openhardware" in hint:
                    src = "OpenHardwareMonitor"
                else:
                    src = "LibreHardwareMonitor"
            kind = classify_sensor_kind(f"{label} {identifier}")
            sensors.append({"label": label, "value": value, "source": src, "kind": kind})
        except Exception:
            continue
    return sensors


def parse_generic_sensors(payload: Any) -> list[dict[str, Any]]:
    """Önceden °C'ye çevrilmiş ``{Label, Value, Source}`` kayıtlarını okur."""
    sensors: list[dict[str, Any]] = []
    for item in as_list(payload):
        try:
            if not isinstance(item, dict):
                continue
            value = valid_temperature(_first_value(item, "Value", "value"))
            if value is None:
                continue
            label = str(_first_value(item, "Label", "label", "Name", "name") or "").strip()
            if not label:
                continue
            source = str(_first_value(item, "Source", "source") or "Sensör").strip() or "Sensör"
            sensors.append(
                {
                    "label": label,
                    "value": value,
                    "source": source,
                    "kind": classify_sensor_kind(label),
                }
            )
        except Exception:
            continue
    return sensors


def _entry_group(item: Any) -> str:
    """CIM/PS kaydının hangi ayrıştırıcıya ait olduğunu belirler."""
    if not isinstance(item, dict):
        return "skip"
    typ = str(item.get("Type") or item.get("type") or "").strip().casefold()
    source = str(item.get("Source") or item.get("source") or "").strip().casefold()
    if typ in ("msacpi", "acpi", "acpiwmi"):
        return "acpi"
    if typ in ("thermalzone", "thermalzoneinformation", "perf", "counter"):
        return "counter"
    if typ in ("monitor", "lhm", "ohm", "librehardwaremonitor", "openhardwaremonitor"):
        return "monitor"
    if "librehardwaremonitor" in source or "openhardwaremonitor" in source:
        return "monitor"
    if "CurrentTemperature" in item or "currentTemperature" in item:
        return "acpi"
    if "HighPrecisionTemperature" in item or "highPrecisionTemperature" in item:
        return "counter"
    if "SensorType" in item or "sensorType" in item:
        if str(item.get("SensorType") or item.get("sensorType") or "").strip().casefold() not in ("", "temperature"):
            return "skip"
        return "monitor"
    if ("Label" in item or "label" in item) and ("Value" in item or "value" in item):
        return "generic"
    if "Temperature" in item and "Name" not in item and "InstanceName" in item:
        return "counter"
    if ("Name" in item or "name" in item) and ("Value" in item or "value" in item):
        return "monitor"
    return "skip"


def parse_cim_payload(payload: Any) -> list[dict[str, Any]]:
    """Birleşik PowerShell/CIM çıktısını katman katman ayrıştırır.

    Bir katmanın ayrıştırıcısı hata verse bile diğer katmanların sonuçları
    korunur.
    """
    groups: dict[str, list[Any]] = {"acpi": [], "counter": [], "monitor": [], "generic": []}
    for item in as_list(payload):
        try:
            group = _entry_group(item)
        except Exception:
            continue
        if group in groups:
            groups[group].append(item)
    results: list[dict[str, Any]] = []
    parsers: list[tuple[str, Callable[[Any], list[dict[str, Any]]]]] = [
        ("acpi", parse_acpi_zones),
        ("counter", parse_thermal_zone_counters),
        ("monitor", parse_lhm_sensors),
        ("generic", parse_generic_sensors),
    ]
    for name, parser in parsers:
        if not groups[name]:
            continue
        try:
            results.extend(parser(groups[name]))
        except Exception as exc:  # pragma: no cover - katman izolasyonu
            log.debug("Termal katman ayrıştırılamadı (%s): %s", name, exc)
    return results


# ---------------------------------------------------------------------- katman okuyucuları
def read_psutil_temps() -> list[dict[str, Any]]:
    """Katman 1: psutil sensörleri (varsa)."""
    try:
        func = getattr(psutil, "sensors_temperatures", None)
        if not callable(func):
            return []
        data = func()
        return parse_psutil_temps(data)
    except Exception as exc:
        log.debug("psutil sıcaklık katmanı okunamadı: %s", exc)
        return []


def read_windows_cim_temps() -> list[dict[str, Any]]:
    """Katman 2+3: ACPI, termal bölge sayaçları ve Libre/OpenHardwareMonitor (tek CIM çağrısı)."""
    try:
        if not IS_WINDOWS:
            return []
        text = run_ps(_CIM_PS, timeout=8.0)
        if not text:
            return []
        raw = parse_ps_json(text, [])
        return parse_cim_payload(raw)
    except Exception as exc:
        log.debug("Windows CIM sıcaklık katmanı okunamadı: %s", exc)
        return []


def read_powershell_thermal() -> list[dict[str, Any]]:
    """Katman 4: tüm Windows katmanlarını yeniden deneyen yedek PowerShell sorgusu."""
    try:
        if not IS_WINDOWS:
            return []
        text = run_ps(_FALLBACK_PS, timeout=8.0)
        if not text:
            return []
        raw = parse_ps_json(text, [])
        return parse_cim_payload(raw)
    except Exception as exc:
        log.debug("Yedek PowerShell sıcaklık katmanı okunamadı: %s", exc)
        return []


def read_nvidia_gpu_temps() -> list[dict[str, Any]]:
    """NVIDIA sürücüsü varsa nvidia-smi ile GPU sıcaklığını okur."""
    try:
        if not IS_WINDOWS:
            return []
        exe = shutil.which("nvidia-smi")
        if not exe:
            program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            for candidate in (
                Path(program_files) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
                Path(system_root) / "System32" / "nvidia-smi.exe",
            ):
                try:
                    if candidate.is_file():
                        exe = str(candidate)
                        break
                except OSError:
                    continue
        if not exe:
            return []
        code, out, _err = run_hidden(
            [exe, "--query-gpu=temperature.gpu,name", "--format=csv,noheader,nounits"],
            timeout=3.0,
        )
        if code != 0:
            return []
        result: list[dict[str, Any]] = []
        for line in out.decode("utf-8", "replace").splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 2:
                continue
            value = valid_temperature(parts[0])
            if value is None:
                continue
            label = f"{parts[1]} (GPU)"
            result.append(
                {
                    "label": label,
                    "value": value,
                    "source": "NVIDIA SMI",
                    "kind": "gpu",
                }
            )
        return result
    except Exception as exc:
        log.debug("NVIDIA sıcaklığı okunamadı: %s", exc)
        return []


# ---------------------------------------------------------------------- okuyucu
class ThermalReader:
    """Katmanlı sıcaklık okuyucu; kısa süreli önbellek ve negatif önbellek uygular.

    - Başarılı okumalar ``ttl`` (varsayılan 5 sn) boyunca önbellekten döner.
    - Boş dönen veya hata veren katmanlar ``failure_ttl`` (varsayılan 60 sn)
      boyunca tekrar denenmez; böylece her saniye PowerShell başlatılmaz.
    - ``read()`` yalnızca gerçek sensörleri döndürür (tahmini kayıt içermez).
    """

    def __init__(self, ttl: float = 5.0, failure_ttl: float = 60.0) -> None:
        self.ttl = max(0.0, float(ttl))
        self.failure_ttl = max(0.0, float(failure_ttl))
        self._lock = threading.RLock()
        self._cache: list[dict[str, Any]] | None = None
        self._cache_time = 0.0
        self._failed_at: dict[str, float] = {}
        self._last_error: dict[str, str] = {}

    def invalidate(self, keep_failures: bool = False) -> None:
        """Sonuç önbelleğini (ve varsayılan olarak katman hata işaretlerini) sıfırlar."""
        with self._lock:
            self._cache = None
            self._cache_time = 0.0
            if not keep_failures:
                self._failed_at.clear()

    def _layer_available(self, name: str, now: float, force: bool) -> bool:
        if force:
            return True
        failed_at = self._failed_at.get(name)
        if failed_at is None:
            return True
        return (now - failed_at) >= self.failure_ttl

    def _run_layer(
        self,
        name: str,
        func: Callable[[], list[dict[str, Any]]],
        now: float,
        force: bool,
    ) -> list[dict[str, Any]]:
        if not self._layer_available(name, now, force):
            return []
        try:
            raw_items = func()
            items = dedupe_sensors(raw_items)
        except Exception as exc:
            self._failed_at[name] = now
            self._last_error[name] = str(exc)
            log.debug("Termal katman '%s' hata verdi: %s", name, exc)
            return []
        if items:
            self._failed_at.pop(name, None)
            self._last_error.pop(name, None)
        else:
            self._failed_at[name] = now
        return items

    @staticmethod
    def _has_gpu_sensor(items: list[dict[str, Any]]) -> bool:
        for item in items:
            if item.get("kind") == "gpu":
                return True
            low = str(item.get("label") or "").casefold()
            if any(key in low for key in ("gpu", "radeon", "nvidia", "geforce", "graphics")):
                return True
        return False

    def _collect(self, now: float, force: bool, include_nvidia: bool) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        # 1) Hızlı psutil katmanı
        results = self._run_layer("psutil", read_psutil_temps, now, force)

        # 2+3) ACPI + termal bölge sayaçları + Libre/OpenHardwareMonitor (tek CIM çağrısı)
        if not results:
            results = self._run_layer("cim", read_windows_cim_temps, now, force)

        # 4) Tüm katmanları yeniden deneyen PowerShell yedeği
        if not results:
            results = self._run_layer("powershell", read_powershell_thermal, now, force)

        # NVIDIA GPU sıcaklığı (başka GPU sensörü yoksa)
        if include_nvidia and not self._has_gpu_sensor(results):
            nvidia_items = self._run_layer("nvidia", read_nvidia_gpu_temps, now, force)
            if nvidia_items:
                results = dedupe_sensors(results + nvidia_items)

        return dedupe_sensors(results)

    def read(self, force: bool = False, include_nvidia: bool = True) -> list[dict[str, Any]]:
        """Gerçek sensörleri döndürür; hiçbir zaman exception sızdırmaz, tahmini kayıt eklemez."""
        with self._lock:
            try:
                now = time.monotonic()
                if (
                    not force
                    and self._cache is not None
                    and (now - self._cache_time) < self.ttl
                ):
                    return copy.deepcopy(self._cache)
                results = self._collect(now, force, include_nvidia)
                self._cache = dedupe_sensors(results)
                self._cache_time = time.monotonic()
                return copy.deepcopy(self._cache)
            except Exception as exc:  # pragma: no cover - beklenmeyen hata
                log.debug("Termal okuma başarısız: %s", exc)
                return []

    def read_with_fallback(
        self,
        cpu_percent: Any = 0.0,
        memory_percent: Any = 0.0,
        disk_busy: Any = None,
        disk_percent: Any = 0.0,
        force: bool = False,
        include_nvidia: bool = True,
    ) -> list[dict[str, Any]]:
        """Gerçek sensör varsa onları, yoksa açıkça işaretli tahmini kaydı döndürür."""
        try:
            sensors = self.read(force=force, include_nvidia=include_nvidia)
            return ensure_thermal_sensors(
                sensors,
                cpu_percent,
                memory_percent,
                disk_busy=disk_busy,
                disk_percent=disk_percent,
            )
        except Exception as exc:  # pragma: no cover
            log.debug("Termal okuma + yedek başarısız: %s", exc)
            return [build_estimated_thermal(cpu_percent, memory_percent, disk_busy=disk_busy, disk_percent=disk_percent)]
