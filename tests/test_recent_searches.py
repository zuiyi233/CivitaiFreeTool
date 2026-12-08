# -*- coding: utf-8 -*-
"""v13 N6：最近搜索只存查询文本、去重且有上限。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recent_searches
import webui


class RecentSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "recent.json")

    def test_record_dedupes_and_caps(self):
        for index in range(15):
            recent_searches.record(self.path, "query %d" % index)
        rows = recent_searches.load(self.path)
        self.assertEqual(len(rows), recent_searches.MAX)
        self.assertEqual(rows[0], "query 14")
        recent_searches.record(self.path, "query 10")
        self.assertEqual(recent_searches.load(self.path)[0], "query 10")
        self.assertEqual(len(recent_searches.load(self.path)), recent_searches.MAX)

    def test_clear_and_api_roundtrip(self):
        api = webui.Api.__new__(webui.Api)
        api.recent_search_path = self.path
        recent_searches.record(self.path, "alpha")
        listed = api.recent_searches_list()
        self.assertEqual(listed["items"], ["alpha"])
        self.assertTrue(api.recent_searches_clear()["ok"])
        self.assertEqual(api.recent_searches_list()["items"], [])


if __name__ == "__main__":
    unittest.main()
