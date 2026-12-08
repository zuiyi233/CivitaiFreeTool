# -*- coding: utf-8 -*-
"""N4 一致性：哈希新鲜度、重复组、孤儿侧车与受控修复。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_consistency
import operation_journal
import webui


class ConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "models"
        self.root.mkdir()
        self.a = self.root / "a.safetensors"
        self.a.write_bytes(b"aaaa")
        (self.root / "a.civitai.info").write_text("{}", encoding="utf-8")
        self.b = self.root / "b.safetensors"
        self.b.write_bytes(b"bbbb")
        (self.root / "orphan.civitai.info").write_text("{}", encoding="utf-8")
        self.rows = [{"path": str(self.a), "name": "a.safetensors", "size": 4},
                     {"path": str(self.b), "name": "b.safetensors", "size": 4}]
        self.hashes = {
            model_consistency.norm(self.a): {
                "path": str(self.a), "sha256": "a" * 64, "size": 4, "at": 1},
            model_consistency.norm(self.b): {
                "path": str(self.b), "sha256": "a" * 64, "size": 99, "at": 1},
        }

    def test_report_states_duplicates_and_orphans(self):
        data = model_consistency.report(self.rows, self.hashes, [str(self.root)])
        self.assertEqual(data["counters"]["verified"], 1)
        self.assertEqual(data["counters"]["stale"], 1)
        self.assertEqual(data["counters"]["duplicate"], 2)
        self.assertEqual(data["counters"]["missing_sidecar"], 1)
        self.assertTrue(any(path.endswith("orphan.civitai.info") for path in data["orphans"]))
        first = next(item for item in data["items"] if item["name"] == "a.safetensors")
        self.assertEqual(first["hash_state"], "verified")
        self.assertTrue(first["duplicate"])
        self.assertTrue(first["sidecar"])

    def test_orphan_scan_covers_subdirs_without_model_rows(self):
        sub = self.root / "nested"
        sub.mkdir()
        orphan = sub / "lonely.preview.png"
        orphan.write_bytes(b"png")
        data = model_consistency.report(self.rows, self.hashes, [str(self.root)])
        self.assertIn(str(orphan), data["orphans"])
        self.assertEqual(data["roots_scanned"], 1)

    def test_archive_duplicates_requires_confirm_and_keeps_first(self):
        api = webui.Api.__new__(webui.Api)
        api.operation_journal_path = os.path.join(self.tmp.name, "ops.json")
        api._toolbox_rows = lambda: self.rows
        api._storage_hash_entries = lambda: self.hashes
        api._models_roots = lambda: [str(self.root)]
        api.model_archive_apply = lambda paths, confirm: json.dumps(
            {"ok": bool(confirm), "archived": paths, "msg": "已归档"})
        preview = json.loads(api.model_consistency_repair("archive_duplicates", [], False))
        self.assertTrue(preview["need_confirm"], preview)
        self.assertEqual(preview["paths"], [str(self.b)])
        done = json.loads(api.model_consistency_repair(
            "archive_duplicates", [str(self.b)], True))
        self.assertTrue(done["ok"], done)
        entries = operation_journal.load(api.operation_journal_path)["entries"]
        self.assertEqual(entries[-1]["action"], "archive")
        self.assertTrue(entries[-1]["undoable"])

    def test_repair_trashes_only_orphans(self):
        api = webui.Api.__new__(webui.Api)
        api.operation_journal_path = os.path.join(self.tmp.name, "ops.json")
        api._toolbox_rows = lambda: self.rows
        api._storage_hash_entries = lambda: self.hashes
        api._models_roots = lambda: [str(self.root)]
        api._trash_paths_timed = Mock(return_value=True)
        orphan = str(self.root / "orphan.civitai.info")
        need = json.loads(api.model_consistency_repair("trash_orphans", [orphan], False))
        self.assertTrue(need["need_confirm"])
        rejected = json.loads(api.model_consistency_repair(
            "trash_orphans", [str(self.a)], True))
        self.assertFalse(rejected["ok"])
        done = json.loads(api.model_consistency_repair("trash_orphans", [orphan], True))
        self.assertTrue(done["ok"], done)
        api._trash_paths_timed.assert_called_once_with([orphan])
        entries = operation_journal.load(api.operation_journal_path)["entries"]
        self.assertEqual(entries[-1]["action"], "delete")
        self.assertFalse(entries[-1]["undoable"])


if __name__ == "__main__":
    unittest.main()
