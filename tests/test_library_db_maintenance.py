# -*- coding: utf-8 -*-
"""媒体库 SQLite 体检与快照优先 VACUUM：只读、确认门、空间/忙碌拒绝与失败保留原库。"""
import collections
import os
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import library_db
import webui

Usage = collections.namedtuple("Usage", "total used free")


def make_db(path, rows=400):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
        conn.executemany("INSERT INTO t(v) VALUES(?)", [("x" * 200,) for _ in range(rows)])
        conn.commit()
        conn.execute("DELETE FROM t WHERE id % 2 = 0")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


class DbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.app = self.base / "app"
        self.app.mkdir()
        self.db = self.app / "media_library.db"
        make_db(self.db)
        self.addCleanup(self._tmp.cleanup)

    def snapshots(self):
        return sorted(p.name for p in self.app.iterdir() if ".pre-vacuum-" in p.name)

    def count_odd(self, path=None):
        conn = sqlite3.connect(str(path or self.db))
        try:
            return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        finally:
            conn.close()


class HealthTests(DbCase):
    def test_missing_db_is_reported_without_creating_it(self):
        missing = self.base / "none.db"
        result = library_db.health(str(missing))
        self.assertTrue(result["ok"])
        self.assertFalse(result["exists"])
        self.assertEqual(result["integrity"], "unknown")
        self.assertIn("尚未建立", result["msg"])
        self.assertFalse(missing.exists())

    def test_health_reports_pages_freelist_and_quick_check(self):
        before = self.db.stat().st_mtime_ns
        result = library_db.health(str(self.db))
        self.assertTrue(result["ok"])
        self.assertTrue(result["exists"])
        self.assertGreater(result["page_size"], 0)
        self.assertGreater(result["page_count"], 0)
        self.assertGreater(result["freelist_count"], 0)
        self.assertEqual(result["reclaimable_bytes"],
                         result["freelist_count"] * result["page_size"])
        self.assertEqual(result["journal_mode"], "wal")
        self.assertEqual(result["quick_check"], "ok")
        self.assertEqual(result["integrity"], "unknown")       # 未深度检查不当成 ok
        self.assertIsNone(result["snapshot"])
        self.assertEqual(before, self.db.stat().st_mtime_ns)   # 只读

    def test_deep_health_runs_integrity_check(self):
        result = library_db.health(str(self.db), deep=True)
        self.assertEqual(result["integrity"], "ok")
        self.assertFalse(result["deep_timed_out"])

    def test_health_lists_latest_snapshot(self):
        older = self.app / "media_library.db.pre-vacuum-20260101-010101.bak"
        newer = self.app / "media_library.db.pre-vacuum-20260102-010101.bak"
        older.write_bytes(b"old")
        newer.write_bytes(b"newer")
        result = library_db.health(str(self.db))
        self.assertEqual(result["snapshot"]["path"], str(newer))
        self.assertEqual(result["snapshot"]["size"], 5)


class VacuumTests(DbCase):
    def test_preview_writes_nothing(self):
        before = self.snapshots()
        size = self.db.stat().st_size
        result = library_db.vacuum(str(self.db), confirm=False)
        self.assertTrue(result["ok"])
        self.assertTrue(result["need_confirm"])
        self.assertFalse(result["vacuumed"])
        self.assertEqual(before, self.snapshots())
        self.assertEqual(size, self.db.stat().st_size)

    def test_vacuum_creates_snapshot_and_reclaims(self):
        rows = self.count_odd()
        before = self.db.stat().st_size
        with patch.object(library_db.shutil, "disk_usage", return_value=Usage(10 ** 9, 0, 10 ** 9)):
            result = library_db.vacuum(str(self.db), confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["vacuumed"])
        self.assertEqual(result["quick_check"], "ok")
        self.assertRegex(os.path.basename(result["snapshot"]),
                         r"^media_library\.db\.pre-vacuum-\d{8}-\d{6}\.bak$")
        self.assertTrue(os.path.isfile(result["snapshot"]))
        self.assertLessEqual(result["after_bytes"], result["before_bytes"])
        self.assertEqual(result["before_bytes"], before)
        self.assertEqual(rows, self.count_odd())
        self.assertEqual(rows, self.count_odd(result["snapshot"]))
        after = library_db.health(str(self.db))
        self.assertEqual(after["freelist_count"], 0)
        self.assertEqual(after["snapshot"]["path"], result["snapshot"])
        self.assertEqual(self.snapshots(), [os.path.basename(result["snapshot"])])

    def test_vacuum_refuses_when_busy(self):
        before = self.snapshots()
        result = library_db.vacuum(str(self.db), confirm=True, busy_reason="资源库扫描进行中")
        self.assertFalse(result["ok"])
        self.assertIn("扫描", result["msg"])
        self.assertEqual(before, self.snapshots())

    def test_vacuum_refuses_insufficient_or_unknown_space(self):
        with patch.object(library_db.shutil, "disk_usage", return_value=Usage(100, 99, 1)):
            result = library_db.vacuum(str(self.db), confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("空间不足", result["msg"])
        with patch.object(library_db.shutil, "disk_usage", side_effect=OSError("no space info")):
            result = library_db.vacuum(str(self.db), confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("unknown", result["msg"])
        self.assertEqual(self.snapshots(), [])

    def test_failure_keeps_original_and_cleans_part(self):
        before_size = self.db.stat().st_size
        with patch.object(library_db, "_connect", side_effect=sqlite3.OperationalError("database is locked")):
            result = library_db.vacuum(str(self.db), confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("原库保留", result["msg"])
        self.assertEqual(self.snapshots(), [])
        self.assertFalse(list(self.app.glob("*.part")))
        self.assertEqual(before_size, self.db.stat().st_size)
        self.assertGreater(self.count_odd(), 0)


class ApiTests(DbCase):
    def api(self):
        a = webui.Api.__new__(webui.Api)
        a._lib_scan_st = {"running": False}
        a.mm_scan_state = {"running": False}
        return a

    def test_health_preview_and_confirm(self):
        a = self.api()
        with patch.object(config, "APP_DIR", str(self.app)):
            health = a.lib_db_health()
            self.assertTrue(health["ok"])
            self.assertEqual(health["quick_check"], "ok")
            preview = a.lib_db_vacuum(False)
            self.assertTrue(preview["need_confirm"], preview)
            self.assertIn("reclaimable_bytes", preview)
            self.assertEqual(self.snapshots(), [])
            with patch.object(library_db.shutil, "disk_usage",
                              return_value=Usage(10 ** 9, 0, 10 ** 9)):
                done = a.lib_db_vacuum(True)
        self.assertTrue(done["ok"], done)
        self.assertTrue(os.path.isfile(done["snapshot"]))

    def test_busy_scan_refuses_vacuum(self):
        a = self.api()
        a._lib_scan_st = {"running": True}
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.lib_db_vacuum(True)
        self.assertFalse(result["ok"])
        self.assertIn("扫描", result["msg"])
        self.assertEqual(self.snapshots(), [])

    def test_preview_reports_busy_without_writing(self):
        a = self.api()
        a.mm_scan_state = {"running": True}
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.lib_db_vacuum(False)
        self.assertTrue(result["need_confirm"])
        self.assertIn("扫描", result.get("busy", ""))
        self.assertEqual(self.snapshots(), [])


if __name__ == "__main__":
    unittest.main()
