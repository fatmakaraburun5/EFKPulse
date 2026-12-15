"""EFKPulse Total Benchmark motoru testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_benchmark.py

Gerçek quick benchmark çalıştırılır; kullanıcı dosyalarına dokunulmaz ve
oluşturulan geçici test klasörleri/geçmiş dosyaları test sonunda temizlenir.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import benchmark as benchmark_mod  # noqa: E402
from core.benchmark import BenchmarkService, default_gateway, ping_host  # noqa: E402


def _leftover_bench_dirs(disks: list[dict]) -> list[str]:
    """Sistem geçici klasöründe ve disk köklerinde kalan test klasörlerini bulur."""
    candidates = [Path(tempfile.gettempdir())]
    for disk in disks:
        mountpoint = str(disk.get("mountpoint") or "")
        if mountpoint and Path(mountpoint).is_dir():
            candidates.append(Path(mountpoint))
    leftovers: list[str] = []
    seen: set[str] = set()
    for base in candidates:
        key = str(base).casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            for entry in base.glob("efkpulse_bench*"):
                leftovers.append(str(entry))
        except Exception:
            continue
    return leftovers


def _benchmark_threads() -> list[threading.Thread]:
    return [
        t
        for t in threading.enumerate()
        if t is not threading.current_thread() and t.name.startswith("efkpulse-benchmark")
    ]


class FakeMonitor:
    def __init__(self, thermal: list[dict]) -> None:
        self._thermal = list(thermal)
        self.refresh_calls = 0

    def refresh_sensors_now(self) -> dict:
        self.refresh_calls += 1
        return {"thermal": [dict(item) for item in self._thermal]}

    def get_latest(self) -> dict:
        return {"thermal": [dict(item) for item in self._thermal]}


class FakeMaintenance:
    def browser_cache_breakdown(self) -> list[dict]:
        return [
            {
                "id": "chrome",
                "name": "Google Chrome",
                "cacheBytes": 1_000_000,
                "codeCacheBytes": 250_000,
                "totalBytes": 1_250_000,
                "profiles": 2,
                "path": "C:/sahte/yol",
            },
            {
                "id": "firefox",
                "name": "Mozilla Firefox",
                "cacheBytes": 400_000,
                "codeCacheBytes": 0,
                "totalBytes": 400_000,
                "profiles": 1,
                "path": "C:/sahte/yol2",
            },
        ]


class FakeProcesses:
    def get_processes(self) -> dict:
        groups = [
            {
                "key": "chrome.exe",
                "name": "Google Chrome",
                "pids": [101, 102, 103],
                "leaderPid": 101,
                "cpu": 12.5,
                "memoryBytes": 500_000_000,
                "instanceCount": 3,
                "safety": "caution",
                "isBrowser": True,
            },
            {
                "key": "code.exe",
                "name": "Visual Studio Code",
                "pids": [201],
                "leaderPid": 201,
                "cpu": 4.0,
                "memoryBytes": 250_000_000,
                "instanceCount": 1,
                "safety": "safe",
                "isBrowser": False,
            },
            {
                "key": "system",
                "name": "System",
                "pids": [4],
                "leaderPid": 4,
                "cpu": 0.5,
                "memoryBytes": 1_000_000,
                "instanceCount": 1,
                "safety": "protected",
                "isBrowser": False,
            },
        ]
        return {
            "processes": [{"pid": 101}, {"pid": 102}, {"pid": 103}, {"pid": 201}, {"pid": 4}],
            "groups": groups,
            "icons": {},
            "summary": {"total": 5, "safe": 1, "caution": 3, "protected": 1, "totalMemory": 751_000_000, "totalCpu": 17.0},
        }


class PingHelperTests(unittest.TestCase):
    def test_ping_localhost(self) -> None:
        result = ping_host("127.0.0.1", count=2, timeout_ms=500)
        self.assertTrue(result["ok"], result)
        self.assertIsInstance(result["avgMs"], (int, float))
        self.assertGreaterEqual(result["avgMs"], 0)
        self.assertEqual(result["sent"], 2)
        self.assertEqual(result["received"], 2)
        self.assertEqual(result["lossPercent"], 0.0)
        self.assertLessEqual(result["minMs"], result["avgMs"])
        self.assertGreaterEqual(result["maxMs"], result["avgMs"])
        for key in ("host", "sent", "received", "lossPercent", "minMs", "avgMs", "maxMs", "ok"):
            self.assertIn(key, result)

    def test_ping_unreachable_does_not_crash(self) -> None:
        started = time.perf_counter()
        result = ping_host("192.0.2.1", count=1, timeout_ms=300)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 6.0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["lossPercent"], 100.0)
        self.assertIsNone(result["avgMs"])
        for key in ("host", "sent", "received", "lossPercent", "minMs", "avgMs", "maxMs", "ok"):
            self.assertIn(key, result)

    def test_ping_invalid_host(self) -> None:
        result = ping_host("", count=1, timeout_ms=200)
        self.assertFalse(result["ok"])
        self.assertEqual(result["lossPercent"], 100.0)

    def test_default_gateway_returns_ipv4_or_none(self) -> None:
        gateway = default_gateway()
        if gateway is not None:
            self.assertIsInstance(gateway, str)
            parts = gateway.split(".")
            self.assertEqual(len(parts), 4)
            for part in parts:
                self.assertTrue(part.isdigit())
                self.assertLessEqual(int(part), 255)


class MockedUnitTests(unittest.TestCase):
    def test_corrupt_history_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-bench-hist-") as tmp:
            history_path = Path(tmp) / "history.json"
            history_path.write_text("{bozuk json: [", encoding="utf-8")
            service = BenchmarkService(history_path=history_path, quick=True)
            self.assertEqual(service.history(), [])
            service.shutdown()

    def test_history_file_loads_last_ten_records(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-bench-hist-") as tmp:
            history_path = Path(tmp) / "history.json"
            records = [
                {
                    "id": f"test-{i}",
                    "ts": 1000 + i,
                    "totalScore": 50 + i,
                    "grade": "C",
                    "cpuScore": 60,
                    "memoryScore": 60,
                    "diskScore": 60,
                    "networkScore": 60,
                    "durationMs": 5000,
                }
                for i in range(12)
            ]
            history_path.write_text(
                json.dumps({"version": 1, "history": records}, ensure_ascii=False), encoding="utf-8"
            )
            service = BenchmarkService(history_path=history_path, quick=True)
            loaded = service.history()
            self.assertEqual(len(loaded), 10)
            self.assertEqual(loaded[0]["id"], "test-2")
            self.assertEqual(loaded[-1]["id"], "test-11")
            self.assertEqual(loaded[-1]["totalScore"], 61)
            service.shutdown()

    def test_thermal_pick_prefers_real_sensor_and_detects_estimated(self) -> None:
        mixed = [
            {"label": "GPU (Disk)", "value": 70.0, "source": "Storage"},
            {"label": "NVIDIA GPU", "value": 65.0, "source": "NVIDIA"},
            {"label": "CPU Package", "value": 58.0, "source": "ACPI"},
            {"label": "Tahmini Yük Isısı", "value": 49.0, "estimated": True},
        ]
        chosen = benchmark_mod._pick_cpu_thermal(mixed)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["label"], "CPU Package")
        self.assertFalse(chosen["estimated"])
        self.assertEqual(chosen["value"], 58.0)

        estimated_only = [{"label": "Tahmini Yük Isısı", "value": 62.5}]
        chosen_est = benchmark_mod._pick_cpu_thermal(estimated_only)
        self.assertIsNotNone(chosen_est)
        self.assertTrue(chosen_est["estimated"])
        self.assertEqual(chosen_est["label"], "Tahmini Yük Isısı")

        empty = benchmark_mod._build_cpu_temperature(None, None)
        self.assertIsNone(empty["start"])
        self.assertIsNone(empty["end"])
        self.assertIsNone(empty["peak"])
        self.assertEqual(empty["estimated"], False)

        temp = benchmark_mod._build_cpu_temperature(chosen, chosen_est)
        self.assertEqual(temp["start"], 58.0)
        self.assertEqual(temp["end"], 62.5)
        self.assertEqual(temp["peak"], 62.5)
        self.assertEqual(temp["delta"], 4.5)
        self.assertTrue(temp["estimated"])
        self.assertEqual(temp["label"], "Tahmini Yük Isısı")

        hottest = benchmark_mod._pick_hottest(mixed, None)
        self.assertEqual(hottest["label"], "GPU (Disk)")
        self.assertEqual(hottest["value"], 70.0)
        self.assertFalse(hottest["estimated"])

    def test_monitor_and_maintenance_integration_helpers(self) -> None:
        monitor = FakeMonitor([{"label": "Tahmini Yük Isısı", "value": 55.0, "estimated": True}])
        thermal = benchmark_mod._read_thermal_snapshot(monitor)
        self.assertEqual(len(thermal), 1)
        self.assertGreaterEqual(monitor.refresh_calls, 1)

        cache_bytes, cleanable_bytes, details, notes = benchmark_mod._collect_browser_cache(FakeMaintenance())
        self.assertEqual(cache_bytes, 1_650_000)
        self.assertEqual(cleanable_bytes, 1_650_000)
        self.assertEqual(len(details), 2)
        self.assertEqual(details[0]["name"], "Google Chrome")
        self.assertNotIn("path", details[0])
        self.assertEqual(notes, [])

        none_bytes, none_cleanable, none_details, none_notes = benchmark_mod._collect_browser_cache(None)
        self.assertIsNone(none_bytes)
        self.assertIsNone(none_cleanable)
        self.assertEqual(none_details, [])
        self.assertTrue(none_notes)

        class BrokenMaintenance:
            def browser_cache_breakdown(self) -> list[dict]:
                raise RuntimeError("bakım hatası")

        broken = benchmark_mod._collect_browser_cache(BrokenMaintenance())
        self.assertIsNone(broken[0])
        self.assertTrue(broken[3])

    def test_system_stage_uses_process_and_maintenance_summaries(self) -> None:
        service = BenchmarkService(
            quick=True,
            monitor=FakeMonitor([{"label": "CPU Package", "value": 60.0}]),
            processes=FakeProcesses(),
            maintenance=FakeMaintenance(),
        )
        messages: list[tuple[int, str, str]] = []

        def report(progress: int, stage: str, message: str, partial: dict | None = None) -> None:
            messages.append((progress, stage, message))

        section, partial = service._run_system_stage(threading.Event(), report)
        self.assertEqual(section["processCount"], 5)
        self.assertEqual(section["processesSummary"]["protected"], 1)
        self.assertEqual(section["processesSummary"]["source"], "processes")
        self.assertEqual(len(section["browsers"]), 1)
        self.assertEqual(section["browsers"][0]["name"], "Google Chrome")
        self.assertEqual(section["browsers"][0]["processes"], 3)
        self.assertEqual(section["browsers"][0]["memoryBytes"], 500_000_000)
        self.assertEqual(section["browsers"][0]["safety"], "caution")
        self.assertEqual(section["browserCacheBytes"], 1_650_000)
        self.assertEqual(section["cleanableBytes"], 1_650_000)
        self.assertTrue(section["topProcesses"])
        self.assertEqual(section["topProcesses"][0]["name"], "Google Chrome")
        self.assertTrue(section["os"])
        self.assertTrue(section["hostname"])
        self.assertGreaterEqual(section["uptimeSeconds"], 0)
        self.assertEqual(partial["processCount"], 5)
        json.dumps(section, ensure_ascii=False)
        service.shutdown()

    def test_network_score_formula_behaviour(self) -> None:
        good_pings = [
            {"target": "1.1.1.1", "ok": True, "avgMs": 12.0, "lossPercent": 0.0},
            {"target": "8.8.8.8", "ok": True, "avgMs": 15.0, "lossPercent": 0.0},
        ]
        fast = benchmark_mod._network_score(good_pings, "http-download", 120.0, "192.168.1.1")
        slow = benchmark_mod._network_score(good_pings, "http-download", 5.0, "192.168.1.1")
        self.assertGreater(fast, slow)
        self.assertLessEqual(fast, 100)
        self.assertGreaterEqual(slow, 0)

        offline_pings = [
            {"target": "1.1.1.1", "ok": False, "avgMs": None, "lossPercent": 100.0},
            {"target": "8.8.8.8", "ok": False, "avgMs": None, "lossPercent": 100.0},
        ]
        offline = benchmark_mod._network_score(offline_pings, "active-throughput", 0.0, "192.168.1.1")
        self.assertGreater(offline, 0)
        self.assertLess(offline, 25)
        local_only = benchmark_mod._network_score(
            offline_pings
            + [{"target": "192.168.1.1", "ok": True, "avgMs": 1.0, "lossPercent": 0.0}],
            "active-throughput",
            0.0,
            "192.168.1.1",
        )
        self.assertGreater(local_only, offline)

    def test_disk_score_penalises_full_disks(self) -> None:
        empty_score = benchmark_mod._disk_score(600.0, 400.0, 0.2, 20.0)
        half_score = benchmark_mod._disk_score(600.0, 400.0, 0.2, 55.0)
        full_score = benchmark_mod._disk_score(600.0, 400.0, 0.2, 95.0)
        slow_score = benchmark_mod._disk_score(80.0, 60.0, 9.0, 20.0)
        self.assertEqual(empty_score, half_score)
        self.assertGreater(empty_score, full_score)
        self.assertGreater(empty_score, slow_score)
        self.assertGreaterEqual(slow_score, 0)
        self.assertLessEqual(empty_score, 100)


class QuickBenchmarkTests(unittest.TestCase):
    def _assert_valid_result(self, result: dict) -> None:
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["progress"], 100)
        self.assertEqual(result["stage"], "final")
        self.assertIsInstance(result["jobId"], str)
        self.assertTrue(result["jobId"])
        self.assertIsInstance(result["startedAt"], int)
        self.assertIsInstance(result["finishedAt"], int)
        self.assertIsInstance(result["durationMs"], int)
        self.assertGreater(result["durationMs"], 0)

        score = result["score"]
        self.assertIsInstance(score["total"], int)
        self.assertGreaterEqual(score["total"], 0)
        self.assertLessEqual(score["total"], 100)
        self.assertIn(score["grade"], ("S", "A", "B", "C", "D"))
        self.assertIsInstance(score["rating"], str)
        self.assertTrue(score["rating"])
        for key in ("cpu", "memory", "disk", "network"):
            self.assertIsInstance(score[key], int)
            self.assertGreaterEqual(score[key], 0)
            self.assertLessEqual(score[key], 100)

        sections = result["sections"]
        for key in ("cpu", "memory", "disks", "network", "system"):
            self.assertIn(key, sections)

        # CPU
        cpu = sections["cpu"]
        self.assertGreater(cpu["iterations"], 0)
        self.assertGreater(cpu["opsPerSec"], 0)
        self.assertGreater(cpu["durationMs"], 0)
        self.assertGreater(cpu["singleCoreScore"], 0)
        self.assertGreater(cpu["multiCoreScore"], 0)
        self.assertGreater(cpu["multiOpsPerSec"], 0)
        self.assertGreaterEqual(cpu["speedup"], 0)
        self.assertGreaterEqual(cpu["threadsUsed"], 1)
        self.assertIn(cpu["method"], ("process", "thread", "sequential", "single-process"))
        self.assertGreaterEqual(cpu["loadAvgPercent"], 0)
        self.assertLessEqual(cpu["loadAvgPercent"], 100)
        self.assertGreaterEqual(cpu["peakLoadPercent"], 0)
        self.assertLessEqual(cpu["peakLoadPercent"], 100)
        self.assertGreaterEqual(cpu["loadSamples"], 2)
        self.assertGreaterEqual(cpu["peakLoadPercent"], cpu["loadAvgPercent"] - 0.01)
        temperature = cpu["temperature"]
        for key in ("start", "end", "peak", "delta", "estimated", "label", "source"):
            self.assertIn(key, temperature)
        self.assertIsInstance(temperature["estimated"], bool)
        self.assertTrue(cpu["name"])
        self.assertGreaterEqual(cpu["score"], 0)
        self.assertLessEqual(cpu["score"], 100)

        # Bellek
        memory = sections["memory"]
        self.assertGreater(memory["total"], 0)
        self.assertGreaterEqual(memory["used"], 0)
        self.assertGreaterEqual(memory["available"], 0)
        self.assertGreaterEqual(memory["percent"], 0)
        self.assertLessEqual(memory["percent"], 100)
        self.assertIn("swapTotal", memory)
        self.assertIn("swapUsed", memory)
        self.assertIn("swapPercent", memory)
        self.assertGreater(memory["readMBps"], 0)
        self.assertGreater(memory["writeMBps"], 0)
        self.assertGreater(memory["copyMBps"], 0)
        self.assertGreater(memory["latencyNs"], 0)
        self.assertIn(memory["pressure"], ("Düşük", "Orta", "Yüksek"))
        self.assertGreaterEqual(memory["pressurePercent"], 0)
        self.assertLessEqual(memory["pressurePercent"], 100)
        self.assertGreaterEqual(memory["availablePercent"], 0)
        self.assertLessEqual(memory["availablePercent"], 100)
        self.assertGreaterEqual(memory["memoryScore"], 0)
        self.assertLessEqual(memory["memoryScore"], 100)

        # Diskler
        disks = sections["disks"]
        self.assertIsInstance(disks, list)
        self.assertTrue(disks, "En az bir disk kaydı bekleniyordu")
        has_system_disk = any(
            str(d.get("device", "")).upper().startswith("C:") for d in disks
        )
        self.assertTrue(has_system_disk, f"C: kaydı bulunamadı: {[d.get('device') for d in disks]}")
        for disk in disks:
            for key in (
                "device", "mountpoint", "fstype", "total", "used", "free", "percent",
                "readMBps", "writeMBps", "latencyMs", "testedMB", "score", "skipped",
            ):
                self.assertIn(key, disk)
            self.assertGreaterEqual(disk["score"], 0)
            self.assertLessEqual(disk["score"], 100)
            if disk["skipped"]:
                self.assertTrue(disk.get("error"), "Atlanan disk için açıklama olmalı")
                self.assertIsNone(disk["readMBps"])
                self.assertEqual(disk["testedMB"], 0.0)
            else:
                self.assertGreater(disk["readMBps"], 0)
                self.assertGreater(disk["writeMBps"], 0)
                self.assertGreaterEqual(disk["latencyMs"], 0)
                self.assertGreater(disk["testedMB"], 0)
                self.assertTrue(disk.get("tempRemoved"), "Geçici test klasörü silinmeli")
        self.assertEqual(_leftover_bench_dirs(disks), [], "Geçici benchmark klasörü kalmış")

        # Ağ
        network = sections["network"]
        self.assertGreaterEqual(network["activeDownMbps"], 0)
        self.assertGreaterEqual(network["activeUpMbps"], 0)
        self.assertIn(network["method"], ("http-download", "active-throughput"))
        self.assertIn("linkMbps", network)
        self.assertIn("uploadMbps", network)
        pings = network["pings"]
        self.assertIsInstance(pings, list)
        targets = {p["target"] for p in pings}
        self.assertIn("1.1.1.1", targets)
        self.assertIn("8.8.8.8", targets)
        for ping in pings:
            for key in ("target", "label", "minMs", "avgMs", "maxMs", "lossPercent", "sent", "received", "ok"):
                self.assertIn(key, ping)
            self.assertGreaterEqual(ping["lossPercent"], 0)
            self.assertLessEqual(ping["lossPercent"], 100)
            self.assertGreaterEqual(ping["sent"], 1)
            self.assertGreaterEqual(ping["received"], 0)
            self.assertLessEqual(ping["received"], ping["sent"])
        if network["method"] == "http-download":
            self.assertIsNotNone(network["downloadMbps"])
            self.assertGreater(network["downloadMbps"], 0)
        self.assertGreaterEqual(network["score"], 0)
        self.assertLessEqual(network["score"], 100)

        # Sistem
        system = sections["system"]
        self.assertTrue(system["os"])
        self.assertTrue(system["hostname"])
        self.assertTrue(system["cpu"])
        self.assertGreaterEqual(system["cores"], 1)
        self.assertGreaterEqual(system["threads"], 1)
        self.assertGreaterEqual(system["uptimeSeconds"], 0)
        self.assertGreater(system["processCount"], 0)
        self.assertIsInstance(system["topProcesses"], list)
        self.assertTrue(system["topProcesses"])
        self.assertIsInstance(system["browsers"], list)
        for key in ("browserCacheBytes", "cleanableBytes", "processesSummary", "notes"):
            self.assertIn(key, system)

        # Kök alanlar
        bottleneck = result["bottleneck"]
        self.assertIn(bottleneck["type"], ("cpu", "memory", "disk", "network", "temperature"))
        self.assertTrue(bottleneck["title"])
        self.assertTrue(bottleneck["detail"])
        self.assertGreaterEqual(bottleneck["score"], 0)
        self.assertLessEqual(bottleneck["score"], 100)
        self.assertTrue(result["summary"])
        self.assertIn("hottest", result)
        self.assertTrue(result["comparison"])
        self.assertIsInstance(result["history"], list)

        # JSON serileştirme
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertIsInstance(dumped, str)
        roundtrip = json.loads(dumped)
        self.assertEqual(roundtrip["score"]["total"], score["total"])

    def test_quick_run_sync_history_and_comparison(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-bench-test-") as tmp:
            history_path = Path(tmp) / "benchmark_history.json"
            service = BenchmarkService(history_path=history_path, quick=True)
            try:
                first_started = time.perf_counter()
                first = service.run_sync()
                first_elapsed = time.perf_counter() - first_started
                self.assertLess(first_elapsed, 60.0)
                self._assert_valid_result(first)

                # İlk test: önceki kayıt yok.
                comparison = first["comparison"]
                self.assertIsNone(comparison["previous"])
                self.assertIsNone(comparison["deltaTotal"])
                self.assertEqual(comparison["text"], "Bu ilk benchmark testiniz.")
                self.assertEqual(len(first["history"]), 1)
                self.assertEqual(len(service.history()), 1)
                first_record = service.history()[0]
                for key in (
                    "id", "ts", "totalScore", "grade", "cpuScore", "memoryScore",
                    "diskScore", "networkScore", "durationMs",
                ):
                    self.assertIn(key, first_record)
                self.assertEqual(first_record["id"], first["jobId"])
                self.assertTrue(history_path.is_file())
                stored = json.loads(history_path.read_text(encoding="utf-8"))
                self.assertEqual(len(stored["history"]), 1)

                # İkinci test: önceki kayıtla karşılaştırma yapılır.
                second_started = time.perf_counter()
                second = service.run_sync()
                second_elapsed = time.perf_counter() - second_started
                self.assertLess(second_elapsed, 60.0)
                self._assert_valid_result(second)

                comparison2 = second["comparison"]
                self.assertIsNotNone(comparison2["previous"])
                self.assertEqual(
                    set(comparison2["previous"].keys()),
                    {"ts", "totalScore", "grade", "breakdown"},
                )
                self.assertEqual(comparison2["previous"]["totalScore"], first["score"]["total"])
                self.assertEqual(comparison2["previous"]["grade"], first["score"]["grade"])
                self.assertEqual(
                    set(comparison2["previous"]["breakdown"].keys()),
                    {"cpu", "memory", "disk", "network"},
                )
                self.assertIsInstance(comparison2["deltaTotal"], int)
                self.assertEqual(
                    comparison2["deltaTotal"],
                    second["score"]["total"] - first["score"]["total"],
                )
                for key in ("cpu", "memory", "disk", "network"):
                    self.assertIsInstance(comparison2["deltaBreakdown"][key], int)
                self.assertTrue(comparison2["text"])
                self.assertNotEqual(comparison2["text"], "Bu ilk benchmark testiniz.")

                self.assertEqual(len(second["history"]), 2)
                self.assertEqual(len(service.history()), 2)
                stored2 = json.loads(history_path.read_text(encoding="utf-8"))
                self.assertEqual(len(stored2["history"]), 2)
                self.assertEqual(service.status()["status"], "done")
                self.assertIsNotNone(service.status()["result"])
                self.assertEqual(service.status()["result"]["jobId"], second["jobId"])
                self.assertEqual(_leftover_bench_dirs(second["sections"]["disks"]), [])
            finally:
                service.shutdown()
            self.assertTrue(history_path.exists())
        # Geçici geçmiş dosyası da silinmiş olmalı (TemporaryDirectory temizler).
        self.assertFalse(history_path.exists())

    def test_start_poll_blocks_second_start_and_cleans_threads(self) -> None:
        service = BenchmarkService(quick=True)
        progress_values: list[int] = []
        stages_seen: set[str] = set()
        partial_keys: set[str] = set()
        final_status: dict | None = None
        try:
            started_at = time.perf_counter()
            started = service.start()
            self.assertLess(time.perf_counter() - started_at, 2.0)
            self.assertTrue(started["ok"])
            self.assertEqual(started["status"], "running")
            job_id = started["jobId"]
            self.assertIsInstance(job_id, str)
            self.assertTrue(job_id)
            self.assertIsInstance(started["startedAt"], int)

            # Çalışırken ikinci start engellenir ve aynı görevi döndürür.
            second = service.start()
            self.assertTrue(second["ok"])
            self.assertEqual(second["status"], "running")
            self.assertEqual(second["jobId"], job_id)

            deadline = time.perf_counter() + 60.0
            last_progress = -1
            while time.perf_counter() < deadline:
                snapshot = service.status(job_id)
                json.dumps(snapshot, ensure_ascii=False)
                self.assertTrue(snapshot["ok"])
                self.assertEqual(snapshot["jobId"], job_id)
                self.assertIn(snapshot["status"], ("running", "done", "error"))
                self.assertIsInstance(snapshot["progress"], int)
                self.assertGreaterEqual(snapshot["progress"], 0)
                self.assertLessEqual(snapshot["progress"], 100)
                self.assertGreaterEqual(snapshot["progress"], last_progress, "İlerleme geriye gitmemeli")
                last_progress = snapshot["progress"]
                progress_values.append(snapshot["progress"])
                self.assertIn(snapshot["stage"], ("idle", "cpu", "memory", "disk", "network", "system", "final"))
                stages_seen.add(snapshot["stage"])
                self.assertIsInstance(snapshot["message"], str)
                self.assertTrue(snapshot["message"])
                partial = snapshot.get("partial") or {}
                partial_keys.update(partial.keys())
                if snapshot["status"] == "running":
                    self.assertIsInstance(snapshot["history"], list)
                    self.assertIsNone(snapshot["error"])
                    self.assertTrue(snapshot.get("startedAt") is not None)
                    time.sleep(0.05)
                    continue
                final_status = snapshot
                break

            elapsed = time.perf_counter() - started_at
            self.assertIsNotNone(final_status, "Benchmark zamanında tamamlanmadı")
            assert final_status is not None
            self.assertEqual(final_status["status"], "done", final_status.get("error"))
            self.assertIsNone(final_status["error"])
            self.assertEqual(final_status["progress"], 100)
            self.assertEqual(final_status["stage"], "final")
            self.assertIsInstance(final_status["finishedAt"], int)
            self.assertGreaterEqual(final_status["finishedAt"], started["startedAt"])
            self.assertIsNotNone(final_status["result"])
            self._assert_valid_result(final_status["result"])
            self.assertLess(elapsed, 60.0)
            self.assertTrue(progress_values)
            self.assertEqual(progress_values[-1], 100)
            self.assertTrue(any(value > 0 for value in progress_values))
            self.assertGreaterEqual(len(progress_values), 2)
            self.assertIn("final", stages_seen)
            for key in ("cpu", "memory", "disks", "network"):
                self.assertIn(key, partial_keys)
            # Tamamlandıktan sonra yeni start yeni bir görev başlatır.
            self.assertEqual(service.status(job_id)["result"]["jobId"], job_id)
        finally:
            service.shutdown()
        time.sleep(0.05)
        self.assertEqual(_benchmark_threads(), [], "Benchmark iş parçacığı sızıntısı var")

    def test_shutdown_cancels_running_job(self) -> None:
        service = BenchmarkService(quick=True)
        started = service.start()
        job_id = started["jobId"]
        time.sleep(0.15)
        service.shutdown()
        time.sleep(0.05)
        self.assertEqual(_benchmark_threads(), [], "İptal edilen görev iş parçacığı kalmamalı")
        snapshot = service.status(job_id)
        self.assertNotEqual(snapshot["status"], "running")
        self.assertIn(snapshot["status"], ("idle", "done"))
        json.dumps(snapshot, ensure_ascii=False)
        # İptalden sonra servis yeniden kullanılabilir.
        result = service.run_sync()
        self._assert_valid_result(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
