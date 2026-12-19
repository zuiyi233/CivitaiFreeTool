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


class DownloadTimestampTests(unittest.TestCase):
    """模型行的 downloaded_at 来自下载历史（可信），旧文件回退 mtime 并标明来源。"""

    def api(self, history):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        api.dl = type("DL", (), {"get_history": lambda self: history})()
        return api

    def test_downloaded_at_uses_done_history_and_falls_back_to_mtime(self):
        downloaded = os.path.join("D:", "models", "loras", "new.safetensors")
        legacy = os.path.join("D:", "models", "checkpoints", "old.safetensors")
        history = [
            {"status": "done", "file_path": downloaded, "finished_at": 1766000000,
             "verification_status": "verified"},
            {"status": "done", "file_path": downloaded, "finished_at": 1766100000,
             "verification_status": "verified"},
            {"status": "error", "file_path": downloaded, "finished_at": 1766200000},
            {"status": "done", "file_path": downloaded, "finished_at": 1766300000,
             "verification_status": "mismatch"},
        ]
        api = self.api(history)
        api.mm_scan_state = {"rows": [
            {"path": downloaded, "name": "new.safetensors", "size": 10, "mtime": 1700000000,
             "type": "LORA", "type_filter": "LORA"},
            {"path": legacy, "name": "old.safetensors", "size": 20, "mtime": 1700000100,
             "type": "Checkpoint", "type_filter": "Checkpoint"},
        ]}
        api.model_rows = api.mm_scan_state["rows"]
        rows = {row["path"]: row for row in api._scan_rows_payload()}
        self.assertEqual(rows[downloaded]["downloaded_at"], 1766100000)
        self.assertEqual(rows[downloaded]["downloaded_src"], "history")
        self.assertEqual(rows[legacy]["downloaded_at"], 1700000100)
        self.assertEqual(rows[legacy]["downloaded_src"], "mtime")

    def test_history_changes_are_visible_without_rescanning(self):
        path = os.path.join("D:", "models", "loras", "new.safetensors")
        history = [{"status": "done", "file_path": path, "finished_at": 1766000000}]
        api = self.api(history)
        api.mm_scan_state = {"rows": [{"path": path, "name": "new", "mtime": 1700000000}]}
        api.model_rows = api.mm_scan_state["rows"]
        self.assertEqual(api._scan_rows_payload()[0]["downloaded_at"], 1766000000)
        history.append({"status": "done", "file_path": path, "finished_at": 1766200000})
        self.assertEqual(api._scan_rows_payload()[0]["downloaded_at"], 1766200000)

    def test_history_index_is_cached_by_downloader_revision(self):
        path = os.path.join("D:", "models", "loras", "new.safetensors")
        history = [{"status": "done", "file_path": path, "finished_at": 1766000000, "total": 100}]

        class DL:
            history_revision = 1

            def __init__(self):
                self.calls = 0

            def get_history(self):
                self.calls += 1
                return list(history)

        dl = DL()
        api = webui.Api.__new__(webui.Api)
        api.dl = dl
        api.mm_scan_state = {"rows": [{"path": path, "name": "new", "size": 100, "mtime": 1700000000}]}
        api.model_rows = api.mm_scan_state["rows"]
        self.assertEqual(api._scan_rows_payload()[0]["downloaded_at"], 1766000000)
        self.assertEqual(api._scan_rows_payload()[0]["downloaded_at"], 1766000000)
        self.assertEqual(dl.calls, 1)

        history.append({"status": "done", "file_path": path, "finished_at": 1766100000, "total": 100})
        dl.history_revision = 2
        row = api._scan_rows_payload()[0]
        self.assertEqual(dl.calls, 2)
        self.assertEqual(row["downloaded_at"], 1766100000)
        self.assertTrue(row["downloaded_redownloaded"])
        self.assertEqual(api._scan_rows_payload()[0]["downloaded_at"], 1766100000)
        self.assertEqual(dl.calls, 2)

    def test_replaced_file_falls_back_to_mtime_and_marks_flags(self):
        path = os.path.join("D:", "models", "loras", "new.safetensors")
        history = [{"status": "done", "file_path": path, "finished_at": 1766000000, "total": 100}]
        api = self.api(history)
        api.mm_scan_state = {"rows": [{"path": path, "name": "new", "size": 100, "mtime": 1766000000}]}
        api.model_rows = api.mm_scan_state["rows"]
        trusted = api._scan_rows_payload()[0]
        self.assertEqual(trusted["downloaded_src"], "history")
        self.assertEqual(trusted["downloaded_at"], 1766000000)
        self.assertFalse(trusted["downloaded_replaced"])
        self.assertFalse(trusted["downloaded_redownloaded"])

        # 同路径文件大小与历史 total 不一致：视为下载后被替换，回退 mtime
        api.mm_scan_state["rows"][0].update(size=200, mtime=1766500000)
        replaced = api._scan_rows_payload()[0]
        self.assertTrue(replaced["downloaded_replaced"])
        self.assertEqual(replaced["downloaded_src"], "mtime")
        self.assertEqual(replaced["downloaded_at"], 1766500000)

        # 文件 mtime 晚于 finished_at 超过允许偏差（120 秒）同样视为替换
        api.mm_scan_state["rows"][0].update(size=100, mtime=1766000121)
        late = api._scan_rows_payload()[0]
        self.assertTrue(late["downloaded_replaced"])
        self.assertEqual(late["downloaded_src"], "mtime")
        self.assertEqual(late["downloaded_at"], 1766000121)

        api.mm_scan_state["rows"][0].update(mtime=1766000100)
        skew = api._scan_rows_payload()[0]
        self.assertFalse(skew["downloaded_replaced"])
        self.assertEqual(skew["downloaded_src"], "history")

    def test_redownloaded_counts_only_valid_done_rows(self):
        path = os.path.join("D:", "models", "loras", "twice.safetensors")
        history = [
            {"status": "done", "file_path": path, "finished_at": 1766000000, "total": 100},
            {"status": "error", "file_path": path, "finished_at": 1766050000, "total": 100},
            {"status": "done", "file_path": path, "finished_at": 1766100000, "total": 100},
            {"status": "done", "file_path": path, "finished_at": 1766200000,
             "verification_status": "mismatch", "total": 100},
            {"status": "done", "file_path": path, "finished_at": 1766300000000, "total": 100},
        ]
        api = self.api(history)
        api.mm_scan_state = {"rows": [{"path": path, "name": "twice", "size": 100, "mtime": 1700000000}]}
        api.model_rows = api.mm_scan_state["rows"]
        row = api._scan_rows_payload()[0]
        self.assertTrue(row["downloaded_redownloaded"])
        self.assertEqual(row["downloaded_at"], 1766300000.0)

    def test_library_page_recent_sort_uses_downloaded_at(self):
        newer_file = os.path.join("D:", "models", "loras", "a.safetensors")
        newer_download = os.path.join("D:", "models", "loras", "b.safetensors")
        api = self.api([{"status": "done", "file_path": newer_download, "finished_at": 1766500000}])
        api.mm_scan_state = {"rows": [
            {"path": newer_file, "name": "a", "mtime": 1766400000, "type_filter": "LORA"},
            {"path": newer_download, "name": "b", "mtime": 1600000000, "type_filter": "LORA"},
        ]}
        api.model_rows = api.mm_scan_state["rows"]
        page = api.get_scan_library_page(0, 80, "", "", "recent")
        self.assertEqual([row["name"] for row in page["rows"]], ["b", "a"])


if __name__ == "__main__":
    unittest.main()
