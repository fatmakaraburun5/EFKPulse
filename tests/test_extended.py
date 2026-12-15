"""EFKPulse genişletilmiş birim testleri (pytest gerektirmez).

Çalıştırma:
    python tests/test_extended.py

Kapsam:
- core.settings  : SettingsStore varsayılanlar, birleştirme, kısıtlama, geçmiş, kalıcılık
- core.advisor   : RecommendationEngine senaryoları ve sözleşmesi
- core.maintenance: browser_cache_breakdown sözleşmesi, _dir_size güvenliği, renew_network
- core.icons     : IconProvider / extract_icon_data_uri gerçek ikon çıkarımı (Windows)
- core.notify    : metin temizleme yardımcıları (gerçek bildirim GÖSTERİLMEZ)
"""
from __future__ import annotations

import base64
import inspect
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from core.advisor import (  # noqa: E402
    MAX_RECOMMENDATIONS,
    SEVERITY_ORDER,
    RecommendationEngine,
    _format_bytes,
    _format_duration,
)
from core.icons import IconProvider, extract_icon_data_uri  # noqa: E402
from core.maintenance import (  # noqa: E402
    _dir_size,
    browser_cache_breakdown,
    flush_dns,
    renew_network,
)
from core.notify import (  # noqa: E402
    DEFAULT_MESSAGE,
    DEFAULT_TITLE,
    _info_flags,
    _resolve_icon_path,
    sanitize_message,
    sanitize_title,
    send_desktop_notification,
)
from core.settings import DEFAULT_SETTINGS, SettingsStore  # noqa: E402
from core.util import is_admin  # noqa: E402

MIB = 1024 * 1024
GIB = 1024 * 1024 * 1024


# ===========================================================================
# 1) SettingsStore testleri
# ===========================================================================


class SettingsStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efkpulse-settings-")
        self.dir = Path(self._tmp.name) / "data"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_defaults_created_dir_and_path_property(self) -> None:
        store = SettingsStore(self.dir)
        self.assertTrue(self.dir.is_dir(), "data_dir otomatik oluşturulmalı")
        self.assertEqual(store.path, self.dir / "settings.json")
        data = store.load()
        self.assertEqual(data["theme"], "blush")
        self.assertEqual(data["last_light_theme"], "blush")
        self.assertTrue(data["notifications_enabled"])
        self.assertEqual(data["window"], {"x": None, "y": None, "width": 1440, "height": 900})
        self.assertEqual(
            data["thresholds"],
            {
                "cpuTemp": 85,
                "gpuTemp": 85,
                "diskTemp": 60,
                "ram": 85,
                "diskFullness": 90,
                "diskBusy": 85,
                "cpuLoad": 90,
            },
        )
        self.assertEqual(data["test_history"], [])
        self.assertEqual(data["last_restart_app"], "")
        # Dönen kopya güvenli olmalı: değiştirmek depoyu etkilememeli.
        data["thresholds"]["ram"] = 1
        data["theme"] = "slate"
        fresh = store.load()
        self.assertEqual(fresh["thresholds"]["ram"], 85)
        self.assertEqual(fresh["theme"], "blush")

    def test_default_settings_constant_unchanged(self) -> None:
        store = SettingsStore(self.dir)
        store.update({"theme": "sage", "thresholds": {"ram": 70}})
        self.assertEqual(DEFAULT_SETTINGS["theme"], "blush")
        self.assertEqual(DEFAULT_SETTINGS["thresholds"]["ram"], 85)

    def test_update_known_keys_only(self) -> None:
        store = SettingsStore(self.dir)
        result = store.update(
            {
                "theme": "sage",
                "last_light_theme": "sage",
                "notifications_enabled": False,
                "last_restart_app": "x" * 300,
                "bilinmeyen_anahtar": "yok sayılmalı",
                "thresholds": {"ram": 70, "olmayanEsik": 5},
                "test_history": [{"hack": 1}],
            }
        )
        self.assertEqual(result["theme"], "sage")
        self.assertEqual(result["last_light_theme"], "sage")
        self.assertIs(result["notifications_enabled"], False)
        self.assertEqual(len(result["last_restart_app"]), 200)
        self.assertNotIn("bilinmeyen_anahtar", result)
        self.assertEqual(result["thresholds"]["ram"], 70)
        self.assertNotIn("olmayanEsik", result["thresholds"])
        self.assertEqual(result["thresholds"]["cpuTemp"], 85)  # eksik eşik korunur
        self.assertEqual(result["test_history"], [], "patch test_history'yi değiştirmemeli")
        # Diske de yazılmalı.
        on_disk = json.loads(store.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["theme"], "sage")
        self.assertEqual(on_disk["test_history"], [])

    def test_invalid_theme_values_rejected(self) -> None:
        store = SettingsStore(self.dir)
        store.update({"theme": "neon", "last_light_theme": "slate"})
        data = store.load()
        self.assertEqual(data["theme"], "blush")
        self.assertEqual(data["last_light_theme"], "blush")
        store.update({"theme": "slate", "last_light_theme": "nude"})
        data = store.load()
        self.assertEqual(data["theme"], "slate")
        self.assertEqual(data["last_light_theme"], "nude")
        store.update({"theme": 123, "last_light_theme": None})
        data = store.load()
        self.assertEqual(data["theme"], "slate")
        self.assertEqual(data["last_light_theme"], "nude")

    def test_thresholds_clamped_and_type_checked(self) -> None:
        store = SettingsStore(self.dir)
        result = store.update(
            {
                "thresholds": {
                    "cpuTemp": 500,  # 110'a kırpılır
                    "gpuTemp": 10,  # 50'ye kırpılır
                    "diskTemp": 0,  # 30'a kırpılır
                    "ram": 200,  # 99'a kırpılır
                    "diskFullness": 1,  # 40'a kırpılır
                    "diskBusy": 999,  # 100'e kırpılır
                    "cpuLoad": "abc",  # geçersiz: korunur
                }
            }
        )
        thresholds = result["thresholds"]
        self.assertEqual(thresholds["cpuTemp"], 110)
        self.assertEqual(thresholds["gpuTemp"], 50)
        self.assertEqual(thresholds["diskTemp"], 30)
        self.assertEqual(thresholds["ram"], 99)
        self.assertEqual(thresholds["diskFullness"], 40)
        self.assertEqual(thresholds["diskBusy"], 100)
        self.assertEqual(thresholds["cpuLoad"], 90)
        self.assertNotIn(5, thresholds)

        # Aşağı sınırların altı ve bool/NaN değerleri
        result = store.update(
            {
                "thresholds": {
                    "cpuTemp": 49.9,
                    "gpuTemp": 110.1,
                    "diskTemp": True,
                    "ram": False,
                    "diskFullness": float("nan"),
                    "diskBusy": float("inf"),
                    "cpuLoad": 72.5,
                }
            }
        )
        thresholds = result["thresholds"]
        self.assertEqual(thresholds["cpuTemp"], 50)
        self.assertEqual(thresholds["gpuTemp"], 110)
        self.assertEqual(thresholds["diskTemp"], 30)
        self.assertEqual(thresholds["ram"], 99)
        self.assertEqual(thresholds["diskFullness"], 40)
        self.assertEqual(thresholds["diskBusy"], 100)
        self.assertEqual(thresholds["cpuLoad"], 72.5)
        self.assertIsInstance(thresholds["cpuLoad"], float)

    def test_window_validation_and_clamping(self) -> None:
        store = SettingsStore(self.dir)
        result = store.update({"window": {"x": None, "y": 120, "width": 100, "height": 99999}})
        self.assertEqual(result["window"], {"x": None, "y": 120, "width": 900, "height": 3500})

        result = store.update({"window": {"x": 10, "y": -5, "width": 99999, "height": 100}})
        self.assertEqual(result["window"], {"x": 10, "y": -5, "width": 5000, "height": 600})

        # Geçersiz türler yok sayılır, önceki değer korunur.
        result = store.update({"window": {"x": "12", "y": True, "width": "geniş", "height": None}})
        self.assertEqual(result["window"], {"x": 10, "y": -5, "width": 5000, "height": 600})

        # Kısmi güncelleme diğer alanları bozmaz.
        result = store.update({"window": {"width": 1280}})
        self.assertEqual(result["window"], {"x": 10, "y": -5, "width": 1280, "height": 600})

    def test_persistence_and_atomic_write_leaves_no_temp_files(self) -> None:
        store = SettingsStore(self.dir)
        store.update({"theme": "nude", "window": {"x": 40, "y": 50}, "thresholds": {"ram": 75}})
        reloaded = SettingsStore(self.dir).load()
        self.assertEqual(reloaded["theme"], "nude")
        self.assertEqual(reloaded["window"]["x"], 40)
        self.assertEqual(reloaded["thresholds"]["ram"], 75)
        leftovers = [p.name for p in self.dir.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [], "Geçici dosyalar temizlenmeli")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["settings.json", "test_history.json"])

    def test_corrupt_and_partial_json_recovery(self) -> None:
        store = SettingsStore(self.dir)
        store.path.write_text("{bu bozuk bir json!!!", encoding="utf-8")
        data = store.load()
        self.assertEqual(data["theme"], "blush")
        self.assertEqual(data["thresholds"]["ram"], 85)
        self.assertEqual(data["window"]["width"], 1440)
        # Bozuk dosyadan sonra update çalışmaya devam eder.
        result = store.update({"theme": "sage"})
        self.assertEqual(result["theme"], "sage")
        self.assertEqual(SettingsStore(self.dir).load()["theme"], "sage")

        # Eksik / kısmi JSON varsayılanlarla derin birleştirilmeli.
        partial = {
            "theme": "slate",
            "thresholds": {"ram": 80, "cpuTemp": "bozuk"},
            "window": {"width": 1200},
            "notifications_enabled": False,
            "bilinmeyen": True,
        }
        store.path.write_text(json.dumps(partial), encoding="utf-8")
        data = store.load()
        self.assertEqual(data["theme"], "slate")
        self.assertEqual(data["thresholds"]["ram"], 80)
        self.assertEqual(data["thresholds"]["cpuTemp"], 85)
        self.assertEqual(data["thresholds"]["diskTemp"], 60)
        self.assertEqual(data["window"], {"x": None, "y": None, "width": 1200, "height": 900})
        self.assertIs(data["notifications_enabled"], False)
        self.assertEqual(data["last_light_theme"], "blush")
        self.assertNotIn("bilinmeyen", data)

        # JSON dizi gibi yanlış kök türü de güvenli olmalı.
        store.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(store.load()["theme"], "blush")

    def test_history_append_trim_persist_and_reset(self) -> None:
        store = SettingsStore(self.dir)
        for index in range(12):
            history = store.append_history({"kind": "cpu", "index": index, "score": index * 10})
        self.assertEqual(len(history), 10, "Geçmiş en fazla 10 kayıt tutmalı")
        # En yeni kayıt başta olmalı (11 ve 10; 1 ve 0 düşmüş).
        self.assertEqual([h["index"] for h in history], [11, 10, 9, 8, 7, 6, 5, 4, 3, 2])
        for entry in history:
            self.assertIn("ts", entry)
            self.assertIn("id", entry)
            self.assertIsInstance(entry["id"], str)
            self.assertTrue(entry["id"])
            # ISO8601 yerel zaman damgası ayrıştırılabilmeli.
            datetime.fromisoformat(entry["ts"])
        self.assertEqual(len({h["id"] for h in history}), 10, "Kimlikler benzersiz olmalı")

        # settings.json ve test_history.json ikisine de yazılmalı.
        settings_json = json.loads(store.path.read_text(encoding="utf-8"))
        history_json = json.loads((self.dir / "test_history.json").read_text(encoding="utf-8"))
        self.assertEqual(settings_json["test_history"], history)
        self.assertEqual(history_json, history)

        # Yeni depo geçmişi diskten okumalı.
        reloaded = SettingsStore(self.dir)
        self.assertEqual(reloaded.load()["test_history"], history)

        # Geçmiş yalnızca append/reset ile değişir; patch ile ezilemez.
        reloaded.update({"test_history": []})
        self.assertEqual(len(reloaded.load()["test_history"]), 10)

        # Sıfırlama hem belleği hem dosyaları temizler.
        self.assertEqual(reloaded.reset_history(), [])
        self.assertEqual(reloaded.load()["test_history"], [])
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8"))["test_history"], [])
        self.assertEqual(json.loads((self.dir / "test_history.json").read_text(encoding="utf-8")), [])

    def test_history_entries_sanitized_from_disk(self) -> None:
        store = SettingsStore(self.dir)
        raw = {
            "test_history": [{"id": str(i), "v": i} if i % 2 == 0 else "bozuk" for i in range(20)]
        }
        store.path.write_text(json.dumps(raw), encoding="utf-8")
        history = store.load()["test_history"]
        self.assertEqual(len(history), 10)
        self.assertTrue(all(isinstance(item, dict) for item in history))
        # Sadece sözlük kayıtlar alınır: 0,2,4,...,18 -> ilk 10'u.
        self.assertEqual([h["v"] for h in history], [0, 2, 4, 6, 8, 10, 12, 14, 16, 18])

    def test_history_file_fallback_when_settings_has_no_history(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "settings.json").write_text(json.dumps({"theme": "sage"}), encoding="utf-8")
        (self.dir / "test_history.json").write_text(
            json.dumps([{"id": "a", "v": 1}, {"id": "b", "v": 2}]), encoding="utf-8"
        )
        data = SettingsStore(self.dir).load()
        self.assertEqual([h["v"] for h in data["test_history"]], [1, 2])

    def test_history_thread_safety(self) -> None:
        store = SettingsStore(self.dir)
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                for step in range(3):
                    store.append_history({"thread": index, "step": step})
            except BaseException as exc:  # pragma: no cover - test hatası olursa
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        history = store.load()["test_history"]
        self.assertEqual(len(history), 10)
        self.assertEqual(len({h["id"] for h in history}), 10)
        self.assertEqual([h["id"] for h in history], [h["id"] for h in store.load()["test_history"]])


# ===========================================================================
# 2) Advisor testleri
# ===========================================================================

REC_KEYS = {"id", "severity", "icon", "title", "description", "actionLabel", "action"}
VALID_SEVERITIES = {"high", "medium", "low", "info"}
VALID_ICONS = {"power", "sparkles", "trash", "thermometer", "hard-drive", "globe", "rocket", "clean"}


class FakeCleaner:
    """Sahte temizleyici: scan çağrılarını sayar, istenirse hata fırlatır."""

    def __init__(self, result: dict | None = None, error: BaseException | None = None) -> None:
        self.result = result if result is not None else {"categories": []}
        self.error = error
        self.calls = 0

    def scan(self, category_ids=None) -> dict:  # noqa: ANN001
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


class FakeStartup:
    """Sahte başlangıç yöneticisi."""

    def __init__(self, items: list[dict] | None = None, error: BaseException | None = None) -> None:
        self.items = items if items is not None else []
        self.error = error
        self.calls = 0

    def list_items(self):  # noqa: ANN201
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"items": self.items, "counts": {"total": len(self.items)}}


def make_scan(*categories: dict) -> dict:
    return {"categories": list(categories), "total_bytes": sum(int(c.get("bytes", 0)) for c in categories)}


def cat(category_id: str, mb: float, available: bool = True, files: int = 1) -> dict:
    return {
        "id": category_id,
        "name": category_id,
        "available": available,
        "bytes": int(mb * MIB),
        "files": files,
    }


def make_snapshot(
    cpu: float = 15.0,
    memory: float = 40.0,
    thermal: list[dict] | None = None,
    disks: list[dict] | None = None,
    disk_busy: float = 2.0,
) -> dict:
    return {
        "ts": int(time.time() * 1000),
        "cpu": {"percent": cpu, "perCore": [cpu, cpu]},
        "memory": {"percent": memory, "used": int(8 * GIB), "total": int(16 * GIB)},
        "diskIo": {"busyPercent": disk_busy},
        "disks": disks or [],
        "thermal": thermal or [],
    }


def make_group(
    name: str = "Google Chrome",
    process_name: str = "chrome.exe",
    pids: tuple[int, ...] = (100, 101),
    leader: int | None = None,
    cpu: float = 1.0,
    memory_mb: float = 300.0,
    memory_percent: float = 2.0,
    safety: str = "safe",
    last_active_minutes: float | None = 1.0,
    is_browser: bool = True,
    key: str | None = None,
    instance_count: int | None = None,
) -> dict:
    pid_list = list(pids)
    if leader is None:
        leader = pid_list[0] if pid_list else 0
    now_ms = time.time() * 1000.0
    last_active = (
        int(now_ms - last_active_minutes * 60_000.0) if last_active_minutes is not None else 0
    )
    return {
        "key": key if key is not None else f"{process_name}:{leader}",
        "name": name,
        "processName": process_name,
        "pids": pid_list,
        "leaderPid": leader,
        "cpu": cpu,
        "memoryBytes": int(memory_mb * MIB),
        "memoryPercent": memory_percent,
        "instanceCount": instance_count if instance_count is not None else len(pid_list),
        "lastActiveAt": last_active,
        "safety": safety,
        "isBrowser": is_browser,
    }


class AdvisorTestBase(unittest.TestCase):
    def assert_valid_recommendations(self, recs: list[dict]) -> None:
        self.assertIsInstance(recs, list)
        self.assertLessEqual(len(recs), MAX_RECOMMENDATIONS)
        ids = [rec.get("id") for rec in recs]
        self.assertEqual(len(ids), len(set(ids)), f"Öneri kimlikleri tekrarsız olmalı: {ids}")
        ranks: list[int] = []
        for rec in recs:
            self.assertEqual(set(rec.keys()), REC_KEYS)
            self.assertIn(rec["severity"], VALID_SEVERITIES)
            self.assertIn(rec["icon"], VALID_ICONS)
            self.assertIsInstance(rec["title"], str)
            self.assertTrue(rec["title"].strip())
            self.assertIsInstance(rec["description"], str)
            self.assertTrue(rec["description"].strip())
            self.assertIsInstance(rec["actionLabel"], str)
            self.assertTrue(rec["actionLabel"].strip())
            action = rec["action"]
            self.assertIsInstance(action, dict)
            kind = action.get("kind")
            self.assertIn(kind, {"kill", "clean", "flush_dns", "navigate"})
            if kind == "kill":
                self.assertEqual(
                    set(action.keys()),
                    {"kind", "pids", "pid", "name", "force", "label", "memoryBytes"},
                )
                self.assertIsInstance(action["pids"], list)
                self.assertTrue(action["pids"])
                self.assertTrue(all(isinstance(p, int) and p > 0 for p in action["pids"]))
                self.assertIsInstance(action["pid"], int)
                self.assertIsInstance(action["name"], str)
                self.assertTrue(action["name"])
                self.assertIs(action["force"], False)
                self.assertIsInstance(action["label"], str)
                self.assertTrue(action["label"])
                self.assertIsInstance(action["memoryBytes"], int)
            elif kind == "clean":
                self.assertEqual(set(action.keys()), {"kind", "categoryIds", "label", "bytes"})
                self.assertIsInstance(action["categoryIds"], list)
                self.assertTrue(action["categoryIds"])
                self.assertIsInstance(action["label"], str)
                self.assertTrue(action["label"])
                self.assertIsInstance(action["bytes"], int)
                self.assertGreater(action["bytes"], 0)
            elif kind == "navigate":
                self.assertEqual(set(action.keys()), {"kind", "page"})
                self.assertIn(action["page"], {"startup", "cleaner", "performance"})
            ranks.append(SEVERITY_ORDER[rec["severity"]])
        self.assertEqual(ranks, sorted(ranks), f"Önem sırası bozuk: {ranks}")

    @staticmethod
    def kill_recs(recs: list[dict]) -> list[dict]:
        return [rec for rec in recs if rec["action"].get("kind") == "kill"]

    @staticmethod
    def by_id(recs: list[dict], prefix: str) -> list[dict]:
        return [rec for rec in recs if rec["id"].startswith(prefix)]


class AdvisorIdleAndRamTests(AdvisorTestBase):
    def test_idle_heavy_app_recommendation(self) -> None:
        cleaner = FakeCleaner()
        engine = RecommendationEngine(cleaner)
        group = make_group(
            name="Google Chrome",
            process_name="chrome.exe",
            pids=(100, 101),
            leader=100,
            cpu=2.0,
            memory_mb=1.4 * 1024,
            last_active_minutes=28.0,
        )
        recs = engine.build(make_snapshot(), [group])
        self.assert_valid_recommendations(recs)
        idle = self.by_id(recs, "idle-")
        self.assertEqual(len(idle), 1)
        rec = idle[0]
        self.assertEqual(rec["title"], "Google Chrome 28 dk'dır aktif değil ve 1,4 GB RAM tüketiyor")
        self.assertEqual(rec["severity"], "high")
        self.assertEqual(rec["icon"], "power")
        self.assertEqual(rec["actionLabel"], "Görevi Sonlandır")
        self.assertIn("kaydedilmemiş veriler kaybolabilir", rec["description"].lower())
        action = rec["action"]
        self.assertEqual(action["kind"], "kill")
        self.assertEqual(action["pids"], [100, 101])
        self.assertEqual(action["pid"], 100)
        self.assertEqual(action["name"], "chrome.exe")
        self.assertIs(action["force"], False)
        self.assertEqual(action["label"], "Google Chrome")
        self.assertEqual(action["memoryBytes"], int(1.4 * 1024 * MIB))
        # Tek ana öneri olduğu için DNS yedek önerisi sonda eklenmeli.
        self.assertEqual(recs[-1]["id"], "dns-flush")
        self.assertEqual(recs[-1]["action"], {"kind": "flush_dns"})
        self.assertEqual(cleaner.calls, 1)

    def test_idle_long_duration_format(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        group = make_group(name="Teams", process_name="ms-teams.exe", pids=(500,), memory_mb=700, last_active_minutes=120)
        recs = engine.build(make_snapshot(), [group], scan={"categories": []})
        idle = self.by_id(recs, "idle-")
        self.assertEqual(len(idle), 1)
        self.assertEqual(idle[0]["title"], "Teams 2 sa'dır aktif değil ve 700 MB RAM tüketiyor")
        self.assertEqual(idle[0]["severity"], "medium")
        self.assert_valid_recommendations(recs)

    def test_recent_or_small_groups_not_recommended_as_idle(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        groups = [
            make_group(name="Yeni Uygulama", process_name="new.exe", pids=(110,), memory_mb=1500, last_active_minutes=2),
            make_group(name="Küçük Uygulama", process_name="small.exe", pids=(120,), memory_mb=100, last_active_minutes=90),
            make_group(name="Sınır Altı", process_name="edge.exe", pids=(130,), memory_mb=249, last_active_minutes=30),
        ]
        recs = engine.build(make_snapshot(), groups, scan={"categories": []})
        self.assertEqual(self.kill_recs(recs), [])
        self.assertEqual([r["id"] for r in recs], ["dns-flush"])

    def test_ram_pressure_recommends_heaviest_active_group(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        group = make_group(
            name="Adobe Premiere",
            process_name="Adobe Premiere Pro.exe",
            pids=(200, 201),
            leader=200,
            cpu=5.0,
            memory_mb=2048,
            last_active_minutes=1.0,
        )
        # 87 >= 85 (ram eşiği) -> high
        recs = engine.build(make_snapshot(memory=87.0), [group], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        ram = self.by_id(recs, "ram-")
        self.assertEqual(len(ram), 1)
        self.assertEqual(ram[0]["title"], "RAM %87 seviyesinde — en ağır uygulamayı kapat")
        self.assertEqual(ram[0]["severity"], "high")
        self.assertEqual(ram[0]["action"]["kind"], "kill")
        self.assertEqual(ram[0]["action"]["pids"], [200, 201])
        self.assertEqual(ram[0]["action"]["pid"], 200)
        self.assertEqual(ram[0]["action"]["memoryBytes"], 2048 * MIB)
        self.assertEqual(ram[0]["actionLabel"], "Görevi Sonlandır")
        # Boşta olmasa bile en ağır uygulama için öneri üretilmeli.
        self.assertEqual(self.by_id(recs, "idle-"), [])

        # Tam eşik - 5 (80) -> medium; altı (79) -> öneri yok.
        recs80 = engine.build(make_snapshot(memory=80.0), [group], scan={"categories": []})
        ram80 = self.by_id(recs80, "ram-")
        self.assertEqual(len(ram80), 1)
        self.assertEqual(ram80[0]["severity"], "medium")
        recs79 = engine.build(make_snapshot(memory=79.0), [group], scan={"categories": []})
        self.assertEqual(self.by_id(recs79, "ram-"), [])

    def test_idle_and_ram_do_not_repeat_same_group(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        chrome = make_group(
            name="Google Chrome", process_name="chrome.exe", pids=(100, 101), leader=100,
            memory_mb=1.4 * 1024, last_active_minutes=28.0,
        )
        discord = make_group(
            name="Discord", process_name="Discord.exe", pids=(200,), leader=200,
            memory_mb=700, last_active_minutes=2.0, is_browser=False,
        )
        recs = engine.build(make_snapshot(memory=88.0), [discord, chrome], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        kills = self.kill_recs(recs)
        all_pids = [pid for rec in kills for pid in rec["action"]["pids"]]
        self.assertEqual(len(all_pids), len(set(all_pids)), "Aynı pid birden fazla öneride olmamalı")
        self.assertEqual(len(self.by_id(recs, "idle-")), 1)
        self.assertEqual(self.by_id(recs, "idle-")[0]["action"]["pids"], [100, 101])
        ram = self.by_id(recs, "ram-")
        self.assertEqual(len(ram), 1)
        # En ağır grup zaten önerildiği için RAM önerisi sıradaki en ağır gruba gitmeli.
        self.assertEqual(ram[0]["action"]["pids"], [200])
        self.assertEqual(ram[0]["action"]["label"], "Discord")


class AdvisorCpuThermalTests(AdvisorTestBase):
    def test_high_cpu_recommendation_uses_highest_safe_group(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        encoder = make_group(
            name="Video Encoder", process_name="encoder.exe", pids=(300, 301), leader=300,
            cpu=45.4, memory_mb=300, last_active_minutes=1.0, is_browser=False,
        )
        protected = make_group(
            name="System", process_name="System", pids=(4,), cpu=80.0, memory_mb=500,
            safety="protected", last_active_minutes=1.0, is_browser=False,
        )
        caution = make_group(
            name="Setup", process_name="setup.exe", pids=(350,), cpu=70.0, memory_mb=500,
            safety="caution", last_active_minutes=1.0, is_browser=False,
        )
        # cpu 92 >= max(60, 90-15=75); 92 >= cpuLoad(90) -> high
        recs = engine.build(make_snapshot(cpu=92.0), [protected, caution, encoder], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        cpu_recs = self.by_id(recs, "cpu-")
        self.assertEqual(len(cpu_recs), 1)
        rec = cpu_recs[0]
        self.assertEqual(rec["title"], "Video Encoder CPU'yu %45 kullanıyor")
        self.assertEqual(rec["severity"], "high")
        self.assertEqual(rec["action"]["kind"], "kill")
        self.assertEqual(rec["action"]["pids"], [300, 301])
        self.assertEqual(rec["action"]["pid"], 300)
        self.assertEqual(rec["actionLabel"], "Görevi Sonlandır")
        # Korumalı / dikkat gruplar asla önerilmemeli.
        for item in self.kill_recs(recs):
            self.assertNotIn(4, item["action"]["pids"])
            self.assertNotIn(350, item["action"]["pids"])

    def test_cpu_threshold_boundary_and_medium_severity(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        heavy = make_group(name="Derleyici", process_name="cc.exe", pids=(400,), cpu=50.0, is_browser=False)
        below = engine.build(make_snapshot(cpu=74.0), [heavy], scan={"categories": []})
        self.assertEqual(self.by_id(below, "cpu-"), [])
        at = engine.build(make_snapshot(cpu=75.0), [heavy], scan={"categories": []})
        cpu_recs = self.by_id(at, "cpu-")
        self.assertEqual(len(cpu_recs), 1)
        self.assertEqual(cpu_recs[0]["severity"], "medium")
        self.assertEqual(cpu_recs[0]["title"], "Derleyici CPU'yu %50 kullanıyor")

    def test_cpu_no_recommendation_below_group_cpu_10(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        light = make_group(name="Hafif", process_name="light.exe", pids=(410,), cpu=9.9, is_browser=False)
        recs = engine.build(make_snapshot(cpu=99.0), [light], scan={"categories": []})
        self.assertEqual(self.by_id(recs, "cpu-"), [])

    def test_thermal_exceeded_kills_highest_cpu_safe_group(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        worker = make_group(name="Video Encoder", process_name="encoder.exe", pids=(300,), cpu=35.0, is_browser=False)
        protected = make_group(
            name="System", process_name="System", pids=(4,), cpu=90.0, safety="protected", is_browser=False
        )
        thermal = [{"label": "CPU Package", "value": 92.0, "source": "test"}]
        recs = engine.build(make_snapshot(cpu=20.0, thermal=thermal), [protected, worker], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        th = self.by_id(recs, "thermal-")
        self.assertEqual(len(th), 1)
        rec = th[0]
        self.assertEqual(rec["severity"], "high")
        self.assertEqual(rec["icon"], "thermometer")
        self.assertEqual(rec["title"], "CPU Package: 92 °C (eşik 85 °C)")
        self.assertIn("eşiğini aştı", rec["description"])
        self.assertEqual(rec["action"]["kind"], "kill")
        self.assertEqual(rec["action"]["pids"], [300])
        self.assertNotIn(4, rec["action"]["pids"])

    def test_thermal_without_safe_group_navigates_to_performance(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        # GPU eşiği 85: 88 > 85 -> high; güvenli grup yok.
        gpu_recs = engine.build(
            make_snapshot(thermal=[{"label": "GPU Core", "value": 88.0, "source": "test"}]),
            [make_group(name="System", process_name="System", pids=(4,), cpu=95.0, safety="protected", is_browser=False)],
            scan={"categories": []},
        )
        self.assert_valid_recommendations(gpu_recs)
        gpu = self.by_id(gpu_recs, "thermal-")
        self.assertEqual(len(gpu), 1)
        self.assertEqual(gpu[0]["severity"], "high")
        self.assertEqual(gpu[0]["title"], "GPU Core: 88 °C (eşik 85 °C)")
        self.assertEqual(gpu[0]["action"], {"kind": "navigate", "page": "performance"})
        self.assertEqual(self.kill_recs(gpu_recs), [])

        # Disk eşiği 60: 65 > 60 -> high; etiket "Disk" içeriyor.
        disk_recs = engine.build(
            make_snapshot(thermal=[{"label": "Samsung SSD (Disk)", "value": 65.0, "source": "test"}]),
            [],
            scan={"categories": []},
        )
        disk = self.by_id(disk_recs, "thermal-")
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0]["title"], "Samsung SSD (Disk): 65 °C (eşik 60 °C)")
        self.assertEqual(disk[0]["action"], {"kind": "navigate", "page": "performance"})

    def test_thermal_unknown_label_falls_back_to_cpu_threshold(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        under = engine.build(
            make_snapshot(thermal=[{"label": "ACPI Zone", "value": 80.0, "source": "test"}]),
            [],
            scan={"categories": []},
        )
        self.assertEqual(self.by_id(under, "thermal-"), [])
        over = engine.build(
            make_snapshot(thermal=[{"label": "ACPI Zone", "value": 86.0, "source": "test"}]),
            [],
            scan={"categories": []},
        )
        recs = self.by_id(over, "thermal-")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["title"], "ACPI Zone: 86 °C (eşik 85 °C)")

    def test_thermal_only_reports_hottest_sensor(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        thermal = [
            {"label": "CPU Package", "value": 60.0, "source": "test"},
            {"label": "GPU Core", "value": 87.0, "source": "test"},
            {"label": "Samsung (Disk)", "value": 55.0, "source": "test"},
        ]
        recs = engine.build(make_snapshot(thermal=thermal), [], scan={"categories": []})
        th = self.by_id(recs, "thermal-")
        self.assertEqual(len(th), 1)
        self.assertIn("GPU Core", th[0]["title"])
        self.assertIn("eşik 85 °C", th[0]["title"])


class AdvisorCleanupDiskTests(AdvisorTestBase):
    def test_cache_cleanup_and_recycle_bin_are_separate(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        scan = make_scan(
            cat("user_temp", 600),
            cat("browser_cache", 500),
            cat("prefetch", 300),
            cat("windows_logs", 100),
            cat("thumbnail_cache", 900, available=False),
            cat("app_caches", 0),
            cat("recycle_bin", 1200),
            cat("system32", 5000),  # güvenli listede değil: asla önerilmez
        )
        recs = engine.build(make_snapshot(), [], scan=scan)
        self.assert_valid_recommendations(recs)

        cache = self.by_id(recs, "cache-cleanup")
        self.assertEqual(len(cache), 1)
        rec = cache[0]
        expected_total = int((600 + 500 + 300 + 100) * MIB)
        self.assertEqual(rec["title"], "Geçici ve önbellek dosyaları 1,5 GB yer kaplıyor")
        self.assertEqual(rec["severity"], "medium")
        self.assertEqual(rec["icon"], "sparkles")
        self.assertEqual(rec["actionLabel"], "Önbelleği Temizle")
        action = rec["action"]
        self.assertEqual(action["kind"], "clean")
        # SAFE_CLEAN_IDS sırası: user_temp, windows_temp, prefetch, browser_cache, ...
        self.assertEqual(action["categoryIds"], ["user_temp", "prefetch", "browser_cache", "windows_logs"])
        self.assertEqual(action["label"], "Önbellek ve geçici dosyalar")
        self.assertEqual(action["bytes"], expected_total)
        self.assertNotIn("recycle_bin", action["categoryIds"])
        self.assertNotIn("system32", action["categoryIds"])
        self.assertNotIn("thumbnail_cache", action["categoryIds"])
        self.assertNotIn("app_caches", action["categoryIds"])

        recycle = self.by_id(recs, "recycle-bin")
        self.assertEqual(len(recycle), 1)
        self.assertEqual(recycle[0]["title"], "Geri Dönüşüm Kutusu 1,2 GB yer kaplıyor")
        self.assertEqual(recycle[0]["severity"], "medium")
        self.assertEqual(recycle[0]["icon"], "trash")
        self.assertEqual(recycle[0]["action"]["kind"], "clean")
        self.assertEqual(recycle[0]["action"]["categoryIds"], ["recycle_bin"])
        self.assertEqual(recycle[0]["action"]["bytes"], 1200 * MIB)
        self.assertEqual(recycle[0]["action"]["label"], "Geri Dönüşüm Kutusu")
        self.assertIn("geri alınamaz", recycle[0]["description"].lower())
        # Önbellek (medium) geri dönüşümden (medium) önce; ikisi de tekrar yok.
        ids = [r["id"] for r in recs]
        self.assertLess(ids.index("cache-cleanup"), ids.index("recycle-bin"))

    def test_cache_thresholds_and_negative_cases(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        # 249 MB < 250 MB -> öneri yok; 250 MB -> öneri var (low).
        recs = engine.build(make_snapshot(), [], scan=make_scan(cat("user_temp", 249), cat("browser_cache", 0)))
        self.assertEqual(self.by_id(recs, "cache-cleanup"), [])
        self.assertEqual(self.by_id(recs, "recycle-bin"), [])
        exact = engine.build(make_snapshot(), [], scan=make_scan(cat("user_temp", 250)))
        cache = self.by_id(exact, "cache-cleanup")
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache[0]["title"], "Geçici ve önbellek dosyaları 250 MB yer kaplıyor")
        self.assertEqual(cache[0]["severity"], "low")
        self.assertEqual(cache[0]["action"]["categoryIds"], ["user_temp"])
        # Geri dönüşüm kutusu 100 MB sınırı ve available=False.
        recy = engine.build(make_snapshot(), [], scan=make_scan(cat("recycle_bin", 100)))
        self.assertEqual(len(self.by_id(recy, "recycle-bin")), 1)
        self.assertEqual(self.by_id(recy, "recycle-bin")[0]["severity"], "low")
        unavailable = engine.build(
            make_snapshot(), [], scan=make_scan(cat("recycle_bin", 5000, available=False))
        )
        self.assertEqual(self.by_id(unavailable, "recycle-bin"), [])
        self.assertEqual(self.by_id(unavailable, "cache-cleanup"), [])

    def test_disk_fullness_with_cleanable_bytes_offers_clean_action(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        disks = [{"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 40 * GIB, "percent": 92.0}]
        scan = make_scan(cat("user_temp", 300))
        recs = engine.build(make_snapshot(disks=disks), [], scan=scan)
        self.assert_valid_recommendations(recs)
        disk = self.by_id(recs, "disk-")
        self.assertEqual(len(disk), 1)
        rec = disk[0]
        self.assertEqual(rec["id"], "disk-c")
        self.assertEqual(rec["title"], "C: diski %92 dolu (40 GB boş)")
        self.assertEqual(rec["severity"], "high")
        self.assertEqual(rec["icon"], "hard-drive")
        self.assertEqual(rec["action"]["kind"], "clean")
        self.assertEqual(rec["action"]["categoryIds"], ["user_temp"])
        self.assertEqual(rec["action"]["bytes"], 300 * MIB)
        self.assertEqual(rec["actionLabel"], "Yer Aç")

    def test_disk_fullness_without_cleanable_bytes_navigates_to_cleaner(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        disks = [{"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 12 * GIB, "percent": 92.0}]
        # Sadece geri dönüşüm kutusu var: disk önerisi clean aksiyonu kullanmamalı.
        scan = make_scan(cat("recycle_bin", 500))
        recs = engine.build(make_snapshot(disks=disks), [], scan=scan)
        disk = self.by_id(recs, "disk-")
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0]["title"], "C: diski %92 dolu (12 GB boş)")
        self.assertEqual(disk[0]["action"], {"kind": "navigate", "page": "cleaner"})
        self.assertIn("Temizleyici", disk[0]["actionLabel"])
        self.assertEqual(disk[0]["severity"], "high")

    def test_disk_low_free_space_and_healthy_disk(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        # Düşük boş alan (<10GB) düşük doluluk yüzdesinde bile öneri üretir.
        low_free_low_percent = [{"device": "D:", "label": "Veri", "total": 400 * GIB, "free": 8 * GIB, "percent": 2.0}]
        recs = engine.build(make_snapshot(disks=low_free_low_percent), [], scan={"categories": []})
        disk = self.by_id(recs, "disk-")
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0]["title"], "D: diski %2 dolu (8 GB boş)")
        self.assertEqual(disk[0]["severity"], "medium")
        self.assertEqual(disk[0]["action"], {"kind": "navigate", "page": "cleaner"})

        healthy = [{"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 200 * GIB, "percent": 60.0}]
        recs_ok = engine.build(make_snapshot(disks=healthy), [], scan={"categories": []})
        self.assertEqual(self.by_id(recs_ok, "disk-"), [])

    def test_disk_picks_worst_disk(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        disks = [
            {"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 40 * GIB, "percent": 92.0},
            {"device": "E:", "label": "Arşiv", "total": 1000 * GIB, "free": 30 * GIB, "percent": 97.0},
        ]
        recs = engine.build(make_snapshot(disks=disks), [], scan={"categories": []})
        disk = self.by_id(recs, "disk-")
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0]["id"], "disk-e")
        self.assertEqual(disk[0]["title"], "E: diski %97 dolu (30 GB boş)")


class AdvisorStartupAndLimitsTests(AdvisorTestBase):
    @staticmethod
    def startup_items(high_enabled: int, high_disabled: int = 0, medium_enabled: int = 0) -> list[dict]:
        items: list[dict] = []
        for index in range(high_enabled):
            items.append({"name": f"High{index}", "enabled": True, "impact": "high"})
        for index in range(high_disabled):
            items.append({"name": f"HighOff{index}", "enabled": False, "impact": "high"})
        for index in range(medium_enabled):
            items.append({"name": f"Med{index}", "enabled": True, "impact": "medium"})
        return items

    def test_startup_high_impact_recommendation(self) -> None:
        startup = FakeStartup(self.startup_items(5, high_disabled=2, medium_enabled=3))
        engine = RecommendationEngine(FakeCleaner(), startup_manager=startup)
        recs = engine.build(make_snapshot(), [], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        rec = self.by_id(recs, "startup-")
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["title"], "Başlangıçta 5 yüksek etkili uygulama otomatik açılıyor")
        self.assertEqual(rec[0]["action"], {"kind": "navigate", "page": "startup"})
        self.assertEqual(rec[0]["icon"], "rocket")
        self.assertEqual(startup.calls, 1)

    def test_startup_below_threshold_and_errors(self) -> None:
        # 3 yüksek etkili etkin -> öneri yok
        engine = RecommendationEngine(FakeCleaner(), startup_manager=FakeStartup(self.startup_items(3, medium_enabled=6)))
        recs = engine.build(make_snapshot(), [], scan={"categories": []})
        self.assertEqual(self.by_id(recs, "startup-"), [])
        # list_items hata fırlatsa bile build çalışır
        failing = RecommendationEngine(FakeCleaner(), startup_manager=FakeStartup(error=RuntimeError("reg hata")))
        recs_fail = failing.build(make_snapshot(), [], scan={"categories": []})
        self.assertEqual([r["id"] for r in recs_fail], ["dns-flush"])
        # startup_manager yoksa öneri yok
        none_engine = RecommendationEngine(FakeCleaner())
        self.assertEqual(self.by_id(none_engine.build(make_snapshot(), [], scan={"categories": []}), "startup-"), [])

    def test_protected_caution_and_pidsiz_groups_never_recommended(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        groups = [
            make_group(
                name="System", process_name="System", pids=(4,), cpu=90.0, memory_mb=4096,
                safety="protected", last_active_minutes=180.0, is_browser=False,
            ),
            make_group(
                name="Setup", process_name="setup.exe", pids=(500,), cpu=80.0, memory_mb=2048,
                safety="caution", last_active_minutes=60.0, is_browser=False,
            ),
            make_group(
                name="Pidsiz", process_name="pidsiz.exe", pids=(), leader=0, cpu=75.0, memory_mb=3072,
                safety="safe", last_active_minutes=60.0, is_browser=False, key="pidsiz:0",
            ),
        ]
        snapshot = make_snapshot(
            cpu=99.0,
            memory=96.0,
            thermal=[{"label": "CPU Package", "value": 99.0, "source": "test"}],
            disks=[{"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 5 * GIB, "percent": 97.0}],
        )
        scan = make_scan(cat("user_temp", 2000), cat("recycle_bin", 2000))
        recs = engine.build(snapshot, groups, scan=scan)
        self.assert_valid_recommendations(recs)
        self.assertEqual(self.kill_recs(recs), [], "Korumalı/dikkat/pidsiz gruplar için kill önerilmemeli")
        # Termal öneri kill yerine performans sekmesine yönlendirmeli.
        thermal = self.by_id(recs, "thermal-")
        self.assertEqual(len(thermal), 1)
        self.assertEqual(thermal[0]["action"], {"kind": "navigate", "page": "performance"})
        # Korunan grupların adları/pid'leri hiçbir öneride geçmemeli.
        serialized = json.dumps(recs, ensure_ascii=False)
        for forbidden in ("System", "pidsiz.exe", '"pid": 4', '"pid": 500', "[4]", "[500]"):
            self.assertNotIn(forbidden, serialized)

    def test_exactly_five_primary_recommendations_exclude_dns(self) -> None:
        startup = FakeStartup(self.startup_items(5))
        engine = RecommendationEngine(FakeCleaner(), startup_manager=startup)
        groups = [
            make_group(name="Google Chrome", process_name="chrome.exe", pids=(100, 101), leader=100,
                       cpu=1.0, memory_mb=1.5 * 1024, last_active_minutes=28.0),
            make_group(name="Discord", process_name="Discord.exe", pids=(200,), cpu=4.0,
                       memory_mb=1.2 * 1024, last_active_minutes=2.0, is_browser=False),
            make_group(name="Video Encoder", process_name="encoder.exe", pids=(300,), cpu=65.0,
                       memory_mb=400, last_active_minutes=1.0, is_browser=False),
            make_group(name="Render Worker", process_name="render.exe", pids=(400,), cpu=30.0,
                       memory_mb=300, last_active_minutes=1.0, is_browser=False),
            make_group(name="System", process_name="System", pids=(4,), cpu=90.0, memory_mb=4096,
                       safety="protected", last_active_minutes=180.0, is_browser=False),
        ]
        snapshot = make_snapshot(
            cpu=95.0,
            memory=90.0,
            thermal=[{"label": "CPU Package", "value": 95.0, "source": "test"}],
            disks=[{"device": "C:", "label": "Sistem", "total": 500 * GIB, "free": 20 * GIB, "percent": 94.0}],
        )
        scan = make_scan(cat("user_temp", 1500), cat("browser_cache", 1500), cat("recycle_bin", 1500))
        recs = engine.build(snapshot, groups, scan=scan)
        self.assert_valid_recommendations(recs)
        self.assertEqual(len(recs), 5, "En fazla 5 öneri dönmeli")
        self.assertNotIn("dns-flush", [r["id"] for r in recs], "Liste doluyken DNS önerisi eklenmemeli")
        self.assertEqual(len(self.kill_recs(recs)), 4)
        # Her öneri farklı bir gruba ait olmalı.
        kill_pid_sets = [tuple(rec["action"]["pids"]) for rec in self.kill_recs(recs)]
        self.assertEqual(len(kill_pid_sets), len(set(kill_pid_sets)))
        self.assertEqual({r["severity"] for r in recs}, {"high"})
        # Beklenen yüksek önemli başlıklar listede olmalı.
        titles = " | ".join(r["title"] for r in recs)
        self.assertIn("CPU Package: 95 °C (eşik 85 °C)", titles)
        self.assertIn("Google Chrome 28 dk'dır aktif değil", titles)
        self.assertIn("RAM %90 seviyesinde", titles)
        self.assertIn("Render Worker CPU'yu %30 kullanıyor", titles)
        self.assertIn("C: diski %94 dolu (20 GB boş)", titles)
        # Sıralama: termal, boşta, RAM, CPU, disk (aynı önemde üretim sırası korunur).
        prefixes = [rec["id"].split("-")[0] for rec in recs]
        self.assertEqual(prefixes, ["thermal", "idle", "ram", "cpu", "disk"])
        for rec in self.kill_recs(recs):
            self.assertNotIn(4, rec["action"]["pids"])

    def test_fewer_than_five_recommendations_appends_dns_last(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        scan = make_scan(cat("user_temp", 1500), cat("recycle_bin", 500))
        recs = engine.build(make_snapshot(), [], scan=scan)
        self.assert_valid_recommendations(recs)
        self.assertEqual([r["id"] for r in recs], ["cache-cleanup", "recycle-bin", "dns-flush"])
        self.assertEqual([r["severity"] for r in recs], ["medium", "low", "low"])
        self.assertEqual(recs[-1]["title"], "DNS önbelleğini yenile")
        self.assertEqual(recs[-1]["action"], {"kind": "flush_dns"})
        self.assertEqual(recs[-1]["icon"], "globe")
        # 4 ana öneri + DNS = 5
        startup = FakeStartup(self.startup_items(4))
        engine2 = RecommendationEngine(FakeCleaner(), startup_manager=startup)
        scan2 = make_scan(cat("user_temp", 1500), cat("recycle_bin", 1500))
        recs2 = engine2.build(
            make_snapshot(disks=[{"device": "C:", "total": 500 * GIB, "free": 20 * GIB, "percent": 94.0}]),
            [],
            scan=scan2,
        )
        self.assert_valid_recommendations(recs2)
        self.assertEqual(len(recs2), 5)
        self.assertEqual(recs2[-1]["id"], "dns-flush")
        self.assertEqual(len([r for r in recs2 if r["id"] == "dns-flush"]), 1)

    def test_no_issues_returns_only_dns_fallback(self) -> None:
        engine = RecommendationEngine(FakeCleaner())
        recs = engine.build(make_snapshot(), [], scan={"categories": []})
        self.assert_valid_recommendations(recs)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["id"], "dns-flush")
        self.assertEqual(recs[0]["severity"], "low")

    def test_scan_cache_ttl_force_and_explicit_scan(self) -> None:
        cleaner = FakeCleaner({"categories": [cat("user_temp", 300)]})
        engine = RecommendationEngine(cleaner, cache_ttl=10.0)
        snap = make_snapshot()
        first = engine.build(snap, [])
        second = engine.build(snap, [])
        self.assertEqual(cleaner.calls, 1, "TTL içinde cleaner.scan tekrar çağrılmamalı")
        self.assertEqual([r["id"] for r in first], [r["id"] for r in second])
        self.assertEqual(cleaner.calls, 1)
        engine.build(snap, [], force=True)
        self.assertEqual(cleaner.calls, 2, "force=True taramayı yenilemeli")
        # Açık scan verilirse temizleyici çağrılmaz ve önbellek bozulmaz.
        explicit = engine.build(snap, [], scan={"categories": []})
        self.assertEqual(cleaner.calls, 2)
        self.assertEqual([r["id"] for r in explicit], ["dns-flush"])
        cached_again = engine.build(snap, [])
        self.assertEqual(cleaner.calls, 2)
        self.assertIn("cache-cleanup", [r["id"] for r in cached_again])

        # invalidate() önbelleği temizler (uygulama temizlik sonrası çağırır).
        engine.invalidate()
        engine.build(snap, [])
        self.assertEqual(cleaner.calls, 3)

        # TTL dolunca yeniden taranır.
        slow_cleaner = FakeCleaner({"categories": []})
        short_engine = RecommendationEngine(slow_cleaner, cache_ttl=0.05)
        short_engine.build(snap, [])
        time.sleep(0.09)
        short_engine.build(snap, [])
        self.assertEqual(slow_cleaner.calls, 2)

    def test_scan_errors_and_missing_cleaner_do_not_crash(self) -> None:
        engine = RecommendationEngine(FakeCleaner(error=RuntimeError("tarama hatası")))
        snap = make_snapshot(
            disks=[{"device": "C:", "total": 500 * GIB, "free": 5 * GIB, "percent": 97.0}]
        )
        recs = engine.build(snap, [])
        self.assert_valid_recommendations(recs)
        disk = self.by_id(recs, "disk-")
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0]["action"], {"kind": "navigate", "page": "cleaner"})
        self.assertEqual(self.by_id(recs, "cache-cleanup"), [])
        self.assertEqual(recs[-1]["id"], "dns-flush")

        # cleaner None veya bozuk girdiler de çökertmez.
        no_cleaner = RecommendationEngine(None)
        recs2 = no_cleaner.build({}, [])  # type: ignore[arg-type]
        self.assertEqual([r["id"] for r in recs2], ["dns-flush"])
        recs3 = no_cleaner.build({"cpu": None, "memory": "x", "thermal": "y", "disks": {}}, [None, "bozuk", 5], scan={"categories": "bozuk"})  # type: ignore[list-item]
        self.assertEqual([r["id"] for r in recs3], ["dns-flush"])

    def test_thresholds_read_from_settings_store(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-advisor-") as tmp:
            store = SettingsStore(Path(tmp))
            store.update(
                {
                    "thresholds": {
                        "ram": 70,
                        "cpuLoad": 60,
                        "cpuTemp": 65,
                        "gpuTemp": 70,
                        "diskTemp": 50,
                        "diskFullness": 60,
                    }
                }
            )
            engine = RecommendationEngine(FakeCleaner(), settings_store=store)
            heavy = make_group(name="Ağır", process_name="heavy.exe", pids=(600,), memory_mb=1000,
                               last_active_minutes=1.0, is_browser=False)
            worker = make_group(name="İşçi", process_name="worker.exe", pids=(610,), cpu=20.0,
                                memory_mb=200, last_active_minutes=1.0, is_browser=False)

            # RAM eşiği 70 -> 65 ve üzeri tetikler; 66 >= 65, 66 < 70 -> medium.
            recs = engine.build(make_snapshot(memory=66.0), [heavy], scan={"categories": []})
            ram = self.by_id(recs, "ram-")
            self.assertEqual(len(ram), 1)
            self.assertEqual(ram[0]["severity"], "medium")
            self.assertEqual(ram[0]["title"], "RAM %66 seviyesinde — en ağır uygulamayı kapat")

            # CPU tetiklemesi max(60, cpuLoad - 15) = max(60, 45) = 60; 59 -> öneri yok, 60 -> var.
            no_cpu = engine.build(make_snapshot(cpu=59.0), [worker], scan={"categories": []})
            self.assertEqual(self.by_id(no_cpu, "cpu-"), [])
            cpu = engine.build(make_snapshot(cpu=60.0), [worker], scan={"categories": []})
            cpu_recs = self.by_id(cpu, "cpu-")
            self.assertEqual(len(cpu_recs), 1)
            self.assertEqual(cpu_recs[0]["severity"], "high")  # 60 >= cpuLoad(60)

            # Termal eşikler ayardan: CPU 65, GPU 70, Disk 50.
            th_cpu = engine.build(
                make_snapshot(thermal=[{"label": "CPU", "value": 66.0, "source": "t"}]),
                [], scan={"categories": []},
            )
            self.assertIn("eşik 65 °C", self.by_id(th_cpu, "thermal-")[0]["title"])
            th_gpu_under = engine.build(
                make_snapshot(thermal=[{"label": "GPU", "value": 68.0, "source": "t"}]),
                [], scan={"categories": []},
            )
            self.assertEqual(self.by_id(th_gpu_under, "thermal-"), [])
            th_disk = engine.build(
                make_snapshot(thermal=[{"label": "Disk 0", "value": 51.0, "source": "t"}]),
                [], scan={"categories": []},
            )
            self.assertIn("eşik 50 °C", self.by_id(th_disk, "thermal-")[0]["title"])

            # Disk doluluk eşiği 60: %61 dolu disk öneri üretir.
            disks = [{"device": "C:", "total": 500 * GIB, "free": 195 * GIB, "percent": 61.0}]
            disk_recs = engine.build(make_snapshot(disks=disks), [], scan={"categories": []})
            self.assertEqual(len(self.by_id(disk_recs, "disk-")), 1)

    def test_format_helpers(self) -> None:
        self.assertEqual(_format_bytes(0), "0 B")
        self.assertEqual(_format_bytes(512), "512 B")
        self.assertEqual(_format_bytes(420 * MIB), "420 MB")
        self.assertEqual(_format_bytes(1500 * MIB), "1,5 GB")
        self.assertEqual(_format_bytes(int(1.4 * GIB)), "1,4 GB")
        self.assertEqual(_format_bytes(12 * GIB), "12 GB")
        self.assertEqual(_format_bytes(-50), "0 B")
        self.assertEqual(_format_bytes("bozuk"), "0 B")
        self.assertEqual(_format_duration(28 * 60 * 1000), "28 dk")
        self.assertEqual(_format_duration(120 * 60 * 1000), "2 sa")
        self.assertEqual(_format_duration(125 * 60 * 1000), "2 sa 5 dk")
        self.assertEqual(_format_duration(-5), "0 dk")


# ===========================================================================
# 3) Maintenance testleri
# ===========================================================================


class MaintenanceTests(unittest.TestCase):
    EXPECTED_ORDER = ["chrome", "edge", "brave", "firefox", "opera", "opera_gx", "vivaldi", "yandex"]
    EXPECTED_NAMES = {
        "chrome": "Google Chrome",
        "edge": "Microsoft Edge",
        "brave": "Brave",
        "firefox": "Mozilla Firefox",
        "opera": "Opera",
        "opera_gx": "Opera GX",
        "vivaldi": "Vivaldi",
        "yandex": "Yandex",
    }

    def test_browser_cache_breakdown_contract(self) -> None:
        items = browser_cache_breakdown()
        self.assertIsInstance(items, list)
        ids = [item["id"] for item in items]
        self.assertEqual(len(ids), len(set(ids)), "Tarayıcı kimlikleri tekrarsız olmalı")
        for item in items:
            self.assertEqual(
                set(item.keys()),
                {"id", "name", "cacheBytes", "codeCacheBytes", "totalBytes", "profiles", "path"},
            )
            self.assertIn(item["id"], self.EXPECTED_ORDER)
            self.assertEqual(item["name"], self.EXPECTED_NAMES[item["id"]])
            for key in ("cacheBytes", "codeCacheBytes", "totalBytes", "profiles"):
                self.assertIsInstance(item[key], int, msg=f"{item['id']}.{key} int olmalı")
                self.assertNotIsInstance(item[key], bool)
                self.assertGreaterEqual(item[key], 0)
            self.assertEqual(item["totalBytes"], item["cacheBytes"] + item["codeCacheBytes"])
            self.assertIsInstance(item["path"], str)
            self.assertTrue(item["path"])
            if item["id"] == "firefox":
                self.assertEqual(item["codeCacheBytes"], 0)
        # Sabit sıra korunmalı.
        indices = [self.EXPECTED_ORDER.index(item_id) for item_id in ids]
        self.assertEqual(indices, sorted(indices), f"Tarayıcı sırası bozuk: {ids}")
        # Sonuç JSON ile serileştirilebilir olmalı (web köprüsü için).
        json.dumps(items, ensure_ascii=False)

    def test_dir_size_counts_nested_files_and_respects_depth(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-cache-") as tmp:
            root = Path(tmp) / "Cache"
            (root / "a" / "b").mkdir(parents=True)
            (root / "f1.bin").write_bytes(b"x" * 100)
            (root / "a" / "f2.bin").write_bytes(b"y" * 200)
            (root / "a" / "b" / "f3.bin").write_bytes(b"z" * 50)
            self.assertEqual(_dir_size(str(root)), 350)
            self.assertEqual(_dir_size(str(root), max_depth=0), 100)
            self.assertEqual(_dir_size(str(root), max_depth=1), 300)
            # Olmayan yol, dosya yolu ve boş dize çökertmez.
            self.assertEqual(_dir_size(str(Path(tmp) / "yok")), 0)
            self.assertEqual(_dir_size(str(root / "f1.bin")), 0)
            self.assertEqual(_dir_size(""), 0)

    def test_dir_size_skips_files_beyond_depth_12(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-depth-") as tmp:
            root = Path(tmp) / "root"
            current = root
            current.mkdir(parents=True)
            (current / "root.bin").write_bytes(b"r" * 10)  # derinlik 0
            for level in range(1, 14):
                current = current / f"d{level}"
                current.mkdir()
                if level == 12:
                    (current / "d12.bin").write_bytes(b"a" * 20)  # derinlik 12: sayılmalı
                if level == 13:
                    (current / "d13.bin").write_bytes(b"b" * 40)  # derinlik 13: atlanmalı
            self.assertEqual(_dir_size(str(root)), 30)

    def test_dir_size_does_not_follow_symlink_or_junction(self) -> None:
        with tempfile.TemporaryDirectory(prefix="efkpulse-link-") as tmp:
            base = Path(tmp)
            root = base / "cache"
            target = base / "target"
            root.mkdir()
            target.mkdir()
            (root / "normal.bin").write_bytes(b"n" * 60)
            (target / "big.bin").write_bytes(b"t" * 5000)
            link = root / "link"
            created = False
            try:
                os.symlink(target, link, target_is_directory=True)
                created = True
            except (OSError, NotImplementedError):
                pass
            if not created and os.name == "nt":
                # Geliştirici modu olmadan symlink açılamıyorsa junction (reparse point) dene.
                import subprocess

                result = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                    capture_output=True,
                    timeout=15,
                    stdin=subprocess.DEVNULL,
                )
                created = result.returncode == 0 and link.exists()
            if not created:
                self.skipTest("Bu ortamda symlink/junction oluşturulamıyor")
            try:
                self.assertEqual(_dir_size(str(root)), 60, "Bağlantı hedefi ölçüme dahil edilmemeli")
            finally:
                try:
                    os.rmdir(str(link))
                except OSError:
                    try:
                        link.unlink()
                    except OSError:
                        pass

    def test_maintenance_functions_exist(self) -> None:
        self.assertTrue(callable(flush_dns))
        self.assertTrue(callable(renew_network))
        self.assertTrue(callable(browser_cache_breakdown))

    def test_renew_network_non_admin_message(self) -> None:
        if os.name != "nt":
            result = renew_network()
            self.assertFalse(result["ok"])
            self.assertFalse(result["needsAdmin"])
            return
        if is_admin():
            self.skipTest("Test yönetici olarak çalışıyor; ağ adaptörüne dokunulmaz")
        result = renew_network()
        self.assertFalse(result["ok"])
        self.assertTrue(result["needsAdmin"])
        self.assertIn("yönetici", result["message"].lower())
        self.assertIn("yeniden başlatın", result["message"].lower())

    @unittest.skipIf(os.name != "nt", "Windows'a özgü")
    def test_flush_dns_non_windows_contract_not_applicable(self) -> None:
        # Windows'ta gerçek çalıştırma yerine yalnızca imza/argümansız çağrılabilirlik doğrulanır.
        self.assertEqual(inspect.signature(flush_dns).parameters, {})


# ===========================================================================
# 4) Icon testleri
# ===========================================================================


class IconTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows'a özgü")
    def test_extract_notepad_icon_as_png_data_uri(self) -> None:
        system_root = os.environ.get("SystemRoot") or r"C:\Windows"
        exe = Path(system_root) / "System32" / "notepad.exe"
        if not exe.is_file():
            self.skipTest("notepad.exe bulunamadı")
        uri = extract_icon_data_uri(str(exe))
        self.assertIsInstance(uri, str, "notepad.exe ikonu çıkarılamadı")
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        image = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))
        image.load()
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (32, 32))
        self.assertEqual(image.mode, "RGBA")
        colors = image.getcolors(maxcolors=32 * 32)
        self.assertIsNotNone(colors)
        self.assertGreater(len(colors), 2, "İkon tek renkli/boş olmamalı")
        # Simgenin gerçekten saydamlık içerdiğini doğrula (alfa kanalı çeşitli).
        alpha_extrema = image.getchannel("A").getextrema()
        self.assertEqual(alpha_extrema[0], 0)
        self.assertEqual(alpha_extrema[1], 255)

    @unittest.skipUnless(os.name == "nt", "Windows'a özgü")
    def test_extract_python_executable_icon_and_custom_size(self) -> None:
        uri = extract_icon_data_uri(sys.executable)
        self.assertIsInstance(uri, str, "sys.executable ikonu çıkarılamadı")
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        image = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))
        self.assertEqual(image.size, (32, 32))

        uri48 = extract_icon_data_uri(sys.executable, size=48)
        self.assertIsInstance(uri48, str)
        image48 = Image.open(io.BytesIO(base64.b64decode(uri48.split(",", 1)[1])))
        self.assertEqual(image48.size, (48, 48))

    @unittest.skipUnless(os.name == "nt", "Windows'a özgü")
    def test_invalid_paths_return_none(self) -> None:
        self.assertIsNone(extract_icon_data_uri(None))
        self.assertIsNone(extract_icon_data_uri(""))
        self.assertIsNone(extract_icon_data_uri("   "))
        self.assertIsNone(extract_icon_data_uri(r"C:\kesin\olmayan\klasor\olmayan.exe"))
        # Exe olmayan bir dosya da güvenli biçimde None döndürmeli.
        with tempfile.TemporaryDirectory(prefix="efkpulse-icon-") as tmp:
            fake = Path(tmp) / "sahte.exe"
            fake.write_bytes(b"MZ bu bir exe degil")
            self.assertIsNone(extract_icon_data_uri(str(fake)))

    @unittest.skipUnless(os.name == "nt", "Windows'a özgü")
    def test_icon_provider_caches_success_and_failure(self) -> None:
        provider = IconProvider()
        first = provider.get(sys.executable)
        second = provider.get(sys.executable)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("data:image/png;base64,"))
        self.assertEqual(len(provider), 1)

        # None/boş yol önbelleğe eklenmez.
        self.assertIsNone(provider.get(None))
        self.assertIsNone(provider.get(""))
        self.assertEqual(len(provider), 1)

        # Başarısız çıkarım da önbelleğe alınır (ikinci çağrıda yeniden denenmez).
        bad = r"C:\kesin\olmayan\klasor\olmayan.exe"
        self.assertIsNone(provider.get(bad))
        self.assertEqual(len(provider), 2)
        self.assertIsNone(provider.get(bad))
        self.assertEqual(len(provider), 2)

        provider.clear()
        self.assertEqual(len(provider), 0)

    @unittest.skipIf(os.name == "nt", "Windows dışı davranış")
    def test_non_windows_returns_none(self) -> None:
        self.assertIsNone(extract_icon_data_uri(sys.executable))
        provider = IconProvider()
        self.assertIsNone(provider.get(sys.executable))
        self.assertEqual(len(provider), 1)


# ===========================================================================
# 5) Notify testleri (gerçek bildirim gösterilmez)
# ===========================================================================


class NotifyTests(unittest.TestCase):
    def test_sanitize_title(self) -> None:
        self.assertEqual(sanitize_title(None), DEFAULT_TITLE)
        self.assertEqual(sanitize_title(""), DEFAULT_TITLE)
        self.assertEqual(sanitize_title("   \n\t  "), DEFAULT_TITLE)
        self.assertEqual(sanitize_title("  Merhaba   Dünya  "), "Merhaba Dünya")
        self.assertEqual(sanitize_title("Satır\nBaşlık"), "Satır Başlık")
        self.assertEqual(sanitize_title("a\x00b\x07c"), "abc")
        self.assertEqual(len(sanitize_title("A" * 200)), 63)
        self.assertEqual(sanitize_title("x" * 100), "x" * 63)
        self.assertEqual(sanitize_title(12345), "12345")
        # Boşluklardan oluşan uzun başlık varsayılana düşer.
        self.assertEqual(sanitize_title(" " * 200), DEFAULT_TITLE)

    def test_sanitize_message(self) -> None:
        self.assertEqual(sanitize_message(""), DEFAULT_MESSAGE)
        self.assertEqual(sanitize_message(None), DEFAULT_MESSAGE)
        self.assertEqual(sanitize_message("  \r\n "), DEFAULT_MESSAGE)
        self.assertEqual(sanitize_message("  Merhaba  "), "Merhaba")
        self.assertEqual(sanitize_message("Satır 1\nSatır 2"), "Satır 1\nSatır 2")
        self.assertEqual(sanitize_message("Satır 1\r\nSatır 2"), "Satır 1\nSatır 2")
        self.assertEqual(sanitize_message("a\x07b\x00c"), "abc")
        self.assertEqual(len(sanitize_message("B" * 400)), 255)
        self.assertEqual(sanitize_message("B" * 400), "B" * 255)
        self.assertEqual(sanitize_message("   \x07  "), DEFAULT_MESSAGE)

    def test_info_flags_mapping(self) -> None:
        self.assertEqual(_info_flags("info"), 0x1)
        self.assertEqual(_info_flags("warning"), 0x2)
        self.assertEqual(_info_flags("error"), 0x3)
        self.assertEqual(_info_flags("bilinmeyen"), 0x1)
        self.assertEqual(_info_flags(""), 0x1)
        self.assertEqual(_info_flags("WARNING"), 0x2)

    def test_icon_path_resolves_to_bundled_asset(self) -> None:
        icon_path = _resolve_icon_path()
        self.assertIsNotNone(icon_path)
        self.assertTrue(Path(icon_path).is_file())
        self.assertEqual(Path(icon_path).name, "efkpulse.ico")

    def test_send_function_signature_without_showing_notification(self) -> None:
        # Gerçek bildirim göstermemek için fonksiyon yalnızca imza düzeyinde doğrulanır.
        self.assertTrue(callable(send_desktop_notification))
        signature = inspect.signature(send_desktop_notification)
        self.assertEqual(list(signature.parameters.keys()), ["title", "message", "kind"])
        self.assertEqual(signature.parameters["kind"].default, "info")
        if os.name != "nt":
            result = send_desktop_notification("Başlık", "Mesaj", "info")
            self.assertEqual(set(result.keys()), {"ok", "method", "error"})
            self.assertFalse(result["ok"])
            self.assertEqual(result["method"], "none")


if __name__ == "__main__":
    unittest.main(verbosity=2)
