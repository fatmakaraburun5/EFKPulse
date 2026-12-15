"""EFKPulse Total Benchmark motoru.

Tüm sistemi gerçek ölçümlerle tarayan, arka planda çalışabilen ve canlı
ilerleme bildirebilen benchmark servisi. Ölçüm bölümleri:

* CPU: tek çekirdek saf Python iş yükü, çok çekirdek süreç havuzu, yük örnekleme,
  termal sensör okuma.
* Bellek: okuma/yazma/kopyalama bant genişliği, küçük erişim gecikmesi, baskı.
* Diskler: güvenli geçici klasörde yazma/okuma hızı ve gecikme; her zaman temizlik.
* Ağ: aktif trafik, isteğe bağlı HTTP indirme testi, çoklu hedefe ping.
* Sistem: işletim sistemi, süreçler, tarayıcılar ve (varsa) bakım önbellek özeti.

Modül tek başına çalıştırılabilir; dış bağımlılık olarak yalnızca ``psutil``
kullanır. Windows'ta çok çekirdek ölçümü ``spawn`` tabanlı süreç havuzuyla
yapıldığından tüm işçi fonksiyonları modül düzeyinde (picklable) tanımlanmıştır.
"""
from __future__ import annotations

import concurrent.futures
import copy
import ipaddress
import json
import logging
import math
import multiprocessing
import os
import platform
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zlib
from typing import Any

import psutil

log = logging.getLogger("efkpulse.benchmark")

__all__ = ["BenchmarkService", "ping_host", "default_gateway"]

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

HISTORY_LIMIT = 10

_WEIGHTS = {"cpu": 0.30, "memory": 0.22, "disk": 0.24, "network": 0.24}
_VALID_STAGES = {"idle", "cpu", "memory", "disk", "network", "system", "final"}

# CPU kalibrasyonu: modern bir masaüstü işlemcinin tek çekirdekte ~4M iter/s
# (iterasyon başına 8 sanal işlem) ürettiği varsayımıyla 100 puan sınırı.
_CPU_OPS_PER_ITER = 8
_CPU_CHUNK = 50_000
_CPU_SINGLE_REF_OPS = 36_000_000.0
_CPU_MULTI_REF_CORES = 4.0

# Bellek kalibrasyonu (MB/s = bayt / 1e6 / sn).
_MEM_READ_REF_MBPS = 2200.0
_MEM_WRITE_REF_MBPS = 2600.0
_MEM_COPY_REF_MBPS = 8000.0

# Disk kalibrasyonu.
_DISK_READ_REF_MBPS = 700.0
_DISK_WRITE_REF_MBPS = 450.0
_DISK_MIN_FREE_BYTES = 256 * 1024 * 1024
_DISK_SKIP_RESERVE_BYTES = 128 * 1024 * 1024

_HTTP_TEST_URL = "https://speed.cloudflare.com/__down?bytes=1500000"
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

_BROWSER_EXE_MAP = {
    "brave": "Brave",
    "bravebrowser": "Brave",
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Mozilla Firefox",
    "opera": "Opera",
    "opera_gx": "Opera GX",
    "vivaldi": "Vivaldi",
    "browser": "Yandex Browser",
    "yandex": "Yandex Browser",
    "yandexbrowser": "Yandex Browser",
}

_CPU_THERMAL_KEYS = (
    "cpu", "package", "core", "tctl", "tdie", "k10temp", "ryzen", "intel",
    "processor", "işlemci",
)
_NON_CPU_THERMAL_KEYS = (
    "gpu", "radeon", "nvidia", "geforce", "disk", "nvme", "ssd", "hdd",
    "storage", "battery", "batarya",
)
_GENERIC_THERMAL_KEYS = ("thermal", "acpi", "zone", "bölge", "sıcaklık")


class _Cancelled(Exception):
    """Benchmark iptal bayrağı algılandığında kullanılan iç istisna."""


# ---------------------------------------------------------------------------
# Küçük yardımcılar
# ---------------------------------------------------------------------------


def _now_ms() -> int:
    return int(time.time() * 1000)


def _finite_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except Exception:
        return default
    if math.isnan(result) or math.isinf(result):
        return default
    return result


def _clamp(value: Any, low: float = 0.0, high: float = 100.0) -> float:
    result = _finite_float(value, low)
    if result < low:
        return low
    if result > high:
        return high
    return result


def _round_opt(value: Any, digits: int = 1) -> float | None:
    if value is None:
        return None
    result = _finite_float(value, float("nan"))
    if math.isnan(result):
        return None
    return round(result, digits)


def _decode_console(data: bytes | None) -> str:
    """Konsol çıktısını Türkçe Windows OEM kod sayfası dahil çözer."""
    if not data:
        return ""
    for encoding in ("utf-8", "oem", "cp1254", "latin-1"):
        try:
            return data.decode(encoding)
        except Exception:
            continue
    try:
        return data.decode("utf-8", "replace")
    except Exception:
        return ""


def _run_command(args: list[str], timeout: float) -> tuple[int, str]:
    """Alt süreci penceresiz çalıştırır; hata durumunda (-1, '') döner."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": max(0.2, float(timeout)),
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0)
    try:
        proc = subprocess.run(args, **kwargs)
        out = _decode_console(getattr(proc, "stdout", b""))
        err = _decode_console(getattr(proc, "stderr", b""))
        text = out if not err else (out + "\n" + err)
        return int(getattr(proc, "returncode", 0) or 0), text
    except Exception:
        return -1, ""


def _system_identity() -> dict[str, Any]:
    """İşletim sistemi, ana makine ve işlemci kimliğini toplar."""
    info: dict[str, Any] = {
        "os": "",
        "platform": "",
        "build": None,
        "hostname": "",
        "cpu": "İşlemci",
        "cores": 1,
        "threads": 1,
    }
    try:
        info["platform"] = platform.platform()
    except Exception:
        info["platform"] = ""
    build: int | None = None
    try:
        if hasattr(sys, "getwindowsversion"):
            build = int(sys.getwindowsversion().build)
    except Exception:
        build = None
    info["build"] = build
    try:
        sysname = platform.system() or "Windows"
        release = platform.release() or ""
        caption = f"{sysname} {release}".strip()
        if sysname.lower() == "windows" and release == "10" and build is not None and build >= 22000:
            caption = "Windows 11"
        elif build is not None and sysname.lower() == "windows":
            caption = f"{caption} (Derleme {build})"
        info["os"] = caption or info["platform"] or "Bilinmeyen işletim sistemi"
    except Exception:
        info["os"] = info["platform"] or "Bilinmeyen işletim sistemi"
    try:
        info["hostname"] = socket.gethostname()
    except Exception:
        info["hostname"] = ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            cleaned = " ".join(str(value).split())
            if cleaned:
                info["cpu"] = cleaned
    except Exception:
        try:
            info["cpu"] = platform.processor() or "İşlemci"
        except Exception:
            info["cpu"] = "İşlemci"
    try:
        logical = int(psutil.cpu_count(logical=True) or os.cpu_count() or 1)
        physical = int(psutil.cpu_count(logical=False) or logical)
        info["threads"] = max(1, logical)
        info["cores"] = max(1, physical)
    except Exception:
        pass
    return info


_IDENTITY_CACHE: dict[str, Any] | None = None
_IDENTITY_LOCK = threading.Lock()


def _system_identity_cached() -> dict[str, Any]:
    """Statik sistem kimliğini önbellekten döndürür (kopya)."""
    global _IDENTITY_CACHE
    try:
        if _IDENTITY_CACHE is None:
            with _IDENTITY_LOCK:
                if _IDENTITY_CACHE is None:
                    _IDENTITY_CACHE = _system_identity()
        return dict(_IDENTITY_CACHE)
    except Exception:
        try:
            return _system_identity()
        except Exception:
            return {
                "os": "Bilinmeyen", "platform": "", "build": None, "hostname": "",
                "cpu": "İşlemci", "cores": 1, "threads": 1,
            }


# ---------------------------------------------------------------------------
# Ping ve ağ geçidi yardımcıları (overlay modülü tarafından da kullanılır)
# ---------------------------------------------------------------------------


def ping_host(host: str, count: int = 4, timeout_ms: int = 800) -> dict[str, Any]:
    """Bir hedefe ICMP ping gönderir ve istatistikleri döndürür.

    Türkçe ve İngilizce Windows ``ping`` çıktısının yanı sıra POSIX ``ping``
    çıktısını da ayrıştırır. Hiçbir koşulda istisna fırlatmaz.
    """
    host = str(host or "").strip()
    try:
        count_int = max(1, min(int(count), 10))
    except Exception:
        count_int = 4
    try:
        timeout_int = max(100, min(int(timeout_ms), 5000))
    except Exception:
        timeout_int = 800
    result: dict[str, Any] = {
        "host": host,
        "sent": count_int,
        "received": 0,
        "lossPercent": 100.0,
        "minMs": None,
        "avgMs": None,
        "maxMs": None,
        "ok": False,
    }
    if not host:
        return result
    try:
        if os.name == "nt":
            cmd = ["ping", "-n", str(count_int), "-w", str(timeout_int), host]
        else:
            seconds = max(1, int(math.ceil(timeout_int / 1000.0)))
            cmd = ["ping", "-c", str(count_int), "-W", str(seconds), host]
        overall_timeout = count_int * (timeout_int / 1000.0 + 1.4) + 3.0
        _code, text = _run_command(cmd, overall_timeout)
        if not text or not text.strip():
            return result

        times: list[float] = []
        for match in re.finditer(
            r"(?:time|süre)\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms", text, re.IGNORECASE
        ):
            try:
                value = float(match.group(2).replace(",", "."))
            except Exception:
                continue
            if match.group(1) == "<" and value <= 0.0:
                value = 0.5
            times.append(value)

        sent = count_int
        summary_sent = re.search(r"(?:Sent|Gönderilen)\s*=\s*(\d+)", text, re.IGNORECASE)
        if summary_sent:
            try:
                sent = int(summary_sent.group(1))
            except Exception:
                sent = count_int

        received: int | None = None
        summary_received = re.search(r"(?:Received|Alınan)\s*=\s*(\d+)", text, re.IGNORECASE)
        if summary_received:
            try:
                received = int(summary_received.group(1))
            except Exception:
                received = None
        if received is None:
            received = len(times) if times else 0
        received = max(0, min(int(received), max(sent, 0)))
        if sent <= 0:
            sent = count_int

        loss: float | None = None
        loss_match = re.search(
            r"\(\s*(\d+(?:[.,]\d+)?)\s*%\s*(?:loss|kayıp)\s*\)", text, re.IGNORECASE
        )
        if not loss_match:
            loss_match = re.search(
                r"%\s*(\d+(?:[.,]\d+)?)\s*(?:loss|kayıp)", text, re.IGNORECASE
            )
        if loss_match:
            try:
                loss = float(loss_match.group(1).replace(",", "."))
            except Exception:
                loss = None

        summary_min: float | None = None
        summary_max: float | None = None
        summary_avg: float | None = None
        for pattern, target in (
            (r"(?:Minimum|En az)\s*=\s*(\d+(?:[.,]\d+)?)\s*ms", "min"),
            (r"(?:Maximum|Maksimum|En çok)\s*=\s*(\d+(?:[.,]\d+)?)\s*ms", "max"),
            (r"(?:Average|Ortalama)\s*=\s*(\d+(?:[.,]\d+)?)\s*ms", "avg"),
        ):
            summary_match = re.search(pattern, text, re.IGNORECASE)
            if not summary_match:
                continue
            try:
                value = float(summary_match.group(1).replace(",", "."))
            except Exception:
                continue
            if target == "min":
                summary_min = value
            elif target == "max":
                summary_max = value
            else:
                summary_avg = value

        if received <= 0:
            loss = 100.0
        elif loss is None:
            loss = round(max(0.0, (sent - received) / float(sent) * 100.0), 1) if sent else 100.0
        loss = round(_clamp(loss, 0.0, 100.0), 1)

        min_ms: float | None = None
        avg_ms: float | None = None
        max_ms: float | None = None
        if times:
            min_ms = round(min(times), 2)
            max_ms = round(max(times), 2)
            avg_ms = round(sum(times) / len(times), 2)
        elif received > 0 and summary_avg is not None:
            min_ms = _round_opt(summary_min, 2)
            max_ms = _round_opt(summary_max, 2)
            avg_ms = _round_opt(summary_avg, 2)

        ok = bool(received > 0)
        if not ok:
            min_ms = None
            avg_ms = None
            max_ms = None
            loss = 100.0

        result.update(
            {
                "sent": int(sent),
                "received": int(received),
                "lossPercent": loss,
                "minMs": min_ms,
                "avgMs": avg_ms,
                "maxMs": max_ms,
                "ok": ok,
            }
        )
    except Exception as exc:  # savunma katmanı: ping asla çökertmez
        log.debug("ping_host hatası (%s): %s", host, exc)
    return result


def _valid_ipv4(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(str(value).strip())
    except Exception:
        return False
    if getattr(addr, "version", None) != 4:
        return False
    return not (addr.is_unspecified or addr.is_loopback or addr.is_multicast)


def default_gateway() -> str | None:
    """Varsayılan IPv4 ağ geçidini bulur; bulunamazsa ``None`` döner."""
    try:
        if os.name == "nt":
            _code, out = _run_command(["ipconfig"], 5.0)
            if out:
                for line in out.splitlines():
                    low = line.casefold()
                    if "default gateway" not in low and "varsayılan ağ geçidi" not in low:
                        continue
                    if ":" in line:
                        tail = line.rsplit(":", 1)[-1]
                    elif "=" in line:
                        tail = line.rsplit("=", 1)[-1]
                    else:
                        tail = line
                    for candidate in _IPV4_RE.findall(tail):
                        if _valid_ipv4(candidate):
                            return candidate
            # ipconfig başarısız olduysa yönlendirme tablosuna bak.
            _code, out = _run_command(["route", "print", "0.0.0.0"], 5.0)
            best: str | None = None
            best_metric: int | None = None
            for line in (out or "").splitlines():
                tokens = line.split()
                if len(tokens) < 4:
                    continue
                if tokens[0] != "0.0.0.0" or tokens[1] != "0.0.0.0":
                    continue
                gateway = tokens[2]
                if not _valid_ipv4(gateway):
                    continue
                try:
                    metric = int(tokens[4]) if len(tokens) >= 5 else 0
                except Exception:
                    metric = 0
                if best is None or (best_metric is not None and metric < best_metric):
                    best, best_metric = gateway, metric
            return best
        _code, out = _run_command(["ip", "route"], 3.0)
        for line in (out or "").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "default" and parts[1] == "via":
                if _valid_ipv4(parts[2]):
                    return parts[2]
    except Exception as exc:
        log.debug("Varsayılan ağ geçidi alınamadı: %s", exc)
    return None


# ---------------------------------------------------------------------------
# Termal sensör yardımcıları
# ---------------------------------------------------------------------------


def _read_thermal_snapshot(monitor: Any) -> list[dict[str, Any]]:
    """Monitor nesnesinden güncel termal sensör listesini güvenle okur."""
    if monitor is None:
        return []
    candidate: Any = None
    for method_name in ("refresh_sensors_now", "sample_now", "get_latest"):
        fn = getattr(monitor, method_name, None)
        if not callable(fn):
            continue
        try:
            candidate = fn()
        except Exception:
            candidate = None
        if isinstance(candidate, dict) and isinstance(candidate.get("thermal"), list):
            return [item for item in candidate.get("thermal") or [] if isinstance(item, dict)]
    # Bazı uygulamalarda üst metot farklı sarmalayıcı döndürebilir; son çare get_latest.
    try:
        fn = getattr(monitor, "get_latest", None)
        if callable(fn):
            candidate = fn()
    except Exception:
        candidate = None
    if isinstance(candidate, dict) and isinstance(candidate.get("thermal"), list):
        return [item for item in candidate.get("thermal") or [] if isinstance(item, dict)]
    return []


def _thermal_label_value(item: Any) -> dict[str, Any] | None:
    """Tek bir termal kaydı normalize eder; geçersizse ``None`` döner."""
    if not isinstance(item, dict):
        return None
    label = str(item.get("label") or item.get("Label") or "").strip()
    value = _finite_float(item.get("value", item.get("Value")), float("nan"))
    if math.isnan(value) or value < -20.0 or value > 150.0:
        return None
    low = label.casefold()
    estimated = bool(item.get("estimated")) or ("tahmini" in low)
    source_raw = item.get("source") or item.get("Source")
    source = str(source_raw).strip() if source_raw else None
    if estimated:
        final_label = label if "tahmini" in low else "Tahmini Yük Isısı"
        if not source:
            source = "Tahmini"
    else:
        final_label = label or "Sensör"
    return {
        "label": final_label,
        "value": round(value, 1),
        "estimated": bool(estimated),
        "source": source,
    }


def _is_cpu_like_label(label: str) -> bool:
    low = str(label or "").casefold()
    if any(key in low for key in _CPU_THERMAL_KEYS):
        return True
    if any(key in low for key in _NON_CPU_THERMAL_KEYS):
        return False
    return any(key in low for key in _GENERIC_THERMAL_KEYS)


def _pick_cpu_thermal(thermal: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Termal listesinden CPU sıcaklığını (gerçek veya tahmini) seçer."""
    parsed: list[tuple[dict[str, Any], bool]] = []
    for item in thermal or []:
        normalized = _thermal_label_value(item)
        if normalized is None:
            continue
        raw_label = str(item.get("label") or item.get("Label") or "")
        cpu_like = _is_cpu_like_label(raw_label)
        if normalized["estimated"] or cpu_like:
            parsed.append((normalized, cpu_like))
    if not parsed:
        return None
    real = [pair for pair in parsed if not pair[0]["estimated"]]
    if real:
        cpu_real = [pair for pair in real if pair[1]]
        return dict((cpu_real or real)[0][0])
    estimated = [pair for pair in parsed if pair[0]["estimated"]]
    # Birden fazla tahmini kayıt varsa en yükseğini (en kötü senaryo) seç.
    return dict(max(estimated, key=lambda pair: pair[0]["value"])[0])


def _build_cpu_temperature(
    before: dict[str, Any] | None, after: dict[str, Any] | None
) -> dict[str, Any]:
    start = before.get("value") if before else None
    end = after.get("value") if after else None
    values = [float(v) for v in (start, end) if v is not None]
    peak = max(values) if values else None
    delta = (
        round(float(end) - float(start), 1)
        if start is not None and end is not None
        else None
    )
    chosen = after or before
    if chosen is None:
        return {
            "start": None,
            "end": None,
            "peak": None,
            "delta": None,
            "estimated": False,
            "label": None,
            "source": None,
        }
    return {
        "start": _round_opt(start, 1),
        "end": _round_opt(end, 1),
        "peak": _round_opt(peak, 1),
        "delta": delta,
        "estimated": bool(chosen.get("estimated")),
        "label": chosen.get("label"),
        "source": chosen.get("source"),
    }


def _pick_hottest(
    thermal_list: list[dict[str, Any]] | None, temperature: dict[str, Any] | None
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for item in thermal_list or []:
        parsed = _thermal_label_value(item)
        if parsed is None:
            continue
        if best is None or parsed["value"] > best["value"]:
            best = {
                "label": parsed["label"],
                "value": float(parsed["value"]),
                "estimated": bool(parsed["estimated"]),
            }
    if best is not None:
        return best
    if isinstance(temperature, dict) and temperature.get("peak") is not None:
        return {
            "label": temperature.get("label") or "CPU",
            "value": float(temperature["peak"]),
            "estimated": bool(temperature.get("estimated")),
        }
    return None


# ---------------------------------------------------------------------------
# CPU ölçümü
# ---------------------------------------------------------------------------


def _math_workload(iterations: int, seed: int = 1) -> int:
    """Sabit miktarda saf Python tamsayı/kayan nokta işi yapar (picklable)."""
    acc = (int(seed) & 0x7FFFFFFF) | 1
    f = 1.000001
    for _ in range(int(iterations)):
        acc = (acc * 1103515245 + 12345) & 0x7FFFFFFF
        f = (f * 1.0000001 + (acc & 0xFF) * 0.0001) % 1000.0
        if acc & 3 == 0:
            acc ^= acc >> 7
    return (acc ^ int(f * 1000.0)) & 0x7FFFFFFF


def _cpu_multi_worker(iterations: int, seed: int) -> tuple[int, float, int]:
    """Süreç/iş parçacığı havuzu işçisi: kendi çalışma süresini ölçer."""
    started = time.perf_counter()
    checksum = _math_workload(iterations, seed)
    elapsed = max(time.perf_counter() - started, 1e-6)
    return int(iterations), float(elapsed), int(checksum)


def _measure_single_core(cancel: threading.Event, target_seconds: float) -> dict[str, Any]:
    total_iterations = 0
    checksum = 0
    started = time.perf_counter()
    while True:
        if cancel.is_set():
            raise _Cancelled()
        checksum ^= _math_workload(_CPU_CHUNK, total_iterations + 1)
        total_iterations += _CPU_CHUNK
        elapsed = time.perf_counter() - started
        if elapsed >= target_seconds:
            break
        # Çok hızlı sistemlerde döngüyü gereksiz uzatma; en az iki parça çalıştır.
        if total_iterations >= _CPU_CHUNK * 2 and elapsed >= target_seconds * 1.25:
            break
    elapsed = max(time.perf_counter() - started, 1e-6)
    iterations_per_sec = total_iterations / elapsed
    ops_per_sec = iterations_per_sec * _CPU_OPS_PER_ITER
    return {
        "iterations": int(total_iterations),
        "durationMs": int(round(elapsed * 1000.0)),
        "opsPerSec": int(round(ops_per_sec)),
        "rate": iterations_per_sec,
        "checksum": int(checksum),
    }


def _run_cpu_pool(
    kind: str,
    iterations: int,
    seeds: list[int],
    workers: int,
    cancel: threading.Event,
) -> list[tuple[int, float, int]]:
    if kind == "process":
        try:
            mp_context = multiprocessing.get_context("spawn")
        except Exception:
            mp_context = None
        executor: Any = concurrent.futures.ProcessPoolExecutor(
            max_workers=workers, mp_context=mp_context
        )
    else:
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    with executor:
        futures = [
            executor.submit(_cpu_multi_worker, iterations, seed) for seed in seeds
        ]
        pending = set(futures)
        results: list[tuple[int, float, int]] = []
        while pending:
            if cancel.is_set():
                for future in pending:
                    future.cancel()
                raise _Cancelled()
            done, pending = concurrent.futures.wait(pending, timeout=0.12)
            for future in done:
                results.append(future.result())
        return results


def _measure_multi_core(
    cancel: threading.Event,
    single_rate: float,
    workers: int,
    per_worker_seconds: float,
) -> dict[str, Any]:
    workers = max(1, int(workers))
    raw_iterations = int(max(0.0, single_rate) * float(per_worker_seconds))
    per_worker = max(_CPU_CHUNK, (raw_iterations // _CPU_CHUNK) * _CPU_CHUNK)
    seeds = [101 + i * 7919 for i in range(workers)]
    results: list[tuple[int, float, int]] | None = None
    method = "process"

    if workers == 1:
        started = time.perf_counter()
        checksum = _math_workload(per_worker, seeds[0])
        elapsed = max(time.perf_counter() - started, 1e-6)
        results = [(per_worker, elapsed, checksum)]
        method = "single-process"
    elif not getattr(sys, "frozen", False):
        # Paketlenmiş (frozen) uygulamada giriş noktası freeze_support çağırmamış
        # olabileceğinden yeni GUI süreçleri başlatmamak için süreç havuzu atlanır.
        try:
            results = _run_cpu_pool("process", per_worker, seeds, workers, cancel)
        except _Cancelled:
            raise
        except Exception as exc:
            log.warning(
                "Çok çekirdek süreç havuzu kullanılamadı (%s); iş parçacıkları denenecek.",
                exc,
            )
            results = None
            method = "thread"

    if results is None:
        method = "thread"
        try:
            results = _run_cpu_pool("thread", per_worker, seeds, workers, cancel)
        except _Cancelled:
            raise
        except Exception as exc:
            log.warning(
                "İş parçacığı havuzu kullanılamadı (%s); sıralı ölçüme dönülüyor.", exc
            )
            method = "sequential"
            results = []
            for seed in seeds:
                if cancel.is_set():
                    raise _Cancelled()
                started = time.perf_counter()
                checksum = _math_workload(per_worker, seed)
                elapsed = max(time.perf_counter() - started, 1e-6)
                results.append((per_worker, elapsed, checksum))

    total_iterations = int(sum(int(item[0]) for item in results))
    if method == "sequential":
        window = float(sum(max(float(item[1]), 0.0) for item in results))
    else:
        window = float(max((max(float(item[1]), 0.0) for item in results), default=0.0))
    window = max(window, 1e-6)
    total_ops_per_sec = total_iterations * _CPU_OPS_PER_ITER / window
    return {
        "totalIterations": total_iterations,
        "iterationsPerWorker": int(per_worker),
        "totalOpsPerSec": int(round(total_ops_per_sec)),
        "windowMs": int(round(window * 1000.0)),
        "workers": int(workers),
        "method": method,
    }


class _CpuLoadSampler(threading.Thread):
    """CPU ölçümü boyunca sistem genelindeki yükü örnekler."""

    def __init__(self, interval: float = 0.12) -> None:
        super().__init__(name="efkpulse-bench-sampler", daemon=True)
        self._interval = max(0.05, float(interval))
        self._stop_event = threading.Event()
        self._samples_lock = threading.Lock()
        self._samples: list[float] = []

    def run(self) -> None:
        while not self._stop_event.wait(self._interval):
            try:
                value = float(psutil.cpu_percent(interval=None, percpu=False))
            except Exception:
                continue
            if 0.0 <= value <= 100.0:
                with self._samples_lock:
                    self._samples.append(round(value, 1))
        # Durdurulmadan hemen önce son aralığı da kaydet.
        try:
            value = float(psutil.cpu_percent(interval=None, percpu=False))
            if 0.0 <= value <= 100.0:
                with self._samples_lock:
                    self._samples.append(round(value, 1))
        except Exception:
            pass

    def stop(self) -> list[float]:
        self._stop_event.set()
        try:
            self.join(timeout=1.5)
        except Exception:
            pass
        with self._samples_lock:
            return list(self._samples)


def _cpu_worker_count(logical: int) -> int:
    try:
        physical = int(psutil.cpu_count(logical=False) or logical)
    except Exception:
        physical = logical
    base = physical if physical > 0 else logical
    if logical < 2:
        return 1
    return max(2, min(int(base), 8))


# ---------------------------------------------------------------------------
# Bellek ölçümü
# ---------------------------------------------------------------------------


def _measure_mem_op(
    cancel: threading.Event,
    size_bytes: int,
    target_seconds: float,
    operation: Any,
) -> tuple[float, int, float]:
    passes = 0
    started = time.perf_counter()
    while True:
        if cancel.is_set():
            raise _Cancelled()
        operation()
        passes += 1
        elapsed = time.perf_counter() - started
        if passes >= 2 and elapsed >= target_seconds:
            break
        if passes >= 5000:
            break
    elapsed = max(time.perf_counter() - started, 1e-6)
    mbps = (size_bytes * passes) / 1e6 / elapsed
    return round(_finite_float(mbps), 1), passes, elapsed


def _measure_memory_bandwidth(
    cancel: threading.Event, total_ram: int, quick: bool
) -> dict[str, Any]:
    cap = (24 if quick else 64) * 1024 * 1024
    five_percent = int(max(0, total_ram) * 0.05)
    size = min(cap, max(five_percent, 1024 * 1024))
    size = max(1024 * 1024, (size // (1024 * 1024)) * 1024 * 1024)
    target = 0.085 if quick else 0.24

    buf_a = bytearray(size)
    buf_b = bytearray(size)
    zeros = bytes(size)
    view_a = memoryview(buf_a)

    def do_write() -> None:
        buf_a[:] = zeros

    def do_copy() -> None:
        buf_b[:] = buf_a

    def do_read() -> int:
        return int(zlib.crc32(view_a))

    # Sayfaları önceden dokun (ilk geçişteki sayfa hatası ölçümü bozmasın).
    do_write()
    do_copy()
    do_read()

    try:
        write_mbps, write_passes, _ = _measure_mem_op(cancel, size, target, do_write)
        copy_mbps, copy_passes, _ = _measure_mem_op(cancel, size, target, do_copy)
        read_mbps, read_passes, _ = _measure_mem_op(cancel, size, target, do_read)
    finally:
        try:
            view_a.release()
        except Exception:
            pass
        del view_a, buf_a, buf_b, zeros

    # Küçük rastgele erişim gecikmesi (kelime boyutunda okuma).
    lat_bytes = max(4096, min(size, 4 * 1024 * 1024))
    lat_bytes -= lat_bytes % 4
    lat_buf = bytearray(b"\xA5" * lat_bytes)
    words = memoryview(lat_buf).cast("I")
    word_count = len(words)
    access_count = 3000 if quick else 8000
    rng = random.Random(0x5EED1234)
    indices = [rng.randrange(word_count) for _ in range(access_count)]
    if cancel.is_set():
        try:
            words.release()
        except Exception:
            pass
        raise _Cancelled()
    acc = 0
    started = time.perf_counter()
    for idx in indices:
        acc ^= words[idx]
    latency_elapsed = max(time.perf_counter() - started, 1e-9)
    try:
        words.release()
    except Exception:
        pass
    latency_ns = latency_elapsed / max(access_count, 1) * 1e9

    return {
        "readMBps": read_mbps,
        "writeMBps": write_mbps,
        "copyMBps": copy_mbps,
        "latencyNs": round(_finite_float(latency_ns), 1),
        "bufferBytes": int(size),
        "passes": {"read": read_passes, "write": write_passes, "copy": copy_passes},
        "checksum": int(acc),
    }


# ---------------------------------------------------------------------------
# Disk ölçümü
# ---------------------------------------------------------------------------

_DISK_BLOCK_CACHE: bytes | None = None


def _disk_block() -> bytes:
    global _DISK_BLOCK_CACHE
    if _DISK_BLOCK_CACHE is None:
        unit = bytes((i * 31 + 7) & 0xFF for i in range(256))
        _DISK_BLOCK_CACHE = unit * 4096  # 1 MiB
    return _DISK_BLOCK_CACHE


def _normalize_device(device: str, mountpoint: str) -> str:
    dev = str(device or "").strip()
    if os.name == "nt":
        if dev:
            trimmed = dev.rstrip("\\/")
            if len(trimmed) >= 2 and trimmed[1] == ":":
                return trimmed[:2].upper()
        mp = str(mountpoint or "").strip()
        if len(mp) >= 2 and mp[1] == ":":
            return mp[:2].upper()
        return dev or mp
    return dev or str(mountpoint or "")


def _volume_label(mountpoint: str) -> str:
    if os.name != "nt":
        return ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(mountpoint), buf, 261, None, None, None, None, 0
        )
        return str(buf.value).strip() if ok else ""
    except Exception:
        return ""


def _same_volume(path_a: str, path_b: str) -> bool:
    try:
        if os.name == "nt":
            drive_a = os.path.splitdrive(os.path.abspath(path_a))[0].casefold()
            drive_b = os.path.splitdrive(os.path.abspath(path_b))[0].casefold()
            return drive_a == drive_b
        return os.stat(path_a).st_dev == os.stat(path_b).st_dev
    except Exception:
        return False


def _iter_partitions() -> list[Any]:
    """Test edilebilir sabit disk bölümlerini döndürür."""
    result: list[Any] = []
    seen: set[str] = set()
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        partitions = []
    for part in partitions:
        try:
            opts = str(getattr(part, "opts", "") or "").lower()
            fstype = str(getattr(part, "fstype", "") or "").lower()
            if "cdrom" in opts or "removable" in opts:
                continue
            if fstype in ("cdfs", "udf", "iso9660"):
                continue
            mountpoint = str(getattr(part, "mountpoint", "") or "")
            if not mountpoint or not os.path.isdir(mountpoint):
                continue
            key = os.path.normcase(os.path.abspath(mountpoint))
            if key in seen:
                continue
            seen.add(key)
            result.append(part)
        except Exception:
            continue
    if not result and os.name == "nt":
        system_drive = os.environ.get("SystemDrive", "C:") + "\\"
        if os.path.isdir(system_drive):
            try:
                from types import SimpleNamespace

                result.append(
                    SimpleNamespace(
                        device=system_drive,
                        mountpoint=system_drive,
                        fstype="",
                        opts="rw,fixed",
                    )
                )
            except Exception:
                pass
    return result


def _make_test_dir(mountpoint: str) -> str | None:
    """Yalnızca benzersiz ``efkpulse_bench_`` klasörünü oluşturur."""
    base = mountpoint
    if not base.endswith(("\\", "/")):
        base = base + os.sep
    try:
        return tempfile.mkdtemp(prefix="efkpulse_bench_", dir=base)
    except Exception:
        # Kök klasöre yazılamıyorsa yalnızca aynı birimdeki sistem geçici
        # klasöründe dene; farklı bir sürücüye asla taşma.
        try:
            temp_root = tempfile.gettempdir()
            if _same_volume(temp_root, mountpoint):
                return tempfile.mkdtemp(prefix="efkpulse_bench_", dir=temp_root)
        except Exception:
            return None
    return None


def _safe_rmtree(directory: str | None) -> bool:
    """Yalnızca verilen geçici klasörü siler ve silindiğini doğrular."""
    if not directory:
        return True
    try:
        if not os.path.exists(directory):
            return True
        shutil.rmtree(directory, ignore_errors=True)
        if os.path.exists(directory):
            # Kalan dosyaların salt okunur niteliğini kaldırıp yeniden dene.
            for root_dir, dirs, files in os.walk(directory, topdown=False):
                for name in files:
                    try:
                        os.chmod(os.path.join(root_dir, name), 0o700)
                        os.remove(os.path.join(root_dir, name))
                    except Exception:
                        pass
                for name in dirs:
                    try:
                        os.rmdir(os.path.join(root_dir, name))
                    except Exception:
                        pass
            try:
                os.rmdir(directory)
            except Exception:
                pass
        return not os.path.exists(directory)
    except Exception:
        return not os.path.exists(directory)


def _write_all(handle: Any, data: Any) -> int:
    view = memoryview(data)
    total = 0
    while len(view) > 0:
        written = handle.write(view)
        if written is None:
            written = len(view)
        if written <= 0:
            raise OSError("Diske yazma sırasında hata oluştu.")
        total += int(written)
        view = view[int(written):]
    return total


def _disk_estimate_score(percent_full: float) -> int:
    p = _clamp(percent_full, 0.0, 100.0)
    return int(round(_clamp(80.0 - p * 0.4, 15.0, 80.0)))


def _disk_score(
    read_mbps: float, write_mbps: float, latency_ms: float, percent_full: float
) -> int:
    read_score = _clamp(read_mbps / _DISK_READ_REF_MBPS * 100.0)
    write_score = _clamp(write_mbps / _DISK_WRITE_REF_MBPS * 100.0)
    latency_score = _clamp(100.0 - 4.5 * max(0.0, _finite_float(latency_ms)), 0.0, 100.0)
    raw = 0.42 * read_score + 0.33 * write_score + 0.25 * latency_score
    fullness = _clamp(percent_full, 0.0, 100.0)
    if fullness <= 60.0:
        space_factor = 1.0
    else:
        space_factor = max(0.5, 1.0 - (fullness - 60.0) / 40.0 * 0.5)
    return int(round(_clamp(raw * (0.65 + 0.35 * space_factor), 0.0, 100.0)))


def _measure_disk_latency(
    path: str, file_size: int, block4k: bytes, quick: bool, cancel: threading.Event
) -> dict[str, float]:
    ops = 12 if quick else 28
    budget = 0.18 if quick else 0.4
    rng = random.Random(0xB3C4)
    max_off = max(0, file_size - len(block4k))
    if max_off >= 4096:
        slots = max_off // 4096
        offsets = [rng.randrange(0, slots + 1) * 4096 for _ in range(ops)]
    else:
        offsets = [0 for _ in range(ops)]
    write_latencies: list[float] = []
    read_latencies: list[float] = []
    started = time.perf_counter()
    with open(path, "r+b", buffering=0) as handle:
        for offset in offsets:
            if cancel.is_set():
                raise _Cancelled()
            t0 = time.perf_counter()
            handle.seek(offset)
            _write_all(handle, block4k)
            try:
                handle.flush()
            except Exception:
                pass
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
            write_latencies.append((time.perf_counter() - t0) * 1000.0)

            t1 = time.perf_counter()
            handle.seek(offset)
            handle.read(len(block4k))
            read_latencies.append((time.perf_counter() - t1) * 1000.0)
            if time.perf_counter() - started > budget:
                break
    all_latencies = write_latencies + read_latencies
    all_avg = sum(all_latencies) / len(all_latencies) if all_latencies else 0.0
    write_avg = sum(write_latencies) / len(write_latencies) if write_latencies else 0.0
    read_avg = sum(read_latencies) / len(read_latencies) if read_latencies else 0.0
    return {
        "latencyMs": all_avg,
        "writeLatencyMs": write_avg,
        "readLatencyMs": read_avg,
    }


def _base_disk_record(part: Any) -> dict[str, Any]:
    mountpoint = str(getattr(part, "mountpoint", "") or "")
    device = _normalize_device(str(getattr(part, "device", "") or ""), mountpoint)
    fstype = str(getattr(part, "fstype", "") or "")
    label = ""
    total = used = free = 0
    percent_full = 0.0
    try:
        label = _volume_label(mountpoint)
    except Exception:
        label = ""
    try:
        usage = psutil.disk_usage(mountpoint)
        total = int(usage.total)
        used = int(usage.used)
        free = int(usage.free)
        percent_full = round(_clamp(float(usage.percent)), 1)
    except Exception:
        pass
    return {
        "device": device or mountpoint,
        "mountpoint": mountpoint,
        "fstype": fstype,
        "label": label or device or mountpoint,
        "total": total,
        "used": used,
        "free": free,
        "percent": percent_full,
        "readMBps": None,
        "writeMBps": None,
        "latencyMs": None,
        "readLatencyMs": None,
        "writeLatencyMs": None,
        "testedMB": 0.0,
        "score": _disk_estimate_score(percent_full),
        "skipped": True,
        "error": None,
        "tempRemoved": None,
    }


def _skipped_disk_record(part: Any, error: str) -> dict[str, Any]:
    record = _base_disk_record(part)
    record["error"] = str(error)
    record["score"] = _disk_estimate_score(record.get("percent", 0.0))
    return record


def _test_disk_partition(
    part: Any,
    quick: bool,
    cancel: threading.Event,
    progress: Any,
) -> dict[str, Any]:
    record = _base_disk_record(part)
    mountpoint = record["mountpoint"]
    device = record["device"]
    free = int(record["free"])
    percent_full = float(record["percent"])

    if not mountpoint:
        record["error"] = "Disk bağlama noktası bulunamadı; test atlandı."
        return record
    if free < _DISK_MIN_FREE_BYTES:
        record["error"] = "Yetersiz boş alan (256 MB altı); disk testi atlandı."
        return record

    cap_mb = 8 if quick else 32
    usable = free - _DISK_SKIP_RESERVE_BYTES
    size_mb = int(min(cap_mb, max(4, usable // (4 * 1024 * 1024))))
    size_bytes = size_mb * 1024 * 1024
    if usable < size_bytes:
        size_mb = max(1, int(usable // (1024 * 1024)))
        size_bytes = size_mb * 1024 * 1024

    try:
        progress(0.08, f"{device} sürücüsünde geçici test klasörü hazırlanıyor…")
    except Exception:
        pass
    if cancel.is_set():
        raise _Cancelled()

    test_dir = _make_test_dir(mountpoint)
    if not test_dir:
        record["error"] = "Geçici test klasörü oluşturulamadı (izin yok veya sürücü kullanılamıyor)."
        return record

    removed = False
    try:
        test_path = os.path.join(test_dir, "efkpulse_test.bin")
        block = _disk_block()
        block4k = block[:4096]

        try:
            progress(0.22, f"{device} sürücüsünde yazma hızı ölçülüyor…")
        except Exception:
            pass
        started = time.perf_counter()
        with open(test_path, "wb", buffering=0) as handle:
            remaining = size_bytes
            while remaining > 0:
                if cancel.is_set():
                    raise _Cancelled()
                chunk = block if remaining >= len(block) else block[:remaining]
                written = _write_all(handle, chunk)
                remaining -= written
            buffered_elapsed = time.perf_counter() - started
            if buffered_elapsed < 3.5:
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
        write_elapsed = max(time.perf_counter() - started, 1e-6)
        write_mbps = size_bytes / 1e6 / write_elapsed

        try:
            progress(0.55, f"{device} sürücüsünde okuma hızı ölçülüyor…")
        except Exception:
            pass
        if cancel.is_set():
            raise _Cancelled()
        started = time.perf_counter()
        bytes_read = 0
        with open(test_path, "rb", buffering=0) as handle:
            while True:
                if cancel.is_set():
                    raise _Cancelled()
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                bytes_read += len(chunk)
        read_elapsed = max(time.perf_counter() - started, 1e-6)
        if bytes_read <= 0:
            raise OSError("Okuma testi veri döndürmedi.")
        read_mbps = bytes_read / 1e6 / read_elapsed

        try:
            progress(0.8, f"{device} sürücüsünde gecikme ölçülüyor…")
        except Exception:
            pass
        latency = _measure_disk_latency(test_path, size_bytes, block4k, quick, cancel)
        latency_ms = _finite_float(latency.get("latencyMs"), 0.0)
        score = _disk_score(read_mbps, write_mbps, latency_ms, percent_full)
        record.update(
            {
                "readMBps": round(_finite_float(read_mbps), 1),
                "writeMBps": round(_finite_float(write_mbps), 1),
                "latencyMs": round(max(0.0, latency_ms), 3),
                "readLatencyMs": round(max(0.0, _finite_float(latency.get("readLatencyMs"))), 3),
                "writeLatencyMs": round(max(0.0, _finite_float(latency.get("writeLatencyMs"))), 3),
                "testedMB": float(size_mb),
                "score": int(score),
                "skipped": False,
                "error": None,
            }
        )
    except _Cancelled:
        raise
    except Exception as exc:
        record["skipped"] = True
        record["error"] = f"{device} diski test edilemedi: {exc}"
        record["score"] = _disk_estimate_score(percent_full)
        record["readMBps"] = None
        record["writeMBps"] = None
        record["latencyMs"] = None
        record["testedMB"] = 0.0
    finally:
        removed = _safe_rmtree(test_dir)

    record["tempRemoved"] = bool(removed)
    if not removed and record.get("error") is None:
        record["error"] = "Geçici test klasörü silinemedi."
    return record


def _combine_disk_score(disks: list[dict[str, Any]]) -> int:
    if not disks:
        return 0
    weighted = 0.0
    weight_sum = 0.0
    for disk in disks:
        try:
            weight = float(disk.get("total") or 0.0)
        except Exception:
            weight = 0.0
        if weight <= 0.0:
            weight = 1.0
        weighted += _clamp(disk.get("score", 0)) * weight
        weight_sum += weight
    if weight_sum <= 0.0:
        return 0
    return int(round(_clamp(weighted / weight_sum, 0.0, 100.0)))


# ---------------------------------------------------------------------------
# Ağ ölçümü
# ---------------------------------------------------------------------------


def _safe_net_counters() -> tuple[int, int] | None:
    try:
        counters = psutil.net_io_counters(pernic=False)
        if counters is None:
            return None
        return int(counters.bytes_recv), int(counters.bytes_sent)
    except Exception:
        return None


def _measure_active_network(
    cancel: threading.Event, duration: float
) -> tuple[float, float]:
    first = _safe_net_counters()
    started = time.perf_counter()
    if cancel.wait(max(0.1, float(duration))):
        raise _Cancelled()
    second = _safe_net_counters()
    elapsed = max(time.perf_counter() - started, 1e-6)
    if first is None or second is None:
        return 0.0, 0.0
    down_bps = max(0, second[0] - first[0]) / elapsed
    up_bps = max(0, second[1] - first[1]) / elapsed
    return down_bps * 8.0 / 1e6, up_bps * 8.0 / 1e6


def _http_download_test(
    cancel: threading.Event, max_bytes: int, timeout: float
) -> float | None:
    """Küçük bir dosyayı indirip gerçek indirme hızını (Mbps) döndürür."""
    request = urllib.request.Request(
        _HTTP_TEST_URL,
        headers={
            "User-Agent": "EFKPulse-Benchmark/1.0",
            "Accept": "*/*",
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    total = 0
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            while total < max_bytes:
                if cancel.is_set():
                    raise _Cancelled()
                chunk = response.read(min(65536, max_bytes - total))
                if not chunk:
                    break
                total += len(chunk)
                if time.perf_counter() - started > timeout:
                    break
    except _Cancelled:
        raise
    except Exception:
        return None
    elapsed = time.perf_counter() - started
    if total < 50_000 or elapsed <= 0.002:
        return None
    return round(total * 8.0 / 1e6 / elapsed, 2)


def _link_speed_mbps() -> int | None:
    try:
        stats = psutil.net_if_stats()
    except Exception:
        return None
    best: float | None = None
    for name, stat in (stats or {}).items():
        try:
            low = str(name).casefold()
            if any(token in low for token in ("loopback", "pseudo", "teredo", "isatap", "tunnel")):
                continue
            if not bool(getattr(stat, "isup", False)):
                continue
            speed = float(getattr(stat, "speed", 0) or 0)
            if speed > 0 and (best is None or speed > best):
                best = speed
        except Exception:
            continue
    return int(round(best)) if best else None


def _network_score(
    pings: list[dict[str, Any]],
    method: str,
    download_mbps: float | None,
    gateway: str | None,
) -> int:
    public = [p for p in pings if p.get("target") in ("1.1.1.1", "8.8.8.8")]
    ok_public = [
        p
        for p in public
        if p.get("ok") and p.get("avgMs") is not None and _finite_float(p.get("avgMs")) > 0
    ]
    if ok_public:
        best_avg = min(_finite_float(p.get("avgMs")) for p in ok_public)
        losses = [_clamp(p.get("lossPercent", 100.0)) for p in public] or [100.0]
        loss_avg = sum(losses) / len(losses)
        latency_score = _clamp(105.0 - 0.85 * best_avg, 10.0, 100.0)
        loss_score = _clamp(100.0 - loss_avg, 0.0, 100.0)
        ping_component = latency_score * 0.55 + loss_score * 0.45
    else:
        loss_score = 0.0
        ping_component = 0.0

    if (
        method == "http-download"
        and download_mbps is not None
        and _finite_float(download_mbps) > 0
    ):
        speed_score = _clamp(_finite_float(download_mbps) / 100.0 * 100.0, 5.0, 100.0)
        raw = 0.45 * ping_component + 0.30 * loss_score + 0.25 * speed_score
    else:
        raw = 0.65 * ping_component + 0.35 * loss_score
        if not ok_public:
            gateway_ok = any(
                p.get("target") == gateway and p.get("ok") for p in pings if p.get("target")
            )
            raw = 12.0 if gateway_ok else 5.0
    return int(round(_clamp(raw, 0.0, 100.0)))


# ---------------------------------------------------------------------------
# Süreç, tarayıcı ve sistem yardımcıları
# ---------------------------------------------------------------------------


def _browser_display_name(name: str) -> str | None:
    base = os.path.basename(str(name or "")).strip().lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return _BROWSER_EXE_MAP.get(base)


def _top_processes_from_records(records: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    by_cpu = sorted(
        records, key=lambda r: (-_finite_float(r.get("cpu")), str(r.get("name", "")).lower(), int(r.get("pid", 0)))
    )[:5]
    by_mem = sorted(
        records,
        key=lambda r: (-int(r.get("memoryBytes", 0)), str(r.get("name", "")).lower(), int(r.get("pid", 0))),
    )[:4]
    chosen: list[dict[str, Any]] = []
    seen: set[int] = set()
    for record in by_cpu + by_mem:
        pid = int(record.get("pid", 0))
        if pid in seen:
            continue
        seen.add(pid)
        chosen.append(
            {
                "name": str(record.get("name") or "Süreç"),
                "pid": pid,
                "cpu": round(max(0.0, _finite_float(record.get("cpu"))), 1),
                "memoryBytes": int(max(0, int(record.get("memoryBytes", 0)))),
            }
        )
        if len(chosen) >= limit:
            break
    return chosen


def _top_processes_from_groups(groups: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for group in groups:
        try:
            pids = group.get("pids") or []
            pid = group.get("leaderPid") or (pids[0] if isinstance(pids, list) and pids else 0)
            records.append(
                {
                    "name": str(group.get("name") or group.get("processName") or "Süreç"),
                    "pid": int(pid or 0),
                    "cpu": _finite_float(group.get("cpu")),
                    "memoryBytes": int(group.get("memoryBytes") or 0),
                }
            )
        except Exception:
            continue
    return _top_processes_from_records(records, limit)


def _aggregate_browsers(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    totals: dict[str, dict[str, Any]] = {}
    for record in records:
        display = _browser_display_name(str(record.get("name") or ""))
        if not display:
            continue
        bucket = totals.setdefault(
            display,
            {"name": display, "processes": 0, "memoryBytes": 0, "cpu": 0.0, "safety": "caution"},
        )
        bucket["processes"] += 1
        bucket["memoryBytes"] += int(record.get("memoryBytes") or 0)
        bucket["cpu"] += _finite_float(record.get("cpu"))
    result = []
    for bucket in totals.values():
        bucket["cpu"] = round(bucket["cpu"], 1)
        result.append(bucket)
    result.sort(key=lambda item: (-int(item["memoryBytes"]), str(item["name"]).lower()))
    return result


def _psutil_process_data(cancel: threading.Event) -> dict[str, Any]:
    """Süreç yöneticisi yokken psutil ile gerçek süreç özeti çıkarır."""
    processes: dict[int, Any] = {}
    try:
        iterator = psutil.process_iter(["pid", "name"])
    except Exception:
        iterator = []
    for proc in iterator:
        try:
            proc.cpu_percent(interval=None)
            processes[int(proc.pid)] = proc
        except Exception:
            continue
    if cancel.wait(0.2):
        raise _Cancelled()
    records: list[dict[str, Any]] = []
    for pid, proc in processes.items():
        try:
            cpu = _finite_float(proc.cpu_percent(interval=None))
            name = str((proc.info or {}).get("name") or proc.name() or "Süreç")
            memory_bytes = int(proc.memory_info().rss or 0)
            records.append({"name": name, "pid": pid, "cpu": cpu, "memoryBytes": memory_bytes})
        except Exception:
            continue
    try:
        process_count = len(records) or len(psutil.pids())
    except Exception:
        process_count = len(records)
    return {
        "processCount": int(process_count),
        "topProcesses": _top_processes_from_records(records, 8),
        "browsers": _aggregate_browsers(records),
    }


def _collect_browser_cache(
    maintenance: Any,
) -> tuple[int | None, int | None, list[dict[str, Any]], list[str]]:
    """Bakım API'sinden tarayıcı önbellek bilgisini güvenle almaya çalışır."""
    notes: list[str] = []
    details: list[dict[str, Any]] = []
    cache_bytes: int | None = None
    cleanable_bytes: int | None = None
    if maintenance is None:
        return None, None, [], ["Bakım servisi sağlanmadığı için tarayıcı önbelleği bilgisi alınmadı."]

    def _compact(entries: Any) -> list[dict[str, Any]]:
        compacted: list[dict[str, Any]] = []
        if not isinstance(entries, list):
            return compacted
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                cache = int(entry.get("cacheBytes") or 0)
                code_cache = int(entry.get("codeCacheBytes") or 0)
                total = entry.get("totalBytes")
                total_int = int(total) if total is not None else cache + code_cache
                compacted.append(
                    {
                        "id": str(entry.get("id") or ""),
                        "name": str(entry.get("name") or "Tarayıcı"),
                        "cacheBytes": cache,
                        "codeCacheBytes": code_cache,
                        "totalBytes": max(0, total_int),
                        "profiles": int(entry.get("profiles") or 0),
                    }
                )
            except Exception:
                continue
        return compacted

    fn = getattr(maintenance, "browser_cache_breakdown", None)
    if callable(fn):
        try:
            entries = fn()
            if isinstance(entries, list):
                details = _compact(entries)
                total_bytes = sum(int(item.get("totalBytes") or 0) for item in details)
                cache_bytes = total_bytes
                cleanable_bytes = total_bytes
            elif isinstance(entries, dict):
                maybe = entries.get("browserCacheBreakdown") or entries.get("entries")
                if isinstance(maybe, list):
                    details = _compact(maybe)
                    cache_bytes = sum(int(item.get("totalBytes") or 0) for item in details)
                    cleanable_bytes = cache_bytes
        except Exception as exc:
            log.debug("browser_cache_breakdown çağrısı başarısız: %s", exc)
            notes.append("Tarayıcı önbelleği bilgisi bakım API'sinden alınamadı.")

    if cache_bytes is None and details == []:
        overview_fn = getattr(maintenance, "get_maintenance_overview", None)
        if callable(overview_fn):
            try:
                overview = overview_fn()
            except Exception as exc:
                log.debug("get_maintenance_overview çağrısı başarısız: %s", exc)
                overview = None
            if isinstance(overview, dict):
                breakdown = overview.get("browserCacheBreakdown")
                if isinstance(breakdown, list):
                    details = _compact(breakdown)
                elif isinstance(overview.get("browserCache"), list):
                    details = _compact(overview.get("browserCache"))
                if details:
                    cache_bytes = sum(int(item.get("totalBytes") or 0) for item in details)
                for key in ("browserCacheBytes", "totalBrowserCacheBytes", "cacheBytes"):
                    if cache_bytes is None and overview.get(key) is not None:
                        try:
                            cache_bytes = int(overview.get(key) or 0)
                        except Exception:
                            cache_bytes = None
                for key in ("cleanableBytes", "totalCleanableBytes", "cleanableSize"):
                    if overview.get(key) is not None:
                        try:
                            cleanable_bytes = int(overview.get(key) or 0)
                            break
                        except Exception:
                            pass
                if cleanable_bytes is None and cache_bytes is not None:
                    cleanable_bytes = cache_bytes
                if cache_bytes is None and details == []:
                    notes.append("Bakım API'si önbellek bilgisi döndürmedi.")
        elif cache_bytes is None and not notes:
            notes.append("Bakım API'sinde önbellek bilgisi bulunamadı.")
    return cache_bytes, cleanable_bytes, details, notes


# ---------------------------------------------------------------------------
# Skor, derece, darboğaz ve karşılaştırma yardımcıları
# ---------------------------------------------------------------------------


def _grade_for(total: int) -> tuple[str, str]:
    if total >= 90:
        return "S", "Mükemmel"
    if total >= 80:
        return "A", "Çok İyi"
    if total >= 70:
        return "B", "İyi"
    if total >= 55:
        return "C", "Orta"
    return "D", "Geliştirilebilir"


def _pick_bottleneck(sections: dict[str, Any], breakdown: dict[str, int]) -> dict[str, Any]:
    cpu = sections.get("cpu") or {}
    memory = sections.get("memory") or {}
    network = sections.get("network") or {}
    disks = sections.get("disks") or []
    temperature = cpu.get("temperature") or {}
    peak = temperature.get("peak")
    order = {"cpu": 0, "memory": 1, "disk": 2, "network": 3}
    low_type = min(("cpu", "memory", "disk", "network"), key=lambda key: (breakdown.get(key, 0), order[key]))
    low_score = int(breakdown.get(low_type, 0))

    temp_high = peak is not None and _finite_float(peak) >= 85.0
    if temp_high and (low_score >= 50 or _finite_float(peak) >= 92.0):
        temp_score = int(round(_clamp(100.0 - (_finite_float(peak) - 70.0) * 4.0, 0.0, 100.0)))
        label = str(temperature.get("label") or "CPU sıcaklığı")
        if temperature.get("estimated"):
            detail = (
                f"{label} teste göre {_finite_float(peak):.1f}°C seviyesine ulaştı (tahmini değer); "
                "yoğun yükte termal kısıtlama olabilir."
            )
        else:
            detail = (
                f"{label} teste göre {_finite_float(peak):.1f}°C seviyesine ulaştı; "
                "termal kısıtlama performansı düşürebilir."
            )
        return {"type": "temperature", "title": "Sıcaklık darboğazı", "detail": detail, "score": temp_score}

    if low_type == "cpu":
        detail = (
            f"İşlemci puanı {low_score}/100 ile en düşük bileşen. Tek çekirdek "
            f"{int(cpu.get('singleCoreScore', 0))}, çok çekirdek {int(cpu.get('multiCoreScore', 0))} puan; "
            f"çok çekirdek hızlanması {_finite_float(cpu.get('speedup')):.2f}x."
        )
        return {"type": "cpu", "title": "İşlemci (CPU) darboğazı", "detail": detail, "score": low_score}
    if low_type == "memory":
        detail = (
            f"Bellek puanı {low_score}/100 ile en düşük bileşen. Kullanım %{_finite_float(memory.get('percent')):.1f}, "
            f"kullanılabilir bellek %{_finite_float(memory.get('availablePercent')):.1f}; okuma "
            f"{_finite_float(memory.get('readMBps')):.0f} MB/s, yazma {_finite_float(memory.get('writeMBps')):.0f} MB/s."
        )
        return {"type": "memory", "title": "Bellek (RAM) darboğazı", "detail": detail, "score": low_score}
    if low_type == "disk":
        worst = None
        for disk in disks:
            if not isinstance(disk, dict):
                continue
            if worst is None or _finite_float(disk.get("score")) < _finite_float(worst.get("score")):
                worst = disk
        if worst is not None:
            if worst.get("skipped"):
                disk_detail = (
                    f"{worst.get('device', 'Disk')} testi atlandı ({worst.get('error') or 'bilinmeyen neden'}); "
                    f"doluluk %{_finite_float(worst.get('percent')):.1f}."
                )
            else:
                disk_detail = (
                    f"{worst.get('device', 'Disk')} okuma {_finite_float(worst.get('readMBps')):.0f} MB/s, "
                    f"yazma {_finite_float(worst.get('writeMBps')):.0f} MB/s, gecikme "
                    f"{_finite_float(worst.get('latencyMs')):.2f} ms, doluluk %{_finite_float(worst.get('percent')):.1f}."
                )
        else:
            disk_detail = "Test edilebilir disk bölümü bulunamadı."
        detail = f"Disk puanı {low_score}/100 ile en düşük bileşen. {disk_detail}"
        return {"type": "disk", "title": "Disk darboğazı", "detail": detail, "score": low_score}

    public_ok = [
        p
        for p in (network.get("pings") or [])
        if isinstance(p, dict)
        and p.get("target") in ("1.1.1.1", "8.8.8.8")
        and p.get("ok")
        and p.get("avgMs") is not None
    ]
    if public_ok:
        avg_ping = min(_finite_float(p.get("avgMs")) for p in public_ok)
        ping_text = f"Ortalama ping {avg_ping:.1f} ms"
    else:
        ping_text = "İnternet pingleri yanıt vermedi"
    download = network.get("downloadMbps")
    download_text = f"{_finite_float(download):.1f} Mbps" if download is not None else "ölçülemedi"
    detail = (
        f"Ağ puanı {low_score}/100 ile en düşük bileşen. {ping_text}; indirme hızı {download_text} "
        f"(yöntem: {network.get('method', 'bilinmiyor')})."
    )
    return {"type": "network", "title": "Ağ bağlantısı darboğazı", "detail": detail, "score": low_score}


def _build_comparison(
    previous_record: dict[str, Any] | None, total: int, breakdown: dict[str, int]
) -> dict[str, Any]:
    if not previous_record:
        return {
            "previous": None,
            "deltaTotal": None,
            "deltaBreakdown": {"cpu": None, "memory": None, "disk": None, "network": None},
            "text": "Bu ilk benchmark testiniz.",
        }
    prev_total = int(previous_record.get("totalScore") or 0)
    prev_breakdown = {
        "cpu": int(previous_record.get("cpuScore") or 0),
        "memory": int(previous_record.get("memoryScore") or 0),
        "disk": int(previous_record.get("diskScore") or 0),
        "network": int(previous_record.get("networkScore") or 0),
    }
    delta_total = int(total - prev_total)
    delta_breakdown = {
        key: int(breakdown.get(key, 0) - prev_breakdown.get(key, 0))
        for key in ("cpu", "memory", "disk", "network")
    }
    if delta_total > 0:
        text = f"Önceki teste göre +{delta_total} puan daha iyi (önceki: {prev_total}, şimdi: {total})."
    elif delta_total < 0:
        text = f"Önceki teste göre {delta_total} puan daha düşük (önceki: {prev_total}, şimdi: {total})."
    else:
        text = f"Önceki testle aynı toplam puan ({total})."
    return {
        "previous": {
            "ts": int(previous_record.get("ts") or 0),
            "totalScore": prev_total,
            "grade": str(previous_record.get("grade") or ""),
            "breakdown": prev_breakdown,
        },
        "deltaTotal": delta_total,
        "deltaBreakdown": delta_breakdown,
        "text": text,
    }


def _build_summary(
    total: int,
    grade: str,
    rating: str,
    bottleneck: dict[str, Any],
    comparison: dict[str, Any],
) -> str:
    first = (
        f"Genel sistem puanı {total}/100 ({grade} – {rating}); en zayıf nokta "
        f"{_tr_lower(bottleneck.get('title'))} ({int(bottleneck.get('score', 0))}/100)."
    )
    previous = comparison.get("previous") if isinstance(comparison, dict) else None
    if previous is not None:
        second = str(comparison.get("text") or "")
    elif total >= 85:
        second = "Sistem genel olarak dengeli ve yüksek performanslı görünüyor."
    elif total >= 65:
        second = "Sistem günlük kullanım ve çoğu görev için yeterli performans sunuyor."
    else:
        second = "Sistem temel görevleri yapabiliyor ancak darboğazlar performansı sınırlıyor."
    return (first + (" " + second if second else "")).strip()


def _fallback_cpu_section(error: str) -> dict[str, Any]:
    identity = _system_identity_cached()
    return {
        "name": identity.get("cpu", "İşlemci"),
        "cores": identity.get("cores", 1),
        "threads": identity.get("threads", 1),
        "iterations": 0,
        "opsPerSec": 0,
        "durationMs": 0,
        "singleCoreScore": 0,
        "multiIterations": 0,
        "multiOpsPerSec": 0,
        "multiDurationMs": 0,
        "multiCoreScore": 0,
        "speedup": 0.0,
        "threadsUsed": 0,
        "workers": 0,
        "method": "none",
        "loadAvgPercent": 0.0,
        "peakLoadPercent": 0.0,
        "loadSamples": 0,
        "temperature": _build_cpu_temperature(None, None),
        "score": 0,
        "cpuScore": 0,
        "error": str(error),
    }


def _fallback_memory_section(error: str) -> dict[str, Any]:
    total = used = available = 0
    percent = 0.0
    swap_total = swap_used = 0
    swap_percent = 0.0
    try:
        vm = psutil.virtual_memory()
        sm = psutil.swap_memory()
        total = int(vm.total)
        available = int(getattr(vm, "available", 0) or 0)
        used = max(0, total - available)
        percent = round(_clamp(float(vm.percent)), 1)
        swap_total = int(sm.total)
        swap_used = int(sm.used)
        swap_percent = round(_clamp(float(sm.percent)), 1)
    except Exception:
        pass
    available_percent = round((available / total * 100.0) if total else 0.0, 1)
    pressure_percent = round(_clamp(percent + swap_percent * 0.15), 1)
    return {
        "total": total,
        "used": used,
        "available": available,
        "percent": percent,
        "swapTotal": swap_total,
        "swapUsed": swap_used,
        "swapPercent": swap_percent,
        "readMBps": 0.0,
        "writeMBps": 0.0,
        "copyMBps": 0.0,
        "latencyNs": 0.0,
        "bufferMB": 0.0,
        "bufferBytes": 0,
        "passes": {"read": 0, "write": 0, "copy": 0},
        "pressure": _memory_pressure_label(pressure_percent),
        "pressurePercent": pressure_percent,
        "availablePercent": available_percent,
        "bandwidthScore": 0,
        "memoryScore": 0,
        "score": 0,
        "error": str(error),
    }


def _fallback_network_section(error: str) -> dict[str, Any]:
    return {
        "activeDownMbps": 0.0,
        "activeUpMbps": 0.0,
        "downloadMbps": None,
        "uploadMbps": None,
        "linkMbps": None,
        "method": "active-throughput",
        "pings": [],
        "gateway": None,
        "speedMbps": 0.0,
        "score": 0,
        "error": str(error),
    }


def _fallback_system_section(error: str) -> dict[str, Any]:
    identity = _system_identity_cached()
    try:
        process_count = len(psutil.pids())
    except Exception:
        process_count = 0
    return {
        "os": identity.get("os", "Bilinmeyen"),
        "platform": identity.get("platform", ""),
        "build": identity.get("build"),
        "hostname": identity.get("hostname", ""),
        "cpu": identity.get("cpu", "İşlemci"),
        "cores": identity.get("cores", 1),
        "threads": identity.get("threads", 1),
        "uptimeSeconds": 0,
        "bootTime": None,
        "processCount": int(process_count),
        "topProcesses": [],
        "browsers": [],
        "processesSummary": {"total": int(process_count), "safe": None, "caution": None, "protected": None, "source": "psutil"},
        "browserCacheBytes": None,
        "cleanableBytes": None,
        "browserCacheDetails": [],
        "notes": ["Sistem özeti alınırken hata oluştu."],
        "error": str(error),
    }


def _fallback_disks(error: str) -> list[dict[str, Any]]:
    disks: list[dict[str, Any]] = []
    for part in _iter_partitions():
        try:
            disks.append(_skipped_disk_record(part, f"Disk testi yapılamadı: {error}"))
        except Exception:
            continue
    return disks


def _memory_pressure_label(pressure_percent: float) -> str:
    if pressure_percent < 70.0:
        return "Düşük"
    if pressure_percent <= 85.0:
        return "Orta"
    return "Yüksek"


def _tr_lower(text: Any) -> str:
    """Türkçe büyük İ/I harflerini bozmadan küçük harfe çevirir."""
    return str(text or "").replace("İ", "i").replace("I", "ı").lower()


# ---------------------------------------------------------------------------
# Geçmiş dosyası yardımcıları
# ---------------------------------------------------------------------------


def _normalize_history_item(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    try:
        return {
            "id": str(item.get("id") or ""),
            "ts": int(item.get("ts") or 0),
            "totalScore": int(round(_clamp(item.get("totalScore", 0)))),
            "grade": str(item.get("grade") or "D"),
            "cpuScore": int(round(_clamp(item.get("cpuScore", 0)))),
            "memoryScore": int(round(_clamp(item.get("memoryScore", 0)))),
            "diskScore": int(round(_clamp(item.get("diskScore", 0)))),
            "networkScore": int(round(_clamp(item.get("networkScore", 0)))),
            "durationMs": max(0, int(_finite_float(item.get("durationMs"), 0.0))),
        }
    except Exception:
        return None


def _load_history_file(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return []
    except Exception:
        return []
    if isinstance(data, dict):
        raw_items = data.get("history")
        if raw_items is None:
            raw_items = data.get("records")
    elif isinstance(data, list):
        raw_items = data
    else:
        raw_items = []
    if not isinstance(raw_items, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw_items:
        normalized = _normalize_history_item(item)
        if normalized is not None:
            cleaned.append(normalized)
    return cleaned[-HISTORY_LIMIT:]


def _save_history_file(path: str | None, items: list[dict[str, Any]]) -> bool:
    if not path:
        return False
    temp_path: str | None = None
    try:
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix=".efkpulse_hist_", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "history": items}, handle, ensure_ascii=False, indent=2)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_path, path)
        temp_path = None
        return True
    except Exception as exc:
        log.debug("Benchmark geçmişi kaydedilemedi: %s", exc)
        return False
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Benchmark servisi
# ---------------------------------------------------------------------------


class BenchmarkService:
    """Total Benchmark motorunu arka planda veya senkron çalıştıran servis."""

    def __init__(
        self,
        history_path: str | os.PathLike[str] | None = None,
        quick: bool = False,
        monitor: Any = None,
        processes: Any = None,
        maintenance: Any = None,
    ) -> None:
        normalized_path: str | None = None
        if history_path is not None:
            try:
                normalized_path = os.fspath(history_path)
            except Exception:
                normalized_path = None
        self._history_path: str | None = normalized_path
        self.quick = bool(quick)
        self._monitor = monitor
        self._processes = processes
        self._maintenance = maintenance

        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()

        self._job_id = ""
        self._state_status = "idle"
        self._progress = 0
        self._stage = "idle"
        self._message = "Hazır. Benchmark başlatılabilir."
        self._started_at: int | None = None
        self._finished_at: int | None = None
        self._error: str | None = None
        self._partial: dict[str, Any] = {}
        self._result: dict[str, Any] | None = None
        self._history: list[dict[str, Any]] = _load_history_file(self._history_path)

    # ------------------------------------------------------------ dış API
    def start(self) -> dict[str, Any]:
        """Benchmark'ı arka plan iş parçacığında başlatır ve hemen döner."""
        with self._lock:
            if self._state_status == "running":
                return self._start_payload_locked(already=True)

        acquired = self._run_lock.acquire(blocking=False)
        if not acquired:
            # Önceki görev yeni tamamlanmış olabilir; kısa bir yarış penceresi.
            try:
                acquired = self._run_lock.acquire(timeout=0.25)
            except Exception:
                acquired = False
        if not acquired:
            with self._lock:
                return {
                    "ok": True,
                    "jobId": self._job_id or "",
                    "status": self._state_status,
                    "startedAt": self._started_at,
                    "progress": int(self._progress),
                    "stage": self._stage,
                    "message": self._message,
                }

        try:
            with self._lock:
                if self._state_status == "running":
                    # Teorik yarış: başka bir çağrı araya girdi.
                    try:
                        self._run_lock.release()
                    except RuntimeError:
                        pass
                    return self._start_payload_locked(already=True)
                job_id, started_at, cancel = self._begin_job_locked()
                thread = threading.Thread(
                    target=self._run_job_thread,
                    args=(job_id, started_at, cancel),
                    name=f"efkpulse-benchmark-{job_id}",
                    daemon=True,
                )
                self._thread = thread
            try:
                thread.start()
            except Exception as exc:
                with self._lock:
                    self._state_status = "error"
                    self._error = f"Benchmark başlatılamadı: {exc}"
                    self._message = self._error
                    self._finished_at = _now_ms()
                    self._thread = None
                try:
                    self._run_lock.release()
                except RuntimeError:
                    pass
                return {
                    "ok": False,
                    "jobId": job_id,
                    "status": "error",
                    "error": self._error,
                    "startedAt": started_at,
                }
            return {
                "ok": True,
                "jobId": job_id,
                "status": "running",
                "startedAt": started_at,
            }
        except Exception as exc:
            with self._lock:
                self._state_status = "error"
                self._error = str(exc)
                self._message = f"Benchmark başlatılamadı: {exc}"
                self._finished_at = _now_ms()
            try:
                self._run_lock.release()
            except RuntimeError:
                pass
            return {
                "ok": False,
                "jobId": self._job_id or "",
                "status": "error",
                "error": str(exc),
                "startedAt": self._started_at,
            }

    def status(self, job_id: str | None = None) -> dict[str, Any]:
        """Anlık görev durumunu JSON serileştirilebilir bir sözlük olarak döner."""
        with self._lock:
            return self._snapshot_locked()

    def run_sync(self, progress_cb: Any = None) -> dict[str, Any]:
        """Benchmark'ı çağıran iş parçacığında çalıştırır ve nihai sonucu döner."""
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Zaten çalışan bir benchmark var.")
        try:
            with self._lock:
                job_id, started_at, cancel = self._begin_job_locked()
                self._thread = None
            try:
                return self._execute(job_id, started_at, cancel, progress_cb)
            except _Cancelled:
                snapshot = self._mark_cancelled(job_id)
                return {
                    "ok": False,
                    "jobId": job_id,
                    "status": "idle",
                    "progress": 0,
                    "stage": "idle",
                    "message": "Benchmark iptal edildi.",
                    "error": None,
                    "startedAt": started_at,
                    "finishedAt": snapshot.get("finishedAt"),
                    "partial": snapshot.get("partial") or {},
                    "result": None,
                    "history": snapshot.get("history") or [],
                }
            except Exception as exc:
                log.exception("Benchmark çalışması başarısız: %s", exc)
                snapshot = self._mark_error(job_id, str(exc))
                return {
                    "ok": False,
                    "jobId": job_id,
                    "status": "error",
                    "progress": snapshot.get("progress", 0),
                    "stage": snapshot.get("stage", "idle"),
                    "message": snapshot.get("message", ""),
                    "error": str(exc),
                    "startedAt": started_at,
                    "finishedAt": snapshot.get("finishedAt"),
                    "partial": snapshot.get("partial") or {},
                    "result": None,
                    "history": snapshot.get("history") or [],
                }
        finally:
            try:
                self._run_lock.release()
            except RuntimeError:
                pass

    def history(self) -> list[dict[str, Any]]:
        """Son 10 benchmark özetini (eskiden yeniye) döndürür."""
        with self._lock:
            return [dict(item) for item in self._history[-HISTORY_LIMIT:]]

    def shutdown(self) -> None:
        """Çalışan arka plan görevini iptal bayrağıyla nazikçe durdurur."""
        with self._lock:
            self._cancel.set()
            thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            try:
                thread.join(timeout=15.0)
            except Exception:
                pass

    # ------------------------------------------------------- iç durum yönetimi
    def _start_payload_locked(self, already: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": True,
            "jobId": self._job_id or "",
            "status": "running",
            "startedAt": self._started_at,
            "progress": int(self._progress),
            "stage": self._stage,
            "message": self._message,
        }
        if already:
            payload["alreadyRunning"] = True
        return payload

    def _begin_job_locked(self) -> tuple[str, int, threading.Event]:
        job_id = f"bench-{_now_ms()}-{uuid.uuid4().hex[:6]}"
        started_at = _now_ms()
        cancel = threading.Event()
        self._job_id = job_id
        self._cancel = cancel
        self._state_status = "running"
        self._progress = 0
        self._stage = "idle"
        self._message = "Benchmark başlatılıyor…"
        self._started_at = started_at
        self._finished_at = None
        self._error = None
        self._partial = {}
        self._result = None
        return job_id, started_at, cancel

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "ok": True,
            "jobId": self._job_id or "",
            "status": self._state_status,
            "progress": int(self._progress),
            "stage": self._stage,
            "message": self._message,
            "startedAt": self._started_at,
            "finishedAt": self._finished_at,
            "error": self._error,
            "partial": copy.deepcopy(self._partial),
            "result": self._result,
            "history": [dict(item) for item in self._history],
        }

    def _update_progress(
        self,
        job_id: str,
        progress: Any,
        stage: str,
        message: str,
        partial_update: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if self._job_id != job_id or self._state_status != "running":
                return None
            try:
                value = int(round(float(progress)))
            except Exception:
                value = self._progress
            value = max(0, min(100, value))
            if value < self._progress:
                value = self._progress
            self._progress = value
            if stage in _VALID_STAGES:
                self._stage = stage
            self._message = str(message)
            if isinstance(partial_update, dict):
                self._partial.update(partial_update)
            return self._snapshot_locked()

    def _complete_job(
        self,
        job_id: str,
        result: dict[str, Any],
        finished_at: int,
        partial_final: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._job_id == job_id:
                if isinstance(partial_final, dict):
                    self._partial.update(partial_final)
                self._state_status = "done"
                self._progress = 100
                self._stage = "final"
                self._message = "Benchmark tamamlandı."
                self._finished_at = finished_at
                self._error = None
                self._result = result
            return self._snapshot_locked()

    def _mark_cancelled(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            if self._job_id == job_id and self._state_status == "running":
                self._state_status = "idle"
                self._progress = 0
                self._stage = "idle"
                self._message = "Benchmark iptal edildi."
                self._finished_at = _now_ms()
                self._error = None
                self._result = None
                self._partial = {}
            return self._snapshot_locked()

    def _mark_error(self, job_id: str, error: str) -> dict[str, Any]:
        with self._lock:
            if self._job_id == job_id and self._state_status == "running":
                self._state_status = "error"
                self._error = str(error)
                self._message = f"Benchmark sırasında hata oluştu: {error}"
                self._finished_at = _now_ms()
                self._result = None
            return self._snapshot_locked()

    def _previous_record(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._history:
                return None
            return dict(self._history[-1])

    def _run_job_thread(self, job_id: str, started_at: int, cancel: threading.Event) -> None:
        try:
            self._execute(job_id, started_at, cancel)
        except _Cancelled:
            self._mark_cancelled(job_id)
        except Exception as exc:
            log.exception("Benchmark arka plan görevi başarısız: %s", exc)
            self._mark_error(job_id, str(exc))
        finally:
            with self._lock:
                if self._thread is threading.current_thread():
                    self._thread = None
            try:
                self._run_lock.release()
            except RuntimeError:
                pass

    # ----------------------------------------------------------- ana akış
    def _execute(
        self,
        job_id: str,
        started_at: int,
        cancel: threading.Event,
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        def report(
            progress: Any,
            stage: str,
            message: str,
            partial_update: dict[str, Any] | None = None,
        ) -> None:
            snapshot = self._update_progress(job_id, progress, stage, message, partial_update)
            if progress_cb is not None and snapshot is not None:
                try:
                    progress_cb(snapshot)
                except Exception:
                    pass

        prev_record = self._previous_record()
        sections: dict[str, Any] = {}
        thermal_after: list[dict[str, Any]] = []

        # 1) CPU ------------------------------------------------------------
        try:
            cpu_section, cpu_partial, thermal_after = self._run_cpu_stage(cancel, report)
        except _Cancelled:
            raise
        except Exception as exc:
            log.exception("CPU benchmark bölümü başarısız: %s", exc)
            cpu_section = _fallback_cpu_section(str(exc))
            cpu_partial = {"score": 0, "error": str(exc)}
            thermal_after = []
        sections["cpu"] = cpu_section
        report(30, "cpu", "CPU ölçümü tamamlandı.", {"cpu": cpu_partial})
        if cancel.is_set():
            raise _Cancelled()

        # 2) Bellek ---------------------------------------------------------
        try:
            memory_section, memory_partial = self._run_memory_stage(cancel, report)
        except _Cancelled:
            raise
        except Exception as exc:
            log.exception("Bellek benchmark bölümü başarısız: %s", exc)
            memory_section = _fallback_memory_section(str(exc))
            memory_partial = {"score": 0, "error": str(exc)}
        sections["memory"] = memory_section
        report(50, "memory", "Bellek ölçümü tamamlandı.", {"memory": memory_partial})
        if cancel.is_set():
            raise _Cancelled()

        # 3) Diskler --------------------------------------------------------
        try:
            disks, disk_partial = self._run_disk_stage(cancel, report)
        except _Cancelled:
            raise
        except Exception as exc:
            log.exception("Disk benchmark bölümü başarısız: %s", exc)
            disks = _fallback_disks(str(exc))
            disk_partial = [
                {
                    "device": d.get("device"),
                    "mountpoint": d.get("mountpoint"),
                    "readMBps": d.get("readMBps"),
                    "writeMBps": d.get("writeMBps"),
                    "latencyMs": d.get("latencyMs"),
                    "score": d.get("score"),
                    "percent": d.get("percent"),
                    "testedMB": d.get("testedMB"),
                    "skipped": d.get("skipped"),
                }
                for d in disks
            ]
        sections["disks"] = disks
        report(72, "disk", "Disk ölçümü tamamlandı.", {"disks": disk_partial})
        if cancel.is_set():
            raise _Cancelled()

        # 4) Ağ -------------------------------------------------------------
        try:
            network_section, network_partial = self._run_network_stage(cancel, report)
        except _Cancelled:
            raise
        except Exception as exc:
            log.exception("Ağ benchmark bölümü başarısız: %s", exc)
            network_section = _fallback_network_section(str(exc))
            network_partial = {"score": 0, "error": str(exc)}
        sections["network"] = network_section
        report(88, "network", "Ağ ölçümü tamamlandı.", {"network": network_partial})
        if cancel.is_set():
            raise _Cancelled()

        # 5) Sistem ---------------------------------------------------------
        try:
            system_section, system_partial = self._run_system_stage(cancel, report)
        except _Cancelled:
            raise
        except Exception as exc:
            log.exception("Sistem özeti bölümü başarısız: %s", exc)
            system_section = _fallback_system_section(str(exc))
            system_partial = {"error": str(exc)}
        sections["system"] = system_section
        report(95, "system", "Sistem özeti tamamlandı.", {"system": system_partial})
        if cancel.is_set():
            raise _Cancelled()

        # 6) Sonuçlar -------------------------------------------------------
        report(97, "final", "Sonuçlar ve puanlar hesaplanıyor…")
        cpu_score = int(round(_clamp(sections["cpu"].get("score", 0.0))))
        memory_score = int(round(_clamp(sections["memory"].get("score", 0.0))))
        disk_score = _combine_disk_score(disks)
        network_score = int(round(_clamp(sections["network"].get("score", 0.0))))
        breakdown = {
            "cpu": cpu_score,
            "memory": memory_score,
            "disk": disk_score,
            "network": network_score,
        }
        total_score = int(
            round(
                _clamp(
                    _WEIGHTS["cpu"] * cpu_score
                    + _WEIGHTS["memory"] * memory_score
                    + _WEIGHTS["disk"] * disk_score
                    + _WEIGHTS["network"] * network_score,
                    0.0,
                    100.0,
                )
            )
        )
        grade, rating = _grade_for(total_score)
        bottleneck = _pick_bottleneck(sections, breakdown)
        hottest = _pick_hottest(thermal_after, sections["cpu"].get("temperature"))
        comparison = _build_comparison(prev_record, total_score, breakdown)
        summary = _build_summary(total_score, grade, rating, bottleneck, comparison)

        finished_at = _now_ms()
        duration_ms = max(0, int(finished_at - started_at))
        record = {
            "id": job_id,
            "ts": int(started_at),
            "totalScore": total_score,
            "grade": grade,
            "cpuScore": cpu_score,
            "memoryScore": memory_score,
            "diskScore": disk_score,
            "networkScore": network_score,
            "durationMs": duration_ms,
        }
        with self._lock:
            self._history.append(record)
            if len(self._history) > HISTORY_LIMIT:
                self._history = self._history[-HISTORY_LIMIT:]
            history_copy = [dict(item) for item in self._history]
            history_full = [dict(item) for item in self._history]
        if self._history_path:
            _save_history_file(self._history_path, history_full)

        result: dict[str, Any] = {
            "ok": True,
            "jobId": job_id,
            "status": "done",
            "progress": 100,
            "stage": "final",
            "startedAt": int(started_at),
            "finishedAt": int(finished_at),
            "durationMs": duration_ms,
            "score": {
                "total": total_score,
                "grade": grade,
                "rating": rating,
                "cpu": cpu_score,
                "memory": memory_score,
                "disk": disk_score,
                "network": network_score,
            },
            "sections": sections,
            "bottleneck": bottleneck,
            "hottest": hottest,
            "summary": summary,
            "comparison": comparison,
            "history": history_copy,
        }
        partial_final = {
            "cpu": sections["cpu"].get("score", cpu_score),
            "disks": disk_partial if isinstance(disk_partial, list) else [],
        }
        final_snapshot = self._complete_job(job_id, result, finished_at, partial_final)
        if progress_cb is not None:
            try:
                progress_cb(final_snapshot)
            except Exception:
                pass
        return result

    # --------------------------------------------------------- aşama: CPU
    def _run_cpu_stage(
        self, cancel: threading.Event, report: Any
    ) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
        identity = _system_identity_cached()
        monitor = self._monitor
        report(5, "cpu", "CPU tek çekirdek hızı ölçülüyor…")
        if cancel.is_set():
            raise _Cancelled()
        before_item: dict[str, Any] | None = None
        try:
            before_item = _pick_cpu_thermal(_read_thermal_snapshot(monitor))
        except Exception:
            before_item = None

        try:
            psutil.cpu_percent(interval=None, percpu=False)
        except Exception:
            pass
        sampler = _CpuLoadSampler(interval=0.12)
        sampler.start()
        try:
            single_target = 0.4 if self.quick else 1.05
            single = _measure_single_core(cancel, single_target)
            report(16, "cpu", "Çok çekirdek performansı ölçülüyor…")
            logical = int(psutil.cpu_count(logical=True) or os.cpu_count() or 1)
            workers = _cpu_worker_count(logical)
            if self.quick:
                workers = 1 if logical < 2 else min(workers, 4)
            per_worker_seconds = 0.36 if self.quick else 0.9
            multi = _measure_multi_core(cancel, single["rate"], workers, per_worker_seconds)
        finally:
            samples = sampler.stop()

        if cancel.is_set():
            raise _Cancelled()
        report(27, "cpu", "CPU yük ve sıcaklık değerleri değerlendiriliyor…")
        after_thermal: list[dict[str, Any]] = []
        try:
            after_thermal = _read_thermal_snapshot(monitor)
        except Exception:
            after_thermal = []
        after_item = _pick_cpu_thermal(after_thermal)
        temperature = _build_cpu_temperature(before_item, after_item)

        if not samples:
            try:
                samples = [round(_clamp(psutil.cpu_percent(interval=None, percpu=False)), 1)]
            except Exception:
                samples = [0.0]
        load_avg = round(sum(samples) / len(samples), 1)
        peak_load = round(max(samples), 1)

        single_score = int(round(_clamp(single["opsPerSec"] / _CPU_SINGLE_REF_OPS * 100.0)))
        multi_ops = int(multi["totalOpsPerSec"])
        multi_score = int(
            round(_clamp(multi_ops / (_CPU_SINGLE_REF_OPS * _CPU_MULTI_REF_CORES) * 100.0))
        )
        speedup_raw = (multi_ops / single["opsPerSec"]) if single["opsPerSec"] > 0 else 0.0
        speedup = round(_clamp(speedup_raw, 0.0, float(max(int(multi["workers"]), 1))), 2)
        cpu_score = int(round(_clamp(0.4 * single_score + 0.6 * multi_score)))

        section: dict[str, Any] = {
            "name": identity.get("cpu", "İşlemci"),
            "cores": identity.get("cores", 1),
            "threads": identity.get("threads", 1),
            "iterations": int(single["iterations"]),
            "opsPerSec": int(single["opsPerSec"]),
            "durationMs": int(single["durationMs"]),
            "singleCoreScore": single_score,
            "multiIterations": int(multi["totalIterations"]),
            "multiIterationsPerWorker": int(multi["iterationsPerWorker"]),
            "multiOpsPerSec": multi_ops,
            "multiDurationMs": int(multi["windowMs"]),
            "multiCoreScore": multi_score,
            "speedup": speedup,
            "threadsUsed": int(multi["workers"]),
            "workers": int(multi["workers"]),
            "method": str(multi["method"]),
            "loadAvgPercent": load_avg,
            "peakLoadPercent": peak_load,
            "loadSamples": len(samples),
            "temperature": temperature,
            "score": cpu_score,
            "cpuScore": cpu_score,
        }
        partial = {
            "name": section["name"],
            "singleCoreScore": single_score,
            "multiCoreScore": multi_score,
            "speedup": speedup,
            "score": cpu_score,
            "loadAvgPercent": load_avg,
            "peakLoadPercent": peak_load,
            "loadSamples": len(samples),
            "temperature": temperature,
            "method": section["method"],
        }
        return section, partial, after_thermal

    # ------------------------------------------------------- aşama: bellek
    def _run_memory_stage(
        self, cancel: threading.Event, report: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        report(32, "memory", "Bellek kullanımı ve bant genişliği ölçülüyor…")
        vm = psutil.virtual_memory()
        sm = psutil.swap_memory()
        total = int(vm.total)
        available = int(getattr(vm, "available", getattr(vm, "free", 0)) or 0)
        used = max(0, total - available)
        percent = round(_clamp(float(vm.percent)), 1)
        swap_total = int(getattr(sm, "total", 0) or 0)
        swap_used = int(getattr(sm, "used", 0) or 0)
        swap_percent = round(_clamp(float(getattr(sm, "percent", 0.0) or 0.0)), 1)

        report(38, "memory", "Bellek okuma, yazma ve kopyalama hızları ölçülüyor…")
        if cancel.is_set():
            raise _Cancelled()
        bandwidth = _measure_memory_bandwidth(cancel, total, self.quick)
        report(47, "memory", "Bellek gecikmesi ve baskısı değerlendiriliyor…")

        read_mbps = _finite_float(bandwidth.get("readMBps"))
        write_mbps = _finite_float(bandwidth.get("writeMBps"))
        copy_mbps = _finite_float(bandwidth.get("copyMBps"))
        latency_ns = _finite_float(bandwidth.get("latencyNs"))
        available_percent = round((available / total * 100.0) if total > 0 else 0.0, 1)
        pressure_percent = round(_clamp(percent + swap_percent * 0.15), 1)
        pressure = _memory_pressure_label(pressure_percent)

        bw_read_score = _clamp(read_mbps / _MEM_READ_REF_MBPS * 100.0)
        bw_write_score = _clamp(write_mbps / _MEM_WRITE_REF_MBPS * 100.0)
        bw_copy_score = _clamp(copy_mbps / _MEM_COPY_REF_MBPS * 100.0)
        bandwidth_score = 0.30 * bw_read_score + 0.35 * bw_write_score + 0.35 * bw_copy_score
        free_score = _clamp((available_percent - 5.0) / 45.0 * 100.0)
        memory_score = int(round(_clamp(0.68 * bandwidth_score + 0.32 * free_score)))

        buffer_bytes = int(bandwidth.get("bufferBytes") or 0)
        section: dict[str, Any] = {
            "total": total,
            "used": used,
            "available": available,
            "percent": percent,
            "swapTotal": swap_total,
            "swapUsed": swap_used,
            "swapPercent": swap_percent,
            "readMBps": round(read_mbps, 1),
            "writeMBps": round(write_mbps, 1),
            "copyMBps": round(copy_mbps, 1),
            "latencyNs": round(latency_ns, 1),
            "bufferMB": round(buffer_bytes / (1024 * 1024), 1),
            "bufferBytes": buffer_bytes,
            "passes": bandwidth.get("passes") or {"read": 0, "write": 0, "copy": 0},
            "pressure": pressure,
            "pressurePercent": pressure_percent,
            "availablePercent": available_percent,
            "bandwidthScore": int(round(_clamp(bandwidth_score))),
            "memoryScore": memory_score,
            "score": memory_score,
        }
        partial = {
            "total": total,
            "used": used,
            "available": available,
            "percent": percent,
            "availablePercent": available_percent,
            "swapPercent": swap_percent,
            "readMBps": section["readMBps"],
            "writeMBps": section["writeMBps"],
            "copyMBps": section["copyMBps"],
            "latencyNs": section["latencyNs"],
            "pressure": pressure,
            "pressurePercent": pressure_percent,
            "score": memory_score,
        }
        return section, partial

    # -------------------------------------------------------- aşama: disk
    def _run_disk_stage(
        self, cancel: threading.Event, report: Any
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        report(51, "disk", "Disk bölümleri taranıyor…")
        partitions = _iter_partitions()
        disks: list[dict[str, Any]] = []
        total_parts = max(len(partitions), 1)
        for index, part in enumerate(partitions):
            if cancel.is_set():
                raise _Cancelled()

            def disk_progress(fraction: Any, message: str, _index: int = index) -> None:
                frac = _clamp(fraction, 0.0, 1.0) / 100.0
                progress = 52 + int(19 * ((_index + frac) / total_parts))
                report(min(71, progress), "disk", message)

            try:
                record = _test_disk_partition(part, self.quick, cancel, disk_progress)
            except _Cancelled:
                raise
            except Exception as exc:
                log.debug("Disk bölümü test edilemedi: %s", exc)
                record = _skipped_disk_record(part, f"Disk testi yapılamadı: {exc}")
            disks.append(record)

        partial = [
            {
                "device": d.get("device"),
                "mountpoint": d.get("mountpoint"),
                "readMBps": d.get("readMBps"),
                "writeMBps": d.get("writeMBps"),
                "latencyMs": d.get("latencyMs"),
                "score": d.get("score"),
                "percent": d.get("percent"),
                "testedMB": d.get("testedMB"),
                "skipped": d.get("skipped"),
            }
            for d in disks
        ]
        return disks, partial

    # --------------------------------------------------------- aşama: ağ
    def _run_network_stage(
        self, cancel: threading.Event, report: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        quick = self.quick
        report(73, "network", "Aktif ağ hızı ölçülüyor…")
        if cancel.is_set():
            raise _Cancelled()
        active_down, active_up = _measure_active_network(cancel, 0.65 if quick else 1.0)
        link_mbps = _link_speed_mbps()

        report(77, "network", "İnternet indirme hızı test ediliyor…")
        if cancel.is_set():
            raise _Cancelled()
        download_mbps: float | None = None
        try:
            download_mbps = _http_download_test(
                cancel,
                max_bytes=800_000 if quick else 1_500_000,
                timeout=3.0 if quick else 4.0,
            )
        except _Cancelled:
            raise
        except Exception:
            download_mbps = None
        if download_mbps is not None and download_mbps > 0:
            method = "http-download"
        else:
            method = "active-throughput"
            download_mbps = round(active_down, 2)

        report(80, "network", "Ping gecikmeleri ölçülüyor…")
        if cancel.is_set():
            raise _Cancelled()
        gateway: str | None = None
        try:
            gateway = default_gateway()
        except Exception:
            gateway = None
        targets: list[tuple[str, str]] = [("1.1.1.1", "Cloudflare"), ("8.8.8.8", "Google")]
        if gateway and all(target != gateway for target, _label in targets):
            targets.append((gateway, "Varsayılan Ağ Geçidi"))

        ping_count = 1 if quick else 3
        ping_timeout = 500 if quick else 750
        pings: list[dict[str, Any]] = []
        total_targets = max(len(targets), 1)
        for index, (target, label) in enumerate(targets):
            if cancel.is_set():
                raise _Cancelled()
            progress = 80 + int(7 * index / total_targets)
            report(progress, "network", f"{label} ({target}) adresine ping atılıyor…")
            raw = ping_host(target, count=ping_count, timeout_ms=ping_timeout)
            pings.append(
                {
                    "target": target,
                    "label": label,
                    "minMs": raw.get("minMs"),
                    "avgMs": raw.get("avgMs"),
                    "maxMs": raw.get("maxMs"),
                    "lossPercent": raw.get("lossPercent", 100.0),
                    "sent": int(raw.get("sent", 0)),
                    "received": int(raw.get("received", 0)),
                    "ok": bool(raw.get("ok")),
                }
            )

        if cancel.is_set():
            raise _Cancelled()
        score = _network_score(pings, method, download_mbps, gateway)
        speed_mbps = download_mbps if download_mbps is not None else round(active_down, 3)
        public_ok = [
            p for p in pings if p["target"] in ("1.1.1.1", "8.8.8.8") and p.get("ok") and p.get("avgMs") is not None
        ]
        avg_ping = (
            round(min(_finite_float(p["avgMs"]) for p in public_ok), 2) if public_ok else None
        )
        section: dict[str, Any] = {
            "activeDownMbps": round(_finite_float(active_down), 3),
            "activeUpMbps": round(_finite_float(active_up), 3),
            "downloadMbps": download_mbps,
            "uploadMbps": None,
            "linkMbps": link_mbps,
            "method": method,
            "speedMbps": round(_finite_float(speed_mbps), 3),
            "avgPingMs": avg_ping,
            "gateway": gateway,
            "pings": pings,
            "score": int(score),
        }
        partial = {
            "activeDownMbps": section["activeDownMbps"],
            "activeUpMbps": section["activeUpMbps"],
            "downloadMbps": download_mbps,
            "uploadMbps": None,
            "linkMbps": link_mbps,
            "method": method,
            "pings": [dict(p) for p in pings],
            "score": int(score),
        }
        return section, partial

    # ------------------------------------------------------ aşama: sistem
    def _run_system_stage(
        self, cancel: threading.Event, report: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        report(89, "system", "Süreçler ve sistem özeti toplanıyor…")
        if cancel.is_set():
            raise _Cancelled()
        identity = _system_identity_cached()
        boot_time: float | None = None
        try:
            boot_time = float(psutil.boot_time())
        except Exception:
            boot_time = None
        uptime = max(0, int(time.time() - boot_time)) if boot_time else 0

        top_processes: list[dict[str, Any]] = []
        browsers: list[dict[str, Any]] = []
        processes_summary: dict[str, Any] | None = None
        process_count = 0
        proc_data: dict[str, Any] | None = None
        if self._processes is not None:
            try:
                fn = getattr(self._processes, "get_processes", None)
                if callable(fn):
                    candidate = fn()
                    if isinstance(candidate, dict):
                        proc_data = candidate
            except Exception as exc:
                log.debug("Süreç yöneticisi verisi alınamadı: %s", exc)
                proc_data = None

        if proc_data is not None:
            groups = [g for g in (proc_data.get("groups") or []) if isinstance(g, dict)]
            summary = proc_data.get("summary") if isinstance(proc_data.get("summary"), dict) else {}
            try:
                process_count = int(
                    summary.get("total")
                    or len(proc_data.get("processes") or [])
                    or len(groups)
                    or 0
                )
            except Exception:
                process_count = len(groups)
            top_processes = _top_processes_from_groups(groups, 8)
            for group in groups:
                if not group.get("isBrowser"):
                    continue
                try:
                    pids = group.get("pids") or []
                    browsers.append(
                        {
                            "name": str(group.get("name") or "Tarayıcı"),
                            "processes": int(
                                group.get("instanceCount")
                                or (len(pids) if isinstance(pids, list) else 0)
                                or 1
                            ),
                            "memoryBytes": int(group.get("memoryBytes") or 0),
                            "cpu": round(_finite_float(group.get("cpu")), 1),
                            "safety": str(group.get("safety") or "caution"),
                        }
                    )
                except Exception:
                    continue
            browsers.sort(key=lambda item: (-int(item.get("memoryBytes", 0)), str(item.get("name", "")).lower()))
            if summary:
                try:
                    processes_summary = {
                        "total": int(summary.get("total") or process_count),
                        "safe": int(summary.get("safe") or 0),
                        "caution": int(summary.get("caution") or 0),
                        "protected": int(summary.get("protected") or 0),
                        "source": "processes",
                    }
                except Exception:
                    processes_summary = None
        else:
            proc_info = _psutil_process_data(cancel)
            process_count = int(proc_info.get("processCount") or 0)
            top_processes = list(proc_info.get("topProcesses") or [])
            browsers = list(proc_info.get("browsers") or [])
            processes_summary = {
                "total": process_count,
                "safe": None,
                "caution": None,
                "protected": None,
                "source": "psutil",
            }
        if process_count <= 0:
            try:
                process_count = len(psutil.pids())
            except Exception:
                process_count = 0

        report(92, "system", "Tarayıcı önbelleği bilgisi alınıyor…")
        if cancel.is_set():
            raise _Cancelled()
        cache_bytes, cleanable_bytes, cache_details, cache_notes = _collect_browser_cache(self._maintenance)

        section: dict[str, Any] = {
            "os": identity.get("os", "Bilinmeyen"),
            "platform": identity.get("platform", ""),
            "build": identity.get("build"),
            "hostname": identity.get("hostname", ""),
            "cpu": identity.get("cpu", "İşlemci"),
            "cores": identity.get("cores", 1),
            "threads": identity.get("threads", 1),
            "uptimeSeconds": int(uptime),
            "bootTime": int(boot_time) if boot_time else None,
            "processCount": int(process_count),
            "topProcesses": top_processes,
            "browsers": browsers,
            "processesSummary": processes_summary,
            "browserCacheBytes": cache_bytes,
            "cleanableBytes": cleanable_bytes,
            "browserCacheDetails": cache_details,
            "notes": cache_notes,
        }
        partial = {
            "os": section["os"],
            "hostname": section["hostname"],
            "processCount": section["processCount"],
            "browsers": [dict(b) for b in browsers],
            "browserCacheBytes": cache_bytes,
        }
        return section, partial


if __name__ == "__main__":  # pragma: no cover - spawn güvenliği
    multiprocessing.freeze_support()
    print("EFKPulse benchmark modülü. Kullanım için BenchmarkService sınıfını içe aktarın.")
