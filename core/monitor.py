"""Gerçek zamanlı sistem izleme motoru.

Arka plan iş parçacığı saniyede bir örnek toplar; CPU, bellek, disk G/Ç,
ağ, GPU, sıcaklık, batarya ve sağlık puanını tek bir anlık görüntüde birleştirir.
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from collections import deque
from typing import Any

import psutil

from .gpu import GpuCollector
from .hardware import HardwareInfo, _volume_label, read_nvidia_gpu_temps, read_thermal_zones, reset_thermal_cache
from .thermal import build_estimated_thermal, dedupe_sensors
from .util import clamp, safe_float, safe_int

log = logging.getLogger("efkpulse.monitor")


def _cpu_name() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            return str(value).strip()
    except Exception:
        import platform

        return platform.processor() or "İşlemci"


class SystemMonitor:
    HISTORY_LENGTH = 90

    def __init__(self, hardware: HardwareInfo | None = None, interval: float = 1.0) -> None:
        self.interval = interval
        self._hardware = hardware or HardwareInfo()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._static_loaded = False
        self._gpu_collector = GpuCollector()
        self._history: deque[dict[str, Any]] = deque(maxlen=self.HISTORY_LENGTH)

        self._cpu_cores = psutil.cpu_count(logical=False) or 1
        self._cpu_threads = psutil.cpu_count(logical=True) or 1
        self._cpu_max_mhz = 0
        try:
            freq = psutil.cpu_freq()
            if freq:
                self._cpu_max_mhz = int(freq.max)
        except Exception:
            pass
        self._cpu_label = _cpu_name()

        self._boot_time = psutil.boot_time()
        self._prev_perf = time.perf_counter()
        self._prev_disk_io: dict[str, Any] = {}
        self._prev_net: Any = None
        self._volumes: list[dict[str, Any]] = []
        self._volumes_ts = 0.0
        self._thermal: list[dict[str, Any]] = []
        self._thermal_ts = 0.0
        self._connections = {"established": 0, "listening": 0}
        self._connections_ts = 0.0
        self._gpu_info: dict[str, Any] = {"name": "Ekran Kartı", "memoryTotal": None}
        self._gpu_last = {"usage": None, "memoryUsed": None, "engine": None}
        self._snapshot: dict[str, Any] = self._empty_snapshot()
        self._sampled_once = False

    # --------------------------------------------------------------- yaşam döngüsü
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._prime()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="EFKPulse-Monitor", daemon=True)
        self._thread.start()
        threading.Thread(target=self._load_static, name="EFKPulse-Hardware", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._gpu_collector.close()

    def _load_static(self) -> None:
        try:
            info = self._hardware.get()
            gpu_name = "Ekran Kartı"
            vram = None
            gpus = info.get("gpus") or []
            if gpus:
                gpu_name = gpus[0].get("name") or gpu_name
                vram = gpus[0].get("vramTotalBytes") or None
            cpu = info.get("cpu") or {}
            with self._lock:
                self._gpu_info = {"name": gpu_name, "memoryTotal": vram}
                if cpu.get("name"):
                    self._cpu_label = cpu["name"]
                if cpu.get("cores"):
                    self._cpu_cores = int(cpu["cores"])
                if cpu.get("threads"):
                    self._cpu_threads = int(cpu["threads"])
                if cpu.get("maxClockMhz"):
                    self._cpu_max_mhz = int(cpu["maxClockMhz"])
                self._static_loaded = True
                if self._snapshot:
                    self._snapshot["cpu"]["name"] = self._cpu_label
                    self._snapshot["cpu"]["cores"] = self._cpu_cores
                    self._snapshot["cpu"]["threads"] = self._cpu_threads
                    self._snapshot["cpu"]["maxClockMhz"] = self._cpu_max_mhz
                    self._snapshot["gpu"]["name"] = self._gpu_info["name"]
                    self._snapshot["gpu"]["memoryTotal"] = self._gpu_info["memoryTotal"]
        except Exception as exc:  # pragma: no cover
            log.debug("Statik donanım bilgisi yüklenemedi: %s", exc)

    def _prime(self) -> None:
        try:
            psutil.cpu_percent(interval=None, percpu=True)
            self._prev_disk_io = psutil.disk_io_counters(perdisk=True) or {}
            self._prev_net = psutil.net_io_counters()
            self._prev_perf = time.perf_counter()
            self._gpu_collector.sample()
        except Exception as exc:  # pragma: no cover
            log.debug("İzleme başlangıç değerleri alınamadı: %s", exc)
        self._sample(silent=True)

    def _run(self) -> None:
        next_tick = time.perf_counter() + self.interval
        while not self._stop.is_set():
            wait = next_tick - time.perf_counter()
            if wait > 0.02:
                if self._stop.wait(wait):
                    break
            else:
                # Sistem uykudan döndüyse veya örnekleme geciktiyse takvimi sıfırla.
                next_tick = time.perf_counter()
            try:
                self._sample()
            except Exception as exc:  # pragma: no cover
                log.exception("İzleme örneklemesi başarısız: %s", exc)
            next_tick += self.interval
            now = time.perf_counter()
            if next_tick < now - self.interval * 2:
                next_tick = now + self.interval

    # --------------------------------------------------------------- örnekleme
    def _read_volumes(self) -> list[dict[str, Any]]:
        volumes: list[dict[str, Any]] = []
        try:
            parts = psutil.disk_partitions(all=False)
        except Exception:
            parts = []
        for part in parts:
            opts = (part.opts or "").lower()
            if "cdrom" in opts and not part.fstype:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except Exception:
                continue
            device = part.device.rstrip("\\")
            cached_label = next((v.get("label") for v in self._volumes if v.get("device") == device and v.get("label")), None)
            volumes.append(
                {
                    "device": device,
                    "mountpoint": part.mountpoint,
                    "label": cached_label or _volume_label(part.mountpoint) or ("Sistem" if part.mountpoint.upper().startswith("C:") else "Birim"),
                    "fstype": part.fstype or "",
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "percent": round(usage.percent, 1),
                }
            )
        return volumes

    def _refresh_thermal(self, now: float) -> None:
        if now - self._thermal_ts < 5.0 and self._thermal_ts > 0:
            return
        self._thermal_ts = now
        try:
            zones = read_thermal_zones()
        except Exception:
            zones = []
        # Gerçek sensörleri tekilleştir; sentetik/tahmini kayıtlar bu önbelleğe girmez.
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for zone in zones or []:
            if not isinstance(zone, dict) or zone.get("estimated"):
                continue
            label = str(zone.get("label") or "").strip()
            if not label:
                continue
            key = label.casefold()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(dict(zone))
        zones = cleaned
        lower_joined = " ".join(seen)
        # ACPI/WMI sensörü yoksa NVIDIA sürücüsünden GPU sıcaklığı denenir.
        if "gpu" not in lower_joined and "radeon" not in lower_joined and "nvidia" not in lower_joined and "geforce" not in lower_joined:
            try:
                for item in read_nvidia_gpu_temps():
                    if not isinstance(item, dict) or item.get("estimated"):
                        continue
                    key = str(item.get("label", "")).strip().casefold()
                    if key and key not in seen:
                        enriched = dedupe_sensors([item])
                        if enriched:
                            seen.add(key)
                            zones.append(enriched[0])
            except Exception:
                pass
        cached = self._hardware.peek()
        if cached:
            for disk in cached.get("physicalDisks") or []:
                temp = disk.get("temperatureC")
                if temp is not None:
                    label = f"{disk.get('name', 'Disk')} (Disk)"
                    key = label.casefold()
                    if key not in seen:
                        enriched = dedupe_sensors(
                            [{"label": label, "value": temp, "source": "Storage Reliability", "kind": "disk"}]
                        )
                        if enriched:
                            seen.add(key)
                            zones.append(enriched[0])
        self._thermal = zones

    @staticmethod
    def _sensor_kind(label: str) -> str:
        low = str(label or "").lower()
        if any(k in low for k in ("tahmini", "yük ısısı", "estimated")):
            return "cpu"
        if any(k in low for k in ("cpu", "package", "core", "tctl", "tdie", "k10temp", "ryzen", "intel")):
            return "cpu"
        if any(k in low for k in ("gpu", "radeon", "nvidia", "geforce", "graphics")):
            return "gpu"
        if any(k in low for k in ("disk", "nvme", "ssd", "hdd", "drive", "storage")):
            return "disk"
        return "other"

    @staticmethod
    def _fmt_bytes(value: float) -> str:
        n = max(0.0, float(value or 0.0))
        units = ["B", "KB", "MB", "GB", "TB"]
        idx = 0
        while n >= 1024 and idx < len(units) - 1:
            n /= 1024.0
            idx += 1
        if idx == 0:
            return f"{int(n)} B"
        return f"{n:.1f} {units[idx]}".replace(".", ",")

    def _compute_hotspot(
        self,
        cpu_total: float,
        per_core: list[float],
        memory_percent: float,
        memory_used: int,
        memory_total: int,
        gpu: dict[str, Any],
        disk_busy: float | None,
        volumes: list[dict[str, Any]],
        thermal: list[dict[str, Any]],
        read_bps: float,
        write_bps: float,
    ) -> dict[str, Any]:
        """En çok zorlanan ve/veya en çok ısınan bileşeni belirler."""
        def temp_kind(item: dict[str, Any]) -> str:
            stored = str(item.get("kind") or "").strip().casefold()
            if stored in ("cpu", "gpu", "disk"):
                return stored
            return self._sensor_kind(item.get("label", ""))

        cpu_temps = [safe_float(t.get("value"), 0.0) for t in thermal if temp_kind(t) == "cpu"]
        gpu_temps = [safe_float(t.get("value"), 0.0) for t in thermal if temp_kind(t) == "gpu"]
        disk_temps = [safe_float(t.get("value"), 0.0) for t in thermal if temp_kind(t) == "disk"]
        cpu_temp = max(cpu_temps) if cpu_temps else None
        gpu_temp = max(gpu_temps) if gpu_temps else None
        disk_temp = max(disk_temps) if disk_temps else None

        candidates: list[dict[str, Any]] = []
        if per_core:
            top_idx = max(range(len(per_core)), key=lambda i: per_core[i])
            top_load = float(per_core[top_idx])
            avg_core = sum(per_core) / len(per_core)
            candidates.append(
                {
                    "type": "cpu-core",
                    "icon": "cpu",
                    "title": f"CPU Çekirdek #{top_idx + 1}",
                    "subtitle": "İşlemci",
                    "loadPercent": round(top_load, 1),
                    "temperature": round(cpu_temp, 1) if cpu_temp is not None else None,
                    "detail": f"Toplam CPU %{cpu_total:.0f} · çekirdek ortalaması %{avg_core:.0f}",
                    "extra": f"{len(per_core)} mantıksal çekirdek",
                }
            )
        else:
            candidates.append(
                {
                    "type": "cpu-core", "icon": "cpu", "title": "İşlemci", "subtitle": "İşlemci",
                    "loadPercent": round(cpu_total, 1), "temperature": round(cpu_temp, 1) if cpu_temp is not None else None,
                    "detail": "Toplam CPU yükü", "extra": "",
                }
            )

        if gpu.get("usage") is not None:
            vram = ""
            if gpu.get("memoryUsed") is not None:
                vram = f"VRAM {self._fmt_bytes(gpu['memoryUsed'])}"
                if gpu.get("memoryTotal"):
                    vram += f" / {self._fmt_bytes(gpu['memoryTotal'])}"
            candidates.append(
                {
                    "type": "gpu", "icon": "gauge", "title": gpu.get("name") or "Ekran Kartı", "subtitle": "Ekran Kartı",
                    "loadPercent": round(float(gpu["usage"]), 1),
                    "temperature": round(gpu_temp, 1) if gpu_temp is not None else None,
                    "detail": " · ".join(x for x in (vram, f"motor: {gpu['engine']}" if gpu.get("engine") else "") if x) or "GPU kullanımı",
                    "extra": "PDH sayacı",
                }
            )

        rate_total = max(0.0, read_bps + write_bps)
        disk_load = float(disk_busy) if disk_busy is not None else min(100.0, (rate_total / (40.0 * 1024 * 1024)) * 100.0)
        busiest = max(volumes, key=lambda v: v.get("percent", 0.0)) if volumes else None
        disk_title = f"{busiest.get('device', 'C:')} Diski" if busiest else "Disk G/Ç"
        disk_detail = f"Okuma {self._fmt_bytes(read_bps)}/sn · Yazma {self._fmt_bytes(write_bps)}/sn"
        if busiest:
            disk_detail += f" · %{safe_float(busiest.get('percent'), 0.0):.0f} dolu"
        candidates.append(
            {
                "type": "disk", "icon": "hard-drive", "title": disk_title, "subtitle": "Depolama",
                "loadPercent": round(clamp(disk_load, 0, 100), 1),
                "temperature": round(disk_temp, 1) if disk_temp is not None else None,
                "detail": disk_detail, "extra": "Disk meşguliyeti" if disk_busy is not None else "G/Ç hızından tahmin",
            }
        )
        if memory_percent >= 85.0:
            candidates.append(
                {
                    "type": "memory", "icon": "memory", "title": "Sistem Belleği", "subtitle": "RAM",
                    "loadPercent": round(memory_percent, 1), "temperature": None,
                    "detail": f"{self._fmt_bytes(memory_used)} / {self._fmt_bytes(memory_total)} kullanımda",
                    "extra": f"%{memory_percent:.0f} doluluk",
                }
            )

        def score(c: dict[str, Any]) -> float:
            temp = c.get("temperature")
            bonus = max(0.0, (float(temp) - 55.0) * 1.15) if temp is not None else 0.0
            weight = 0.95 if c["type"] == "memory" else 1.0
            return float(c["loadPercent"]) * weight + bonus

        winner = max(candidates, key=score)
        reason = "Anlık en yüksek donanım yükü"
        if winner.get("temperature") is not None and winner["temperature"] >= 75:
            reason = "En yüksek sıcaklık ve yük bileşimi"
        elif winner["loadPercent"] < 25:
            reason = "Sistem şu an rahat görünüyor; yine de en yüksek bileşen"
        result = dict(winner)
        result["reason"] = reason
        result["candidates"] = [
            {"type": c["type"], "title": c["title"], "loadPercent": c["loadPercent"], "temperature": c["temperature"], "score": round(score(c), 1)}
            for c in candidates
        ]
        return result

    def _refresh_connections(self, now: float) -> None:
        if now - self._connections_ts < 4.0 and self._connections_ts > 0:
            return
        self._connections_ts = now
        try:
            conns = psutil.net_connections(kind="inet")
            established = sum(1 for c in conns if c.status == psutil.CONN_ESTABLISHED)
            listening = sum(1 for c in conns if c.status == psutil.CONN_LISTEN)
            self._connections = {"established": established, "listening": listening}
        except Exception:
            pass

    def _empty_snapshot(self) -> dict[str, Any]:
        return {
            "ts": int(time.time() * 1000),
            "cpu": {
                "percent": 0.0,
                "perCore": [],
                "cores": self._cpu_cores,
                "threads": self._cpu_threads,
                "freqMhz": 0,
                "maxClockMhz": self._cpu_max_mhz,
                "name": self._cpu_label,
            },
            "memory": {"total": 0, "used": 0, "available": 0, "percent": 0.0, "swapTotal": 0, "swapUsed": 0, "swapPercent": 0.0},
            "disks": [],
            "diskIo": {"readBps": 0.0, "writeBps": 0.0, "readBytes": 0, "writeBytes": 0, "busyPercent": None},
            "network": {"upBps": 0.0, "downBps": 0.0, "sent": 0, "recv": 0, "established": 0, "listening": 0},
            "gpu": {"name": "Ekran Kartı", "usage": None, "memoryUsed": None, "memoryTotal": None, "engine": None, "available": False},
            "thermal": [],
            "thermalEstimated": False,
            "hotspot": None,
            "battery": {"present": False},
            "uptime": 0.0,
            "bootTime": self._boot_time,
            "processCount": 0,
            "health": {"score": 100, "label": "Mükemmel", "factors": []},
        }

    def _health(self, cpu: float, mem: float, disk_percent: float, thermal: list[dict[str, Any]]) -> dict[str, Any]:
        score = 100.0
        factors: list[dict[str, str]] = []

        def add(label: str, detail: str, status: str) -> None:
            factors.append({"label": label, "detail": detail, "status": status})

        if cpu >= 85:
            score -= 18
            add("İşlemci", f"Yoğun yük: %{cpu:.0f}", "bad")
        elif cpu >= 65:
            score -= 9
            add("İşlemci", f"Yüksek yük: %{cpu:.0f}", "warn")
        elif cpu >= 40:
            score -= 3
            add("İşlemci", f"Orta yük: %{cpu:.0f}", "warn")
        else:
            add("İşlemci", f"Rahat: %{cpu:.0f}", "good")

        if mem >= 90:
            score -= 22
            add("Bellek", f"Kritik doluluk: %{mem:.0f}", "bad")
        elif mem >= 80:
            score -= 12
            add("Bellek", f"Yüksek doluluk: %{mem:.0f}", "warn")
        elif mem >= 65:
            score -= 4
            add("Bellek", f"Normal: %{mem:.0f}", "good")
        else:
            add("Bellek", f"Ferah: %{mem:.0f}", "good")

        if disk_percent >= 92:
            score -= 15
            add("Disk", f"Alan azalıyor: %{disk_percent:.0f} dolu", "bad")
        elif disk_percent >= 82:
            score -= 7
            add("Disk", f"Doluluk yüksek: %{disk_percent:.0f}", "warn")
        else:
            add("Disk", f"Sağlıklı: %{disk_percent:.0f} dolu", "good")

        if thermal:
            hottest = max(item.get("value", 0.0) for item in thermal)
            if hottest >= 88:
                score -= 20
                add("Sıcaklık", f"Yüksek: {hottest:.0f} °C", "bad")
            elif hottest >= 78:
                score -= 10
                add("Sıcaklık", f"Ilık: {hottest:.0f} °C", "warn")
            else:
                add("Sıcaklık", f"Normal: {hottest:.0f} °C", "good")
        else:
            add("Sıcaklık", "Sensör verisi yok", "info")

        score = int(round(clamp(score, 5, 100)))
        if score >= 85:
            label = "Mükemmel"
        elif score >= 70:
            label = "İyi"
        elif score >= 50:
            label = "Orta"
        else:
            label = "Dikkat"
        return {"score": score, "label": label, "factors": factors}

    def _sample(self, silent: bool = False) -> None:
        now = time.perf_counter()
        dt = max(0.15, now - self._prev_perf)
        self._prev_perf = now

        # CPU
        try:
            per_cpu = psutil.cpu_percent(interval=None, percpu=True) or []
        except Exception:
            per_cpu = []
        per_cpu_rounded = [round(clamp(float(v)), 1) for v in per_cpu]
        cpu_total = sum(per_cpu_rounded) / len(per_cpu_rounded) if per_cpu_rounded else 0.0
        freq_mhz = 0
        try:
            freq = psutil.cpu_freq()
            if freq:
                freq_mhz = int(freq.current)
        except Exception:
            pass

        # Bellek
        vm = psutil.virtual_memory()
        sm = psutil.swap_memory()

        # Disk G/Ç
        read_bps = write_bps = 0.0
        disk_total_read = disk_total_write = 0
        try:
            disk_io = psutil.disk_io_counters(perdisk=True) or {}
            for name, cur in disk_io.items():
                prev = self._prev_disk_io.get(name)
                disk_total_read += safe_int(getattr(cur, "read_bytes", 0))
                disk_total_write += safe_int(getattr(cur, "write_bytes", 0))
                if prev is not None:
                    read_bps += max(0.0, (cur.read_bytes - prev.read_bytes) / dt)
                    write_bps += max(0.0, (cur.write_bytes - prev.write_bytes) / dt)
            self._prev_disk_io = disk_io
        except Exception:
            pass

        # Ağ
        up_bps = down_bps = 0.0
        sent_total = recv_total = 0
        try:
            net = psutil.net_io_counters()
            if net is not None:
                sent_total, recv_total = int(net.bytes_sent), int(net.bytes_recv)
                prev_net = self._prev_net
                if prev_net is not None:
                    up_bps = max(0.0, (net.bytes_sent - prev_net.bytes_sent) / dt)
                    down_bps = max(0.0, (net.bytes_recv - prev_net.bytes_recv) / dt)
                self._prev_net = net
        except Exception:
            pass

        # GPU
        gpu_sample = self._gpu_collector.sample()
        if gpu_sample.get("usage") is not None:
            self._gpu_last = gpu_sample

        # Termal + bağlantılar (seyrek)
        self._refresh_thermal(now)
        self._refresh_connections(now)

        # Birimler (5 saniyede bir)
        if not self._volumes or now - self._volumes_ts >= 5.0:
            self._volumes_ts = now
            self._volumes = self._read_volumes()
        volumes = copy.deepcopy(self._volumes)

        # Batarya
        battery: dict[str, Any] = {"present": False}
        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                battery = {
                    "present": True,
                    "percent": round(float(bat.percent), 1),
                    "plugged": bool(bat.power_plugged),
                    "timeLeftMinutes": None if bat.secsleft in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) or bat.secsleft < 0 else int(bat.secsleft // 60),
                }
        except Exception:
            pass

        with self._lock:
            gpu_info = dict(self._gpu_info)
            thermal = copy.deepcopy(self._thermal)
            connections = dict(self._connections)
            cpu_name = self._cpu_label
            cores, threads, max_mhz = self._cpu_cores, self._cpu_threads, self._cpu_max_mhz

        disk_percent = max([v.get("percent", 0.0) for v in volumes] or [0.0])
        disk_busy = gpu_sample.get("diskBusy")

        # Gerçek sensör yoksa (veya yalnızca sentetik varsa) sistem yüküne dayalı
        # açıkça işaretli tahmini kaydı ekle; gerçek veri varsa sentetik eklenmez.
        real_thermal = [item for item in thermal if isinstance(item, dict) and not item.get("estimated")]
        thermal_estimated = False
        if real_thermal:
            thermal = real_thermal
        else:
            try:
                thermal = [
                    build_estimated_thermal(
                        cpu_total,
                        float(vm.percent),
                        disk_busy=disk_busy,
                        disk_percent=float(disk_percent),
                    )
                ]
            except Exception:
                thermal = [
                    {
                        "label": "Tahmini Yük Isısı",
                        "value": 42.0,
                        "source": "Yük Tahmini",
                        "estimated": True,
                        "kind": "cpu",
                    }
                ]
            thermal_estimated = True

        health = self._health(cpu_total, float(vm.percent), float(disk_percent), thermal)

        gpu_dict = {
            "name": gpu_info.get("name") or "Ekran Kartı",
            "usage": gpu_sample.get("usage"),
            "memoryUsed": gpu_sample.get("memoryUsed"),
            "memoryTotal": gpu_info.get("memoryTotal"),
            "engine": gpu_sample.get("engine"),
            "available": gpu_sample.get("usage") is not None,
        }
        hotspot = self._compute_hotspot(
            cpu_total, per_cpu_rounded, float(vm.percent), int(vm.total - vm.available), int(vm.total),
            gpu_dict, disk_busy, volumes, thermal, read_bps, write_bps,
        )

        snapshot: dict[str, Any] = {
            "ts": int(time.time() * 1000),
            "cpu": {
                "percent": round(cpu_total, 1),
                "perCore": per_cpu_rounded,
                "cores": cores,
                "threads": threads,
                "freqMhz": freq_mhz,
                "maxClockMhz": max_mhz,
                "name": cpu_name,
            },
            "memory": {
                "total": int(vm.total),
                "used": int(vm.total - vm.available),
                "available": int(vm.available),
                "percent": round(float(vm.percent), 1),
                "swapTotal": int(sm.total),
                "swapUsed": int(sm.used),
                "swapPercent": round(float(sm.percent), 1),
            },
            "disks": volumes,
            "diskIo": {
                "readBps": round(read_bps, 0),
                "writeBps": round(write_bps, 0),
                "readBytes": disk_total_read,
                "writeBytes": disk_total_write,
                "busyPercent": disk_busy,
            },
            "network": {
                "upBps": round(up_bps, 0),
                "downBps": round(down_bps, 0),
                "sent": sent_total,
                "recv": recv_total,
                "established": connections.get("established", 0),
                "listening": connections.get("listening", 0),
            },
            "gpu": gpu_dict,
            "thermal": thermal,
            "thermalEstimated": thermal_estimated,
            "hotspot": hotspot,
            "battery": battery,
            "uptime": round(max(0.0, time.time() - self._boot_time), 0),
            "bootTime": self._boot_time,
            "processCount": len(psutil.pids()),
            "health": health,
        }

        history_entry = {
            "t": snapshot["ts"],
            "cpu": snapshot["cpu"]["percent"],
            "mem": snapshot["memory"]["percent"],
            "diskR": round(read_bps, 0),
            "diskW": round(write_bps, 0),
            "netUp": round(up_bps, 0),
            "netDown": round(down_bps, 0),
            "gpu": gpu_dict["usage"] if gpu_dict["usage"] is not None else 0.0,
        }

        with self._lock:
            self._snapshot = snapshot
            if not silent or self._sampled_once:
                self._history.append(history_entry)
            self._sampled_once = True

    # --------------------------------------------------------------- dış API
    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            result = copy.deepcopy(self._snapshot)
            result["history"] = [dict(item) for item in self._history]
        return result

    def get_latest(self) -> dict[str, Any]:
        with self._lock:
            result = copy.deepcopy(self._snapshot)
        return result

    def sample_now(self) -> dict[str, Any]:
        """Anlık yeni bir örneklem alır (ör. 'Her Şeyi Yeniden Test Et')."""
        try:
            self._sample()
        except Exception as exc:  # pragma: no cover
            log.debug("Anlık örnekleme başarısız: %s", exc)
        return self.get_latest()

    def refresh_sensors_now(self) -> dict[str, Any]:
        """Termal sensör önbelleğini sıfırlayıp yeni örneklem alır."""
        self._thermal_ts = 0.0
        try:
            reset_thermal_cache()
        except Exception:
            pass
        try:
            self._sample()
        except Exception as exc:  # pragma: no cover
            log.debug("Sensör yenileme başarısız: %s", exc)
        return self.get_latest()
