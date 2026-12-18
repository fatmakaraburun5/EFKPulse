"""core.network (Ağ / Speedtest) testleri — pytest gerektirmez.

Çalıştırma: python tests/test_network.py
Gerçek ağ isteği yapılmaz; tüm ölçüm uçları taklit edilir.
"""
from __future__ import annotations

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
from core.network import NetworkManager, get_speedtest_result, start_speedtest  # noqa: E402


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
