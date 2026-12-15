"""EFKPulse çok katmanlı termal okuyucu testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_thermal.py
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import thermal  # noqa: E402
from core.monitor import SystemMonitor  # noqa: E402
from core.thermal import (  # noqa: E402
    ESTIMATED_LABEL,
    ESTIMATED_SOURCE,
    ThermalReader,
    build_estimated_thermal,
    classify_sensor_kind,
    dedupe_sensors,
    ensure_thermal_sensors,
    estimate_thermal_value,
    is_valid_temperature,
    kelvin_tenths_to_celsius,
    parse_acpi_zones,
    parse_cim_payload,
    parse_lhm_sensors,
    parse_psutil_temps,
    parse_thermal_zone_counters,
    thermal_zone_counter_to_celsius,
)


class ConversionTests(unittest.TestCase):
    def test_msacpi_kelvin_tenths_conversion(self) -> None:
        self.assertEqual(kelvin_tenths_to_celsius(2981), 24.95)
        self.assertEqual(kelvin_tenths_to_celsius("2981"), 24.95)
        self.assertAlmostEqual(kelvin_tenths_to_celsius(3000), 26.85, places=2)
        self.assertEqual(kelvin_tenths_to_celsius(0), None)
        self.assertEqual(kelvin_tenths_to_celsius(-50), None)
        self.assertEqual(kelvin_tenths_to_celsius(5000), None)  # > 150 °C
        self.assertEqual(kelvin_tenths_to_celsius("bozuk"), None)
        self.assertEqual(kelvin_tenths_to_celsius(float("nan")), None)

    def test_invalid_temperatures_are_rejected(self) -> None:
        for bad in (0, -1, -20.5, 150.01, 999, None, "x", float("inf"), float("nan")):
            self.assertFalse(is_valid_temperature(bad), msg=f"{bad!r} geçersiz olmalı")
        for good in (0.1, 24.95, 45, 150):
            self.assertTrue(is_valid_temperature(good), msg=f"{good!r} geçerli olmalı")

    def test_parse_acpi_zones_label_and_filtering(self) -> None:
        payload = [
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ00", "CurrentTemperature": 2981},
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ01", "CurrentTemperature": 0},
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ02", "CurrentTemperature": -100},
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ03", "CurrentTemperature": 5000},
            "bozuk",
        ]
        sensors = parse_acpi_zones(payload)
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["label"], "TZ00")
        self.assertEqual(sensors[0]["value"], 24.95)
        self.assertEqual(sensors[0]["source"], "ACPI WMI")

    def test_thermal_zone_counter_conversion(self) -> None:
        self.assertEqual(thermal_zone_counter_to_celsius(3001, 3001), 26.95)
        self.assertEqual(thermal_zone_counter_to_celsius(300.1, None), 26.95)
        self.assertIsNone(thermal_zone_counter_to_celsius(0, 0))
        self.assertIsNone(thermal_zone_counter_to_celsius(-5, -5))
        self.assertIsNone(thermal_zone_counter_to_celsius(4500, 4500))  # > 150 °C
        sensors = parse_thermal_zone_counters(
            [{"Type": "ThermalZone", "Name": r"\_TZ.TZ00", "Temperature": 300, "HighPrecisionTemperature": 3001}]
        )
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["label"], "TZ.TZ00")
        self.assertAlmostEqual(sensors[0]["value"], 26.95, places=2)


class ParserTests(unittest.TestCase):
    def test_lhm_and_ohm_parsing_with_classification(self) -> None:
        payload = [
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "CPU Package", "Identifier": "/amdcpu/0/temperature/0", "Value": 61.5, "SensorType": "Temperature"},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "GPU Core", "Identifier": "/gpu-nvidia/0/temperature/0", "Value": 55.0, "SensorType": "Temperature"},
            {"Type": "Monitor", "Source": "OpenHardwareMonitor", "Name": "Samsung SSD 990 (Disk)", "Identifier": "/nvme/0/temperature/0", "Value": 42.0, "SensorType": "Temperature"},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "Fan", "Identifier": "/ motherboard/0/fan/0", "Value": 1200, "SensorType": "Fan"},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "Geçersiz", "Identifier": "/cpu/0/temperature/1", "Value": 0, "SensorType": "Temperature"},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "Çok Sıcak", "Identifier": "/cpu/0/temperature/2", "Value": 190, "SensorType": "Temperature"},
        ]
        sensors = parse_lhm_sensors(payload)
        self.assertEqual(len(sensors), 3)
        by_label = {s["label"]: s for s in sensors}
        self.assertEqual(by_label["CPU Package"]["source"], "LibreHardwareMonitor")
        self.assertEqual(by_label["CPU Package"]["kind"], "cpu")
        self.assertEqual(by_label["GPU Core"]["kind"], "gpu")
        self.assertEqual(by_label["Samsung SSD 990 (Disk)"]["kind"], "disk")
        self.assertEqual(by_label["Samsung SSD 990 (Disk)"]["source"], "OpenHardwareMonitor")

    def test_classify_unknown_and_estimated(self) -> None:
        self.assertEqual(classify_sensor_kind(ESTIMATED_LABEL), "cpu")
        self.assertEqual(classify_sensor_kind("ACPI Zone"), "other")

    def test_cim_payload_routes_layers_and_tolerates_bad_items(self) -> None:
        payload = [
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ00", "CurrentTemperature": 2981},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "CPU Package", "Identifier": "/amdcpu/0/temperature/0", "Value": 50.0, "SensorType": "Temperature"},
            {"Type": "Monitor", "Source": "OpenHardwareMonitor", "Name": "GPU Core", "Identifier": "/gpu/0/temperature/0", "Value": 48.0, "SensorType": "Temperature"},
            None,
            123,
            {"Type": "Monitor", "Name": "Bozuk", "Value": "abc"},
        ]
        sensors = parse_cim_payload(payload)
        labels = {s["label"] for s in sensors}
        self.assertIn("TZ00", labels)
        self.assertIn("CPU Package", labels)
        self.assertIn("GPU Core", labels)
        self.assertEqual(len(sensors), 3)

    def test_parse_cim_payload_isolates_parser_exception(self) -> None:
        payload = [
            {"Type": "MSAcpi", "InstanceName": r"ACPI\ThermalZone\TZ00", "CurrentTemperature": 2981},
            {"Type": "Monitor", "Source": "LibreHardwareMonitor", "Name": "GPU Core", "Value": 49.0, "SensorType": "Temperature"},
        ]
        with mock.patch.object(thermal, "parse_acpi_zones", side_effect=RuntimeError("ACPI ayrıştırma hatası")):
            sensors = parse_cim_payload(payload)
        self.assertEqual([s["label"] for s in sensors], ["GPU Core"])

    def test_psutil_parsing(self) -> None:
        class Entry:
            def __init__(self, label: str, current: float) -> None:
                self.label = label
                self.current = current

        data = {"coretemp": [Entry("Package id 0", 47.0), Entry("Core 0", 44.0)], "acpitz": [Entry("", 0)]}
        sensors = parse_psutil_temps(data)
        labels = [s["label"] for s in sensors]
        self.assertIn("Package id 0 (coretemp)", labels)
        self.assertIn("Core 0 (coretemp)", labels)
        self.assertNotIn("acpitz", labels)
        self.assertEqual(len(sensors), 2)

    def test_dedupe_casefold_and_invalid_values(self) -> None:
        items = [
            {"label": "CPU Package", "value": 55.0, "source": "A"},
            {"label": "cpu package", "value": 60.0, "source": "B"},
            {"label": "GPU Core", "value": 0, "source": "A"},
            {"label": "Disk", "value": 200, "source": "A"},
            {"label": "Disk", "value": 41.5, "source": "A"},
            {"label": "  ", "value": 50, "source": "A"},
        ]
        sensors = dedupe_sensors(items)
        self.assertEqual([s["label"] for s in sensors], ["CPU Package", "Disk"])
        self.assertEqual(sensors[0]["value"], 55.0)
        self.assertEqual(sensors[1]["kind"], "disk")


class ReaderTests(unittest.TestCase):
    def test_layer_order_and_exception_tolerance(self) -> None:
        calls: list[str] = []

        def psutil_empty() -> list:
            calls.append("psutil")
            return []

        def acpi_raises() -> list:
            calls.append("cim")
            raise RuntimeError("CIM patladı")

        def fallback_ok() -> list:
            calls.append("powershell")
            return [{"label": "CPU Package", "value": 58.0, "source": "PowerShell"}]

        def nvidia_ok() -> list:
            calls.append("nvidia")
            return [{"label": "RTX 4060 (GPU)", "value": 52.0, "source": "NVIDIA SMI"}]

        reader = ThermalReader()
        with mock.patch.object(thermal, "read_psutil_temps", side_effect=psutil_empty), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=acpi_raises
        ), mock.patch.object(thermal, "read_powershell_thermal", side_effect=fallback_ok), mock.patch.object(
            thermal, "read_nvidia_gpu_temps", side_effect=nvidia_ok
        ), mock.patch.object(thermal, "run_ps", side_effect=AssertionError("gerçek PowerShell çağrılmamalı")):
            sensors = reader.read(force=True)
        self.assertEqual(calls, ["psutil", "cim", "powershell", "nvidia"])
        labels = [s["label"] for s in sensors]
        self.assertEqual(labels, ["CPU Package", "RTX 4060 (GPU)"])
        self.assertEqual([s["kind"] for s in sensors], ["cpu", "gpu"])

    def test_fallback_skipped_when_cim_has_sensors_and_nvidia_skipped_with_gpu(self) -> None:
        calls: list[str] = []

        def cim_ok() -> list:
            calls.append("cim")
            return [
                {"label": "CPU Package", "value": 55.0, "source": "LibreHardwareMonitor", "kind": "cpu"},
                {"label": "GPU Core", "value": 50.0, "source": "LibreHardwareMonitor", "kind": "gpu"},
            ]

        reader = ThermalReader()
        with mock.patch.object(thermal, "read_psutil_temps", side_effect=lambda: calls.append("psutil") or []), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=cim_ok
        ), mock.patch.object(
            thermal, "read_powershell_thermal", side_effect=lambda: calls.append("powershell") or []
        ), mock.patch.object(
            thermal, "read_nvidia_gpu_temps", side_effect=lambda: calls.append("nvidia") or []
        ):
            sensors = reader.read(force=True)
        self.assertEqual(calls, ["psutil", "cim"])
        self.assertEqual(len(sensors), 2)

    def test_psutil_result_short_circuits_windows_layers(self) -> None:
        calls: list[str] = []

        def psutil_ok() -> list:
            calls.append("psutil")
            return [{"label": "Package id 0 (coretemp)", "value": 46.0, "source": "psutil"}]

        reader = ThermalReader()
        with mock.patch.object(thermal, "read_psutil_temps", side_effect=psutil_ok), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=lambda: calls.append("cim") or []
        ), mock.patch.object(
            thermal, "read_powershell_thermal", side_effect=lambda: calls.append("powershell") or []
        ), mock.patch.object(
            thermal, "read_nvidia_gpu_temps", side_effect=lambda: calls.append("nvidia") or []
        ):
            sensors = reader.read(force=True)
        self.assertEqual(calls, ["psutil", "nvidia"])
        self.assertEqual(sensors[0]["value"], 46.0)

    def test_cache_and_negative_cache(self) -> None:
        calls: list[str] = []

        def empty_psutil() -> list:
            calls.append("psutil")
            return []

        def empty_cim() -> list:
            calls.append("cim")
            return []

        def empty_fallback() -> list:
            calls.append("powershell")
            return []

        def empty_nvidia() -> list:
            calls.append("nvidia")
            return []

        reader = ThermalReader(ttl=0.02, failure_ttl=60.0)
        with mock.patch.object(thermal, "read_psutil_temps", side_effect=empty_psutil), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=empty_cim
        ), mock.patch.object(
            thermal, "read_powershell_thermal", side_effect=empty_fallback
        ), mock.patch.object(thermal, "read_nvidia_gpu_temps", side_effect=empty_nvidia):
            self.assertEqual(reader.read(), [])
            self.assertEqual(len(calls), 4)
            # TTL içinde önbellekten boş liste döner, katmanlar tekrar çağrılmaz.
            self.assertEqual(reader.read(), [])
            self.assertEqual(len(calls), 4)
            # TTL geçse bile başarısız katmanlar failure_ttl boyunca atlanır.
            time.sleep(0.03)
            self.assertEqual(reader.read(), [])
            self.assertEqual(len(calls), 4)
            # Zorla okuma negatif önbelleği aşar.
            self.assertEqual(reader.read(force=True), [])
            self.assertEqual(len(calls), 8)

    def test_negative_cache_isolated_per_layer(self) -> None:
        calls: list[str] = []

        def failing_acpi() -> list:
            calls.append("cim")
            raise RuntimeError("yok")

        def fallback_ok() -> list:
            calls.append("powershell")
            return [{"label": "CPU Package", "value": 57.0, "source": "PowerShell"}]

        reader = ThermalReader(ttl=5.0, failure_ttl=60.0)
        with mock.patch.object(thermal, "read_psutil_temps", return_value=[]), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=failing_acpi
        ), mock.patch.object(thermal, "read_powershell_thermal", side_effect=fallback_ok), mock.patch.object(
            thermal, "read_nvidia_gpu_temps", return_value=[]
        ):
            first = reader.read()
            second = reader.read()
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        # Sonuç 5 sn önbellekten döndüğü için ikinci okumada katman çağrılmadı.
        self.assertEqual(calls, ["cim", "powershell"])


class EstimatedFallbackTests(unittest.TestCase):
    def test_estimated_fallback_contract_and_range(self) -> None:
        sensor = build_estimated_thermal(5.0, 50.0, disk_busy=None, disk_percent=40.0)
        self.assertEqual(sensor["label"], "Tahmini Yük Isısı")
        self.assertEqual(sensor["source"], "Yük Tahmini")
        self.assertIs(sensor["estimated"], True)
        self.assertEqual(sensor["kind"], "cpu")
        self.assertGreaterEqual(sensor["value"], 35.0)
        self.assertLessEqual(sensor["value"], 85.0)

    def test_estimated_value_increases_with_load_and_is_realistic(self) -> None:
        idle = estimate_thermal_value(cpu_percent=3.0, memory_percent=40.0, disk_busy=5.0)
        medium = estimate_thermal_value(cpu_percent=50.0, memory_percent=55.0, disk_busy=20.0)
        heavy = estimate_thermal_value(cpu_percent=100.0, memory_percent=70.0, disk_busy=60.0)
        self.assertGreaterEqual(idle, 35.0)
        self.assertLessEqual(idle, 47.0)
        self.assertGreater(medium, idle)
        self.assertGreater(heavy, medium)
        self.assertGreaterEqual(heavy, 70.0)
        self.assertLessEqual(heavy, 85.0)
        # Aşırı yüklerde clamp 35..85 aralığında kalır.
        self.assertGreaterEqual(estimate_thermal_value(999, 999, disk_busy=999), 35.0)
        self.assertLessEqual(estimate_thermal_value(999, 999, disk_busy=999), 85.0)
        self.assertGreaterEqual(estimate_thermal_value(-50, -50, disk_busy=-10), 35.0)

    def test_no_fallback_when_real_sensor_exists(self) -> None:
        real = [{"label": "CPU Package", "value": 61.0, "source": "LibreHardwareMonitor", "kind": "cpu"}]
        sensors = ensure_thermal_sensors(real, 90.0, 80.0, disk_busy=50.0)
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["label"], "CPU Package")
        self.assertFalse(sensors[0].get("estimated", False))
        self.assertEqual([s["label"] for s in sensors], ["CPU Package"])

    def test_fallback_when_no_real_sensor_or_only_estimated_input(self) -> None:
        for empty in ([], None, [build_estimated_thermal(10, 20)]):
            sensors = ensure_thermal_sensors(empty, cpu_percent=15.0, memory_percent=45.0, disk_busy=10.0)
            self.assertEqual(len(sensors), 1)
            self.assertEqual(sensors[0]["label"], ESTIMATED_LABEL)
            self.assertEqual(sensors[0]["source"], ESTIMATED_SOURCE)
            self.assertIs(sensors[0]["estimated"], True)

    def test_reader_read_with_fallback(self) -> None:
        reader = ThermalReader()
        with mock.patch.object(thermal, "read_psutil_temps", return_value=[]), mock.patch.object(
            thermal, "read_windows_cim_temps", side_effect=RuntimeError("yok")
        ), mock.patch.object(thermal, "read_powershell_thermal", return_value=[]), mock.patch.object(
            thermal, "read_nvidia_gpu_temps", return_value=[]
        ):
            sensors = reader.read_with_fallback(cpu_percent=95.0, memory_percent=60.0, disk_busy=30.0, force=True)
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["label"], ESTIMATED_LABEL)
        self.assertIs(sensors[0]["estimated"], True)
        self.assertGreaterEqual(sensors[0]["value"], 35.0)
        self.assertLessEqual(sensors[0]["value"], 85.0)


class MonitorThermalIntegrationTests(unittest.TestCase):
    def test_real_monitor_snapshot_has_thermal_and_contract(self) -> None:
        monitor = SystemMonitor()
        try:
            snap = monitor.refresh_sensors_now()
            self.assertIn("thermal", snap)
            self.assertIn("thermalEstimated", snap)
            thermal_items = snap.get("thermal") or []
            self.assertGreater(len(thermal_items), 0, msg="thermal listesi boş olmamalı")
            for item in thermal_items:
                self.assertIn("label", item)
                self.assertIn("value", item)
                self.assertIn("source", item)
                self.assertIsInstance(item["label"], str)
                self.assertTrue(item["label"].strip())
                self.assertIsInstance(item["value"], (int, float))
                self.assertGreater(item["value"], 0.0)
                self.assertLessEqual(item["value"], 150.0)
                self.assertIsInstance(item["source"], str)
                self.assertTrue(item["source"].strip())
            estimated_items = [item for item in thermal_items if item.get("estimated")]
            if snap["thermalEstimated"]:
                self.assertEqual(len(thermal_items), len(estimated_items))
                self.assertIn(ESTIMATED_LABEL, [item["label"] for item in thermal_items])
                self.assertTrue(all(item["source"] == ESTIMATED_SOURCE for item in estimated_items))
                for item in estimated_items:
                    self.assertGreaterEqual(item["value"], 35.0)
                    self.assertLessEqual(item["value"], 85.0)
            else:
                self.assertEqual(estimated_items, [])
                self.assertGreater(len(thermal_items), 0)
            # Hotspot hesabı tahmini kaydı CPU sensörü saymalı ve çökmemeli.
            self.assertEqual(monitor._sensor_kind(ESTIMATED_LABEL), "cpu")
            self.assertIn("hotspot", snap)
            self.assertIn("health", snap)
            self.assertIn("score", snap["health"])

            snap2 = monitor.sample_now()
            self.assertGreater(len(snap2.get("thermal") or []), 0)
        finally:
            monitor.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
