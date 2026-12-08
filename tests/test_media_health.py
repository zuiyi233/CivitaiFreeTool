# -*- coding: utf-8 -*-
"""v12 N5：媒体健康汇总、根目录重链与孤儿海报回收门禁。"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_library
import webui


class FakeLib:
    def __init__(self):
        self.relinked = None

    def stats(self):
        return {"total": 10, "missing": 2, "no_meta": 1}

    def image_rows_for_duplicates(self):
        return [
            {"path": "D:/media/a.png", "size": 100, "width": 512, "height": 512},
            {"path": "D:/media/b.png", "size": 100, "width": 512, "height": 512},
            {"path": "D:/media/c.png", "size": 200, "width": 512, "height": 512},
        ]

    def relink_moved_roots(self, ids):
        self.relinked = list(ids)
        return 3


def make_api():
    api = webui.Api.__new__(webui.Api)
    api.cfg = {}
    fake = FakeLib()
    api._media_lib = lambda: fake
    api._media_roots = lambda: ["D:/media"]
    api.lib_missing_plan = lambda: {
        "ok": True, "total": 2, "stats": {"relinkable": 1, "ambiguous": 1, "none": 0},
        "warnings": ["只列出最近 1 条"], "truncated": True}
    api.media_cache_plan = lambda: json.dumps({
        "ok": True,
        "orphans": {"posters": [{"path": "D:/app/media_posters/a.jpg", "size": 10}], "images": []},
        "totals": {"bytes": 10, "posters": 1}, "warnings": ["海报扫描完成"]})
    calls = []
    api.media_cache_recycle = lambda paths, confirm: calls.append((list(paths), bool(confirm))) or {
        "ok": True, "moved": len(paths), "need_confirm": not confirm}
    return api, fake, calls


class MediaHealthTests(unittest.TestCase):
    def test_report_combines_missing_and_cache_without_writing(self):
        api, fake, calls = make_api()
        with patch.object(media_library, "root_id", return_value="root-1"):
            report = api.media_health_report()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["stats"], {"total": 10, "missing": 2, "no_meta": 1})
        self.assertEqual(report["missing"]["total"], 2)
        self.assertEqual(report["roots"], [{"id": "root-1", "path": "D:/media"}])
        self.assertEqual(report["reclaim_bytes"], 10)
        self.assertEqual(report["duplicates"]["groups"], 1)
        self.assertEqual(report["duplicates"]["files"], 2)
        self.assertEqual(calls, [])
        self.assertIsNone(fake.relinked)

    def test_relink_uses_current_roots(self):
        api, fake, _ = make_api()
        with patch.object(media_library, "root_id", return_value="root-1"):
            out = api.media_health_relink([])
        self.assertEqual(out, {"ok": True, "moved": 3})
        self.assertEqual(fake.relinked, ["root-1"])

    def test_cleanup_only_accepts_current_plan_and_requires_confirm(self):
        api, _, calls = make_api()
        denied = api.media_health_cleanup(["D:/elsewhere/x.jpg"], True)
        self.assertFalse(denied["ok"])
        self.assertEqual(calls, [])
        preview = api.media_health_cleanup([], False)
        self.assertTrue(preview["need_confirm"])
        self.assertEqual(calls[-1], (["D:/app/media_posters/a.jpg"], False))
        done = api.media_health_cleanup([], True)
        self.assertTrue(done["ok"])
        self.assertEqual(calls[-1], (["D:/app/media_posters/a.jpg"], True))


if __name__ == "__main__":
    unittest.main()
