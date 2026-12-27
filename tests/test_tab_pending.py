# -*- coding: utf-8 -*-
"""新开模型标签页待确认队列：基线、新条目、忽略/入队、清理。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tab_pending


def row(tab_id, model_id, title="t", url=None):
    return {"tabId": tab_id, "windowId": 1, "title": title,
            "url": url or ("https://civitai.com/models/%s" % model_id), "modelId": str(model_id)}


class TabPendingTests(unittest.TestCase):
    def test_first_observe_is_baseline(self):
        data = tab_pending.default_state()
        added = tab_pending.observe(data, [row(1, 100), row(2, 101)], now=1000)
        self.assertEqual(added, [])
        self.assertEqual(tab_pending.pending_items(data), [])
        self.assertEqual(set(data["seen"]), {"100", "101"})

    def test_new_model_after_baseline_becomes_pending(self):
        data = tab_pending.default_state()
        tab_pending.observe(data, [row(1, 100)], now=1000)
        added = tab_pending.observe(data, [row(1, 100), row(2, 200, "New Model")], now=1060)
        self.assertEqual(added, ["200"])
        items = tab_pending.pending_items(data)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["model_id"], "200")
        self.assertEqual(items[0]["title"], "New Model")
        self.assertEqual(items[0]["tab_ids"], [2])
        self.assertEqual(items[0]["first_seen"], 1060)

    def test_reobserve_does_not_duplicate_and_updates_tabs(self):
        data = tab_pending.default_state()
        tab_pending.observe(data, [row(1, 100)], now=1000)
        tab_pending.observe(data, [row(2, 200)], now=1010)
        added = tab_pending.observe(data, [row(3, 200), row(4, 200)], now=1020)
        self.assertEqual(added, [])
        item = data["items"]["200"]
        self.assertEqual(item["tab_ids"], [3, 4])
        self.assertEqual(item["last_seen"], 1020)

    def test_ignored_model_is_not_re_added(self):
        data = tab_pending.default_state()
        tab_pending.observe(data, [row(1, 100)], now=1000)
        tab_pending.observe(data, [row(2, 200)], now=1010)
        tab_pending.decide(data, "200", "ignored")
        added = tab_pending.observe(data, [row(2, 200)], now=1020)
        self.assertEqual(added, [])
        self.assertEqual(tab_pending.pending_items(data), [])
        self.assertEqual(data["items"]["200"]["status"], "ignored")

    def test_decide_queued_and_prune(self):
        data = tab_pending.default_state()
        tab_pending.observe(data, [row(1, 100)], now=1000)
        tab_pending.observe(data, [row(2, 200)], now=1010)
        item = tab_pending.decide(data, "200", "queued", now=1010, task_id="t1")
        self.assertEqual(item["status"], "queued")
        self.assertEqual(item["task_id"], "t1")
        self.assertIsNone(tab_pending.decide(data, "999", "ignored"))
        removed = tab_pending.prune(data, days=30, now=1010 + 31 * 86400)
        self.assertEqual(removed, 1)
        self.assertNotIn("200", data["items"])

    def test_load_save_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tab_pending.json")
            data = tab_pending.default_state()
            tab_pending.observe(data, [row(1, 100)], now=1000)
            tab_pending.observe(data, [row(2, 200)], now=1010)
            tab_pending.save(path, data)
            loaded = tab_pending.load(path)
            self.assertEqual(loaded["seen"], ["100", "200"])
            self.assertEqual(loaded["items"]["200"]["status"], "pending")
            self.assertEqual(tab_pending.load(os.path.join(tmp, "missing.json"))["items"], {})

    def test_invalid_rows_ignored(self):
        data = tab_pending.default_state()
        tab_pending.observe(data, [row(1, 100)], now=1000)
        added = tab_pending.observe(data, [{"modelId": "abc"}, {"modelId": ""}, None, row(2, 300)], now=1010)
        self.assertEqual(added, ["300"])


if __name__ == "__main__":
    unittest.main()
