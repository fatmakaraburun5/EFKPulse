"""EFKPulse çekirdek birim testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_core.py

Testler gerçek kullanıcı dosyalarına/süreçlerine zarar vermez; yalnızca
geçici klasörler ve salt okunur sistem sorguları kullanılır.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from core.logo import LogoResolver  # noqa: E402
from core.monitor import SystemMonitor  # noqa: E402
from core.processes import ProcessManager, classify_process  # noqa: E402


class LogoResolverTests(unittest.TestCase):
    def test_custom_logo_overrides_bundled_and_fallback_restores(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-logo-") as tmp:
            root = Path(tmp)
            assets = root / "assets"
            images = root / "images"
            assets.mkdir()
            images.mkdir()
            # Paketlenmiş varsayılanı taklit et
            shutil.copyfile(ROOT / "assets" / "efkpulse.png", assets / "efkpulse.png")
            # Kullanıcının eklediği özel logoyu taklit et
            custom = images / "efksoft-logo.png"
            Image.new("RGBA", (320, 180), (90, 70, 220, 255)).save(custom)

            resolver = LogoResolver(root)
            branding = resolver.resolve()
            self.assertTrue(branding["isCustom"])
            self.assertIn("efksoft-logo.png", branding["sourceFile"].replace("\\", "/"))
            self.assertTrue(branding["dataUri"].startswith("data:image/png;base64,"))
            self.assertIsNotNone(branding["iconPath"])
            self.assertTrue(Path(branding["iconPath"]).is_file())

            # Özel logo kaldırılınca paket logosuna dönülmeli
            custom.unlink()
            branding2 = LogoResolver(root).resolve()
            self.assertFalse(branding2["isCustom"])
            self.assertEqual(branding2["source"], "bundled")
            self.assertTrue(branding2["dataUri"].startswith("data:image/png;base64,"))

    def test_unrelated_image_is_not_selected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-logo2-") as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            (root / "other").mkdir()
            shutil.copyfile(ROOT / "assets" / "efkpulse.png", root / "assets" / "efkpulse.png")
            shutil.copyfile(ROOT / "assets" / "efksoft-mark.png", root / "assets" / "efksoft-mark.png")
            # Logo klasörleri dışındaki marka adı taşımayan görseller aday olmamalı.
            Image.new("RGB", (64, 64), (10, 20, 30)).save(root / "other" / "screenshot.png")
            branding = LogoResolver(root).resolve()
            self.assertFalse(branding["isCustom"])
            self.assertEqual(branding["source"], "bundled")

    def test_any_image_in_logo_folder_is_detected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-logo3-") as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            (root / "logo").mkdir()
            shutil.copyfile(ROOT / "assets" / "efkpulse.png", root / "assets" / "efkpulse.png")
            shutil.copyfile(ROOT / "assets" / "efksoft-mark.png", root / "assets" / "efksoft-mark.png")
            # Marka adı içermeyen rastgele isimli görsel, logo/ klasöründe olduğu için aday olmalı.
            Image.new("RGBA", (200, 200), (120, 160, 140, 255)).save(root / "logo" / "ekran.png")
            branding = LogoResolver(root).resolve()
            self.assertTrue(branding["isCustom"])
            self.assertIn("ekran.png", branding["sourceFile"].replace("\\", "/"))


class ProcessSafetyTests(unittest.TestCase):
    def test_protected_system_processes(self) -> None:
        for pid, name in ((4, "System"), (0, "System Idle Process"), (1234, "csrss.exe"), (5555, "explorer.exe"), (777, "lsass.exe")):
            safety, reason, _category = classify_process(pid, name, r"C:\Windows\System32\foo.exe", "NT AUTHORITY\\SYSTEM")
            self.assertEqual(safety, "protected", msg=f"{name} korumalı olmalı")
            self.assertTrue(reason)

    def test_user_application_is_safe(self) -> None:
        safety, reason, category = classify_process(4242, "Discord.exe", r"C:\Users\User\AppData\Local\Discord\Discord.exe", "PC\\User")
        self.assertEqual(safety, "safe")
        self.assertEqual(category, "Uygulama")
        self.assertIn("kullanıcı", reason.lower())

    def test_windows_binary_and_system_account_are_caution(self) -> None:
        safety, _, _ = classify_process(4243, "ping.exe", r"C:\Windows\System32\PING.EXE", "PC\\User")
        self.assertEqual(safety, "caution")
        safety2, _, _ = classify_process(4244, "vendorsvc.exe", r"C:\Program Files\Vendor\svc.exe", "NT AUTHORITY\\SYSTEM")
        self.assertEqual(safety2, "caution")

    def test_own_process_is_protected(self) -> None:
        import os

        safety, _, _ = classify_process(os.getpid(), "python.exe", sys.executable, "PC\\User")
        self.assertEqual(safety, "protected")


class MonitorTests(unittest.TestCase):
    def test_snapshot_contract_and_history(self) -> None:
        monitor = SystemMonitor()
        try:
            monitor.start()
            time.sleep(2.4)
            snap = monitor.get_snapshot()
        finally:
            monitor.stop()
        for key in ("cpu", "memory", "disks", "diskIo", "network", "gpu", "thermal", "battery", "uptime", "health", "history"):
            self.assertIn(key, snap)
        self.assertGreaterEqual(snap["cpu"]["percent"], 0)
        self.assertLessEqual(snap["cpu"]["percent"], 100)
        self.assertGreater(snap["memory"]["total"], 0)
        self.assertGreaterEqual(len(snap["cpu"]["perCore"]), 1)
        self.assertIn("score", snap["health"])
        self.assertGreaterEqual(snap["health"]["score"], 0)
        self.assertLessEqual(snap["health"]["score"], 100)
        self.assertGreaterEqual(len(snap["history"]), 1)
        latest = snap["history"][-1]
        for key in ("t", "cpu", "mem", "diskR", "diskW", "netUp", "netDown", "gpu"):
            self.assertIn(key, latest)

    def test_process_manager_refresh_is_fast_and_contract(self) -> None:
        manager = ProcessManager()
        started = time.perf_counter()
        items = manager.refresh()
        duration = time.perf_counter() - started
        self.assertGreater(len(items), 10)
        self.assertLess(duration, 2.0, msg="Süreç taraması beklenenden yavaş")
        item = items[0]
        for key in ("pid", "name", "cpu", "memoryBytes", "startedAt", "lastActiveAt", "safety", "safetyLabel", "reason"):
            self.assertIn(key, item)
        self.assertIn(item["safety"], ("safe", "caution", "protected"))
        # Kendi PID'imiz listede korumalı olmalı
        import os

        own = next((p for p in items if p["pid"] == os.getpid()), None)
        self.assertIsNotNone(own)
        self.assertEqual(own["safety"], "protected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
