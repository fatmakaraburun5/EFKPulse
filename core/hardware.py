"""Donanım envanteri ve sensör bilgileri.

Sık değişmeyen donanım bilgileri PowerShell CIM + psutil + kayıt defteri ile
toplanır ve önbelleğe alınır. Sıcaklık sensörleri sürücüye bağlı olarak
bulunmayabilir; bu durumda açıkça ``available: False`` raporlanır.
"""
from __future__ import annotations

import copy
import ctypes
import logging
import os
import platform
import socket
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from .thermal import ThermalReader, read_nvidia_gpu_temps as _thermal_nvidia_gpu_temps
from .util import (
    IS_WINDOWS,
    as_list,
    is_admin,
    parse_ps_date,
    parse_ps_json,
    run_ps,
    safe_float,
    safe_int,
)

log = logging.getLogger("efkpulse.hardware")

_INVENTORY_PS = r"""
$cs = Get-CimInstance Win32_ComputerSystem | Select-Object -First 1 Manufacturer,Model,TotalPhysicalMemory;
$bb = Get-CimInstance Win32_BaseBoard | Select-Object -First 1 Manufacturer,Product,Version;
$bios = Get-CimInstance Win32_BIOS | Select-Object -First 1 Manufacturer,SMBIOSBIOSVersion,ReleaseDate;
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1 Name,Manufacturer,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed,L2CacheSize,L3CacheSize,SocketDesignation;
$mem = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Manufacturer,PartNumber,Capacity,Speed,ConfiguredClockSpeed,DeviceLocator);
$gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,AdapterRAM,VideoProcessor,CurrentHorizontalResolution,CurrentVerticalResolution,CurrentRefreshRate);
$os = Get-CimInstance Win32_OperatingSystem | Select-Object -First 1 Caption,Version,BuildNumber,OSArchitecture,InstallDate,LastBootUpTime;
$bat = @(Get-CimInstance Win32_Battery | Select-Object Name,EstimatedChargeRemaining,BatteryStatus,DesignCapacity,FullChargeCapacity);
$net = @(Get-CimInstance Win32_NetworkAdapter -Filter "PhysicalAdapter=True" | Select-Object Name,MACAddress,NetConnectionID,Speed,Manufacturer);
$disk = @(Get-CimInstance Win32_DiskDrive | Select-Object Model,Size,InterfaceType,MediaType,FirmwareRevision,Status,Index);
$phys = @(Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,OperationalStatus,Size,BusType,DeviceId);
$rel = @(Get-PhysicalDisk | ForEach-Object { $d = $_; $r = $d | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; if ($null -ne $r) { [pscustomobject]@{ FriendlyName = $d.FriendlyName; DeviceId = $d.DeviceId; Temperature = $r.Temperature; Wear = $r.Wear; PowerOnHours = $r.PowerOnHours; ReadErrorsTotal = $r.ReadErrorsTotal; WriteErrorsTotal = $r.WriteErrorsTotal } } });
[pscustomobject]@{ cs = $cs; board = $bb; bios = $bios; cpu = $cpu; memory = $mem; gpu = $gpu; os = $os; battery = $bat; net = $net; disks = $disk; physical = $phys; reliability = $rel } | ConvertTo-Json -Depth 6 -Compress
"""

_THERMAL_READER = ThermalReader()


def reset_thermal_cache() -> None:
    """Termal okuyucu önbelleğini ve başarısız katman işaretlerini sıfırlar."""
    try:
        _THERMAL_READER.invalidate()
    except Exception:
        pass


def _registry_gpu_vram() -> dict[str, int]:
    """Kayıt defterinden ekran kartı adı -> toplam VRAM (bayt) eşlemesi."""
    result: dict[str, int] = {}
    if not IS_WINDOWS:
        return result
    try:
        import winreg

        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if not (sub.isdigit() and len(sub) == 4):
                    continue
                try:
                    with winreg.OpenKey(root, sub) as key:
                        try:
                            desc, _ = winreg.QueryValueEx(key, "DriverDesc")
                        except OSError:
                            continue
                        size = 0
                        for value_name in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                            try:
                                raw, reg_type = winreg.QueryValueEx(key, value_name)
                                if isinstance(raw, int):
                                    size = int(raw)
                                elif isinstance(raw, (bytes, bytearray)):
                                    size = int.from_bytes(raw[:8], "little")
                                if size > 0:
                                    break
                            except OSError:
                                continue
                        if size > 0:
                            result[str(desc).lower()] = size
                except OSError:
                    continue
    except Exception as exc:  # pragma: no cover
        log.debug("GPU VRAM kayıt defteri okunamadı: %s", exc)
    return result


def _volume_label(mountpoint: str) -> str:
    if not IS_WINDOWS:
        return ""
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        kernel32.GetVolumeInformationW.restype = wintypes.BOOL
        buf = ctypes.create_unicode_buffer(261)
        ok = kernel32.GetVolumeInformationW(mountpoint, buf, 261, None, None, None, None, 0)
        return buf.value if ok else ""
    except Exception:
        return ""


def read_thermal_zones() -> list[dict[str, Any]]:
    """Çok katmanlı okuyucudan gerçek sıcaklık sensörlerini döndürür.

    Tahmini yedek kayıt bu listede yer almaz; sensör yoksa boş liste dönebilir.
    """
    try:
        return _THERMAL_READER.read()
    except Exception:
        return []


def read_nvidia_gpu_temps() -> list[dict[str, Any]]:
    """Geriye dönük uyumluluk için NVIDIA GPU sıcaklığını core.thermal üzerinden okur."""
    return _thermal_nvidia_gpu_temps()


class HardwareInfo:
    """Donanım envanterini toplar ve TTL boyunca önbellekte tutar."""

    def __init__(self, cache_ttl: float = 120.0) -> None:
        self.cache_ttl = cache_ttl
        self._cache: dict[str, Any] | None = None
        self._cache_time = 0.0
        self._lock = threading.RLock()

    def peek(self) -> dict[str, Any] | None:
        """Toplama yapmadan önbellekteki son envanteri döndürür."""
        with self._lock:
            return copy.deepcopy(self._cache) if self._cache is not None else None

    def get(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._cache is not None and (time.time() - self._cache_time) < self.cache_ttl:
                return copy.deepcopy(self._cache)
            try:
                data = self._collect()
            except Exception as exc:  # pragma: no cover - beklenmeyen env hataları
                log.exception("Donanım bilgisi toplanamadı: %s", exc)
                data = self._minimal_fallback(str(exc))
            self._cache = data
            self._cache_time = time.time()
            return copy.deepcopy(data)

    # ------------------------------------------------------------------ toplama
    def _minimal_fallback(self, error: str | None = None) -> dict[str, Any]:
        mem = psutil.virtual_memory()
        return {
            "generatedAt": int(time.time() * 1000),
            "system": {"manufacturer": "", "model": platform.node()},
            "os": {
                "caption": f"{platform.system()} {platform.release()}",
                "version": platform.version(),
                "build": platform.version().split(".")[-1],
                "architecture": platform.machine(),
                "hostname": socket.gethostname(),
                "username": psutil.Process().username() if hasattr(psutil, "Process") else "",
                "installDate": None,
                "bootTime": psutil.boot_time(),
            },
            "motherboard": {},
            "bios": {},
            "cpu": {
                "name": platform.processor() or "İşlemci",
                "manufacturer": "",
                "cores": psutil.cpu_count(logical=False) or 1,
                "threads": psutil.cpu_count(logical=True) or 1,
                "maxClockMhz": 0,
                "l2CacheMb": 0,
                "l3CacheMb": 0,
                "socket": "",
                "architecture": platform.machine(),
            },
            "memory": {"totalBytes": mem.total, "modules": [], "moduleCount": 0},
            "gpus": [],
            "volumes": self._volumes(),
            "physicalDisks": [],
            "thermal": [],
            "battery": {"present": False},
            "network": [],
            "security": {"admin": is_admin()},
            "error": error,
        }

    def _collect(self) -> dict[str, Any]:
        raw = parse_ps_json(run_ps(_INVENTORY_PS, timeout=25), {})
        if not isinstance(raw, dict):
            raw = {}
        cs = raw.get("cs") or {}
        board = raw.get("board") or {}
        bios = raw.get("bios") or {}
        cpu = raw.get("cpu") or {}
        os_raw = raw.get("os") or {}

        # ---- İşlemci
        cpu_info = {
            "name": str(cpu.get("Name") or platform.processor() or "İşlemci").strip(),
            "manufacturer": str(cpu.get("Manufacturer") or "").strip(),
            "cores": safe_int(cpu.get("NumberOfCores"), psutil.cpu_count(logical=False) or 1),
            "threads": safe_int(cpu.get("NumberOfLogicalProcessors"), psutil.cpu_count(logical=True) or 1),
            "maxClockMhz": safe_int(cpu.get("MaxClockSpeed")),
            "l2CacheMb": round(safe_float(cpu.get("L2CacheSize")) / 1024.0, 1),
            "l3CacheMb": round(safe_float(cpu.get("L3CacheSize")) / 1024.0, 1),
            "socket": str(cpu.get("SocketDesignation") or "").strip(),
            "architecture": platform.machine(),
        }
        try:
            freq = psutil.cpu_freq()
            if freq:
                cpu_info["currentClockMhz"] = int(freq.current)
                if not cpu_info["maxClockMhz"]:
                    cpu_info["maxClockMhz"] = int(freq.max)
        except Exception:
            pass

        # ---- Bellek
        mem_mods: list[dict[str, Any]] = []
        for module in as_list(raw.get("memory")):
            if not isinstance(module, dict):
                continue
            mem_mods.append(
                {
                    "slot": str(module.get("DeviceLocator") or "").strip(),
                    "manufacturer": str(module.get("Manufacturer") or "").strip(),
                    "partNumber": str(module.get("PartNumber") or "").strip(),
                    "capacityBytes": safe_int(module.get("Capacity")),
                    "speedMhz": safe_int(module.get("Speed")),
                    "configuredMhz": safe_int(module.get("ConfiguredClockSpeed")),
                }
            )
        vm = psutil.virtual_memory()
        memory_info = {
            "totalBytes": safe_int(cs.get("TotalPhysicalMemory"), vm.total) or vm.total,
            "modules": mem_mods,
            "moduleCount": len(mem_mods),
        }
        try:
            smbios = psutil.virtual_memory()
            memory_info["totalBytes"] = smbios.total
        except Exception:
            pass

        # ---- Ekran kartları
        vram_map = _registry_gpu_vram()
        gpus: list[dict[str, Any]] = []
        for g in as_list(raw.get("gpu")):
            if not isinstance(g, dict):
                continue
            name = str(g.get("Name") or "Ekran Kartı").strip()
            vram = vram_map.get(name.lower(), 0)
            if not vram:
                vram = safe_int(g.get("AdapterRAM"))
            res_w = safe_int(g.get("CurrentHorizontalResolution"))
            res_h = safe_int(g.get("CurrentVerticalResolution"))
            gpus.append(
                {
                    "name": name,
                    "vramTotalBytes": vram,
                    "driverVersion": str(g.get("DriverVersion") or "").strip(),
                    "processor": str(g.get("VideoProcessor") or "").strip(),
                    "resolution": f"{res_w} × {res_h}" if res_w and res_h else None,
                    "refreshRate": safe_int(g.get("CurrentRefreshRate")) or None,
                }
            )

        # ---- Fiziksel diskler + güvenilirlik sayaçları
        rel_by_name: dict[str, dict[str, Any]] = {}
        for rel in as_list(raw.get("reliability")):
            if isinstance(rel, dict) and rel.get("FriendlyName"):
                rel_by_name[str(rel["FriendlyName"])] = rel
        disks_raw = as_list(raw.get("disks"))
        physical: list[dict[str, Any]] = []
        for idx, p in enumerate(as_list(raw.get("physical"))):
            if not isinstance(p, dict):
                continue
            name = str(p.get("FriendlyName") or f"Disk {idx + 1}").strip()
            rel = rel_by_name.get(name, {})
            health = str(p.get("HealthStatus") or "Unknown")
            health_tr = {"Healthy": "Sağlıklı", "Warning": "Uyarı", "Unhealthy": "Sorunlu"}.get(health, health)
            interface = ""
            firmware = ""
            if idx < len(disks_raw) and isinstance(disks_raw[idx], dict):
                interface = str(disks_raw[idx].get("InterfaceType") or "")
                firmware = str(disks_raw[idx].get("FirmwareRevision") or "")
            temp_val = safe_float(rel.get("Temperature"), 0.0)
            physical.append(
                {
                    "name": name,
                    "mediaType": str(p.get("MediaType") or "Unspecified"),
                    "busType": str(p.get("BusType") or interface or ""),
                    "sizeBytes": safe_int(p.get("Size")),
                    "health": health_tr,
                    "healthRaw": health,
                    "temperatureC": round(temp_val, 1) if temp_val > 0 else None,
                    "wearPercent": safe_float(rel.get("Wear")) if rel.get("Wear") is not None else None,
                    "powerOnHours": safe_int(rel.get("PowerOnHours")) if rel.get("PowerOnHours") is not None else None,
                    "firmware": firmware,
                    "interface": interface,
                }
            )

        # ---- Batarya
        battery: dict[str, Any] = {"present": False}
        ps_battery = None
        try:
            ps_battery = psutil.sensors_battery()
        except Exception:
            ps_battery = None
        bat_raw = next((b for b in as_list(raw.get("battery")) if isinstance(b, dict)), None)
        if ps_battery is not None or bat_raw:
            battery = {
                "present": True,
                "name": str((bat_raw or {}).get("Name") or "Batarya").strip(),
                "percent": round(ps_battery.percent, 1) if ps_battery is not None else safe_float((bat_raw or {}).get("EstimatedChargeRemaining")),
                "plugged": bool(ps_battery.power_plugged) if ps_battery is not None else None,
                "designCapacity": safe_int((bat_raw or {}).get("DesignCapacity")) or None,
                "fullChargeCapacity": safe_int((bat_raw or {}).get("FullChargeCapacity")) or None,
                "status": "Şarjda" if (ps_battery and ps_battery.power_plugged) else "Pil ile çalışıyor",
            }

        # ---- Ağ bağdaştırıcıları
        addrs = {}
        try:
            addrs = psutil.net_if_addrs()
            stats = psutil.net_if_stats()
        except Exception:
            stats = {}
        network: list[dict[str, Any]] = []
        for adapter in as_list(raw.get("net")):
            if not isinstance(adapter, dict):
                continue
            mac = str(adapter.get("MACAddress") or "").strip()
            if not mac:
                continue
            conn_name = str(adapter.get("NetConnectionID") or "").strip()
            iface_key = conn_name if conn_name in addrs else None
            ipv4: list[str] = []
            ipv6: list[str] = []
            if iface_key:
                for addr in addrs.get(iface_key, []):
                    if getattr(addr, "family", None) == socket.AF_INET and addr.address:
                        ipv4.append(addr.address)
                    elif getattr(addr, "family", None) == socket.AF_INET6 and addr.address:
                        ipv6.append(addr.address.split("%")[0])
            st = stats.get(iface_key) if iface_key else None
            speed_bps = safe_float(adapter.get("Speed"), 0.0)
            speed_mbps = round(speed_bps / 1_000_000.0) if speed_bps > 0 else (safe_int(getattr(st, "speed", 0)) if st else 0)
            network.append(
                {
                    "name": conn_name or str(adapter.get("Name") or "Ağ Bağdaştırıcısı").strip(),
                    "description": str(adapter.get("Name") or "").strip(),
                    "manufacturer": str(adapter.get("Manufacturer") or "").strip(),
                    "mac": mac.upper(),
                    "ipv4": ipv4,
                    "ipv6": ipv6[:2],
                    "speedMbps": speed_mbps,
                    "isUp": bool(getattr(st, "isup", False)) if st is not None else bool(ipv4),
                }
            )
        network.sort(key=lambda a: (not a["isUp"], a["name"].lower()))

        # ---- İşletim sistemi
        os_info = {
            "caption": str(os_raw.get("Caption") or f"{platform.system()} {platform.release()}").strip(),
            "version": str(os_raw.get("Version") or platform.version()).strip(),
            "build": str(os_raw.get("BuildNumber") or platform.version().split(".")[-1]).strip(),
            "architecture": str(os_raw.get("OSArchitecture") or platform.machine()).strip(),
            "hostname": socket.gethostname(),
            "username": _current_user(),
            "installDate": parse_ps_date(os_raw.get("InstallDate")),
            "bootTime": psutil.boot_time(),
        }

        return {
            "generatedAt": int(time.time() * 1000),
            "system": {
                "manufacturer": str(cs.get("Manufacturer") or "").strip(),
                "model": str(cs.get("Model") or "").strip(),
            },
            "os": os_info,
            "motherboard": {
                "manufacturer": str(board.get("Manufacturer") or "").strip(),
                "product": str(board.get("Product") or "").strip(),
                "version": str(board.get("Version") or "").strip(),
            },
            "bios": {
                "manufacturer": str(bios.get("Manufacturer") or "").strip(),
                "version": str(bios.get("SMBIOSBIOSVersion") or "").strip(),
                "releaseDate": parse_ps_date(bios.get("ReleaseDate")),
            },
            "cpu": cpu_info,
            "memory": memory_info,
            "gpus": gpus,
            "volumes": self._volumes(),
            "physicalDisks": physical,
            "thermal": read_thermal_zones(),
            "battery": battery,
            "network": network,
            "security": {"admin": is_admin()},
            "error": None,
        }

    def _volumes(self) -> list[dict[str, Any]]:
        volumes: list[dict[str, Any]] = []
        try:
            partitions = psutil.disk_partitions(all=False)
        except Exception:
            partitions = []
        for part in partitions:
            opts = (part.opts or "").lower()
            if "cdrom" in opts and not part.fstype:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except Exception:
                continue
            device = part.device.rstrip("\\")
            volumes.append(
                {
                    "device": device,
                    "mountpoint": part.mountpoint,
                    "label": _volume_label(part.mountpoint) or ("Sistem" if part.mountpoint.upper().startswith("C:") else "Birim"),
                    "fstype": part.fstype or "Bilinmiyor",
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "percent": round(usage.percent, 1),
                }
            )
        return volumes


def _current_user() -> str:
    try:
        return psutil.Process().username()
    except Exception:
        import getpass

        return getpass.getuser()
