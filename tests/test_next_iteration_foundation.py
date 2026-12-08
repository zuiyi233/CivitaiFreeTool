# -*- coding: utf-8 -*-
"""下一轮 P0 基础：下载时段/限速、存储中心、大库索引。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import download_schedule
import model_index
import storage_center


class ScheduleTests(unittest.TestCase):
    def test_parse_and_overnight(self):
        self.assertEqual(download_schedule.parse_window("00:00-08:00"), (0, 480))
        self.assertIsNone(download_schedule.parse_window(""))
        self.assertIsNone(download_schedule.parse_window("8:00"))          # 缺结束
        self.assertIsNone(download_schedule.parse_window("25:00-08:00"))   # 非法小时
        self.assertIsNone(download_schedule.parse_window("08:00-08:00"))   # 零长度

        def at(hour, minute=0):
            return time.struct_time((2026, 12, 8, hour, minute, 0, 1, 342, 0))

        self.assertTrue(download_schedule.window_allows("00:00-08:00", at(3)))
        self.assertFalse(download_schedule.window_allows("00:00-08:00", at(8)))
        self.assertTrue(download_schedule.window_allows("22:00-06:00", at(23)))
        self.assertTrue(download_schedule.window_allows("22:00-06:00", at(5, 59)))
        self.assertFalse(download_schedule.window_allows("22:00-06:00", at(12)))
        self.assertTrue(download_schedule.window_allows("22:00-06:00", at(12), enabled=False))
        self.assertTrue(download_schedule.window_allows("bad", at(12)))    # 笔误按不限

    def test_rate_limiter_throttles_with_fake_clock(self):
        now = [0.0]

        def clock():
            return now[0]

        def sleep(seconds):
            now[0] += seconds

        limiter = download_schedule.RateLimiter(1, clock=clock, sleep=sleep)  # 1 KB/s
        self.assertTrue(limiter.consume(1024))
        self.assertLess(now[0], 0.01)                 # 1 秒额度可突发
        self.assertTrue(limiter.consume(1024))
        self.assertGreaterEqual(now[0], 0.9)          # 第二 KB 必须等额度
        self.assertFalse(limiter.consume(1024, should_stop=lambda: True))
        self.assertTrue(download_schedule.RateLimiter(0).consume(10 ** 9))

    def test_describe_window(self):
        self.assertIn("00:00", download_schedule.describe_window("00:00-08:00"))
        self.assertIn("无效", download_schedule.describe_window("bad"))
        self.assertEqual(download_schedule.describe_window("bad", enabled=False), "不限时段")


class StorageTests(unittest.TestCase):
    def test_walk_top_and_truncation(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a.bin").write_bytes(b"x" * 10)
            Path(d, "sub").mkdir()
            Path(d, "sub", "b.bin").write_bytes(b"x" * 100)
            result = storage_center.walk_root(d)
            self.assertEqual(result["files"], 2)
            self.assertEqual(result["bytes"], 110)
            self.assertEqual(result["top"][0]["size"], 100)
            small = storage_center.walk_root(d, max_files=1)
            self.assertTrue(small["truncated"])
            self.assertEqual(small["files"], 1)

    def test_scan_low_disk_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            first = Path(d, "a.safetensors")
            second = Path(d, "b.safetensors")
            first.write_bytes(b"x" * 8)
            second.write_bytes(b"x" * 8)
            sha = "a" * 64
            entries = {
                "a": {"path": str(first), "size": 8, "sha256": sha},
                "b": {"path": str(second), "size": 8, "sha256": sha},
            }
            rows = [{"path": str(first), "size": 8},
                    {"path": str(second), "size": 8}]
            with patch.object(storage_center, "_free_bytes", return_value=1024):
                report = storage_center.scan([d], rows=rows, hash_entries=entries,
                                             low_free_gb=10)
            self.assertTrue(report["ok"])
            self.assertEqual(report["totals"]["duplicate_bytes"], 8)
            self.assertEqual(report["duplicates"]["group_count"], 1)
            self.assertEqual(report["totals"]["low_free"], [os.path.abspath(d)])
            self.assertEqual(report["top"][0]["size"], 8)
            self.assertTrue(any("可用空间不足" in w for w in report["warnings"]))

    def test_move_plan_rejects_nesting_and_collision(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "src")
            dst = Path(d, "dst")
            src.mkdir()
            dst.mkdir()
            model = src / "a.safetensors"
            model.write_bytes(b"x")
            rows = [{"path": str(model), "size": 1}]
            self.assertFalse(storage_center.move_plan(rows, src, src)["ok"])
            self.assertFalse(storage_center.move_plan(rows, src, src / "inner")["ok"])
            self.assertFalse(storage_center.move_plan(rows, str(src / "missing"), dst)["ok"])
            (dst / "a.safetensors").write_bytes(b"y")
            plan = storage_center.move_plan(rows, src, dst)
            self.assertTrue(plan["ok"])
            self.assertEqual(plan["blocked"][0]["reason"], "目标已存在")
            (dst / "a.safetensors").unlink()
            plan = storage_center.move_plan(rows, src, dst)
            self.assertTrue(plan["items"][0]["ok"])
            self.assertEqual(plan["items"][0]["target"], str(dst / "a.safetensors"))


class IndexTests(unittest.TestCase):
    def row(self, path, name, base="SDXL 1.0", type_="LORA", tags=None, mtime=1):
        return {"path": path, "name": name, "civitai_name": name, "base": base,
                "type": type_, "size": 10, "mtime": mtime,
                "info": {"tags": tags or []}}

    def test_rebuild_search_filters_and_sync(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "index.sqlite3")
            rows = [self.row("D:/m/猫娘.safetensors", "猫娘", tags=["anime"]),
                    self.row("D:/m/real.safetensors", "写实模型", type_="Checkpoint",
                             base="SD 1.5", tags=["photo"])]
            built = model_index.rebuild(db, rows)
            self.assertTrue(built["ok"], built)
            self.assertEqual(built["count"], 2)
            by_name = model_index.search(db, "猫娘")
            self.assertEqual(by_name["total"], 1)
            by_english = model_index.search(db, "real")
            self.assertEqual(by_english["total"], 1)
            filtered = model_index.search(db, "", {"base": "SD 1.5"})
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["rows"][0]["name"], "写实模型")
            stats = model_index.stats(db)
            self.assertTrue(stats["exists"])
            self.assertEqual(stats["count"], 2)

            changed = [self.row("D:/m/猫娘.safetensors", "猫娘 v2", tags=["anime"], mtime=2)]
            synced = model_index.sync(db, changed)
            self.assertEqual(synced["added"], 0)
            self.assertEqual(synced["updated"], 1)
            self.assertEqual(synced["removed"], 1)
            self.assertEqual(model_index.search(db, "猫娘")["rows"][0]["name"], "猫娘 v2")

    def test_missing_index(self):
        with tempfile.TemporaryDirectory() as d:
            result = model_index.search(os.path.join(d, "none.sqlite3"), "x")
            self.assertFalse(result["ok"])
            self.assertEqual(model_index.stats(os.path.join(d, "none.sqlite3"))["exists"], False)


if __name__ == "__main__":
    unittest.main()
