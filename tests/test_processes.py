"""EFKPulse süreç yöneticisi ve Prefetch temizleme testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_processes.py

Testler gerçek kullanıcı uygulamalarına ASLA dokunmaz; yalnızca bu test
tarafından başlatılan güvenli süreçler sonlandırılır/yeniden başlatılır ve
tüm başlatılan süreçler ``finally`` bloklarında temizlenir.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Test dosyası doğrudan `python tests/test_processes.py` ile çalıştırıldığında
# proje kökünü içe aktarma yoluna ekle.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import psutil  # noqa: E402

from core import processes as processes_module  # noqa: E402
from core.cleaner import CATEGORIES, SafeCleaner  # noqa: E402
from core.processes import ProcessManager, classify_process  # noqa: E402

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
SAFE_SLEEP_CODE = "import time; time.sleep(60)"

BROWSER_KEYS = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "opera.exe",
    "opera_gx.exe",
    "vivaldi.exe",
    "yandex.exe",
    "chromium.exe",
}

EXPECTED_BROWSER_NAMES = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave",
    "firefox.exe": "Mozilla Firefox",
    "opera.exe": "Opera",
    "opera_gx.exe": "Opera GX",
    "vivaldi.exe": "Vivaldi",
    "yandex.exe": "Yandex Browser",
    "chromium.exe": "Chromium",
}

GROUP_KEYS = {
    "key",
    "name",
    "processName",
    "pids",
    "leaderPid",
    "cpu",
    "memoryBytes",
    "memoryPercent",
    "instanceCount",
    "startedAt",
    "lastActiveAt",
    "safety",
    "safetyLabel",
    "reason",
    "category",
    "iconKey",
    "path",
    "user",
    "isBrowser",
    "idleSeconds",
}

TERMINATE_KEYS = {
    "ok",
    "pid",
    "name",
    "terminatedCount",
    "freedBytes",
    "freedMb",
    "message",
    "survivors",
    "error",
}

SAFETY_LABELS = {"safe": "Güvenli", "caution": "Dikkatli", "protected": "Korumalı"}


# ---------------------------------------------------------------------------
# Süreç yardımcıları
# ---------------------------------------------------------------------------


def _spawn_python(exe: str | None = None) -> subprocess.Popen:
    """Test için 60 saniye uyuyan güvenli bir Python alt süreci başlatır."""
    return subprocess.Popen(
        [exe or sys.executable, "-c", SAFE_SLEEP_CODE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )


def _wait_alive(pid: int, timeout: float = 8.0) -> psutil.Process:
    """PID'nin canlı bir süreç olarak görünmesini bekler."""
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            proc = psutil.Process(pid)
            if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                return proc
        except Exception as exc:  # süreç henüz başlamamış olabilir
            last_error = exc
        time.sleep(0.05)
    raise AssertionError(f"Süreç zamanında başlamadı: pid={pid} ({last_error})")


def _is_dead(pid: int) -> bool:
    """PID artık yaşamıyor veya zombiyse True."""
    try:
        if not psutil.pid_exists(pid):
            return True
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return True
    except Exception:
        return False


def _kill_pid_tree(pid: int) -> None:
    """Testte başlatılan süreci ve alt süreçlerini sessizce temizler."""
    try:
        proc = psutil.Process(pid)
    except Exception:
        return
    procs: list[psutil.Process] = []
    try:
        procs = proc.children(recursive=True)
    except Exception:
        procs = []
    procs.append(proc)
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass
    try:
        psutil.wait_procs(procs, timeout=3)
    except Exception:
        pass


def _reap(popen: subprocess.Popen | None) -> None:
    """Başlatılan Popen nesnesini öldürür ve kaynağını serbest bırakır."""
    if popen is None:
        return
    try:
        if popen.poll() is None:
            _kill_pid_tree(popen.pid)
        try:
            popen.wait(timeout=5)
        except Exception:
            pass
    except Exception:
        pass


def _reap_restart_handles(manager: ProcessManager) -> None:
    """restart() ile ayrık başlatılan süreçlerin Popen kayıtlarını temizler."""
    for handle in list(getattr(manager, "_restart_children", []) or []):
        try:
            if handle.poll() is None and not psutil.pid_exists(handle.pid):
                handle.wait(timeout=1)
            else:
                handle.poll()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Sözleşme ve gruplama testleri
# ---------------------------------------------------------------------------


class ProcessManagerContractTests(unittest.TestCase):
    def test_get_processes_contract_and_group_consistency(self) -> None:
        manager = ProcessManager()
        started = time.perf_counter()
        items = manager.refresh()
        duration = time.perf_counter() - started
        # Hızlı Win32 okuma korunmalı.
        self.assertLess(duration, 3.0, msg="Süreç taraması bekenden yavaş")
        self.assertGreater(len(items), 10)

        data = manager.get_processes()
        for key in ("processes", "groups", "icons", "summary", "updatedAt", "cores"):
            self.assertIn(key, data)
        processes = data["processes"]
        groups = data["groups"]
        icons = data["icons"]
        summary = data["summary"]

        self.assertIsInstance(processes, list)
        self.assertIsInstance(groups, list)
        self.assertIsInstance(icons, dict)
        self.assertEqual(len(processes), len(items))
        self.assertEqual(summary["total"], len(processes))
        self.assertEqual(
            summary["totalMemory"], sum(p["memoryBytes"] for p in processes)
        )
        for key in ("total", "safe", "caution", "protected", "totalMemory", "totalCpu"):
            self.assertIn(key, summary)

        by_pid = {p["pid"]: p for p in processes}
        for item in processes:
            for key in (
                "pid",
                "name",
                "cpu",
                "memoryBytes",
                "startedAt",
                "lastActiveAt",
                "safety",
                "safetyLabel",
                "reason",
                "iconKey",
                "parentPid",
            ):
                self.assertIn(key, item)
            self.assertIn(item["safety"], ("safe", "caution", "protected"))
            self.assertIsInstance(item["iconKey"], str)
            self.assertTrue(item["iconKey"])
            self.assertIsInstance(item["parentPid"], int)
            expected_icon = (
                item["path"].lower() if item["path"] else item["name"].lower()
            )
            self.assertEqual(item["iconKey"], expected_icon)

        covered_pids: set[int] = set()
        previous_memory: int | None = None
        all_group_icon_keys: set[str] = set()
        for group in groups:
            self.assertTrue(
                GROUP_KEYS.issubset(set(group.keys())),
                msg=f"Eksik grup alanları: {GROUP_KEYS - set(group.keys())}",
            )
            self.assertEqual(group["key"], group["processName"].lower())
            self.assertEqual(group["instanceCount"], len(group["pids"]))
            self.assertEqual(len(set(group["pids"])), len(group["pids"]))
            self.assertIn(group["leaderPid"], group["pids"])
            self.assertIsInstance(group["isBrowser"], bool)
            self.assertEqual(group["isBrowser"], group["key"] in BROWSER_KEYS)
            self.assertGreaterEqual(group["idleSeconds"], 0)
            self.assertIsInstance(group["iconKey"], str)
            self.assertTrue(group["iconKey"])
            self.assertIn(group["safety"], SAFETY_LABELS)
            self.assertEqual(group["safetyLabel"], SAFETY_LABELS[group["safety"]])

            # pids bellek azalan sırada olmalı.
            memories = [by_pid[pid]["memoryBytes"] for pid in group["pids"]]
            self.assertEqual(memories, sorted(memories, reverse=True))

            members = [by_pid[pid] for pid in group["pids"]]
            # Toplamlar üyelerle tutarlı olmalı.
            self.assertEqual(
                group["memoryBytes"], sum(m["memoryBytes"] for m in members)
            )
            self.assertAlmostEqual(
                group["memoryPercent"],
                round(sum(m["memoryPercent"] for m in members), 2),
                places=2,
            )
            self.assertAlmostEqual(
                group["cpu"], round(sum(m["cpu"] for m in members), 1), places=1
            )
            self.assertEqual(
                group["startedAt"],
                min((m["startedAt"] for m in members if m["startedAt"] > 0), default=0),
            )
            self.assertEqual(
                group["lastActiveAt"], max(m["lastActiveAt"] for m in members)
            )
            safeties = {m["safety"] for m in members}
            if "protected" in safeties:
                expected_safety = "protected"
            elif "caution" in safeties:
                expected_safety = "caution"
            else:
                expected_safety = "safe"
            self.assertEqual(group["safety"], expected_safety)

            # Gruplar toplam belleğe göre azalan sırada.
            if previous_memory is not None:
                self.assertLessEqual(group["memoryBytes"], previous_memory)
            previous_memory = group["memoryBytes"]

            covered_pids.update(group["pids"])
            all_group_icon_keys.add(group["iconKey"])

            if group["key"] in EXPECTED_BROWSER_NAMES:
                self.assertTrue(group["isBrowser"], msg=group["key"])
                self.assertEqual(group["name"], EXPECTED_BROWSER_NAMES[group["key"]])

        # Her süreç tam olarak bir grupta yer almalı.
        self.assertEqual(covered_pids, set(by_pid.keys()))

        # İkonlar yalnızca grupların iconKey'leri için olmalı.
        self.assertTrue(set(icons.keys()).issubset(all_group_icon_keys))
        if processes_module.IconProvider is None:
            self.assertEqual(icons, {})
        for value in icons.values():
            self.assertIsInstance(value, str)
            self.assertTrue(value)

        # Örnek dostça adlar (ilgili süreç varsa).
        by_key = {g["key"]: g for g in groups}
        if "python.exe" in by_key:
            self.assertEqual(by_key["python.exe"]["name"], "Python")
        if "explorer.exe" in by_key:
            self.assertEqual(by_key["explorer.exe"]["name"], "Windows Gezgini")
            self.assertEqual(by_key["explorer.exe"]["safety"], "protected")


class GroupingUnitTests(unittest.TestCase):
    def _item(self, pid: int, name: str, memory: int, parent: int, **extra) -> dict:
        now_ms = int(time.time() * 1000)
        base = {
            "pid": pid,
            "name": name,
            "cpu": 0.0,
            "memoryBytes": memory,
            "memoryPercent": round(memory / 1000.0, 2),
            "startedAt": now_ms - 5000,
            "lastActiveAt": now_ms - 1000,
            "safety": "safe",
            "safetyLabel": "Güvenli",
            "reason": "Kullanıcı uygulaması.",
            "category": "Uygulama",
            "iconKey": r"c:\test\chrome.exe",
            "path": r"C:\Test\chrome.exe",
            "user": "kullanici",
            "parentPid": parent,
        }
        base.update(extra)
        return base

    def test_build_groups_browser_aggregation_and_names(self) -> None:
        manager = ProcessManager()
        now_ms = int(time.time() * 1000)
        chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        items = [
            self._item(
                9_000_008,
                "chrome.exe",
                300,
                9_000_004,
                cpu=0.4,
                startedAt=now_ms - 1000,
                path=chrome_path,
                iconKey=chrome_path.lower(),
            ),
            self._item(
                9_000_004,
                "chrome.exe",
                100,
                4,
                cpu=1.1,
                startedAt=now_ms - 5000,
                path=chrome_path,
                iconKey=chrome_path.lower(),
            ),
            self._item(
                9_000_012,
                "opencode-cli.exe",
                200,
                4,
                path=r"C:\Tools\opencode-cli.exe",
                iconKey=r"c:\tools\opencode-cli.exe",
            ),
        ]
        groups = manager._build_groups(items)
        self.assertEqual([g["key"] for g in groups], ["chrome.exe", "opencode-cli.exe"])

        chrome = groups[0]
        self.assertEqual(chrome["name"], "Google Chrome")
        self.assertEqual(chrome["processName"], "chrome.exe")
        self.assertTrue(chrome["isBrowser"])
        self.assertEqual(chrome["pids"], [9_000_008, 9_000_004])
        # 9_000_004'ün ebeveyni grupta değil ve daha erken başlamış → lider.
        self.assertEqual(chrome["leaderPid"], 9_000_004)
        self.assertEqual(chrome["instanceCount"], 2)
        self.assertEqual(chrome["memoryBytes"], 400)
        self.assertAlmostEqual(chrome["cpu"], 1.5, places=1)
        self.assertAlmostEqual(chrome["memoryPercent"], 0.40, places=2)
        self.assertEqual(chrome["iconKey"], chrome_path.lower())
        self.assertEqual(chrome["path"], chrome_path)
        self.assertEqual(chrome["safety"], "safe")
        self.assertEqual(chrome["safetyLabel"], "Güvenli")

        other = groups[1]
        self.assertEqual(other["name"], "Opencode-cli")
        self.assertFalse(other["isBrowser"])
        self.assertEqual(other["iconKey"], r"c:\tools\opencode-cli.exe")


# ---------------------------------------------------------------------------
# Sonlandırma testleri
# ---------------------------------------------------------------------------


class TerminateTests(unittest.TestCase):
    def test_terminate_own_safe_process(self) -> None:
        manager = ProcessManager()
        popen = _spawn_python()
        try:
            proc = _wait_alive(popen.pid)
            name = proc.name()
            result = manager.terminate(popen.pid, name, force=False)
            self.assertTrue(result["ok"], msg=result)
            self.assertTrue(TERMINATE_KEYS.issubset(set(result.keys())))
            self.assertEqual(result["pid"], popen.pid)
            self.assertGreaterEqual(result["terminatedCount"], 1)
            self.assertGreater(result["freedBytes"], 0)
            self.assertGreater(result["freedMb"], 0)
            self.assertIsNone(result["error"])
            self.assertIn("sonlandırıldı", result["message"])
            self.assertIn("RAM", result["message"])
            popen.wait(timeout=5)
            self.assertTrue(_is_dead(popen.pid))
            self.assertIsNotNone(popen.poll())
        finally:
            _reap(popen)

    def test_terminate_caution_requires_force(self) -> None:
        manager = ProcessManager()
        popen = subprocess.Popen(
            ["ping", "-n", "31", "127.0.0.1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        try:
            proc = _wait_alive(popen.pid)
            name = proc.name()
            first = manager.terminate(popen.pid, name, force=False)
            self.assertFalse(first["ok"], msg=first)
            self.assertTrue(first.get("requiresForce"), msg=first)
            self.assertTrue(first.get("error"))
            self.assertEqual(first.get("terminatedCount"), 0)
            self.assertTrue(TERMINATE_KEYS.issubset(set(first.keys())))
            # force=False sonrası süreç hâlâ yaşamalı.
            self.assertFalse(_is_dead(popen.pid))
            self.assertIsNone(popen.poll())

            second = manager.terminate(popen.pid, name, force=True)
            self.assertTrue(second["ok"], msg=second)
            self.assertGreaterEqual(second["terminatedCount"], 1)
            self.assertIn("sonlandırıldı", second["message"])
            self.assertIn("RAM", second["message"])
            popen.wait(timeout=5)
            self.assertTrue(_is_dead(popen.pid))
            self.assertIsNotNone(popen.poll())
        finally:
            _reap(popen)

    def test_wrong_name_own_pid_and_pid4_are_rejected(self) -> None:
        manager = ProcessManager()
        # Kendi PID'imiz ve PID 4 (System) reddedilmeli.
        own = manager.terminate(os.getpid())
        self.assertFalse(own["ok"])
        self.assertTrue(own.get("error"))
        self.assertTrue(TERMINATE_KEYS.issubset(set(own.keys())))
        system = manager.terminate(4)
        self.assertFalse(system["ok"])
        self.assertTrue(system.get("error"))

        popen = _spawn_python()
        try:
            proc = _wait_alive(popen.pid)
            wrong = manager.terminate(popen.pid, "kesinlikle_baska_isim.exe", force=False)
            self.assertFalse(wrong["ok"])
            self.assertTrue(wrong.get("error"))
            # Yanlış isimle reddedilen süreç henüz ölmemeli.
            self.assertFalse(_is_dead(popen.pid))
            self.assertIsNone(popen.poll())
            # Doğru adla temizle.
            ok = manager.terminate(popen.pid, proc.name(), force=False)
            self.assertTrue(ok["ok"], msg=ok)
            popen.wait(timeout=5)
            self.assertTrue(_is_dead(popen.pid))
        finally:
            _reap(popen)

    def test_group_terminate_with_extra_pids(self) -> None:
        manager = ProcessManager()
        p1 = _spawn_python()
        p2 = _spawn_python()
        try:
            proc1 = _wait_alive(p1.pid)
            proc2 = _wait_alive(p2.pid)
            name1 = proc1.name()
            name2 = proc2.name()
            self.assertEqual(
                name1.lower(), name2.lower(), "İki test süreci aynı ada sahip olmalı"
            )
            result = manager.terminate(
                p1.pid, name1, force=False, extra_pids=[p2.pid]
            )
            self.assertTrue(result["ok"], msg=result)
            self.assertGreaterEqual(result["terminatedCount"], 2)
            self.assertGreater(result["freedBytes"], 0)
            self.assertIn("sonlandırıldı", result["message"])
            self.assertIn("RAM", result["message"])
            self.assertIn("süreç", result["message"])
            self.assertEqual(result["survivors"], [])
            p1.wait(timeout=5)
            p2.wait(timeout=5)
            self.assertTrue(_is_dead(p1.pid))
            self.assertTrue(_is_dead(p2.pid))
        finally:
            _reap(p1)
            _reap(p2)

    def test_extra_pids_with_different_name_are_ignored(self) -> None:
        manager = ProcessManager()
        p1 = _spawn_python()
        ping = None
        try:
            proc1 = _wait_alive(p1.pid)
            ping = subprocess.Popen(
                ["ping", "-n", "31", "127.0.0.1"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            _wait_alive(ping.pid)
            # Farklı adlı ek PID yok sayılır; yalnızca p1 sonlandırılır.
            result = manager.terminate(
                p1.pid, proc1.name(), force=False, extra_pids=[ping.pid, 999_999_999]
            )
            self.assertTrue(result["ok"], msg=result)
            p1.wait(timeout=5)
            self.assertTrue(_is_dead(p1.pid))
            self.assertFalse(_is_dead(ping.pid), "Farklı adlı ek PID sonlandırılmamalı")
            self.assertIsNone(ping.poll())
        finally:
            _reap(p1)
            _reap(ping)


# ---------------------------------------------------------------------------
# Yeniden başlatma testi
# ---------------------------------------------------------------------------


class RestartTests(unittest.TestCase):
    def _restart_executable(self, tmp_dir: Path) -> str:
        """Yeniden başlatma testi için 'safe' sınıflandırılan çalıştırılabilir yolu."""
        probe = _spawn_python(sys.executable)
        try:
            proc = _wait_alive(probe.pid)
            try:
                exe = proc.exe()
            except Exception:
                exe = ""
            try:
                username = proc.username()
            except Exception:
                username = ""
            safety, _reason, _ = classify_process(probe.pid, proc.name(), exe, username)
        finally:
            _reap(probe)
        if safety == "safe":
            return sys.executable
        # Windows dizini/sistem hesabı altındaysa geçici kopyayı dene.
        copied = tmp_dir / os.path.basename(sys.executable)
        shutil.copy2(sys.executable, copied)
        return str(copied)

    def test_restart_safe_process(self) -> None:
        manager = ProcessManager()
        with tempfile.TemporaryDirectory(prefix="efkpulse_restart_") as tmp:
            exe = self._restart_executable(Path(tmp))
            popen: subprocess.Popen | None = None
            new_pid: int | None = None
            try:
                try:
                    popen = _spawn_python(exe)
                    proc = _wait_alive(popen.pid)
                except Exception as exc:
                    self.skipTest(f"Güvenli test çalıştırılabilir dosyası başlatılamadı: {exc}")
                old_pid = popen.pid
                name = proc.name()
                result = manager.restart(old_pid, name)
                self.assertTrue(result["ok"], msg=result)
                new_pid = int(result["pid"])
                self.assertNotEqual(new_pid, old_pid)
                self.assertIn("yeniden başlatıldı", result["message"])
                self.assertIn(str(new_pid), result["message"])
                popen.wait(timeout=5)
                self.assertTrue(_is_dead(old_pid))
                new_proc = _wait_alive(new_pid, timeout=8.0)
                self.assertTrue(new_proc.is_running())
                self.assertNotEqual(new_proc.status(), psutil.STATUS_ZOMBIE)
                self.assertNotEqual(new_proc.status(), psutil.STATUS_DEAD)
            finally:
                _reap(popen)
                if new_pid:
                    _kill_pid_tree(new_pid)
                _reap_restart_handles(manager)

    def test_restart_rejects_protected_and_caution(self) -> None:
        manager = ProcessManager()
        own = manager.restart(os.getpid())
        self.assertFalse(own["ok"])
        self.assertTrue(own.get("error"))
        system = manager.restart(4)
        self.assertFalse(system["ok"])

        # Windows sistem bileşeni (caution) yeniden başlatılmamalı.
        ping = subprocess.Popen(
            ["ping", "-n", "31", "127.0.0.1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        try:
            proc = _wait_alive(ping.pid)
            rejected = manager.restart(ping.pid, proc.name())
            self.assertFalse(rejected["ok"], msg=rejected)
            self.assertTrue(rejected.get("error"))
            self.assertFalse(_is_dead(ping.pid))
            self.assertIsNone(ping.poll())
        finally:
            _reap(ping)


# ---------------------------------------------------------------------------
# Cleaner Prefetch kategorisi testleri
# ---------------------------------------------------------------------------


class PrefetchCleanerTests(unittest.TestCase):
    def test_prefetch_category_metadata(self) -> None:
        cleaner = SafeCleaner()
        listed = {item["id"]: item for item in cleaner.list_categories()}
        self.assertIn("prefetch", listed)
        item = listed["prefetch"]
        self.assertEqual(item["name"], "Prefetch Önyükleme Önbelleği")
        self.assertEqual(item["risk"], "low")
        self.assertTrue(item["requires_admin"])
        self.assertIsInstance(item["available"], bool)

        cat_ids = [cat["id"] for cat in CATEGORIES]
        self.assertIn("prefetch", cat_ids)
        meta = next(cat for cat in CATEGORIES if cat["id"] == "prefetch")
        self.assertEqual(meta["default_min_age_hours"], 24.0)
        self.assertIn(r"C:\Windows\Prefetch", meta["description"])

    def test_prefetch_only_deletes_old_top_level_pf_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse_prefetch_test_") as tmp:
            root = Path(tmp) / "Prefetch"
            root.mkdir(parents=True)
            readyboot = root / "ReadyBoot"
            readyboot.mkdir()

            def write(path: Path, content: bytes, age_hours: float) -> Path:
                path.write_bytes(content)
                timestamp = time.time() - age_hours * 3600.0
                os.utime(path, (timestamp, timestamp))
                return path

            old_pf = write(root / "APP-OLD.pf", b"a" * 40, 48)
            old_pf_upper = write(root / "LEGACY.PF", b"b" * 10, 48)
            fresh_pf = write(root / "FRESH.pf", b"c" * 20, 1)
            old_txt = write(root / "notes.txt", b"d" * 30, 48)
            nested_pf = write(readyboot / "NESTED.pf", b"e" * 50, 48)

            cleaner = SafeCleaner(extra_roots={"prefetch": [root]})

            scan_result = cleaner.scan(["prefetch"])
            category = scan_result["categories"][0]
            self.assertEqual(category["id"], "prefetch")
            self.assertTrue(category["available"])
            self.assertEqual(category["files"], 2)
            self.assertEqual(category["bytes"], 50)
            self.assertEqual(category["skipped"], 1)
            # Tarama hiçbir şeyi silmez.
            self.assertTrue(old_pf.exists())
            self.assertTrue(fresh_pf.exists())
            self.assertTrue(nested_pf.exists())

            result = cleaner.clean(["prefetch"])
            self.assertEqual(result["freed_bytes"], 50)
            self.assertEqual(result["deleted_files"], 2)
            self.assertEqual(result["errors"], 0)
            self.assertFalse(old_pf.exists())
            self.assertFalse(old_pf_upper.exists())
            self.assertTrue(fresh_pf.exists())
            self.assertTrue(old_txt.exists())
            self.assertTrue(nested_pf.exists())
            # Kök ve alt klasörler silinmez.
            self.assertTrue(root.is_dir())
            self.assertTrue(readyboot.is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
