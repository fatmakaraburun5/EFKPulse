"""EFKPulse tarayıcı sekme servisi testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_browser_tabs.py

Testler kullanıcının açık tarayıcı pencerelerine dokunmaz. Kendi geçici
profiliyle (--user-data-dir=<temp>) ayrı bir tarayıcı süreci başlatır, yalnızca
bu profile ait süreçleri kapatır ve geçici klasörü siler. Uygun tarayıcı
(brave.exe / chrome.exe / msedge.exe) bulunamazsa canlı testler atlanır.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

from core.browser_tabs import BrowserTabService, clean_tab_title  # noqa: E402

TAB_TITLES = [
    "EFK Tab Test 1",
    "EFK Tab Test 2",
    "EFK Tab Test 3",
    "EFK Tab Test 4",
]
WINDOW_WAIT = 15.0

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.IsWindow.argtypes = [ctypes.c_void_p]
_user32.IsWindow.restype = ctypes.c_int


def is_window(hwnd: int) -> bool:
    """Verilen hwnd hâlâ geçerli bir pencere mi? (salt okunur Win32 sorgusu)"""
    try:
        return bool(_user32.IsWindow(int(hwnd)))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# clean_tab_title birim testleri
# ---------------------------------------------------------------------------
class CleanTabTitleTests(unittest.TestCase):
    def test_removes_turkish_memory_suffix(self) -> None:
        self.assertEqual(
            clean_tab_title("EFK Tab Test 1 - Bellek kullanımı - 19,0 MB"),
            "EFK Tab Test 1",
        )

    def test_removes_english_memory_suffix(self) -> None:
        self.assertEqual(
            clean_tab_title("GitHub - Memory usage - 19.0 MB"),
            "GitHub",
        )

    def test_removes_memory_suffix_with_extra_whitespace(self) -> None:
        self.assertEqual(
            clean_tab_title("  Haberler   -   Bellek kullanımı  -  128,45 MB  "),
            "Haberler",
        )

    def test_keeps_normal_titles(self) -> None:
        self.assertEqual(clean_tab_title("EFK Tab Test 2"), "EFK Tab Test 2")
        self.assertEqual(
            clean_tab_title("Python - Google'da Ara"), "Python - Google'da Ara"
        )
        self.assertEqual(
            clean_tab_title("Memory usage raporu"), "Memory usage raporu"
        )

    def test_only_suffix_becomes_untitled(self) -> None:
        self.assertEqual(
            clean_tab_title(" - Bellek kullanımı - 19,0 MB"), "Adsız sekme"
        )
        self.assertEqual(
            clean_tab_title(" - Memory usage - 19.0 MB"), "Adsız sekme"
        )

    def test_empty_and_none_titles(self) -> None:
        self.assertEqual(clean_tab_title(""), "Adsız sekme")
        self.assertEqual(clean_tab_title("   \t  "), "Adsız sekme")
        self.assertEqual(clean_tab_title(None), "Adsız sekme")  # type: ignore[arg-type]

    def test_truncates_long_titles(self) -> None:
        long_title = "Çok uzun başlık " * 60
        cleaned = clean_tab_title(long_title)
        self.assertLessEqual(len(cleaned), 200)
        self.assertTrue(cleaned.endswith("…"), cleaned[-10:])
        # Sınırda kalan başlık kırpılmamalı
        exact = "A" * 200
        self.assertEqual(clean_tab_title(exact), exact)


# ---------------------------------------------------------------------------
# Tarayıcı bulma
# ---------------------------------------------------------------------------
def _browser_candidates() -> list[tuple[str, str, list[str]]]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    return [
        (
            "brave",
            "brave.exe",
            [
                os.path.join(pf, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                os.path.join(pf86, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                os.path.join(local, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
            ],
        ),
        (
            "chrome",
            "chrome.exe",
            [
                os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
            ],
        ),
        (
            "edge",
            "msedge.exe",
            [
                os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(local, r"Microsoft\Edge\Application\msedge.exe"),
            ],
        ),
    ]


def find_browser() -> tuple[str, str] | None:
    """Öncelik sırası: Brave, Chrome, Edge. (id, exe_yolu) döndürür."""
    # İsteğe bağlı test kolaylığı: EFKPULSE_TEST_BROWSER=<exe yolu>
    override = os.environ.get("EFKPULSE_TEST_BROWSER", "").strip()
    if override and os.path.isfile(override):
        exe_name = os.path.basename(override).lower()
        bid = {
            "brave.exe": "brave",
            "chrome.exe": "chrome",
            "msedge.exe": "edge",
        }.get(exe_name, "chrome")
        return bid, override
    candidates = _browser_candidates()
    # 1) Bilinen kurulum konumları
    for bid, _exe_name, paths in candidates:
        for path in paths:
            if path and os.path.isfile(path):
                return bid, path
    # 2) Çalışan süreçlerin exe yolları (psutil)
    running: dict[str, str] = {}
    try:
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                name = (proc.info.get("name") or "").lower()
                exe = proc.info.get("exe") or ""
                if exe and name not in running:
                    running[name] = exe
            except Exception:
                continue
    except Exception:
        running = {}
    for bid, exe_name, _paths in candidates:
        exe = running.get(exe_name)
        if exe and os.path.isfile(exe):
            return bid, exe
    return None


# ---------------------------------------------------------------------------
# Canlı tarayıcı testleri (geçici profilli kendi tarayıcımızla)
# ---------------------------------------------------------------------------
class BrowserTabServiceLiveTests(unittest.TestCase):
    service: BrowserTabService
    browser_id: str = ""
    browser_exe: str = ""
    tempdir: str | None = None
    profile_dir: str | None = None
    urls: list[str] = []
    popen: subprocess.Popen | None = None
    _popen_list: list[subprocess.Popen] = []
    hwnd: int = 0

    # ------------------------------------------------------------- kurulum
    @classmethod
    def setUpClass(cls) -> None:
        found = find_browser()
        if found is None:
            raise unittest.SkipTest(
                "Brave, Chrome veya Edge bulunamadı; canlı sekme testleri atlandı."
            )
        cls.browser_id, cls.browser_exe = found
        cls.service = None  # type: ignore[assignment]
        cls.popen = None
        cls._popen_list = []
        cls.tempdir = None
        cls.profile_dir = None
        cls.urls = []
        cls.hwnd = 0
        try:
            cls._setup()
        except BaseException:
            cls._cleanup()
            raise

    @classmethod
    def _setup(cls) -> None:
        cls.tempdir = tempfile.mkdtemp(prefix="efkpulse-tabtest-")
        cls.profile_dir = os.path.join(cls.tempdir, "profile")
        pages_dir = os.path.join(cls.tempdir, "pages")
        os.makedirs(cls.profile_dir, exist_ok=True)
        os.makedirs(pages_dir, exist_ok=True)

        cls.urls = []
        for idx, title in enumerate(TAB_TITLES, start=1):
            page = os.path.join(pages_dir, f"tab{idx}.html")
            html = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{title}</title></head>"
                f"<body><h1>{title}</h1>"
                f"<p>EFKPulse sekme testi sayfası {idx}</p></body></html>"
            )
            with open(page, "w", encoding="utf-8") as fh:
                fh.write(html)
            cls.urls.append(Path(page).resolve().as_uri())

        cls.popen = cls._launch(cls.urls)
        cls.service = BrowserTabService(cache_ttl=0.5)

        deadline = time.monotonic() + WINDOW_WAIT
        found_window = None
        last_res = None
        while time.monotonic() < deadline:
            last_res = cls.service.list_windows(force=True)
            for win in last_res.get("windows", []):
                if "efk tab test" not in (win.get("title") or "").lower():
                    continue
                if not win.get("accessible"):
                    continue
                titles = {t.get("title") for t in win.get("tabs", [])}
                if all(t in titles for t in TAB_TITLES):
                    found_window = win
                    break
            if found_window is not None:
                break
            time.sleep(0.4)

        if found_window is None:
            detail = json.dumps(last_res, ensure_ascii=False)[:2500]
            raise AssertionError(
                f"Test tarayıcı penceresi {int(WINDOW_WAIT)} sn içinde 4 sekmesiyle "
                f"görünmedi (tarayıcı: {cls.browser_exe}). Son liste: {detail}"
            )
        cls.hwnd = int(found_window["hwnd"])

    @classmethod
    def _launch(cls, urls: list[str]) -> subprocess.Popen:
        args = [
            cls.browser_exe,
            f"--user-data-dir={cls.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-search-engine-choice-screen",
            "--new-window",
            *urls,
        ]
        popen = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls._popen_list.append(popen)
        return popen

    @classmethod
    def _profile_pids(cls) -> set[int]:
        """Komut satırında geçici profil klasörü geçen süreçler (yalnızca bizim)."""
        pids: set[int] = set()
        profile = cls.profile_dir
        popen = cls.popen
        if popen is not None and profile:
            try:
                if psutil.pid_exists(popen.pid):
                    cmdline = psutil.Process(popen.pid).cmdline() or []
                    if any(profile.lower() in str(arg).lower() for arg in cmdline):
                        pids.add(int(popen.pid))
            except Exception:
                pass
        if not profile:
            return pids
        marker = profile.lower()
        try:
            for proc in psutil.process_iter(["pid", "cmdline"]):
                try:
                    cmdline = proc.info.get("cmdline") or []
                    if any(marker in str(arg).lower() for arg in cmdline):
                        pids.add(int(proc.info["pid"]))
                except Exception:
                    continue
        except Exception:
            pass
        return pids

    @classmethod
    def _kill_profile_processes(cls) -> None:
        procs: dict[int, psutil.Process] = {}
        for pid in cls._profile_pids():
            try:
                proc = psutil.Process(pid)
                for child in proc.children(recursive=True):
                    procs.setdefault(child.pid, child)
                procs.setdefault(proc.pid, proc)
            except Exception:
                continue
        for proc in procs.values():
            try:
                proc.kill()
            except Exception:
                pass
        if procs:
            try:
                psutil.wait_procs(list(procs.values()), timeout=3)
            except Exception:
                pass

    @classmethod
    def _cleanup(cls) -> None:
        service = cls.service
        if service is not None:
            try:
                service.shutdown()
            except Exception:
                pass
            cls.service = None  # type: ignore[assignment]
        cls._kill_profile_processes()
        # Başlatılan tüm Popen tutamaçlarını topla (ResourceWarning olmasın)
        for popen in cls._popen_list:
            try:
                popen.wait(timeout=3)
            except Exception:
                try:
                    popen.kill()
                    popen.wait(timeout=2)
                except Exception:
                    pass
        cls._popen_list = []
        cls.popen = None
        tempdir = cls.tempdir
        if tempdir:
            for _ in range(10):
                shutil.rmtree(tempdir, ignore_errors=True)
                if not os.path.exists(tempdir):
                    break
                time.sleep(0.4)
        cls.tempdir = None

    @classmethod
    def tearDownClass(cls) -> None:
        cls._cleanup()

    # ------------------------------------------------------------ yardımcılar
    def _window_by_hwnd(self, res: dict, hwnd: int) -> dict | None:
        for win in res.get("windows", []):
            if int(win.get("hwnd", 0)) == int(hwnd):
                return win
        return None

    def _assert_window_gone(self, hwnd: int, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not is_window(hwnd):
                break
            time.sleep(0.1)
        self.assertFalse(is_window(hwnd), f"Pencere hâlâ açık: hwnd={hwnd}")

    def _find_extra_single_tab_window(
        self, existing_hwnds: set[int]
    ) -> dict | None:
        res = self.service.refresh()
        for win in res.get("windows", []):
            hwnd = int(win.get("hwnd", 0))
            if hwnd == self.hwnd or hwnd in existing_hwnds:
                continue
            if not win.get("accessible"):
                continue
            titles = [t.get("title") for t in win.get("tabs", [])]
            if titles == ["EFK Tab Test 1"] and "efk tab test 1" in (
                win.get("title") or ""
            ).lower():
                return win
        return None

    # ----------------------------------------------------------------- testler
    def test_01_list_windows_returns_our_window_and_tabs(self) -> None:
        res = self.service.refresh()
        self.assertTrue(res.get("ok"), res)
        self.assertTrue(res.get("uiaAvailable"), res)
        self.assertIsNone(res.get("error"))
        self.assertIsInstance(res.get("windows"), list)
        self.assertIsInstance(res.get("browsers"), list)
        self.assertIsInstance(res.get("generatedAt"), int)
        self.assertEqual(res["totalWindows"], len(res["windows"]))
        self.assertEqual(
            res["totalTabs"], sum(w["tabCount"] for w in res["windows"])
        )

        win = self._window_by_hwnd(res, self.hwnd)
        self.assertIsNotNone(win, f"Test penceresi listede yok: hwnd={self.hwnd}")
        assert win is not None
        self.assertEqual(win["browser"], self.browser_id)
        self.assertIn(win["browserName"], ("Brave", "Google Chrome", "Microsoft Edge"))
        self.assertEqual(
            win["processName"], os.path.basename(self.browser_exe).lower()
        )
        self.assertTrue(win["iconKey"].endswith(win["processName"]), win["iconKey"])
        self.assertGreaterEqual(win["windowNumber"], 1)
        self.assertEqual(
            win["displayTitle"],
            f"{win['browserName']} — Pencere #{win['windowNumber']}",
        )
        self.assertIn("efk tab test", win["title"].lower())
        self.assertFalse(win["isMinimized"])
        self.assertTrue(win["accessible"], win)
        self.assertIsNone(win["error"])
        self.assertEqual(win["tabCount"], len(win["tabs"]))
        titles = [t["title"] for t in win["tabs"]]
        for expected in TAB_TITLES:
            self.assertIn(expected, titles)
        self.assertGreaterEqual(len(titles), 3)
        self.assertEqual(
            [t["index"] for t in win["tabs"]], list(range(len(win["tabs"])))
        )
        for tab in win["tabs"]:
            self.assertIsInstance(tab["title"], str)
            self.assertIsInstance(tab["selected"], bool)
        self.assertEqual(
            sum(1 for t in win["tabs"] if t["selected"]),
            1,
            f"Tam olarak bir sekme seçili olmalı: {win['tabs']}",
        )

        entry = next(
            (b for b in res["browsers"] if b["id"] == win["browser"]), None
        )
        self.assertIsNotNone(entry, res["browsers"])
        assert entry is not None
        self.assertEqual(entry["name"], win["browserName"])
        self.assertEqual(entry["iconKey"], win["iconKey"])
        self.assertGreaterEqual(entry["windowCount"], 1)
        self.assertGreaterEqual(entry["tabCount"], win["tabCount"])
        browser_ids = [b["id"] for b in res["browsers"]]
        self.assertEqual(len(browser_ids), len(set(browser_ids)))
        for b in res["browsers"]:
            self.assertGreaterEqual(b["windowCount"], 1)

        # TTL önbelleği: hemen ardışık çağrı aynı üretim zamanını döndürmeli
        first = self.service.list_windows()
        second = self.service.list_windows()
        self.assertEqual(first["generatedAt"], second["generatedAt"])

    def test_02_close_tab_by_title(self) -> None:
        res = self.service.refresh()
        win = self._window_by_hwnd(res, self.hwnd)
        self.assertIsNotNone(win, "Test penceresi bulunamadı")
        assert win is not None
        before_titles = [t["title"] for t in win["tabs"]]
        self.assertIn("EFK Tab Test 2", before_titles)
        before_count = win["tabCount"]

        # Olmayan bir sekme başlığı: stale=True + not_found, pencereye dokunulmaz
        stale = self.service.close_tab(self.hwnd, tab_title="EFK Tab Test 99")
        self.assertFalse(stale.get("ok"), stale)
        self.assertEqual(stale.get("code"), "not_found", stale)
        self.assertTrue(stale.get("stale"), stale)
        self.assertTrue(stale.get("error"))
        self.assertEqual(stale.get("remainingTabs"), before_titles)
        self.assertEqual(stale.get("remainingCount"), before_count)
        self.assertTrue(is_window(self.hwnd))

        result = self.service.close_tab(self.hwnd, tab_title="EFK Tab Test 2")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("hwnd"), self.hwnd)
        self.assertEqual(result.get("closedTitle"), "EFK Tab Test 2")
        self.assertFalse(result.get("windowClosed"), result)
        self.assertEqual(result.get("remainingCount"), before_count - 1)
        self.assertEqual(
            result.get("remainingTabs"),
            [t for t in before_titles if t != "EFK Tab Test 2"],
        )
        self.assertNotIn("EFK Tab Test 2", result.get("remainingTabs", []))
        self.assertIn("kapatıldı", result.get("message", ""))
        self.assertIn("EFK Tab Test 2", result.get("message", ""))
        self.assertTrue(is_window(self.hwnd), "Pencere kapanmamalıydı")

        # close_tab önbelleği geçersiz kıldığı için normal list_windows taze olmalı
        fresh = self.service.list_windows()
        win_after = self._window_by_hwnd(fresh, self.hwnd)
        self.assertIsNotNone(win_after, "Pencere kapandıktan sonra listede olmalı")
        assert win_after is not None
        after_titles = [t["title"] for t in win_after["tabs"]]
        self.assertNotIn("EFK Tab Test 2", after_titles)
        self.assertEqual(win_after["tabCount"], before_count - 1)
        self.assertEqual(win_after["tabCount"], len(after_titles))

        # İndeksle kapatma: 0. sekme (EFK Tab Test 1) kapanmalı
        expected_closed = after_titles[0]
        idx_result = self.service.close_tab(self.hwnd, tab_index=0)
        self.assertTrue(idx_result.get("ok"), idx_result)
        self.assertEqual(idx_result.get("closedTitle"), expected_closed)
        self.assertFalse(idx_result.get("windowClosed"), idx_result)
        self.assertEqual(idx_result.get("remainingCount"), before_count - 2)
        self.assertEqual(
            idx_result.get("remainingTabs"),
            [t for i, t in enumerate(after_titles) if i != 0],
        )
        self.assertTrue(is_window(self.hwnd), "Pencere kapanmamalıydı")

        fresh2 = self.service.list_windows()
        win_after2 = self._window_by_hwnd(fresh2, self.hwnd)
        self.assertIsNotNone(win_after2)
        assert win_after2 is not None
        titles_after2 = [t["title"] for t in win_after2["tabs"]]
        self.assertNotIn(expected_closed, titles_after2)
        self.assertEqual(win_after2["tabCount"], before_count - 2)

    def test_03_single_tab_rule_and_single_tab_bulk_close(self) -> None:
        existing = {int(w["hwnd"]) for w in self.service.refresh().get("windows", [])}

        # Aynı geçici profile tek URL ile ikinci bir pencere aç (tek sekmeli)
        self._launch([self.urls[0]])
        single = None
        deadline = time.monotonic() + WINDOW_WAIT
        while time.monotonic() < deadline:
            single = self._find_extra_single_tab_window(existing)
            if single is not None:
                break
            time.sleep(0.4)
        self.assertIsNotNone(
            single, "Tek sekmeli ikinci tarayıcı penceresi açılamadı"
        )
        assert single is not None
        single_hwnd = int(single["hwnd"])
        self.assertNotEqual(single_hwnd, self.hwnd)

        # Tek sekme kuralı: kapatmamalı, single_tab dönmeli
        res = self.service.close_tab(single_hwnd, tab_title="EFK Tab Test 1")
        self.assertFalse(res.get("ok"), res)
        self.assertEqual(res.get("code"), "single_tab", res)
        self.assertEqual(res.get("remainingCount"), 1)
        self.assertEqual(res.get("remainingTabs"), ["EFK Tab Test 1"])
        self.assertFalse(res.get("windowClosed"))
        self.assertIn("yalnızca 1 sekme", res.get("error", ""))
        self.assertTrue(is_window(single_hwnd), "Tek sekmeli pencere kapanmamalıydı")
        res_list = self.service.refresh()
        self.assertIn(
            single_hwnd, [int(w["hwnd"]) for w in res_list.get("windows", [])]
        )

        # Aynı pencereye toplu kapatma: tek sekme kapanınca pencere de kapanmalı
        bulk = self.service.close_window_tabs(single_hwnd)
        self.assertTrue(bulk.get("ok"), bulk)
        self.assertEqual(bulk.get("hwnd"), single_hwnd)
        self.assertEqual(bulk.get("detectedCount"), 1)
        self.assertEqual(bulk.get("detectedTabs"), ["EFK Tab Test 1"])
        self.assertEqual(bulk.get("closedCount"), 1)
        self.assertEqual(bulk.get("remainingCount"), 0)
        self.assertEqual(bulk.get("remainingTabs"), [])
        self.assertTrue(bulk.get("windowClosed"), bulk)
        self.assertIsNone(bulk.get("error"), bulk)
        self.assertIn(single["browserName"], bulk.get("message", ""))
        self.assertIn("tamamı kapatıldı (pencere kapandı)", bulk.get("message", ""))
        self._assert_window_gone(single_hwnd)

        # Ana pencere hâlâ açık ve dokunulmamış olmalı
        self.assertTrue(is_window(self.hwnd), "Ana test penceresi etkilenmemeliydi")
        res_main = self.service.refresh()
        main = self._window_by_hwnd(res_main, self.hwnd)
        self.assertIsNotNone(main, "Ana pencere hâlâ listede olmalı")
        assert main is not None
        self.assertGreaterEqual(main["tabCount"], 1)

    def test_04_close_window_tabs_closes_all_tabs_and_window(self) -> None:
        res = self.service.refresh()
        win = self._window_by_hwnd(res, self.hwnd)
        self.assertIsNotNone(win, "Test penceresi bulunamadı")
        assert win is not None
        self.assertTrue(win["accessible"], win)
        detected = [t["title"] for t in win["tabs"]]
        self.assertGreaterEqual(len(detected), 1)

        result = self.service.close_window_tabs(self.hwnd)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("hwnd"), self.hwnd)
        self.assertGreaterEqual(result.get("detectedCount"), 1)
        self.assertEqual(result.get("detectedCount"), len(detected))
        self.assertEqual(result.get("detectedTabs"), detected)
        self.assertEqual(result.get("closedCount"), result.get("detectedCount"))
        self.assertEqual(result.get("remainingCount"), 0)
        self.assertEqual(result.get("remainingTabs"), [])
        self.assertTrue(result.get("windowClosed"), result)
        self.assertIsNone(result.get("error"), result)
        self.assertIn(win["browserName"], result.get("message", ""))
        self.assertIn("tamamı kapatıldı (pencere kapandı)", result.get("message", ""))

        self._assert_window_gone(self.hwnd)
        after = self.service.refresh()
        self.assertNotIn(
            self.hwnd, [int(w["hwnd"]) for w in after.get("windows", [])]
        )

    def test_05_missing_windows_return_errors_without_crashing(self) -> None:
        used = {int(w["hwnd"]) for w in self.service.refresh().get("windows", [])}
        bogus = None
        for candidate in (0x7FFFFF00, 0x7FFFFE01, 0x7FFFFD02, 987654321, 999999999):
            if candidate not in used and not is_window(candidate):
                bogus = candidate
                break
        self.assertIsNotNone(bogus, "Kullanılmayan bir hwnd bulunamadı")
        assert bogus is not None

        for bad in (bogus, 0, -5, None, "abc"):
            with self.subTest(close_tab=bad):
                res = self.service.close_tab(bad)  # type: ignore[arg-type]
                self.assertFalse(res.get("ok"), res)
                self.assertEqual(res.get("code"), "not_found_window", res)
                self.assertTrue(res.get("error"), res)
            with self.subTest(close_window_tabs=bad):
                res = self.service.close_window_tabs(bad)  # type: ignore[arg-type]
                self.assertFalse(res.get("ok"), res)
                self.assertEqual(res.get("code"), "not_found_window", res)
                self.assertEqual(res.get("closedCount"), 0)
                self.assertEqual(res.get("remainingCount"), 0)
                self.assertEqual(res.get("remainingTabs"), [])
                self.assertFalse(res.get("windowClosed"))
                self.assertTrue(res.get("error"), res)

        # Servis hâlâ sağlıklı çalışıyor
        listing = self.service.refresh()
        self.assertTrue(listing.get("ok"), listing)
        self.assertIsInstance(listing.get("windows"), list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
