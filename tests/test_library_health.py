# -*- coding: utf-8 -*-
"""模型库体检的判据：缺封面、孤儿附属/封面、断链目录、失效封面索引。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import library_health
import webui


def touch(path):
    Path(path).write_bytes(b"x")
    return str(path)


class LibraryHealthTests(unittest.TestCase):
    def test_categories_are_split(self):
        with tempfile.TemporaryDirectory() as d:
            model_ok = touch(os.path.join(d, "ok.safetensors"))
            touch(os.path.join(d, "ok.cover.png"))
            model_bare = touch(os.path.join(d, "bare.safetensors"))
            touch(os.path.join(d, "ghost.civitai.info"))
            touch(os.path.join(d, "ghost.preview.png"))
            touch(os.path.join(d, "ok.info.json"))
            missing_root = os.path.join(d, "missing-root")
            report = library_health.scan(
                [model_ok, model_bare],
                roots=[d, missing_root],
                cover_index={os.path.normcase(model_ok): os.path.join(d, "ok.cover.png"),
                             os.path.normcase(model_bare): os.path.join(d, "gone.png")},
            )
            self.assertEqual(report["models"], 2)
            self.assertEqual(report["missing_cover"], [model_bare])
            self.assertEqual(report["orphan_sidecar"], [os.path.join(d, "ghost.civitai.info")])
            self.assertEqual(report["orphan_cover"], [os.path.join(d, "ghost.preview.png")])
            self.assertEqual(report["broken_root"], [missing_root])
            self.assertEqual([item["model"] for item in report["stale_cover_index"]],
                             [os.path.normcase(model_bare)])
            self.assertEqual(report["counts"]["missing_cover"], 1)
            self.assertEqual(report["counts"]["orphan_sidecar"], 1)

    def test_model_with_example_frames_counts_as_covered(self):
        """有示例帧的模型不该被报成缺封面：封面探测本来就认它们。"""
        with tempfile.TemporaryDirectory() as d:
            model = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "m_image_01.png"))
            report = library_health.scan([model])
            self.assertEqual(report["missing_cover"], [])

    def test_prune_keeps_valid_entries(self):
        with tempfile.TemporaryDirectory() as d:
            good = touch(os.path.join(d, "a.safetensors"))
            cover = touch(os.path.join(d, "a.cover.png"))
            index = {"a": cover, "b": os.path.join(d, "missing.png")}
            report = library_health.scan([good], cover_index=index)
            kept, removed = library_health.prune_cover_index(index, report)
            self.assertEqual(removed, 1)
            self.assertEqual(kept, {"a": cover})

    def test_empty_library_is_clean(self):
        report = library_health.scan([], roots=[])
        self.assertEqual(report["models"], 0)
        self.assertEqual(sum(report["counts"][key] for key in library_health.CATEGORIES[:3]), 0)


class HealthScanApiTests(unittest.TestCase):
    """webui.mm_health_scan 只做装配：报告来自 library_health，清理只动索引。"""

    def test_scan_reports_and_clean_only_touches_index(self):
        with tempfile.TemporaryDirectory() as d:
            model = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "ghost.civitai.info"))
            stale = os.path.join(d, "gone.png")
            api = webui.Api.__new__(webui.Api)
            api.cfg = dict(config.DEFAULTS, models_dir=d, models_dirs=[d])
            api.model_rows = [{"path": model}]
            with patch.object(config, "APP_DIR", d):
                webui._cover_index = {os.path.normcase(model): stale}
                webui._cover_index_dirty = False
                report = json.loads(api.mm_health_scan(True))
                self.assertTrue(report["ok"], report)
                self.assertEqual(report["counts"]["missing_cover"], 1)
                self.assertEqual(report["counts"]["stale_cover_index"], 1)
                cleaned = json.loads(api.mm_health_scan(False))
                self.assertEqual(cleaned["cleaned"], 1)
                self.assertEqual(webui._cover_index, {})
                self.assertEqual(cleaned["counts"]["stale_cover_index"], 0)
                webui._cover_index = None


if __name__ == "__main__":
    unittest.main()
