# -*- coding: utf-8 -*-
"""订阅 API：本地行自动填 ID、同步检查、忽略版本与取消订阅。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


class FakeApi:
    def get_model(self, model_id):
        return {"id": int(model_id), "name": "Test", "modelVersions": [
            {"id": 22, "name": "v2", "publishedAt": "2026-02-01", "baseModel": "SDXL",
             "files": [{"primary": True, "sizeKB": 1024}]},
            {"id": 11, "name": "v1", "publishedAt": "2026-01-01", "baseModel": "SDXL",
             "files": [{"primary": True, "sizeKB": 1024}]},
        ]}


class ModelWatchApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"model_watch_enabled": True, "model_watch_interval_hours": 24,
                        "model_watch_include_early_access": False}
        self.api.api = FakeApi()
        self.api._model_watch_path = os.path.join(self.tmp.name, "model_watch.json")
        self.api._watch_state = {"running": False}
        self.api.model_rows = [{"path": "D:/m/a.safetensors", "name": "Test",
                                "modelId": "10", "verId": "11", "author": "alice"}]

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_check_ignore_remove(self):
        out = self.api.model_watch_add(path="D:/m/a.safetensors")
        self.assertTrue(out["ok"], out)
        item = out["subscription"]
        self.assertEqual(item["model_id"], "10")
        self.assertEqual(item["local_version_id"], "11")
        checked = self.api.model_watch_check(item["id"], wait=True)
        self.assertTrue(checked["ok"], checked)
        rows = self.api.model_watch_list()
        self.assertEqual(rows["total"], 1)
        self.assertEqual(rows["unread"], 1)
        update = rows["subscriptions"][0]["updates"][0]
        self.assertEqual(update["version_id"], "22")
        ignored = self.api.model_watch_ignore(item["id"], "22")
        self.assertTrue(ignored["ok"])
        self.assertEqual(self.api.model_watch_list()["unread"], 0)
        removed = self.api.model_watch_remove(item["id"])
        self.assertTrue(removed["ok"])
        self.assertEqual(self.api.model_watch_list()["total"], 0)


if __name__ == "__main__":
    unittest.main()
