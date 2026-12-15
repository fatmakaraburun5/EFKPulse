"""EFKPulse SafeCleaner testleri.

Çalıştırma:
    python tests/test_cleaner.py

Testler yalnızca geçici klasörlerdeki sahte kökler üzerinde silme yapar;
gerçek kullanıcı dizinlerine yalnızca salt okunur ``SafeCleaner().scan()`` ile
dokunulur. Gerçek ``clean`` asla çağrılmaz.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

# Test dosyası doğrudan `python tests/test_cleaner.py` ile çalıştırıldığında
# proje kökünü içe aktarma yoluna ekle.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.cleaner import CATEGORIES, SafeCleaner  # noqa: E402

EXPECTED_CATEGORY_IDS = [
    "user_temp",
    "windows_temp",
    "prefetch",
    "browser_cache",
    "gpu_shader_cache",
    "thumbnail_cache",
    "crash_dumps",
    "windows_logs",
    "update_cache",
    "app_caches",
    "recycle_bin",
]

LIST_CATEGORY_KEYS = {
    "id",
    "name",
    "description",
    "risk",
    "requires_admin",
    "available",
}
SCAN_RESULT_KEYS = {
    "categories",
    "total_bytes",
    "total_files",
    "admin",
    "scanned_at",
    "duration_ms",
}
SCAN_CATEGORY_KEYS = {
    "id",
    "name",
    "description",
    "risk",
    "requires_admin",
    "available",
    "bytes",
    "files",
    "skipped",
    "error",
}
CLEAN_RESULT_KEYS = {
    "freed_bytes",
    "deleted_files",
    "skipped",
    "errors",
    "per_category",
    "dry_run",
    "duration_ms",
    "admin",
    "finished_at",
}
CLEAN_CATEGORY_KEYS = {
    "id",
    "name",
    "bytes",
    "files",
    "skipped",
    "errors",
    "error",
}


def _age_file(path: Path, age_hours: float) -> None:
    """Dosyanın mtime değerini şu andan `age_hours` saat geriye ayarlar."""
    timestamp = time.time() - age_hours * 3600.0
    os.utime(path, (timestamp, timestamp))


def _write_file(path: Path, content: bytes, age_hours: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if age_hours is not None:
        _age_file(path, age_hours)
    return path


def _remove_dir_link(path: Path) -> None:
    """Junction/symlink klasör bağlantısını hedefe dokunmadan kaldırır."""
    if not os.path.lexists(path):
        return
    try:
        os.rmdir(path)  # Windows junction için doğru yöntem
        return
    except OSError:
        pass
    try:
        os.unlink(path)  # POSIX dizin symlink'i
    except OSError:
        pass


def _try_make_dir_link(link: Path, target: Path) -> bool:
    """Windows'ta junction, diğer sistemlerde dizin symlink'i oluşturmayı dener."""
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if completed.returncode != 0:
            return False
        return link.exists() and not link.is_symlink()
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


class SafeCleanerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory(prefix="efkpulse_cleaner_test_")
        self.root = Path(self._temp_dir.name)
        self.addCleanup(self._temp_dir.cleanup)

    # ------------------------------------------------------------------
    # Yaş eşiği, silme ve raporlama
    # ------------------------------------------------------------------

    def test_young_files_protected_old_files_deleted_and_reported(self) -> None:
        temp_root = self.root / "user_temp"
        old_file = _write_file(temp_root / "old.tmp", b"a" * 100, age_hours=48)
        young_file = _write_file(temp_root / "young.tmp", b"b" * 50, age_hours=0)
        nested_old = _write_file(
            temp_root / "nested" / "old_nested.tmp", b"c" * 30, age_hours=24
        )
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        scan_result = cleaner.scan(["user_temp"])
        self.assertEqual(
            scan_result["categories"][0]["id"], "user_temp"
        )
        category = scan_result["categories"][0]
        self.assertTrue(category["available"])
        self.assertEqual(category["files"], 2)
        self.assertEqual(category["bytes"], 130)
        self.assertEqual(category["skipped"], 1)
        self.assertEqual(scan_result["total_bytes"], 130)
        self.assertEqual(scan_result["total_files"], 2)
        # Tarama hiçbir şeyi silmez.
        self.assertTrue(old_file.exists())
        self.assertTrue(young_file.exists())
        self.assertTrue(nested_old.exists())

        result = cleaner.clean(["user_temp"])
        self.assertEqual(result["freed_bytes"], 130)
        self.assertEqual(result["deleted_files"], 2)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["errors"], 0)
        self.assertFalse(result["dry_run"])

        self.assertFalse(old_file.exists())
        self.assertFalse(nested_old.exists())
        self.assertTrue(young_file.exists())
        self.assertEqual(young_file.read_bytes(), b"b" * 50)
        # Kök ve boş kalan alt klasör silinmez.
        self.assertTrue(temp_root.is_dir())
        self.assertTrue((temp_root / "nested").is_dir())

    def test_min_age_zero_disables_age_check_and_override_works(self) -> None:
        temp_root = self.root / "user_temp"
        very_new = _write_file(temp_root / "very_new.tmp", b"1" * 10, age_hours=0.1)
        medium = _write_file(temp_root / "medium.tmp", b"2" * 20, age_hours=5)
        old = _write_file(temp_root / "old.tmp", b"3" * 30, age_hours=36)
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        # Varsayılan 12 saat: yalnızca 36 saatlik dosya uygundur.
        scan_default = cleaner.scan(["user_temp"])
        category = scan_default["categories"][0]
        self.assertEqual(category["files"], 1)
        self.assertEqual(category["bytes"], 30)
        self.assertEqual(category["skipped"], 2)

        # Açık eşik 1 saat: 5 ve 36 saatlik dosyalar uygundur, 0.1 saatlik korunur.
        result = cleaner.clean(["user_temp"], min_age_hours=1)
        self.assertEqual(result["deleted_files"], 2)
        self.assertEqual(result["freed_bytes"], 50)
        self.assertEqual(result["skipped"], 1)
        self.assertFalse(medium.exists())
        self.assertFalse(old.exists())
        self.assertTrue(very_new.exists())

        # min_age_hours=0: yaş kontrolü tamamen kapalı, yeni dosya da silinir.
        scan_no_age = cleaner.scan(["user_temp"], min_age_hours=0)
        self.assertEqual(scan_no_age["categories"][0]["files"], 1)
        self.assertEqual(scan_no_age["categories"][0]["skipped"], 0)

        result_no_age = cleaner.clean(["user_temp"], min_age_hours=0)
        self.assertEqual(result_no_age["deleted_files"], 1)
        self.assertEqual(result_no_age["freed_bytes"], 10)
        self.assertEqual(result_no_age["skipped"], 0)
        self.assertFalse(very_new.exists())

    def test_default_age_thresholds_for_browser_and_gpu_categories(self) -> None:
        browser_root = self.root / "browser_cache" / "Cache"
        _write_file(browser_root / "fresh_entry", b"x" * 40, age_hours=1)
        _write_file(browser_root / "stale_entry", b"y" * 60, age_hours=48)
        gpu_root = self.root / "gpu_cache"
        _write_file(gpu_root / "fresh_shader.bin", b"z" * 70, age_hours=0)

        cleaner = SafeCleaner(
            extra_roots={
                "browser_cache": [browser_root],
                "gpu_shader_cache": [gpu_root],
            }
        )
        result = cleaner.scan(["browser_cache", "gpu_shader_cache"])
        by_id = {item["id"]: item for item in result["categories"]}

        # browser_cache varsayılanı 24 saat: yeni dosya korunur.
        self.assertEqual(by_id["browser_cache"]["files"], 1)
        self.assertEqual(by_id["browser_cache"]["bytes"], 60)
        self.assertEqual(by_id["browser_cache"]["skipped"], 1)

        # gpu_shader_cache varsayılanı 0: yaş kontrolü yok, yeni dosya dahil.
        self.assertEqual(by_id["gpu_shader_cache"]["files"], 1)
        self.assertEqual(by_id["gpu_shader_cache"]["bytes"], 70)
        self.assertEqual(by_id["gpu_shader_cache"]["skipped"], 0)

    def test_dry_run_reports_without_deleting(self) -> None:
        temp_root = self.root / "user_temp"
        old_a = _write_file(temp_root / "a.tmp", b"a" * 12, age_hours=48)
        old_b = _write_file(temp_root / "sub" / "b.tmp", b"b" * 8, age_hours=48)
        young = _write_file(temp_root / "young.tmp", b"c" * 5, age_hours=0)
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        result = cleaner.clean(["user_temp"], dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["freed_bytes"], 20)
        self.assertEqual(result["deleted_files"], 2)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["errors"], 0)
        per_category = result["per_category"][0]
        self.assertEqual(per_category["bytes"], 20)
        self.assertEqual(per_category["files"], 2)

        # dry_run hiçbir dosyayı silmemelidir.
        self.assertTrue(old_a.exists())
        self.assertTrue(old_b.exists())
        self.assertTrue(young.exists())

    def test_totals_across_categories_and_multiple_roots(self) -> None:
        temp_root_a = self.root / "user_temp_a"
        temp_root_b = self.root / "user_temp_b"
        dump_root = self.root / "crash_dumps"
        missing_root = self.root / "does_not_exist"

        _write_file(temp_root_a / "one.tmp", b"1" * 100, age_hours=48)
        _write_file(temp_root_a / "deep" / "two.tmp", b"2" * 200, age_hours=48)
        _write_file(temp_root_b / "three.tmp", b"3" * 25, age_hours=48)
        _write_file(dump_root / "app.dmp", b"4" * 50, age_hours=48)

        cleaner = SafeCleaner(
            extra_roots={
                "user_temp": [temp_root_a, temp_root_b, missing_root],
                "crash_dumps": [dump_root],
            }
        )

        # extra_roots varsayılan köklerin YERİNE geçer; toplamlar yalnızca sahte köklerden gelir.
        scan_result = cleaner.scan(["user_temp", "crash_dumps"])
        by_id = {item["id"]: item for item in scan_result["categories"]}
        self.assertTrue(by_id["user_temp"]["available"])
        self.assertEqual(by_id["user_temp"]["files"], 3)
        self.assertEqual(by_id["user_temp"]["bytes"], 325)
        self.assertEqual(by_id["crash_dumps"]["files"], 1)
        self.assertEqual(by_id["crash_dumps"]["bytes"], 50)
        self.assertEqual(scan_result["total_bytes"], 375)
        self.assertEqual(scan_result["total_files"], 4)

        result = cleaner.clean(["user_temp", "crash_dumps"])
        self.assertEqual(result["freed_bytes"], 375)
        self.assertEqual(result["deleted_files"], 4)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(
            [item["id"] for item in result["per_category"]],
            ["user_temp", "crash_dumps"],
        )
        self.assertEqual(result["per_category"][0]["bytes"], 325)
        self.assertEqual(result["per_category"][0]["files"], 3)
        self.assertEqual(result["per_category"][1]["bytes"], 50)
        self.assertEqual(result["per_category"][1]["files"], 1)

        for root in (temp_root_a, temp_root_b, dump_root):
            self.assertTrue(root.is_dir())
        self.assertFalse(missing_root.exists())

    def test_roots_are_never_deleted_even_when_empty(self) -> None:
        temp_root = self.root / "empty_user_temp"
        temp_root.mkdir()
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        scan_result = cleaner.scan(["user_temp"])
        category = scan_result["categories"][0]
        self.assertTrue(category["available"])
        self.assertEqual(category["files"], 0)
        self.assertEqual(category["bytes"], 0)

        result = cleaner.clean(["user_temp"], min_age_hours=0)
        self.assertEqual(result["freed_bytes"], 0)
        self.assertEqual(result["deleted_files"], 0)
        self.assertEqual(result["errors"], 0)
        self.assertTrue(temp_root.is_dir())

    def test_missing_roots_make_category_unavailable(self) -> None:
        missing = self.root / "not_there"
        cleaner = SafeCleaner(extra_roots={"user_temp": [missing]})

        scan_result = cleaner.scan(["user_temp"])
        category = scan_result["categories"][0]
        self.assertFalse(category["available"])
        self.assertEqual(category["bytes"], 0)
        self.assertEqual(category["files"], 0)
        self.assertIsInstance(category["error"], str)
        self.assertTrue(category["error"])

        clean_result = cleaner.clean(["user_temp"])
        self.assertEqual(clean_result["freed_bytes"], 0)
        self.assertEqual(clean_result["deleted_files"], 0)
        item = clean_result["per_category"][0]
        self.assertIsInstance(item["error"], str)
        self.assertEqual(item["errors"], 0)

    def test_thumbnail_cache_only_matches_explorer_patterns(self) -> None:
        thumb_root = self.root / "explorer"
        keep_fresh = _write_file(thumb_root / "thumbcache_96.db", b"t" * 40, age_hours=0)
        stale_thumb = _write_file(thumb_root / "thumbcache_256.db", b"t" * 10, age_hours=48)
        stale_icon = _write_file(thumb_root / "iconcache_32.db", b"i" * 20, age_hours=48)
        upper_ext = _write_file(thumb_root / "THUMBCACHE_48.DB", b"u" * 5, age_hours=48)
        other_db = _write_file(thumb_root / "other.db", b"o" * 30, age_hours=48)
        backup = _write_file(
            thumb_root / "thumbcache_96.db.bak", b"b" * 30, age_hours=48
        )
        nested = _write_file(
            thumb_root / "sub" / "thumbcache_nested.db", b"n" * 30, age_hours=48
        )
        cleaner = SafeCleaner(extra_roots={"thumbnail_cache": [thumb_root]})

        scan_result = cleaner.scan(["thumbnail_cache"])
        category = scan_result["categories"][0]
        self.assertTrue(category["available"])
        self.assertEqual(category["files"], 3)
        self.assertEqual(category["bytes"], 35)
        self.assertEqual(category["skipped"], 1)

        result = cleaner.clean(["thumbnail_cache"])
        self.assertEqual(result["deleted_files"], 3)
        self.assertEqual(result["freed_bytes"], 35)
        self.assertFalse(stale_thumb.exists())
        self.assertFalse(stale_icon.exists())
        self.assertFalse(upper_ext.exists())
        self.assertTrue(keep_fresh.exists())
        self.assertTrue(other_db.exists())
        self.assertTrue(backup.exists())
        self.assertTrue(nested.exists())
        self.assertTrue(thumb_root.is_dir())

    def test_windows_logs_only_deletes_log_etl_cab_files(self) -> None:
        logs_root = self.root / "Logs"
        cbs_log = _write_file(logs_root / "CBS" / "CBS.log", b"l" * 15, age_hours=96)
        etl = _write_file(logs_root / "DISM" / "dism.etl", b"e" * 25, age_hours=96)
        cab = _write_file(logs_root / "CBS" / "old.cab", b"c" * 35, age_hours=96)
        txt = _write_file(logs_root / "CBS" / "notes.txt", b"x" * 45, age_hours=96)
        fresh_log = _write_file(logs_root / "CBS" / "fresh.log", b"f" * 10, age_hours=1)
        cleaner = SafeCleaner(extra_roots={"windows_logs": [logs_root]})

        scan_result = cleaner.scan(["windows_logs"])
        category = scan_result["categories"][0]
        self.assertEqual(category["files"], 3)
        self.assertEqual(category["bytes"], 75)
        self.assertEqual(category["skipped"], 1)

        result = cleaner.clean(["windows_logs"])
        self.assertEqual(result["deleted_files"], 3)
        self.assertEqual(result["freed_bytes"], 75)
        self.assertEqual(result["errors"], 0)
        self.assertFalse(cbs_log.exists())
        self.assertFalse(etl.exists())
        self.assertFalse(cab.exists())
        self.assertTrue(txt.exists())
        self.assertTrue(fresh_log.exists())
        self.assertTrue((logs_root / "CBS").is_dir())
        self.assertTrue((logs_root / "DISM").is_dir())

    def test_locked_or_readonly_file_is_skipped_without_aborting(self) -> None:
        if os.name != "nt":
            self.skipTest("Salt okunur dosya silme davranışı Windows'a özgüdür")
        temp_root = self.root / "user_temp"
        readonly = _write_file(temp_root / "readonly.tmp", b"r" * 30, age_hours=48)
        normal = _write_file(temp_root / "normal.tmp", b"n" * 20, age_hours=48)
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        os.chmod(readonly, stat.S_IREAD)
        try:
            result = cleaner.clean(["user_temp"])
            self.assertEqual(result["deleted_files"], 1)
            self.assertEqual(result["freed_bytes"], 20)
            self.assertEqual(result["skipped"], 1)
            self.assertEqual(result["errors"], 1)
            self.assertTrue(readonly.exists())
            self.assertFalse(normal.exists())
            item = result["per_category"][0]
            self.assertEqual(item["files"], 1)
            self.assertEqual(item["errors"], 1)
            self.assertEqual(item["skipped"], 1)
        finally:
            # Geçici klasör temizlenebilsin diye yazma iznini geri ver.
            try:
                os.chmod(readonly, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Bağlantılar / güvenlik
    # ------------------------------------------------------------------

    def test_junction_or_directory_symlink_target_is_not_touched(self) -> None:
        temp_root = self.root / "user_temp"
        outside = self.root / "outside"
        temp_root.mkdir(parents=True, exist_ok=True)
        outside.mkdir(parents=True, exist_ok=True)

        delete_me = _write_file(temp_root / "delete_me.tmp", b"d" * 30, age_hours=48)
        outside_file = _write_file(outside / "important.txt", b"protected" * 5, age_hours=48)
        link = temp_root / "linked_outside"

        if not _try_make_dir_link(link, outside):
            self.skipTest("Junction/symlink oluşturulamadı (izin yok)")

        try:
            cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

            scan_result = cleaner.scan(["user_temp"])
            category = scan_result["categories"][0]
            # Bağlantı hedefi taranmamalı; yalnızca gerçek dosya sayılmalı.
            self.assertEqual(category["files"], 1)
            self.assertEqual(category["bytes"], 30)
            self.assertGreaterEqual(category["skipped"], 1)
            self.assertEqual(scan_result["total_bytes"], 30)

            result = cleaner.clean(["user_temp"])
            self.assertEqual(result["deleted_files"], 1)
            self.assertEqual(result["freed_bytes"], 30)
            self.assertGreaterEqual(result["skipped"], 1)
            self.assertEqual(result["errors"], 0)

            self.assertFalse(delete_me.exists())
            # Dışarıdaki hedef ve içeriği kesinlikle korunmalı.
            self.assertTrue(outside.is_dir())
            self.assertTrue(outside_file.exists())
            self.assertEqual(outside_file.read_bytes(), b"protected" * 5)
            self.assertTrue(temp_root.is_dir())
            self.assertTrue(os.path.lexists(link))
        finally:
            _remove_dir_link(link)

    def test_file_symlink_target_is_not_deleted(self) -> None:
        temp_root = self.root / "user_temp"
        outside = self.root / "outside"
        temp_root.mkdir(parents=True, exist_ok=True)
        outside_file = _write_file(outside / "target.txt", b"keep-me" * 4, age_hours=48)
        _write_file(temp_root / "normal.tmp", b"n" * 10, age_hours=48)
        link = temp_root / "link_to_target.tmp"
        try:
            os.symlink(outside_file, link)
        except (OSError, NotImplementedError):
            self.skipTest("Dosya symlink'i oluşturulamadı (izin yok)")

        try:
            cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})
            scan_result = cleaner.scan(["user_temp"])
            category = scan_result["categories"][0]
            self.assertEqual(category["files"], 1)
            self.assertEqual(category["bytes"], 10)
            self.assertGreaterEqual(category["skipped"], 1)

            result = cleaner.clean(["user_temp"])
            self.assertEqual(result["deleted_files"], 1)
            self.assertEqual(result["freed_bytes"], 10)
            self.assertEqual(result["errors"], 0)
            self.assertTrue(outside_file.exists())
            self.assertEqual(outside_file.read_bytes(), b"keep-me" * 4)
            self.assertTrue(os.path.lexists(link))
        finally:
            if os.path.lexists(link):
                try:
                    os.unlink(link)
                except OSError:
                    pass

    def test_junction_as_category_root_is_not_traversed(self) -> None:
        target = self.root / "outside_root"
        target_file = _write_file(target / "important.tmp", b"keep" * 10, age_hours=48)
        linked_root = self.root / "linked_root"
        if not _try_make_dir_link(linked_root, target):
            self.skipTest("Junction/symlink oluşturulamadı (izin yok)")

        try:
            cleaner = SafeCleaner(extra_roots={"user_temp": [linked_root]})
            scan_result = cleaner.scan(["user_temp"])
            category = scan_result["categories"][0]
            self.assertFalse(category["available"])
            self.assertEqual(category["files"], 0)
            self.assertEqual(category["bytes"], 0)
            self.assertIsInstance(category["error"], str)

            result = cleaner.clean(["user_temp"])
            self.assertEqual(result["deleted_files"], 0)
            self.assertEqual(result["freed_bytes"], 0)
            self.assertTrue(target_file.exists())
            self.assertTrue(target.is_dir())
        finally:
            _remove_dir_link(linked_root)

    # ------------------------------------------------------------------
    # Seçim, bilinmeyen kimlikler ve sözleşme
    # ------------------------------------------------------------------

    def test_unknown_category_ids_are_ignored(self) -> None:
        temp_root = self.root / "user_temp"
        old_file = _write_file(temp_root / "old.tmp", b"x" * 16, age_hours=48)
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        scan_result = cleaner.scan(["bilinmeyen", "user_temp", "bilinmeyen", "yok"])
        self.assertEqual([c["id"] for c in scan_result["categories"]], ["user_temp"])
        self.assertEqual(scan_result["total_files"], 1)
        self.assertEqual(scan_result["total_bytes"], 16)

        only_unknown_scan = cleaner.scan(["boyle_bir_kategori_yok"])
        self.assertEqual(only_unknown_scan["categories"], [])
        self.assertEqual(only_unknown_scan["total_bytes"], 0)
        self.assertEqual(only_unknown_scan["total_files"], 0)
        self.assertEqual(set(only_unknown_scan.keys()), SCAN_RESULT_KEYS)

        only_unknown_clean = cleaner.clean(["boyle_bir_kategori_yok"])
        self.assertEqual(only_unknown_clean["per_category"], [])
        self.assertEqual(only_unknown_clean["freed_bytes"], 0)
        self.assertEqual(only_unknown_clean["deleted_files"], 0)
        self.assertEqual(only_unknown_clean["skipped"], 0)
        self.assertEqual(only_unknown_clean["errors"], 0)
        self.assertEqual(set(only_unknown_clean.keys()), CLEAN_RESULT_KEYS)
        # Bilinmeyen kimlik yüzünden hiçbir dosya silinmemeli.
        self.assertTrue(old_file.exists())

    def test_clean_and_scan_result_contracts(self) -> None:
        temp_root = self.root / "user_temp"
        _write_file(temp_root / "old.tmp", b"a" * 11, age_hours=48)
        _write_file(temp_root / "fresh.tmp", b"b" * 5, age_hours=0)
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})

        scan_result = cleaner.scan(["user_temp"])
        self.assertEqual(set(scan_result.keys()), SCAN_RESULT_KEYS)
        self.assertIsInstance(scan_result["admin"], bool)
        self.assertIsInstance(scan_result["duration_ms"], int)
        self.assertGreaterEqual(scan_result["duration_ms"], 0)
        datetime.fromisoformat(scan_result["scanned_at"])
        scan_category = scan_result["categories"][0]
        self.assertEqual(set(scan_category.keys()), SCAN_CATEGORY_KEYS)
        self.assertTrue(scan_category["available"])
        self.assertIsNone(scan_category["error"])

        clean_result = cleaner.clean(["user_temp"])
        self.assertEqual(set(clean_result.keys()), CLEAN_RESULT_KEYS)
        self.assertIsInstance(clean_result["admin"], bool)
        self.assertIsInstance(clean_result["duration_ms"], int)
        self.assertIsInstance(clean_result["dry_run"], bool)
        datetime.fromisoformat(clean_result["finished_at"])
        clean_category = clean_result["per_category"][0]
        self.assertEqual(set(clean_category.keys()), CLEAN_CATEGORY_KEYS)
        self.assertTrue(clean_category["error"] is None)

    def test_list_categories_contract(self) -> None:
        temp_root = self.root / "user_temp"
        temp_root.mkdir()
        cleaner = SafeCleaner(extra_roots={"user_temp": [temp_root]})
        listed = cleaner.list_categories()

        self.assertEqual([c["id"] for c in listed], EXPECTED_CATEGORY_IDS)
        for item in listed:
            self.assertEqual(set(item.keys()), LIST_CATEGORY_KEYS)
            self.assertIn(item["risk"], {"low", "medium", "high"})
            self.assertIsInstance(item["requires_admin"], bool)
            self.assertIsInstance(item["available"], bool)
        by_id = {c["id"]: c for c in listed}
        self.assertTrue(by_id["user_temp"]["available"])
        # Modül sabiti de aynı kimlikleri içermeli.
        self.assertEqual([c["id"] for c in CATEGORIES], EXPECTED_CATEGORY_IDS)

    def test_real_scan_is_read_only_and_matches_contract(self) -> None:
        # Gerçek kullanıcı dizinlerine yalnızca salt okunur tarama yapılır.
        cleaner = SafeCleaner()
        listed = cleaner.list_categories()
        self.assertEqual([c["id"] for c in listed], EXPECTED_CATEGORY_IDS)
        for item in listed:
            self.assertEqual(set(item.keys()), LIST_CATEGORY_KEYS)
            self.assertIsInstance(item["available"], bool)

        result = cleaner.scan()
        self.assertEqual(set(result.keys()), SCAN_RESULT_KEYS)
        self.assertIsInstance(result["admin"], bool)
        self.assertIsInstance(result["duration_ms"], int)
        self.assertGreaterEqual(result["duration_ms"], 0)
        scanned_at = datetime.fromisoformat(result["scanned_at"])
        self.assertIsNotNone(scanned_at.tzinfo)

        self.assertEqual(
            [c["id"] for c in result["categories"]], EXPECTED_CATEGORY_IDS
        )
        total_bytes = 0
        total_files = 0
        for category in result["categories"]:
            self.assertEqual(set(category.keys()), SCAN_CATEGORY_KEYS)
            self.assertIn(category["risk"], {"low", "medium", "high"})
            self.assertIsInstance(category["requires_admin"], bool)
            self.assertIsInstance(category["available"], bool)
            self.assertIsInstance(category["bytes"], int)
            self.assertIsInstance(category["files"], int)
            self.assertIsInstance(category["skipped"], int)
            self.assertNotIsInstance(category["bytes"], bool)
            self.assertNotIsInstance(category["files"], bool)
            self.assertGreaterEqual(category["bytes"], 0)
            self.assertGreaterEqual(category["files"], 0)
            self.assertGreaterEqual(category["skipped"], 0)
            if category["available"]:
                self.assertIsNone(category["error"])
            else:
                self.assertEqual(category["bytes"], 0)
                self.assertEqual(category["files"], 0)
                self.assertIsInstance(category["error"], str)
                self.assertTrue(category["error"])
            total_bytes += category["bytes"]
            total_files += category["files"]

        self.assertEqual(result["total_bytes"], total_bytes)
        self.assertEqual(result["total_files"], total_files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
