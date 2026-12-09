# -*- coding: utf-8 -*-
"""模型更新订阅：基线不误报、忽略版本、失败保留旧结果、取消订阅、EA 闸。"""
import os
import tempfile
import unittest

import model_watch


def _model(versions, model_id=10):
    return {"id": model_id, "name": "Test Model", "modelVersions": versions}


def _version(vid, name, published, base="SDXL", early=False, size_kb=1024):
    return {"id": vid, "modelId": 10, "name": name, "publishedAt": published,
            "baseModel": base, "earlyAccessEndsAt": "2099-01-01" if early else None,
            "files": [{"primary": True, "sizeKB": size_kb, "name": "model.safetensors"}]}


class ModelWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "model_watch.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_baseline_first_check_does_not_flood(self):
        item = model_watch.add(self.path, model_id="10", name="Test", now=100)
        versions = [_version(3, "v3", "2026-03-01"), _version(2, "v2", "2026-02-01")]
        out = model_watch.check_model(self.path, item["id"], _model(versions), now=200)
        self.assertTrue(out["ok"])
        self.assertEqual(out["new"], 0)
        self.assertEqual(out["subscription"]["updates"], [])
        self.assertEqual(out["subscription"]["local_version_id"], "3")

    def test_newer_version_once_ignore_and_ack(self):
        item = model_watch.add(self.path, model_id="10", local_version_id="1", now=100)
        old = [_version(1, "v1", "2026-01-01")]
        self.assertEqual(model_watch.check_model(self.path, item["id"], _model(old), 200)["new"], 0)
        newer = [_version(3, "v3", "2026-03-01", base="Pony"),
                 _version(2, "v2", "2026-02-01"), _version(1, "v1", "2026-01-01")]
        out = model_watch.check_model(self.path, item["id"], _model(newer), 300)
        self.assertEqual(out["new"], 2)
        self.assertEqual([u["version_id"] for u in out["subscription"]["updates"]], ["3", "2"])
        self.assertTrue(out["subscription"]["updates"][0]["base_changed"])
        # 同一版本再次检查不重复添加
        again = model_watch.check_model(self.path, item["id"], _model(newer), 400)
        self.assertEqual(len(again["subscription"]["updates"]), 2)
        ignored = model_watch.ignore_version(self.path, item["id"], "3")
        self.assertTrue(ignored["ok"])
        self.assertEqual([u["version_id"] for u in ignored["subscription"]["updates"]], ["2"])
        ack = model_watch.acknowledge(self.path, item["id"])
        self.assertEqual(ack["acknowledged"], 1)
        self.assertEqual(model_watch.summary(self.path)["unread"], 0)

    def test_early_access_filter_and_failure_keeps_previous(self):
        item = model_watch.add(self.path, model_id="10", local_version_id="1", now=100)
        versions = [_version(2, "ea", "2026-02-01", early=True), _version(1, "v1", "2026-01-01")]
        out = model_watch.check_model(self.path, item["id"], _model(versions), 200)
        self.assertEqual(out["new"], 0)
        ok = model_watch.check_model(
            self.path, item["id"], _model([_version(3, "v3", "2026-03-01")] + versions), 300)
        self.assertEqual(ok["new"], 1)
        failed = model_watch.check_failed(self.path, item["id"], "HTTP 429", 400)
        self.assertFalse(failed["ok"])
        kept = model_watch.get(self.path, item["id"])
        self.assertTrue(kept["stale"])
        self.assertEqual(len(kept["updates"]), 1)
        self.assertEqual(kept["last_error"], "HTTP 429")

    def test_remove_and_due(self):
        item = model_watch.add(self.path, model_id="10", interval_hours=1, now=100)
        self.assertEqual(len(model_watch.due(self.path, now=100)), 1)
        model_watch.check_failed(self.path, item["id"], "x", 100)
        self.assertEqual(len(model_watch.due(self.path, now=100 + 3601)), 1)
        self.assertEqual(model_watch.remove(self.path, item["id"]), 1)
        self.assertEqual(model_watch.summary(self.path)["total"], 0)


if __name__ == "__main__":
    unittest.main()
