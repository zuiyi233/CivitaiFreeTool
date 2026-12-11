# -*- coding: utf-8 -*-
"""资源库服务端分页（get_scan_library_page）：扩展弹层只拉当前页，搜索/类型/排序在服务端做。"""
import json
import unittest

import webui


ROWS = [
    {"path": "D:/a.safetensors", "name": "Alpha", "size": 300, "mtime": 3,
     "type": "LORA", "type_filter": "LORA", "base": "SDXL", "trainedWords": ["cat"],
     "civitai_name": "Alpha LoRA"},
    {"path": "D:/b.safetensors", "name": "Beta", "size": 100, "mtime": 1,
     "type": "Checkpoint", "type_filter": "Checkpoint", "base": "Flux", "trainedWords": [],
     "civitai_name": "Beta CKPT"},
    {"path": "D:/c.safetensors", "name": "Gamma", "size": 200, "mtime": 2,
     "type": "LORA", "type_filter": "LORA", "base": "SDXL", "trainedWords": ["dog"],
     "civitai_name": "Gamma LoRA"},
]


class ScanLibraryPageTests(unittest.TestCase):
    def setUp(self):
        self.api = webui.Api.__new__(webui.Api)
        self.api.mm_scan_state = {"rows": [dict(row) for row in ROWS]}
        self.api.model_rows = self.api.mm_scan_state["rows"]

    def test_slices_with_total_and_types(self):
        page = self.api.get_scan_library_page(0, 2, "", "", "recent")
        self.assertTrue(page["ok"])
        self.assertEqual(page["total"], 3)
        self.assertEqual([row["path"] for row in page["rows"]], ["D:/a.safetensors", "D:/c.safetensors"])
        self.assertEqual(page["types"], ["Checkpoint", "LORA"])
        second = self.api.get_scan_library_page(2, 2, "", "", "recent")
        self.assertEqual([row["path"] for row in second["rows"]], ["D:/b.safetensors"])

    def test_query_matches_words_and_fields(self):
        page = self.api.get_scan_library_page(0, 10, "dog", "", "recent")
        self.assertEqual([row["name"] for row in page["rows"]], ["Gamma"])
        page = self.api.get_scan_library_page(0, 10, "beta", "", "recent")
        self.assertEqual([row["name"] for row in page["rows"]], ["Beta"])

    def test_type_filter_and_name_sort(self):
        page = self.api.get_scan_library_page(0, 10, "", "LORA", "name")
        self.assertEqual([row["name"] for row in page["rows"]], ["Alpha", "Gamma"])
        page = self.api.get_scan_library_page(0, 10, "", "", "size")
        self.assertEqual([row["name"] for row in page["rows"]], ["Alpha", "Gamma", "Beta"])

    def test_limits_are_bounded(self):
        page = self.api.get_scan_library_page(-5, 999, "", "", "recent")
        self.assertEqual(page["offset"], 0)
        self.assertEqual(page["limit"], 200)
        self.assertEqual(len(page["rows"]), 3)

    def test_get_scan_rows_still_returns_full_json(self):
        rows = json.loads(self.api.get_scan_rows())
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["civitai_name"], "Alpha LoRA")


if __name__ == "__main__":
    unittest.main()
