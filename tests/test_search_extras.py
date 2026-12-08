# -*- coding: utf-8 -*-
"""v12 N6：查询语法、保存的搜索与分页偏移。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_library
import model_index
import saved_searches
import search_tools
import webui


class FakeMediaLib:
    def __init__(self, items=None, total=None):
        self.items = list(items or [])
        self.total = len(self.items) if total is None else total
        self.filters = []

    def list_items(self, flt):
        self.filters.append(dict(flt))
        return {"items": list(self.items), "total": self.total}

    def list_tags(self):
        return []


class FakeDownloader:
    def get_history(self):
        return []


def make_api(rows=None, media=None, media_total=None):
    api = webui.Api.__new__(webui.Api)
    api.cfg = {}
    api.model_rows = list(rows or [])
    api.dl = FakeDownloader()
    api.get_tasks = lambda: []
    api._media_root_ids = lambda: []
    fake_media = FakeMediaLib(media, media_total)
    api._media_lib = lambda: fake_media
    api._workflow_usage_scan = lambda refresh=False: {"items": [], "warnings": []}
    return api, fake_media


class SearchSyntaxTests(unittest.TestCase):
    def test_parse_extracts_known_filters_and_keeps_quotes(self):
        parsed = search_tools.parse('type:lora base:"SD XL" author:alice alpha tag:"soft light"')
        self.assertEqual(parsed["filters"],
                         {"type": "lora", "base": "SD XL", "author": "alice",
                          "tag": "soft light"})
        self.assertEqual(parsed["text"], "alpha")

    def test_unknown_key_and_plain_text_stay_searchable(self):
        parsed = search_tools.parse("color:red alpha")
        self.assertEqual(parsed["filters"], {})
        self.assertEqual(parsed["text"], "color:red alpha")


class SavedSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "saved_searches.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_replaces_duplicate_query_and_remove(self):
        first = saved_searches.add(self.path, "Lora", "type:lora alpha")
        second = saved_searches.add(self.path, "Alpha", "Alpha")
        replaced = saved_searches.add(self.path, "Lora new", "type:lora alpha")
        rows = saved_searches.load(self.path)["items"]
        self.assertEqual([row["name"] for row in rows], ["Alpha", "Lora new"])
        self.assertEqual(replaced["id"], first["id"])
        renamed = saved_searches.rename(self.path, second["id"], "Alpha renamed")
        self.assertEqual(renamed["name"], "Alpha renamed")
        self.assertEqual(saved_searches.remove(self.path, second["id"]), 1)
        self.assertEqual([row["query"] for row in saved_searches.load(self.path)["items"]],
                         ["type:lora alpha"])

    def test_empty_query_is_rejected(self):
        with self.assertRaises(ValueError):
            saved_searches.add(self.path, "", "   ")


class SearchPagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "media.db")
        with open(self.db, "wb"):
            pass
        self.patches = [
            patch.object(media_library, "db_path", return_value=self.db),
            patch.object(model_index, "stats", return_value={"exists": False, "count": 0}),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_model_filter_and_offset(self):
        rows = [
            {"path": "D:/m/a.safetensors", "name": "alpha_a", "type": "LORA", "base": "SDXL"},
            {"path": "D:/m/b.safetensors", "name": "alpha_b", "type": "Checkpoint", "base": "SDXL"},
            {"path": "D:/m/c.safetensors", "name": "alpha_c", "type": "LORA", "base": "SD 1.5"},
        ]
        api, _ = make_api(rows=rows)
        raw = json.loads(api.global_search("alpha type:lora", kinds="models", limit=1))
        group = raw["groups"][0]
        self.assertEqual([item["title"] for item in group["items"]], ["alpha_a"])
        self.assertEqual(group["total"], 2)
        self.assertEqual(group["next_offset"], 1)
        second = json.loads(api.global_search("alpha type:lora", kinds="models",
                                             limit=1, offset=1))["groups"][0]
        self.assertEqual([item["title"] for item in second["items"]], ["alpha_c"])
        self.assertIsNone(second["next_offset"])

    def test_media_offset_is_forwarded(self):
        media = [{"id": 3, "filename": "alpha.png", "path": "D:/out/alpha.png"}]
        api, fake = make_api(media=media, media_total=9)
        raw = json.loads(api.global_search("alpha", kinds="media", limit=5, offset=5))
        self.assertEqual(fake.filters[0]["offset"], 5)
        self.assertEqual(fake.filters[0]["limit"], 5)
        self.assertEqual(raw["groups"][0]["next_offset"], 6)

    def test_api_saved_search_roundtrip(self):
        api, _ = make_api()
        api.saved_search_path = os.path.join(self.tmp.name, "saved.json")
        saved = api.saved_search_save("", "type:lora alpha", "")
        self.assertTrue(saved["ok"], saved)
        listed = api.saved_searches_list()
        self.assertEqual([row["query"] for row in listed["items"]], ["type:lora alpha"])
        removed = api.saved_search_delete(saved["item"]["id"])
        self.assertEqual(removed, {"ok": True, "removed": 1})
        self.assertEqual(api.saved_searches_list()["items"], [])


if __name__ == "__main__":
    unittest.main()
