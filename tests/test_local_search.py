# -*- coding: utf-8 -*-
"""统一本地检索：字段命中、过滤、中文、过期标记、缺失索引不伪成功。"""
import os
import tempfile
import unittest

import local_search


class LocalSearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "local_search.sqlite3")
        docs = [
            {"kind": "models", "key": "m1", "title": "White Hair Red Eyes LoRA",
             "path": "D:/models/white.safetensors", "type": "LORA", "base": "SDXL",
             "author": "alice", "tags": "白发\x1f红瞳", "prompt": "",
             "notes": "夜色里的银发角色", "model_id": "1", "mtime": 10},
            {"kind": "media", "key": "i1", "title": "night.png", "path": "D:/out/night.png",
             "type": "image", "base": "SDXL", "author": "alice",
             "tags": "夜景", "prompt": "silver hair, red eyes, night city",
             "notes": "", "mtime": 20},
            {"kind": "workflows", "key": "w1", "title": "anima-workflow.json",
             "path": "D:/wf/anima-workflow.json", "workflow": "KSampler CheckpointLoader",
             "mtime": 5},
            {"kind": "downloads", "key": "d1", "title": "failed.safetensors",
             "path": "D:/models/failed.safetensors", "error": "HTTP 429 quota",
             "mtime": 4},
        ]
        out = local_search.rebuild(self.path, docs, signature="sig-1", now=100)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["count"], 4)

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_prompt_and_explain_fields(self):
        out = local_search.search(self.path, "silver hair", signature="sig-1")
        self.assertTrue(out["ok"])
        self.assertEqual(out["total"], 1)
        self.assertEqual(out["results"][0]["kind"], "media")
        self.assertIn("prompt", out["results"][0]["matched_fields"])
        self.assertIn("silver hair", out["results"][0]["snippet"])

    def test_chinese_notes_and_tags(self):
        out = local_search.search(self.path, "银发", signature="sig-1")
        self.assertEqual(out["total"], 1)
        self.assertIn("notes", out["results"][0]["matched_fields"])
        out = local_search.search(self.path, "tag:红瞳", signature="sig-1")
        self.assertEqual(out["total"], 1)
        self.assertEqual(out["results"][0]["title"], "White Hair Red Eyes LoRA")

    def test_filters_and_workflow_and_error(self):
        out = local_search.search(self.path, "type:image 夜景", signature="sig-1")
        self.assertEqual(out["total"], 1)
        out = local_search.search(self.path, "KSampler", kinds=["workflows"], signature="sig-1")
        self.assertEqual(out["total"], 1)
        out = local_search.search(self.path, "429", kinds=["downloads"], signature="sig-1")
        self.assertEqual(out["total"], 1)
        self.assertIn("error", out["results"][0]["matched_fields"])

    def test_stale_and_missing_are_explicit(self):
        out = local_search.search(self.path, "night", signature="sig-2")
        self.assertTrue(out["stale"])
        self.assertTrue(out["warnings"])
        missing = local_search.search(os.path.join(self.tmp.name, "none.sqlite3"), "night")
        self.assertFalse(missing["exists"])
        self.assertTrue(missing["stale"])


if __name__ == "__main__":
    unittest.main()
