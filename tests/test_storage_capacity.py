# -*- coding: utf-8 -*-
"""存储容量预测与冷模型建议：只读、样本不足如实说明、引用中的模型不建议。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage_center


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_forecast_needs_two_samples(self):
        storage_center.record_history(self.tmp.name, [{"path": "D:/models", "bytes": 100,
                                                       "free_bytes": 50}], now=1000)
        out = storage_center.capacity_forecast(self.tmp.name)
        self.assertFalse(out["available"])
        self.assertIn("样本不足", out["reason"])

    def test_forecast_reports_growth_and_days(self):
        storage_center.record_history(self.tmp.name, [{"path": "D:/models", "bytes": 100,
                                                       "free_bytes": 100}], now=1000)
        storage_center.record_history(self.tmp.name, [{"path": "D:/models", "bytes": 1100,
                                                       "free_bytes": 50}], now=1000 + 86400)
        out = storage_center.capacity_forecast(self.tmp.name)
        self.assertTrue(out["available"])
        self.assertEqual(out["roots"][0]["growth_bytes_per_day"], 1000)
        self.assertEqual(out["roots"][0]["days_left"], 0.1)

    def test_tier_plan_skips_referenced_and_recent(self):
        import time
        old = time.time() - 400 * 86400
        rows = [
            {"path": "D:/models/old.safetensors", "size": 1024 ** 3, "mtime": old},
            {"path": "D:/models/used.safetensors", "size": 1024 ** 3, "mtime": old},
            {"path": "D:/models/new.safetensors", "size": 1024 ** 3, "mtime": time.time()},
            {"path": "D:/models/small.safetensors", "size": 100, "mtime": old},
        ]
        usage = {"items": [{"path": "D:/models/used.safetensors", "media_count": 1}]}
        out = storage_center.tier_plan(rows, usage=usage)
        self.assertEqual([item["name"] for item in out["items"]], ["old.safetensors"])
        self.assertGreater(out["bytes"], 0)


if __name__ == "__main__":
    unittest.main()
