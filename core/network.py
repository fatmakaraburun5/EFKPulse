"""Ağ durumu ve Speedtest ölçümü (Free sürümde açık).

Harici bağımlılık gerektirmez: yalnızca standart kütüphane ve zaten
kullanılan ``psutil`` kullanılır. Tüm ölçümler try/except içinde yapılır;
internet yoksa veya bir uç nokta erişilemezse uygulama çökmez, anlaşılır
bir durum mesajı döndürülür.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import psutil

try:  # Benchmark modülü varsa gerçek ICMP ping kullanılır.
    from core.benchmark import ping_host
except Exception:  # pragma: no cover - benchmark her zaman mevcut
    ping_host = None  # type: ignore[assignment]


DOWNLOAD_URLS: tuple[str, ...] = (
    "https://proof.ovh.net/files/10Mb.dat",
    "https://httpbin.org/bytes/1048576",
)
UPLOAD_URL = "https://httpbin.org/post"
PING_HOST = "8.8.8.8"
CHUNK_SIZE = 65536
UPLOAD_BYTES = 1024 * 1024
SAMPLE_INTERVAL = 1.0
HISTORY_LIMIT = 8


def _safe_float(value: Any) -> float | None:
    try:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return max(0.0, number)
    except (TypeError, ValueError):
        return None


def _round(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


def _local_ip() -> str:
    """İlk döngü dışı IPv4 adresini döndürür; yoksa boş string."""
    try:
        for _name, addresses in sorted(psutil.net_if_addrs().items()):
            for address in addresses:
                if getattr(address, "family", None) == socket.AF_INET:
                    ip = str(address.address or "")
                    if ip and not ip.startswith("127."):
                        return ip
    except Exception:
        pass
    return ""


class NetworkManager:
    """Anlık ağ trafiği ve isteğe bağlı speedtest ölçümü."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._last_io: tuple[float, int, int] | None = None
        self._download_mbps: float | None = None
        self._upload_mbps: float | None = None
        self._sampler_started = False
        self._state: dict[str, Any] = {
            "running": False,
            "status": "idle",  # idle | running | ok | error
            "message": "Henüz ölçüm yapılmadı.",
            "result": None,
            "error": "",
            "startedAt": 0,
            "finishedAt": 0,
        }
        self._history: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ anlık trafik
    def _start_sampler(self) -> None:
        with self._lock:
            if self._sampler_started:
                return
            self._sampler_started = True

        def loop() -> None:
            while True:
                try:
                    self._sample_io()
                except Exception:
                    pass
                time.sleep(SAMPLE_INTERVAL)

        thread = threading.Thread(target=loop, name="efkpulse-net-sampler", daemon=True)
        thread.start()

    def _sample_io(self) -> None:
        now = time.monotonic()
        try:
            counters = psutil.net_io_counters()
            sent = int(getattr(counters, "bytes_sent", 0) or 0)
            received = int(getattr(counters, "bytes_recv", 0) or 0)
        except Exception:
            return
        with self._lock:
            previous = self._last_io
            self._last_io = (now, sent, received)
            if previous is None:
                return
            elapsed = now - previous[0]
            if elapsed <= 0:
                return
            down = _safe_float((received - previous[2]) * 8.0 / elapsed / 1_000_000.0)
            up = _safe_float((sent - previous[1]) * 8.0 / elapsed / 1_000_000.0)
            self._download_mbps = down if down is not None else 0.0
            self._upload_mbps = up if up is not None else 0.0

    def get_status(self) -> dict[str, Any]:
        """Anlık indirme/yükleme hızı, son ping ve yerel IP bilgisi."""
        self._start_sampler()
        # İlk örneklemede değer yoksa hemen bir örnek al.
        self._sample_io()
        with self._lock:
            result = self._state.get("result") or {}
            last_ping = _safe_float(result.get("pingMs"))
            interface = ""
            try:
                interface = next(
                    (name for name, stats in sorted(psutil.net_if_stats().items())
                     if getattr(stats, "isup", False) and not name.lower().startswith("lo")),
                    "",
                )
            except Exception:
                interface = ""
            return {
                "ok": True,
                "downloadMbps": _round(self._download_mbps),
                "uploadMbps": _round(self._upload_mbps),
                "pingMs": _round(last_ping),
                "localIp": _local_ip(),
                "interface": interface,
                "speedtest": self._public_state(),
                "timestamp": int(time.time() * 1000),
            }

    # ------------------------------------------------------------------ speedtest
    def _public_state(self) -> dict[str, Any]:
        with self._lock:
            result = dict(self._state["result"]) if isinstance(self._state.get("result"), dict) else None
            return {
                "running": bool(self._state["running"]),
                "status": str(self._state["status"]),
                "message": str(self._state["message"]),
                "result": result,
                "error": str(self._state["error"] or ""),
                "history": [dict(item) for item in self._history],
            }

    def get_speedtest_result(self) -> dict[str, Any]:
        try:
            return {"ok": True, **self._public_state()}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "running": False, "status": "error", "message": "Durum okunamadı."}

    def start_speedtest(self) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return {
                    "ok": True, "started": False, "running": True, "status": "running",
                    "message": "Ölçüm zaten devam ediyor.",
                }
            self._state.update({
                "running": True,
                "status": "running",
                "message": "Ölçüm başlatıldı: ping, indirme ve yükleme ölçülüyor…",
                "error": "",
                "startedAt": int(time.time() * 1000),
                "finishedAt": 0,
            })
        thread = threading.Thread(target=self._run_speedtest, name="efkpulse-speedtest", daemon=True)
        thread.start()
        return {"ok": True, "started": True, "running": True, "status": "running", "message": "Ölçüm başlatıldı."}

    def _set_state(self, **changes: Any) -> None:
        with self._lock:
            self._state.update(changes)

    def _measure_ping(self) -> tuple[float | None, float]:
        errors: list[str] = []
        for host in (PING_HOST, "1.1.1.1"):
            try:
                if ping_host is None:
                    raise RuntimeError("ping aracı kullanılamıyor")
                data = ping_host(host, count=3, timeout_ms=1200)
                if isinstance(data, dict) and data.get("ok"):
                    value = _safe_float(data.get("avgMs"))
                    if value is not None:
                        return value, float(data.get("lossPercent") or 0.0)
                errors.append(f"{host}: yanıt alınamadı")
            except Exception as exc:
                errors.append(f"{host}: {exc}")
        if errors:
            raise RuntimeError("Ping ölçülemedi (" + "; ".join(errors[:2]) + ")")
        return None, 100.0

    def _fetch_once(self, url: str, upload: bool = False, timeout: float = 12.0) -> float | None:
        payload = b""
        headers = {"User-Agent": "EFKPulse/1.0 (+speedtest)", "Cache-Control": "no-cache"}
        if upload:
            payload = os.urandom(UPLOAD_BYTES)
            headers["Content-Type"] = "application/octet-stream"
        request = urllib.request.Request(url, data=payload if upload else None, headers=headers, method="POST" if upload else "GET")
        started = time.perf_counter()
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if upload:
                # Sunucu yanıtını tüket; yükleme süresi istek gönderimiyle ölçülür.
                while response.read(CHUNK_SIZE):
                    pass
            else:
                total = 0
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    total += len(chunk)
                if total <= 0:
                    return None
        elapsed = time.perf_counter() - started
        if elapsed <= 0:
            return None
        bits = (len(payload) if upload else total) * 8.0
        return bits / elapsed / 1_000_000.0

    def _measure_download(self) -> tuple[float | None, str]:
        errors: list[str] = []
        for url in DOWNLOAD_URLS:
            try:
                value = self._fetch_once(url + ("&" if "?" in url else "?") + "t=" + str(int(time.time())) if "proof.ovh" not in url else url, timeout=15.0)
                if value is not None:
                    return value, url
                errors.append(f"{url}: veri alınamadı")
            except Exception as exc:
                errors.append(f"{url}: {exc}")
        raise RuntimeError("İndirme ölçülemedi (" + "; ".join(errors[:2]) + ")")

    def _measure_upload(self) -> tuple[float | None, str]:
        try:
            value = self._fetch_once(UPLOAD_URL, upload=True, timeout=15.0)
            if value is not None:
                return value, UPLOAD_URL
        except Exception as exc:
            raise RuntimeError(f"Yükleme ölçülemedi ({exc})") from exc
        raise RuntimeError("Yükleme ölçülemedi (sunucu yanıt vermedi)")

    def _run_speedtest(self) -> None:
        result: dict[str, Any] = {
            "downloadMbps": None,
            "uploadMbps": None,
            "pingMs": None,
            "lossPercent": None,
            "servers": {},
            "measuredAt": 0,
        }
        messages: list[str] = []
        failures: list[str] = []
        try:
            ping, loss = self._measure_ping()
            result["pingMs"] = _round(ping)
            result["lossPercent"] = _round(loss)
            messages.append("Ping ölçüldü." if ping is not None else "Ping ölçülemedi.")
        except Exception as exc:
            failures.append(str(exc))
            messages.append("Ping ölçülemedi.")
        try:
            download, download_url = self._measure_download()
            result["downloadMbps"] = _round(download)
            result["servers"]["download"] = download_url
            messages.append("İndirme ölçüldü.")
        except Exception as exc:
            failures.append(str(exc))
            messages.append("İndirme ölçülemedi.")
        try:
            upload, upload_url = self._measure_upload()
            result["uploadMbps"] = _round(upload)
            result["servers"]["upload"] = upload_url
            messages.append("Yükleme ölçüldü.")
        except Exception as exc:
            failures.append(str(exc))
            messages.append("Yükleme ölçülemedi.")
        result["measuredAt"] = int(time.time() * 1000)
        ok = any(value is not None for value in (result["downloadMbps"], result["uploadMbps"], result["pingMs"]))
        summary = self._summarize(result)
        if ok:
            message = summary + (" Bazı ölçümler yapılamadı: " + "; ".join(failures[:2]) if failures else "")
            status = "ok"
        else:
            message = "Speedtest tamamlanamadı: " + ("; ".join(failures[:2]) or "Ağ bağlantısı kullanılamıyor.")
            status = "error"
        with self._lock:
            self._state["result"] = result
            self._state["status"] = status
            self._state["message"] = message
            self._state["error"] = "; ".join(failures)
            self._state["running"] = False
            self._state["finishedAt"] = int(time.time() * 1000)
            self._history.insert(0, {"result": dict(result), "message": message, "status": status})
            del self._history[HISTORY_LIMIT:]

    @staticmethod
    def _summarize(result: dict[str, Any]) -> str:
        parts: list[str] = []
        if result.get("downloadMbps") is not None:
            parts.append(f"İndirme {result['downloadMbps']:.1f} Mbps")
        if result.get("uploadMbps") is not None:
            parts.append(f"Yükleme {result['uploadMbps']:.1f} Mbps")
        if result.get("pingMs") is not None:
            parts.append(f"Ping {result['pingMs']:.0f} ms")
        return " · ".join(parts) if parts else "Ölçüm sonucu yok."


network_manager = NetworkManager()


def get_network_status() -> dict[str, Any]:
    return network_manager.get_status()


def start_speedtest() -> dict[str, Any]:
    return network_manager.start_speedtest()


def get_speedtest_result() -> dict[str, Any]:
    return network_manager.get_speedtest_result()


__all__ = [
    "NetworkManager",
    "network_manager",
    "get_network_status",
    "start_speedtest",
    "get_speedtest_result",
]
