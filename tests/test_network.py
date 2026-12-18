"""core.network (Ağ / Speedtest) testleri — pytest gerektirmez.

Çalıştırma: python tests/test_network.py
Gerçek ağ isteği yapılmaz; tüm ölçüm uçları taklit edilir.
"""
from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import network as network_mod  # noqa: E402
from core.network import (  # noqa: E402
    NetworkManager,
    get_speedtest_result,
    normalize_isp,
    start_speedtest,
)


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _size: int = -1) -> bytes:
        return self.payload


def counters(sent: int, received: int) -> SimpleNamespace:
    return SimpleNamespace(bytes_sent=sent, bytes_recv=received)


class NetworkManagerTests(unittest.TestCase):
    def test_default_state_is_idle_and_clear(self) -> None:
        state = NetworkManager().get_speedtest_result()
        self.assertTrue(state["ok"])
        self.assertFalse(state["running"])
        self.assertEqual(state["status"], "idle")
        self.assertIn("message", state)
        self.assertIsNone(state["result"])
        self.assertEqual(state["history"], [])

    def test_sample_io_computes_mbps(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(manager, "_start_sampler"), \
             mock.patch.object(network_mod.time, "monotonic", side_effect=[0.0, 1.0]), \
             mock.patch.object(network_mod.psutil, "net_io_counters",
                               side_effect=[counters(0, 0), counters(4_000_000, 8_000_000)]):
            manager._sample_io()
            manager._sample_io()
        self.assertAlmostEqual(manager._download_mbps, 64.0, places=2)
        self.assertAlmostEqual(manager._upload_mbps, 32.0, places=2)

    def test_get_status_shape_and_local_ip(self) -> None:
        manager = NetworkManager()
        addresses = [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1"),
                     SimpleNamespace(family=socket.AF_INET, address="192.168.1.20")]
        with mock.patch.object(manager, "_start_sampler"), \
             mock.patch.object(manager, "_sample_io"), \
             mock.patch.object(network_mod.psutil, "net_if_addrs", return_value={"eth0": addresses}), \
             mock.patch.object(network_mod.psutil, "net_if_stats",
                               return_value={"lo": SimpleNamespace(isup=True),
                                             "eth0": SimpleNamespace(isup=True)}):
            status = manager.get_status()
        self.assertTrue(status["ok"])
        for key in ("downloadMbps", "uploadMbps", "pingMs", "localIp", "interface", "speedtest", "timestamp"):
            self.assertIn(key, status)
        self.assertEqual(status["localIp"], "192.168.1.20")
        self.assertEqual(status["interface"], "eth0")
        self.assertFalse(status["speedtest"]["running"])

    def test_successful_measurement(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(manager, "_measure_ping", return_value=(25.0, 0.0)), \
             mock.patch.object(manager, "_measure_download", return_value=(48.5, "https://example.test/down")), \
             mock.patch.object(manager, "_measure_upload", return_value=(12.3, "https://example.test/up")):
            manager._run_speedtest()
        state = manager.get_speedtest_result()
        self.assertEqual(state["status"], "ok")
        self.assertFalse(state["running"])
        self.assertEqual(state["result"]["downloadMbps"], 48.5)
        self.assertEqual(state["result"]["uploadMbps"], 12.3)
        self.assertEqual(state["result"]["pingMs"], 25.0)
        self.assertIn("İndirme", state["message"])
        self.assertEqual(len(state["history"]), 1)

    def test_partial_measurement_still_ok_with_notice(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(manager, "_measure_ping", side_effect=RuntimeError("Ping ölçülemedi")), \
             mock.patch.object(manager, "_measure_download", return_value=(30.0, "https://example.test/down")), \
             mock.patch.object(manager, "_measure_upload", return_value=(5.0, "https://example.test/up")):
            manager._run_speedtest()
        state = manager.get_speedtest_result()
        self.assertEqual(state["status"], "ok")
        self.assertIsNone(state["result"]["pingMs"])
        self.assertIn("Bazı ölçümler yapılamadı", state["message"])

    def test_total_failure_gives_clear_message_without_crash(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(manager, "_measure_ping", side_effect=RuntimeError("Ping yok")), \
             mock.patch.object(manager, "_measure_download", side_effect=RuntimeError("İndirme yok")), \
             mock.patch.object(manager, "_measure_upload", side_effect=RuntimeError("Yükleme yok")):
            manager._run_speedtest()
        state = manager.get_speedtest_result()
        self.assertEqual(state["status"], "error")
        self.assertFalse(state["running"])
        self.assertIn("Speedtest tamamlanamadı", state["message"])
        self.assertIsNone(state["result"]["downloadMbps"])

    def test_start_is_idempotent_while_running(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(network_mod.threading, "Thread") as fake_thread:
            first = manager.start_speedtest()
            second = manager.start_speedtest()
        self.assertTrue(first["started"])
        self.assertFalse(second["started"])
        self.assertTrue(second["running"])
        self.assertIn("zaten devam", second["message"])
        fake_thread.assert_called_once()

    def test_summarize_handles_empty_and_values(self) -> None:
        self.assertEqual(NetworkManager._summarize({}), "Ölçüm sonucu yok.")
        summary = NetworkManager._summarize({"downloadMbps": 10.0, "uploadMbps": 2.0, "pingMs": 18.0})
        self.assertEqual(summary, "İndirme 10.0 Mbps · Yükleme 2.0 Mbps · Ping 18 ms")


class PublicIpTests(unittest.TestCase):
    def test_normalize_isp_maps_turkish_providers(self) -> None:
        cases = {
            "AS47524 Turksat Uydu Haberlesme Kablo TV ve Isletme A.S.": "Turksat",
            "TTNET": "Türk Telekom",
            "Turk Net": "TurkNet",
            "Turkcell Superonline": "Turkcell Superonline",
            "Vodafone Turkey": "Vodafone",
            "": "Bilinmiyor",
            "AS99999 Example Network": "Example Network",
        }
        for raw, expected in cases.items():
            self.assertEqual(normalize_isp(raw), expected, raw)

    def test_fetch_ip_info_reads_ipinfo_payload(self) -> None:
        manager = NetworkManager()
        payload = {"ip": "1.2.3.4", "city": "Istanbul", "country": "TR",
                   "org": "AS47524 Turksat Uydu Haberlesme A.S."}
        with mock.patch.object(network_mod.urllib.request, "urlopen", return_value=FakeResponse(payload)):
            info = manager._fetch_ip_info()
        self.assertTrue(info["ok"])
        self.assertEqual(info["ip"], "1.2.3.4")
        self.assertEqual(info["isp"], "Turksat")
        self.assertEqual(info["asn"], "47524")
        self.assertEqual(info["country"], "Türkiye")
        self.assertEqual(info["source"], network_mod.IP_INFO_ENDPOINTS[0])

    def test_fetch_ip_info_falls_back_to_ipwho(self) -> None:
        manager = NetworkManager()
        payload = {"ip": "5.6.7.8", "success": True, "city": "Ankara", "country": "TR",
                   "connection": {"asn": 1234, "org": "Turk Net"}}
        responses = [RuntimeError("ilk sunucu kapalı"), FakeResponse(payload)]
        with mock.patch.object(network_mod.urllib.request, "urlopen", side_effect=responses):
            info = manager._fetch_ip_info()
        self.assertTrue(info["ok"])
        self.assertEqual(info["ip"], "5.6.7.8")
        self.assertEqual(info["isp"], "TurkNet")
        self.assertEqual(info["asn"], "1234")

    def test_fetch_ip_info_failure_keeps_clear_message(self) -> None:
        manager = NetworkManager()
        with mock.patch.object(network_mod.urllib.request, "urlopen", side_effect=RuntimeError("bağlantı yok")):
            info = manager._fetch_ip_info()
        self.assertFalse(info["ok"])
        self.assertEqual(info["isp"], "Bilinmiyor")
        self.assertIn("bağlantı yok", info["error"])

    def test_refresh_public_ip_stores_cache(self) -> None:
        manager = NetworkManager()
        payload = {"ip": "9.8.7.6", "city": "Izmir", "country": "TR", "org": "AS1111 Turk Telekom"}
        with mock.patch.object(network_mod.urllib.request, "urlopen", return_value=FakeResponse(payload)):
            info = manager.refresh_public_ip()
        self.assertTrue(info["ok"])
        self.assertEqual(manager._ip_info["ip"], "9.8.7.6")
        self.assertEqual(manager._ip_info["isp"], "Türk Telekom")

    def test_status_includes_public_ip_and_isp(self) -> None:
        manager = NetworkManager()
        manager._ip_info = {
            "ok": True, "ip": "1.2.3.4", "isp": "Turksat", "ispRaw": "Turksat A.S.",
            "asn": "47524", "city": "Istanbul", "country": "Türkiye",
            "source": "https://ipinfo.io/json", "error": "", "fetchedAt": 123,
        }
        with mock.patch.object(manager, "_start_sampler"), \
             mock.patch.object(manager, "_sample_io"), \
             mock.patch.object(network_mod.psutil, "net_if_addrs", return_value={}), \
             mock.patch.object(network_mod.psutil, "net_if_stats", return_value={}):
            status = manager.get_status()
        self.assertEqual(status["publicIp"], "1.2.3.4")
        self.assertEqual(status["isp"], "Turksat")
        self.assertEqual(status["asn"], "47524")
        self.assertEqual(status["ipStatus"], "ok")


class ModuleHelpersTests(unittest.TestCase):
    def test_module_helpers_delegate_to_singleton(self) -> None:
        with mock.patch.object(network_mod.network_manager, "start_speedtest",
                               return_value={"ok": True, "started": True}) as started, \
             mock.patch.object(network_mod.network_manager, "get_speedtest_result",
                               return_value={"ok": True, "status": "idle"}) as result:
            self.assertTrue(start_speedtest()["started"])
            self.assertEqual(get_speedtest_result()["status"], "idle")
        started.assert_called_once_with()
        result.assert_called_once_with()


if __name__ == "__main__":
    unittest.main(verbosity=2)
