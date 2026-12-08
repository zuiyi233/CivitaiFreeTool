# -*- coding: utf-8 -*-
"""N10 大库基线：索引同步/搜索在固定合成库上保持可用，不依赖真实模型文件。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_index


class LargeLibraryBudgetTests(unittest.TestCase):
    def test_index_sync_and_search_budget(self):
        rows = [{"path": "D:/models/%04d/m%04d.safetensors" % (i, i),
                 "name": "m%04d.safetensors" % i,
                 "civitai_name": "Model %04d" % i,
                 "type": "LORA", "base": "SDXL", "author": "a%d" % (i % 50),
                 "size": 1024, "mtime": 1 + i,
                 "info": {"tags": ["t%d" % (i % 20)]}} for i in range(10000)]
        with tempfile.TemporaryDirectory() as folder:
            path = model_index.db_path(folder)
            started = time.perf_counter()
            synced = model_index.sync(path, rows)
            sync_s = time.perf_counter() - started
            self.assertTrue(synced.get("ok"), synced)
            self.assertEqual(model_index.stats(path)["count"], len(rows))
            self.assertLess(sync_s, 15, "10000 行索引同步超过 15s：%.1fs" % sync_s)
            timings = []
            found = {}
            for index in range(5):
                started = time.perf_counter()
                found = model_index.search(path, "m%04d" % (index * 17), limit=50)
                timings.append(time.perf_counter() - started)
                self.assertTrue(found.get("ok"), found)
            self.assertGreaterEqual(found.get("total") or 0, 1)
            self.assertLess(max(timings), 0.5, "索引搜索超过 0.5s：%.2fs" % max(timings))


if __name__ == "__main__":
    unittest.main()
