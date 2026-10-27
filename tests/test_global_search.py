# -*- coding: utf-8 -*-
"""全局检索：参数清洗、类型过滤、分组上限、注入样式输入与只读边界。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_library
import webui


class FakeMediaLib:
    def __init__(self, items=None, tags=None, fail=False):
        self.items = list(items or [])
        self.tags = list(tags or [])
        self.fail = fail
        self.filters = []

    def list_items(self, flt):
        self.filters.append(dict(flt))
        if self.fail:
            raise RuntimeError("fts 表损坏")
        return {"items": list(self.items), "total": len(self.items)}

    def list_tags(self):
        return list(self.tags)


class FakeDownloader:
    def __init__(self, history=None):
        self.history = list(history or [])

    def get_history(self):
        return list(self.history)


def make_api(rows=None, tasks=None, history=None, media=None, tags=None,
             workflows=None, media_fail=False):
    api = webui.Api.__new__(webui.Api)
    api.cfg = {}
    api.model_rows = list(rows or [])
    api.dl = FakeDownloader(history)
    api.get_tasks = lambda: list(tasks or [])
    api._media_root_ids = lambda: []
    fake_media = FakeMediaLib(media, tags, fail=media_fail)
    api._media_lib = lambda: fake_media
    api._workflow_usage_scan = lambda refresh=False: {
        "items": list(workflows or []), "files": len(workflows or []),
        "dirs": [], "truncated": False, "warnings": [], "errors": [],
        "history_count": 0, "scanned_at": 0, "cache": {},
    }
    return api, fake_media


class GlobalSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "media_library.db")
        with open(self.db, "wb") as handle:
            handle.write(b"")
        self.patches = [patch.object(media_library, "db_path", return_value=self.db)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_empty_query_returns_hint_without_scanning(self):
        calls = []
        api, fake = make_api(rows=[{"path": "D:/m/a.safetensors", "name": "a.safetensors"}])
        api._workflow_usage_scan = lambda refresh=False: calls.append(refresh) or {"items": []}
        raw = json.loads(api.global_search("   \x00  "))
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["query"], "")
        self.assertEqual(raw["groups"], [])
        self.assertEqual(raw["total"], 0)
        self.assertIn("输入关键词", raw["hint"])
        self.assertEqual(calls, [])
        self.assertEqual(fake.filters, [])

    def test_query_is_trimmed_and_capped_at_100_chars(self):
        api, _ = make_api()
        raw = json.loads(api.global_search("x" * 500))
        self.assertEqual(len(raw["query"]), 100)
        raw = json.loads(api.global_search("  loose.safetensors  "))
        self.assertEqual(raw["query"], "loose.safetensors")

    def test_groups_filter_and_limits(self):
        rows = [
            {"path": "D:/models/Alpha.safetensors", "name": "Alpha.safetensors",
             "type": "LORA", "base": "SD 1.5", "ver": "v2", "civitai_name": "Alpha Style",
             "trainedWords": ["alpha_style"]},
            {"path": "D:/models/beta.safetensors", "name": "beta.safetensors"},
            {"path": "D:/models/gamma.safetensors", "name": "gamma.safetensors"},
        ]
        media = [
            {"id": 7, "filename": "alpha_render.png", "path": "D:/out/alpha_render.png",
             "kind": "image", "ext": ".png", "checkpoint": "alpha.safetensors",
             "snippet": "a portrait", "tags": [{"id": 1, "name": "alpha"}]},
        ]
        workflows = [
            {"path": "D:/wf/alpha_flow.json", "title": "alpha_flow.json",
             "source": "directory", "node_count": 12,
             "models": [{"name": "Alpha.safetensors"}], "error": ""},
            {"path": "D:/wf/other.json", "title": "other.json",
             "source": "directory", "node_count": 1, "models": [], "error": ""},
        ]
        tasks = [
            {"id": "t1", "filename": "alpha_task.safetensors", "status": "downloading",
             "dest_dir": "D:/models", "modelName": "Alpha", "versionName": "v2"},
        ]
        history = [
            {"id": "h1", "filename": "alpha_old.safetensors", "status": "done",
             "dest_dir": "D:/models", "modelName": "Alpha"},
        ]
        tags = [{"id": 1, "name": "alpha", "count": 3},
                {"id": 2, "name": "beta", "count": 1}]
        api, fake = make_api(rows=rows, tasks=tasks, history=history,
                             media=media, tags=tags, workflows=workflows)

        raw = json.loads(api.global_search("alpha"))
        self.assertEqual([group["kind"] for group in raw["groups"]],
                         ["models", "media", "workflows", "downloads", "tags"])
        counts = {group["kind"]: len(group["items"]) for group in raw["groups"]}
        self.assertEqual(counts, {"models": 1, "media": 1, "workflows": 1,
                                  "downloads": 2, "tags": 1})
        self.assertEqual(raw["total"], 6)
        self.assertFalse(raw["truncated"])

        calls_before = len(fake.filters)
        only = json.loads(api.global_search("alpha", kinds="models,tags"))
        self.assertEqual([group["kind"] for group in only["groups"]], ["models", "tags"])
        self.assertEqual(len(fake.filters), calls_before)   # 未选 media 不碰资源库

        bad = json.loads(api.global_search("alpha", kinds="bogus"))
        self.assertTrue(bad["ok"])
        self.assertEqual(bad["groups"], [])
        self.assertIn("没有可搜索的类型", bad["hint"])

    def test_per_group_limit_and_total_cap(self):
        rows = [{"path": "D:/models/p%d.safetensors" % i,
                 "name": "people_%03d.safetensors" % i} for i in range(120)]
        api, _ = make_api(rows=rows)
        raw = json.loads(api.global_search("people", limit=20))
        self.assertEqual(len(raw["groups"][0]["items"]), 20)
        self.assertEqual(raw["groups"][0]["total"], 120)
        self.assertTrue(raw["truncated"])

        media = [{"id": i, "filename": "people_%03d.png" % i,
                  "path": "D:/out/people_%03d.png" % i} for i in range(60)]
        workflows = [{"path": "D:/wf/people_%03d.json" % i,
                      "title": "people_%03d.json" % i, "node_count": 1,
                      "models": [], "error": ""} for i in range(60)]
        tasks = [{"id": "t%d" % i, "filename": "people_%03d.safetensors" % i,
                  "status": "done", "dest_dir": "D:/m"} for i in range(60)]
        api, _ = make_api(rows=rows, media=media, workflows=workflows, tasks=tasks,
                          tags=[{"id": 1, "name": "people", "count": 1}])
        raw = json.loads(api.global_search("people", limit=100))
        self.assertEqual(raw["total"], 100)
        self.assertTrue(raw["truncated"])
        self.assertEqual(sum(len(group["items"]) for group in raw["groups"]), 100)

    def test_injection_style_query_is_passed_as_data(self):
        media = [{"id": 1, "filename": "quote.png", "path": "D:/out/quote.png"}]
        api, fake = make_api(media=media)
        text = "\" OR 1=1; DROP TABLE items; --"
        raw = json.loads(api.global_search(text))
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(fake.filters[0]["q"], text)
        # 查询原样交给资源库的参数绑定层，不在检索层拼 SQL 或改写输入
        self.assertEqual(raw["query"], text)

    def test_media_failure_is_a_warning_not_a_crash(self):
        api, fake = make_api(rows=[{"path": "D:/models/alpha.safetensors",
                                    "name": "alpha.safetensors"}],
                             media=[{"id": 1, "filename": "alpha.png",
                                     "path": "D:/out/alpha.png"}],
                             media_fail=True)
        raw = json.loads(api.global_search("alpha"))
        self.assertTrue(raw["ok"], raw)
        self.assertEqual([group["kind"] for group in raw["groups"]], ["models"])
        self.assertTrue(any("资源库检索失败" in warning for warning in raw["warnings"]))
        self.assertEqual(fake.filters[0]["q"], "alpha")

    def test_missing_media_index_is_skipped_with_warning(self):
        self.patches[0].stop()
        api, fake = make_api(rows=[{"path": "D:/models/alpha.safetensors",
                                    "name": "alpha.safetensors"}])
        with patch.object(media_library, "db_path",
                          return_value=os.path.join(self.tmp.name, "missing.db")):
            raw = json.loads(api.global_search("alpha"))
        self.assertTrue(raw["ok"], raw)
        self.assertEqual([group["kind"] for group in raw["groups"]], ["models"])
        self.assertTrue(any("还没有索引" in warning for warning in raw["warnings"]))
        self.assertEqual(fake.filters, [])
        self.patches[0].start()                     # tearDown 仍需停止该 patch


if __name__ == "__main__":
    unittest.main()
