# -*- coding: utf-8 -*-
"""扩展批量依赖交接：来源页只留 C 站 URL/标题，不写正文/凭据。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


class DependencyHandoffTests(unittest.TestCase):
    def make_api(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {}
        a._pending_dep_request = None
        a._dep_req_rev = 0
        a._dep_req_at = 0.0
        return a

    def test_pages_are_cleaned_deduped_and_returned(self):
        a = self.make_api()
        raw = a.set_pending_dependency_request([
            {"name": "alpha.safetensors", "modelId": 101, "modelVersionId": 1001},
        ], "extension", [
            {"url": "https://civitai.com/models/101/a?modelVersionId=1001&token=SECRET&utm_source=x",
             "title": "Alpha | Civitai"},
            {"url": "https://civitai.com/models/101/a?modelVersionId=1001", "title": "duplicate"},
            {"url": "https://civitai.red/images/9001?utm_campaign=y", "title": "Civitai | Image"},
            {"url": "https://evil.example/models/1", "title": "bad"},
            {"url": "https://user:pass@civitai.com/models/2", "title": "creds"},
            {"url": "javascript:alert(1)", "title": "js"},
        ])
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["page_count"], 2)
        self.assertEqual([p["url"] for p in raw["pages"]], [
            "https://civitai.com/models/101/a?modelVersionId=1001",
            "https://civitai.red/images/9001",
        ])
        self.assertEqual([p["title"] for p in raw["pages"]], ["Alpha", "Image"])
        text = json.dumps(raw)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("utm_source", text)
        self.assertNotIn("evil.example", text)
        got = a.get_pending_dependency_request()
        self.assertEqual(got["pages"], raw["pages"])
        self.assertGreaterEqual(got["rev"], 1)

    def test_pages_string_and_invalid_shape(self):
        a = self.make_api()
        raw = a.set_pending_dependency_request(
            ["alpha.safetensors"], "extension",
            json.dumps([{"url": "https://www.civitai.red/models/1?fileId=9", "title": "x"}]))
        self.assertEqual(raw["pages"][0]["url"], "https://www.civitai.red/models/1?fileId=9")
        bad = a.set_pending_dependency_request(["alpha.safetensors"], "extension", {"url": "x"})
        self.assertTrue(bad["ok"])
        self.assertEqual(bad["pages"], [])
        self.assertTrue(any("数组" in w for w in bad["warnings"]))

    def test_pages_cap_at_50(self):
        a = self.make_api()
        pages = [{"url": "https://civitai.com/models/%d" % (i + 1), "title": "m%d" % i}
                 for i in range(60)]
        raw = a.set_pending_dependency_request(["alpha.safetensors"], "extension", pages)
        self.assertEqual(len(raw["pages"]), 50)
        self.assertTrue(any("50" in w for w in raw["warnings"]))

    def test_no_pages_keeps_old_shape(self):
        a = self.make_api()
        raw = a.set_pending_dependency_request([{"name": "alpha.safetensors",
                                                 "modelVersionId": 2}], "extension")
        self.assertEqual(raw["pages"], [])
        self.assertEqual(raw["page_count"], 0)
        self.assertEqual(raw["count"], 1)


if __name__ == "__main__":
    unittest.main()
