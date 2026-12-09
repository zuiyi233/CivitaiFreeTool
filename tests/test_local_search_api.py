# -*- coding: utf-8 -*-
"""统一索引接入全局检索：命中字段、过期回退、离线构建。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_search
import media_library
import model_index
import webui


class FakeMedia:
    def __init__(self):
        self.tags = [{"id": 7, "name": "夜景"}]

    def stats(self):
        return {"total": 1}

    def last_scan_at(self):
        return 10

    def search_documents(self, limit=100000):
        return [{"id": 1, "path": "D:/out/night.png", "filename": "night.png",
                 "kind": "image", "size": 10, "mtime": 20, "checkpoint": "SDXL",
                 "prompt": "silver hair, red eyes", "negative": "", "search_text": "",
                 "tags": "夜景", "starred": False}]

    def list_tags(self):
        return list(self.tags)


class FakeDl:
    def get_history(self):
        return [{"id": "t1", "filename": "bad.safetensors", "dest_dir": "D:/m",
                 "file_path": "D:/m/bad.safetensors", "status": "error",
                 "error": "HTTP 429 quota", "finished_at": 30, "model_id": "1",
                 "version_id": "2"}]


class LocalSearchApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "local_search.sqlite3")
        self.media_db = os.path.join(self.tmp.name, "media.db")
        Path(self.media_db).write_bytes(b"")
        self.patch = patch.object(local_search, "db_path", return_value=self.db)
        self.patch.start()
        self.patch_media = patch.object(media_library, "db_path", return_value=self.media_db)
        self.patch_media.start()
        self.patch_index = patch.object(model_index, "db_path",
                                        return_value=os.path.join(self.tmp.name, "none.sqlite3"))
        self.patch_index.start()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {}
        self.api.model_rows = [{
            "path": "D:/m/white.safetensors", "name": "White Hair LoRA",
            "type": "LORA", "base": "SDXL", "author": "alice",
            "tags": ["白发"], "trainedWords": ["white hair"], "mtime": 40,
            "modelId": "1", "verId": "2",
        }]
        self.api.dl = FakeDl()
        self.api._media_lib = lambda: FakeMedia()
        self.api._workflow_usage_scan = lambda refresh=False: {
            "items": [{"path": "D:/wf/a.json", "title": "anima.json", "models": ["a.safetensors"],
                       "node_types": ["KSampler"], "mtime": 5, "error": ""}],
            "scanned_at": 10,
        }

    def tearDown(self):
        self.patch_index.stop()
        self.patch_media.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def test_rebuild_then_global_search_uses_index_and_explains(self):
        out = self.api.search_index_rebuild(wait=True)
        self.assertTrue(out["ok"], out)
        status = self.api.search_index_status()
        self.assertTrue(status["exists"])
        self.assertFalse(status["stale"], status)
        raw = json.loads(self.api.global_search("silver hair"))
        self.assertTrue(raw["index"]["used"], raw)
        self.assertEqual(raw["total"], 1)
        item = raw["groups"][0]["items"][0]
        self.assertEqual(item["action"], "media")
        self.assertIn("prompt", item["matched_fields"])

    def test_signature_same_before_and_after_model_rows_load(self):
        stats = {"exists": True, "count": 1, "built_at": 111}
        with patch.object(model_index, "db_path", return_value="fake.sqlite3"),                 patch.object(model_index, "stats", return_value=stats):
            before = self.api._local_search_signature()
            self.api.model_rows = []
            after = self.api._local_search_signature()
            self.assertEqual(before, after)
            stats["built_at"] = 999
            self.assertEqual(after, self.api._local_search_signature())

    def test_workflow_cache_loss_does_not_mark_index_stale(self):
        self.api.search_index_rebuild(wait=True)
        self.api._workflow_usage_cache = None
        status = self.api.search_index_status()
        self.assertTrue(status["exists"])
        self.assertFalse(status["stale"], status)

    def test_stale_index_falls_back_with_warning(self):
        self.api.search_index_rebuild(wait=True)
        self.api.model_rows[0]["mtime"] = 99
        raw = json.loads(self.api.global_search("white"))
        self.assertFalse(raw["index"]["used"])
        self.assertTrue(any("过期" in text for text in raw["warnings"]))


if __name__ == "__main__":
    unittest.main()
