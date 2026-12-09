# -*- coding: utf-8 -*-
"""空间回收 API：预览、确认门、批次撤销与保留项拒绝。"""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_trash
import model_integrity
import webui


class ReclaimApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        os.makedirs(os.path.join(self.root, "deep"))
        self.one = os.path.join(self.root, "a.safetensors")
        self.two = os.path.join(self.root, "deep", "a.safetensors")
        for path in (self.one, self.two):
            Path(path).write_bytes(b"same")
        self.trash_dir = os.path.join(self.tmp.name, "trash")
        os.makedirs(self.trash_dir)
        self.app_dir = os.path.join(self.tmp.name, "app")
        os.makedirs(self.app_dir)
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"models_dirs": [self.root]}
        self.api.model_rows = [{"path": self.one, "name": "A", "modelId": "1"}]
        self.api._models_roots = lambda: [self.root]
        self.api._hash_index_path = lambda: os.path.join(self.app_dir, "hash.json")
        self.api._hash_index_lock = threading.Lock()
        self.api.operation_journal_path = os.path.join(self.app_dir, "op.json")
        self.api._trash_paths_timed = self._trash
        entries = {}
        for path in (self.one, self.two):
            stat = os.stat(path)
            entries[model_integrity.norm_path(path)] = {
                "path": path, "size": stat.st_size, "mtime": stat.st_mtime_ns,
                "sha256": "a" * 64, "at": 1,
            }
        Path(self.api._hash_index_path()).write_text(json.dumps({
            "version": 1, "updated_at": 1, "roots": [self.root], "entries": entries,
        }), encoding="utf-8")
        self.patch = patch.object(app_trash, "restore", side_effect=self._restore)
        self.patch.start()
        self.patch_dir = patch.object(webui.config, "APP_DIR", self.app_dir)
        self.patch_dir.start()

    def tearDown(self):
        self.patch_dir.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def _trash(self, paths, timeout=25, batch=""):
        for path in paths:
            target = os.path.join(self.trash_dir, os.path.basename(path) + "-" + str(len(os.listdir(self.trash_dir))))
            os.replace(path, target)
            app_trash.record(self.app_dir, [path], batch=batch or "manual")
        return True

    def _restore(self, app_dir, paths=None):
        restored = []
        for path in paths or []:
            restored.append(path)
        return {"ok": True, "restored": restored, "failed": []}

    def test_preview_confirm_apply_and_undo(self):
        plan = self.api.reclaim_preview()
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(plan["totals"]["groups"], 1)
        target = plan["groups"][0]["duplicates"][0]["path"]
        denied = self.api.reclaim_apply([target])
        self.assertTrue(denied["need_confirm"])
        out = self.api.reclaim_apply([target], True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["trashed"]), 1)
        self.assertTrue(out["batch_id"].startswith("reclaim-"))
        self.assertFalse(os.path.exists(target))
        undo = self.api.reclaim_undo(out["batch_id"])
        self.assertTrue(undo["ok"], undo)
        self.assertEqual(undo["restored"], [out["trashed"][0]])
        self.assertEqual(undo["batch_id"], out["batch_id"])


if __name__ == "__main__":
    unittest.main()
