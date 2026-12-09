# -*- coding: utf-8 -*-
"""模型扫描快照：启动先读旧行，根不一致/损坏文件一律不用。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import webui


class ModelScanSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patch = patch.object(config, "APP_DIR", str(self.root))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.dl = object()
        api._model_scan_cache = {}
        api._model_inventory = None
        api._mm_dirty = False
        api.mm_scan_state = {"running": False, "rows": [], "msg": ""}
        api._model_scan_roots_key = lambda: [os.path.normcase(str(self.root / "models"))]
        def apply_visibility():
            api.mm_scan_state["rows"] = list(api._model_inventory or [])
        api._apply_model_visibility = apply_visibility
        return api

    def test_round_trip_uses_same_root_set(self):
        api = self.api()
        row = {"path": str(self.root / "models" / "a.safetensors"),
               "name": "a.safetensors", "type": "LORA", "info": {"name": "A"}}
        api._model_scan_cache = {row["path"]: ((1, 2, "", 0, 0), row)}
        self.assertTrue(api._save_model_scan_snapshot())
        other = self.api()
        self.assertTrue(other._load_model_scan_snapshot())
        self.assertEqual(other._model_inventory[0]["name"], "a.safetensors")
        self.assertTrue(other._mm_dirty)
        self.assertEqual(other.mm_scan_state["rows"][0]["path"], row["path"])

    def test_root_change_and_broken_file_are_ignored(self):
        api = self.api()
        row = {"path": str(self.root / "models" / "a.safetensors"), "name": "a"}
        api._model_scan_cache = {row["path"]: ((1,), row)}
        self.assertTrue(api._save_model_scan_snapshot())
        changed = self.api()
        changed._model_scan_roots_key = lambda: [os.path.normcase(str(self.root / "other"))]
        self.assertFalse(changed._load_model_scan_snapshot())
        path = os.path.join(str(self.root), webui.MODEL_SCAN_CACHE_NAME)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        broken = self.api()
        self.assertFalse(broken._load_model_scan_snapshot())


if __name__ == "__main__":
    unittest.main()
