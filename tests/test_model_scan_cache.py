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
import name_alias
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


class ScanNameAliasTests(unittest.TestCase):
    """扫描行的中文显示名来自 `<主干>.cft.json`；侧车一变，缓存行必须失效重读。"""

    def wait(self, api, timeout=20):
        import time
        deadline = time.monotonic() + timeout
        while api.get_scan_state()["running"] and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(api.get_scan_state()["running"])

    def scan(self, api):
        self.assertTrue(api.scan_models()["started"])
        self.wait(api)
        return json.loads(api.get_scan_rows())

    def test_scan_rows_carry_sidecar_name_zh_and_refresh_on_change(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            model = root / "white_dragon_girl.safetensors"
            model.write_bytes(b"x")
            info = root / "shared.info.json"
            info.write_text(json.dumps({"type": "LORA", "name": "White Dragon Girl"}), encoding="utf-8")
            files = [{"path": str(model), "rel": model.name, "name": model.name, "size": 1, "mtime": 1}]
            with patch.object(config, "APP_DIR", str(root / "app")),                  patch.object(webui.model_manager, "scan_models", return_value=files),                  patch.object(webui.model_manager, "find_info_file", return_value=str(info)):
                api = webui.Api.__new__(webui.Api)
                api.cfg = dict(config.DEFAULTS, models_dir=d, models_dirs=[d])
                api.model_rows = []
                api.mm_scan_state = {"running": False, "rows": [], "msg": ""}
                self.assertEqual(self.scan(api)[0]["name_zh"], "")
                name_alias.record_translation(str(model), "White Dragon Girl", "白龙娘")
                self.assertEqual(self.scan(api)[0]["name_zh"], "白龙娘")


if __name__ == "__main__":
    unittest.main()
