# -*- coding: utf-8 -*-
"""存储中心 / 模型索引 RPC：扫描只读、迁移需显式路径、索引用新鲜数据。"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui

SHA = "a" * 64


class NextIterationApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app = base / "app"
        self.app.mkdir()
        self.root = base / "models"
        self.root.mkdir()
        self.dst = base / "models2"
        self.dst.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def api(self, rows, hashes=None):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": [str(self.root)], "models_dir": "",
                 "route_by_type": False, "archive_dir": ""}
        a.model_rows = rows
        a.mm_scan_state = {"running": False, "msg": "", "rows": []}
        data = model_integrity.empty_index()
        for path, sha in (hashes or {}).items():
            st = os.stat(path)
            data["entries"][model_integrity.norm_path(path)] = {
                "path": path, "size": int(st.st_size), "mtime": int(st.st_mtime_ns),
                "sha256": sha, "at": 0,
            }
        model_integrity.save_index(str(self.app / "model_hash_index.json"), data)
        return a

    def wait(self, api, timeout=5):
        deadline = time.time() + timeout
        while api.mm_progress.get("running") and time.time() < deadline:
            time.sleep(0.01)
        return api.mm_progress

    def make(self, name, content=b"x" * 8):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)

    def test_scan_status_and_duplicates(self):
        first = self.make("a.safetensors")
        second = self.make("sub/a.safetensors")
        rows = [{"path": first, "name": "a.safetensors", "size": 8},
                {"path": second, "name": "a.safetensors", "size": 8}]
        api = self.api(rows, {first: SHA, second: SHA})
        with patch.object(config, "APP_DIR", str(self.app)):
            status = json.loads(api.mm_storage("status"))
            started = json.loads(api.mm_storage("scan"))
            self.assertTrue(started["ok"], started)
            progress = self.wait(api)
        self.assertTrue(progress["result"]["ok"], progress)
        self.assertEqual(progress["result"]["duplicates"]["group_count"], 1)
        self.assertEqual(progress["result"]["totals"]["duplicate_bytes"], 8)
        self.assertTrue(status["ok"])
        self.assertIn("schedule", status)

    def test_move_plan_and_apply(self):
        path = self.make("a.safetensors")
        sidecar = Path(path).with_suffix(".civitai.info")
        sidecar.write_text("{}")
        rows = [{"path": path, "name": "a.safetensors", "size": 8}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            plan = json.loads(api.mm_storage("move_plan", {"src": str(self.root),
                                                           "dst": str(self.dst)}))
            self.assertTrue(plan["ok"], plan)
            self.assertTrue(plan["items"][0]["ok"])
            started = json.loads(api.mm_storage("move_apply", {
                "src": str(self.root), "dst": str(self.dst), "paths": [path]}))
            self.assertTrue(started["ok"], started)
            progress = self.wait(api)
        result = progress["result"]
        self.assertEqual(result["moved"], 1, result)
        target = self.dst / "a.safetensors"
        self.assertTrue(target.is_file())
        self.assertTrue((target.parent / "a.civitai.info").is_file())
        self.assertFalse(os.path.exists(path))
        log = json.loads((self.app / "storage_move_log.json").read_text(encoding="utf-8"))
        self.assertEqual(log[-1]["dest"], str(target))
        self.assertTrue(log[-1]["ok"])

    def test_index_rebuild_search_and_global_search(self):
        first = self.make("猫娘.safetensors")
        second = self.make("real.safetensors", b"y" * 9)
        rows = [{"path": first, "name": "猫娘.safetensors", "civitai_name": "Cat",
                 "base": "SDXL 1.0", "type": "LORA", "size": 8, "mtime": 1,
                 "info": {"tags": ["anime"]}},
                {"path": second, "name": "real.safetensors", "civitai_name": "Real",
                 "base": "SD 1.5", "type": "Checkpoint", "size": 9, "mtime": 2}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            built = json.loads(api.mm_storage("index_rebuild"))
            self.assertTrue(built["ok"], built)
            self.assertEqual(built["count"], 2)
            found = json.loads(api.mm_storage(
                "index_search", {"query": "猫娘", "filters": {}}))
            self.assertEqual(found["total"], 1)
            filtered = json.loads(api.mm_storage(
                "index_search", {"query": "", "filters": {"base": "SD 1.5"}}))
            self.assertEqual(filtered["total"], 1)
            global_result = json.loads(api.global_search("real", kinds="models"))
        group = [g for g in global_result["groups"] if g.get("kind") == "models"][0]
        self.assertEqual(group["total"], 1)
        self.assertEqual(group["items"][0]["path"], second)


if __name__ == "__main__":
    unittest.main()
