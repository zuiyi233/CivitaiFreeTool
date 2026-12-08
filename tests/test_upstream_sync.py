# -*- coding: utf-8 -*-
"""上游同步体检脚本的判据：只测纯函数，不碰真实 git 与网络。"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("upstream_sync", ROOT / "scripts" / "upstream_sync.py")
upstream_sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstream_sync)


class ClassifyTests(unittest.TestCase):
    def test_splits_three_buckets(self):
        upstream = {"webui.py": "M", "web/app.js": "M", "README.md": "M"}
        ours = {"webui.py": "M", "native/CftChrome.cs": "M"}
        overlap, upstream_only, ours_only = upstream_sync.classify(upstream, ours)
        self.assertEqual(list(overlap), ["webui.py"])
        self.assertEqual(sorted(upstream_only), ["README.md", "web/app.js"])
        self.assertEqual(list(ours_only), ["native/CftChrome.cs"])

    def test_high_risk_covers_native_and_frontend(self):
        for path in ("native/CftChrome.cs", "web/app.js", "webui.py", "main_web.py",
                     "chrome-extension/manifest.json"):
            self.assertTrue(upstream_sync.is_high_risk(path), path)
        for path in ("docs/FORKS.md", "CHANGELOG.md", "tests/test_x.py"):
            self.assertFalse(upstream_sync.is_high_risk(path), path)


class RelatedTestsTests(unittest.TestCase):
    def test_matches_test_names_by_module_stem(self):
        names = ["test_webui_cover.py", "test_download_safety.cjs", "test_unrelated.py"]
        hits = upstream_sync.related_tests(["webui.py", "downloader.py"], names)
        self.assertIn("test_webui_cover.py", hits)
        self.assertIn("test_download_safety.cjs", hits)
        self.assertNotIn("test_unrelated.py", hits)

    def test_no_overlap_means_no_tests(self):
        self.assertEqual(upstream_sync.related_tests([], ["test_a.py"]), [])


class ReportTests(unittest.TestCase):
    def test_report_lists_counts_and_overlap(self):
        upstream = {"webui.py": "M", "docs/x.md": "M"}
        ours = {"webui.py": "M"}
        summary = upstream_sync.summarize(upstream, ours, ["test_webui_cover.py"])
        text = upstream_sync.render_markdown("abc123def456", "upstream/main",
                                             [("deadbeef", "2026-12-01", "v9: demo")],
                                             summary, {"upstream": 2, "ours": 1})
        self.assertIn("上游新提交：**1**", text)
        self.assertIn("`webui.py`", text)
        self.assertIn("test_webui_cover.py", text)
        self.assertIn("deadbeef", text)
        self.assertIn("symbol-map.py --verify", text)

    def test_report_says_nothing_to_merge_when_no_overlap(self):
        summary = upstream_sync.summarize({"docs/x.md": "M"}, {"src.py": "M"}, [])
        text = upstream_sync.render_markdown("abc", "upstream/main", [], summary,
                                             {"upstream": 1, "ours": 1})
        self.assertIn("无：上游改的文件我们一处都没碰过", text)


if __name__ == "__main__":
    unittest.main()
