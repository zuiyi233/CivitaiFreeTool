# -*- coding: utf-8 -*-
"""存储占用报告：有界 walk、Top 文件、媒体聚合与只读 API。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import media_library
import storage_report
import webui


class WalkUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "root")
        os.makedirs(os.path.join(self.root, "sub"))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, size):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def make_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(link):
            self.skipTest("当前环境不允许创建 junction")

    def test_counts_nested_files_and_skips_missing(self):
        self.write("a.bin", 10)
        self.write("sub/b.bin", 20)
        raw = storage_report.walk_usage(self.root)
        self.assertTrue(raw["exists"], raw)
        self.assertEqual((raw["files"], raw["bytes"]), (2, 30))
        self.assertFalse(raw["truncated"])
        missing = storage_report.walk_usage(os.path.join(self.tmp.name, "nope"))
        self.assertFalse(missing["exists"])
        self.assertIn("不存在", missing["warnings"][0])

    def test_truncates_at_file_limit(self):
        for i in range(5):
            self.write("f%d.bin" % i, 1)
        raw = storage_report.walk_usage(self.root, max_files=2)
        self.assertEqual(raw["files"], 2)
        self.assertTrue(raw["truncated"])
        self.assertIn("截断", " ".join(raw["warnings"]))

    def test_time_limit_is_honest(self):
        self.write("a.bin", 1)
        raw = storage_report.walk_usage(self.root, max_seconds=0)
        self.assertTrue(raw["truncated"])
        self.assertEqual(raw["files"], 0)

    def test_junction_root_and_child_are_skipped(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "secret.bin"), "wb") as f:
            f.write(b"x" * 100)
        link = os.path.join(self.root, "linked")
        self.make_junction(link, outside)
        raw = storage_report.walk_usage(self.root)
        self.assertEqual(raw["bytes"], 0)
        self.assertEqual(raw["files"], 0)
        root_link = os.path.join(self.tmp.name, "root-link")
        self.make_junction(root_link, self.root)
        linked = storage_report.walk_usage(root_link)
        self.assertEqual(linked["bytes"], 0)
        self.assertIn("符号链接", " ".join(linked["warnings"]))

    def test_top_items_sorts_and_filters(self):
        rows = [{"path": "b", "name": "b", "size": 5}, {"path": "a", "size": 5},
                {"path": "c", "size": 9}, {"path": "bad", "size": "x"}, {"path": "z", "size": 0}]
        top = storage_report.top_items(rows, 2)
        self.assertEqual([item["path"] for item in top], ["c", "a"])
        self.assertEqual(storage_report.sum_section([
            {"bytes": 3, "files": 1, "warnings": ["w"]},
            {"bytes": 4, "files": 2, "truncated": True},
        ])["bytes"], 7)


class MediaStorageSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = media_library.MediaLibrary(os.path.join(self.tmp.name, "media.db"))
        with self.lib._db() as conn:
            for i, (kind, size, missing) in enumerate([
                    ("image", 100, None), ("image", 200, None), ("video", 400, None)]):
                conn.execute(
                    "INSERT INTO items(path, root_id, relpath, dir_path, filename, ext, kind, size, "
                    "mtime, added_at, missing_since) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("D:/m/a%d.png" % i, "root1", "a%d.png" % i, "D:/m", "a%d.png" % i,
                     ".png", kind, size, 1.0, 1.0, missing))
            conn.execute(
                "INSERT INTO items(path, root_id, relpath, dir_path, filename, ext, kind, size, "
                "mtime, added_at, missing_since) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("D:/m/gone.png", "root1", "gone.png", "D:/m", "gone.png", ".png",
                 "image", 50, 1.0, 1.0, 9.0))

    def tearDown(self):
        self.tmp.cleanup()

    def test_summary_reports_kinds_roots_and_missing(self):
        raw = self.lib.storage_summary()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["count"], 3)
        self.assertEqual(raw["bytes"], 700)
        kinds = {item["kind"]: (item["count"], item["bytes"]) for item in raw["kinds"]}
        self.assertEqual(kinds["image"], (2, 300))
        self.assertEqual(kinds["video"], (1, 400))
        self.assertEqual(raw["roots"][0]["root_id"], "root1")
        self.assertEqual(raw["missing"], {"count": 1, "bytes": 50})
        self.assertGreater(raw["db_bytes"], 0)
        self.assertEqual(self.lib.largest_items(2)[0]["size"], 400)


class StorageReportApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.thumb = os.path.join(self.tmp.name, "thumb")
        self.recovery = os.path.join(self.tmp.name, "recovery")
        for path in (self.data, self.thumb, self.recovery):
            os.makedirs(path)
        self.patches = [
            patch.object(config, "APP_DIR", self.data),
            patch.object(webui.posix_compat, "thumb_cache_dir", return_value=self.thumb),
        ]
        for item in self.patches:
            item.start()
        with open(os.path.join(self.data, "download_tasks.json"), "w", encoding="utf-8") as f:
            json.dump([{"id": "t"}], f)
        with open(os.path.join(self.data, "CFT-state-backup-20260101-000000.zip"), "wb") as f:
            f.write(b"backup")
        with open(os.path.join(self.recovery, "CFT-recovery-20260101-010101.zip"), "wb") as f:
            f.write(b"point")
        with open(os.path.join(self.thumb, "t.jpg"), "wb") as f:
            f.write(b"x" * 7)
        self.db = os.path.join(self.data, "media_library.db")
        with open(self.db, "wb") as f:
            f.write(b"db")
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"recovery_dir": self.recovery, "media_roots": ["D:/m"]}
        self.api.model_rows = [
            {"path": "D:/models/a.safetensors", "name": "a.safetensors", "size": 1000,
             "type_filter": "Checkpoint"},
            {"path": "D:/models/b.pt", "name": "b.pt", "size": 500,
             "type_filter": "LoRA"},
        ]
        self.api._root_of = lambda path: "D:/models"
        self.fake_media = type("Lib", (), {
            "storage_summary": lambda _self: {
                "ok": True, "count": 2, "bytes": 300, "db_bytes": 10,
                "kinds": [{"kind": "image", "count": 2, "bytes": 300}],
                "roots": [{"root_id": "rid", "count": 2, "bytes": 300}],
                "missing": {"count": 1, "bytes": 5}},
            "largest_items": lambda _self, _limit=15: [
                {"path": "D:/out/a.png", "name": "a.png", "kind": "image", "size": 200,
                 "source": "media"}],
        })()
        self.api._media_lib = lambda: self.fake_media
        self.api._model_usage_data = lambda refresh=False, sample_limit=1: {
            "unused": [{"path": "D:/models/b.pt", "size": 500}],
            "coverage": {"unused_reliable": True, "notes": []},
        }

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def call(self, include_usage=True, db_exists=True, refresh=False):
        db = self.db if db_exists else os.path.join(self.data, "missing.db")
        with patch.object(media_library, "db_path", return_value=db), \
                patch.object(media_library, "root_id", return_value="rid"):
            return json.loads(self.api.storage_report(include_usage, refresh))

    def test_report_sections_and_read_only(self):
        before = sorted(os.listdir(self.data))
        before_recovery = sorted(os.listdir(self.recovery))
        raw = self.call()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["sections"]["models"]["bytes"], 1500)
        self.assertEqual(raw["sections"]["models"]["count"], 2)
        self.assertEqual(raw["sections"]["media"]["bytes"], 300)
        self.assertEqual(raw["sections"]["media"]["roots"][0]["root"], "D:/m")
        self.assertEqual(raw["sections"]["caches"]["bytes"], 7)
        self.assertEqual(raw["sections"]["backups"]["count"], 2)
        self.assertEqual(raw["sections"]["backups"]["bytes"], 11)
        self.assertEqual(raw["totals"]["bytes"],
                         sum(section["bytes"] for section in raw["sections"].values()))
        self.assertGreater(raw["sections"]["state"]["bytes"], 10)
        self.assertEqual(raw["unused"]["count"], 1)
        self.assertTrue(raw["unused"]["reliable"])
        self.assertEqual(raw["largest"][0]["size"], 1000)
        self.assertEqual(sorted(os.listdir(self.data)), before)
        self.assertEqual(sorted(os.listdir(self.recovery)), before_recovery)

    def test_repeated_report_is_cached_and_refresh_forces_recompute(self):
        first = self.call()
        with patch.object(storage_report, "walk_usage", wraps=storage_report.walk_usage) as walk:
            cached = self.call()
            self.assertEqual(walk.call_count, 0)
            self.call(refresh=True)
            self.assertGreater(walk.call_count, 0)
        self.assertEqual(first, cached)

    def test_without_media_or_usage(self):
        raw = self.call(include_usage=False, db_exists=False)
        self.assertTrue(raw["ok"], raw)
        self.assertFalse(raw["sections"]["media"]["available"])
        self.assertFalse(raw["unused"]["available"])
        self.assertIn("资源库尚未建立", " ".join(raw["warnings"]))

    def test_missing_model_library_is_flagged(self):
        self.api.model_rows = []
        raw = self.call()
        self.assertFalse(raw["sections"]["models"]["scanned"])
        self.assertIn("模型库尚未扫描", " ".join(raw["warnings"]))


if __name__ == "__main__":
    unittest.main()
