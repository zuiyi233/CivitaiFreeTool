# -*- coding: utf-8 -*-
"""v13 N5/N10：媒体库基准脚本可重复运行且分页/搜索可用。"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MediaBenchmarkTests(unittest.TestCase):
    def test_script_runs_on_small_synthetic_library(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "media_benchmark.py"),
                               "--rows", "800", "--check"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["rows"], 800)
        self.assertEqual(data["items"], 120)
        self.assertLess(data["first_page_s"], 2)
        self.assertLess(data["search_s"], 0.5)


if __name__ == "__main__":
    unittest.main()
