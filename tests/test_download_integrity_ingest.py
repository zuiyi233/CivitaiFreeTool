# -*- coding: utf-8 -*-
"""下载完整性收尾：verified 回填索引；孤儿 .part 只走专用回收接口。"""
import hashlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui


class DownloadIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(self.root)
        os.makedirs(self.data)
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"models_dirs": [self.root], "models_dir": self.root}
        self.api.dl = types.SimpleNamespace(tasks=[])
        self.api._models_roots = lambda: [self.root]
        self.path = os.path.join(self.root, "a.safetensors")
        with open(self.path, "wb") as f:
            f.write(b"weights")
        self.sha = hashlib.sha256(b"weights").hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, path=None, sha=None):
        with patch.object(config, "APP_DIR", self.data):
            return self.api._hash_index_ingest(path or self.path,
                                               self.sha if sha is None else sha)

    def load(self):
        data, _warnings = model_integrity.load_index(
            os.path.join(self.data, "model_hash_index.json"))
        return data

    def test_verified_hash_is_written_to_index(self):
        self.assertTrue(self.ingest())
        entry = self.load()["entries"][model_integrity.norm_path(self.path)]
        self.assertEqual(entry["sha256"], self.sha)
        self.assertEqual(entry["size"], 7)
        self.assertTrue(os.path.isfile(self.path))

    def test_invalid_or_outside_path_is_not_written(self):
        self.assertFalse(self.ingest(sha="not-a-hash"))
        outside = os.path.join(self.tmp.name, "outside.safetensors")
        with open(outside, "wb") as f:
            f.write(b"weights")
        self.assertFalse(self.ingest(path=outside))
        self.assertNotIn(model_integrity.norm_path(outside), self.load()["entries"])

    def test_running_index_is_not_raced(self):
        self.api._hash_index_state = {"running": True}
        self.assertFalse(self.ingest())
        self.assertFalse(os.path.exists(os.path.join(self.data, "model_hash_index.json")))

    def test_part_recycle_rejects_non_part_and_outside(self):
        outside = os.path.join(self.tmp.name, "outside.part")
        with open(outside, "wb") as f:
            f.write(b"x")
        notes = os.path.join(self.root, "notes.txt")
        with open(notes, "wb") as f:
            f.write(b"x")
        calls = []
        self.api.mm_dedupe_delete = lambda paths: calls.append(paths) or {"ok": True}
        for path in (outside, notes):
            raw = self.api.recycle_orphan_parts([path])
            self.assertFalse(raw["ok"], path)
            self.assertIn("未执行任何操作", raw["msg"])
        self.assertEqual(calls, [])

    def test_active_part_is_rejected(self):
        part = self.path + ".part"
        with open(part, "wb") as f:
            f.write(b"partial")
        self.api.dl = types.SimpleNamespace(tasks=[types.SimpleNamespace(
            status="downloading", dest_dir=self.root, filename="a.safetensors",
            _partial_path=part)])
        self.api.mm_dedupe_delete = lambda paths: {"ok": True, "paths": paths}
        raw = self.api.recycle_orphan_parts([part])
        self.assertFalse(raw["ok"])
        self.assertIn("仍在下载", raw["rejected"][0]["reason"])

    def test_valid_part_uses_guarded_cleanup(self):
        part = self.path + ".part"
        with open(part, "wb") as f:
            f.write(b"partial")
        calls = []
        self.api.mm_dedupe_delete = lambda paths: calls.append(paths) or {"ok": True, "started": True}
        raw = self.api.recycle_orphan_parts([part])
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(calls, [[part]])
        self.assertTrue(os.path.isfile(self.path))


if __name__ == "__main__":
    unittest.main()
