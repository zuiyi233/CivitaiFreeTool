# -*- coding: utf-8 -*-
"""N3 全局操作历史：记录、撤销改名/移动、冲突拒绝与删除不可逆标记。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import operation_journal
import webui


class OperationJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = os.path.join(self.tmp.name, "operation_journal.json")

    def test_record_list_and_mark(self):
        entry = operation_journal.record(self.path, "rename", "改名", [], True)
        self.assertEqual(operation_journal.load(self.path)["entries"][0]["id"], entry["id"])
        operation_journal.mark(self.path, entry["id"], True)
        self.assertTrue(operation_journal.get(self.path, entry["id"])["undone"])
        operation_journal.clear(self.path)
        self.assertEqual(operation_journal.load(self.path)["entries"], [])

    def test_undo_rename_and_conflict(self):
        api = webui.Api.__new__(webui.Api)
        api.operation_journal_path = self.path
        api.dl = Mock()
        api.dl.relocate = Mock()
        api.model_rows = []
        api.mm_scan_state = {"rows": []}
        api.rp_rows = []
        api._model_inventory = None
        src = self.root / "old.safetensors"
        dst = self.root / "new.safetensors"
        src.write_bytes(b"x")
        self.assertTrue(os.rename(src, dst) is None)
        entry = operation_journal.record(self.path, "rename", "改名",
                                         [{"old": str(src), "new": str(dst)}], True)
        out = api.operation_undo(entry["id"])
        self.assertTrue(out["ok"], out)
        self.assertTrue(src.is_file())
        self.assertFalse(dst.exists())
        self.assertTrue(operation_journal.get(self.path, entry["id"])["undone"])

        src.write_bytes(b"x")
        dst.write_bytes(b"y")
        second = operation_journal.record(self.path, "rename", "冲突",
                                          [{"old": str(src), "new": str(dst)}], True)
        conflict = api.operation_undo(second["id"])
        self.assertFalse(conflict["ok"])
        self.assertIn("未覆盖", conflict["msg"])

    def test_delete_is_not_auto_undoable(self):
        api = webui.Api.__new__(webui.Api)
        api.operation_journal_path = self.path
        entry = operation_journal.record(self.path, "delete", "删除",
                                         [{"old": "D:/m/a.safetensors"}], False)
        out = api.operation_undo(entry["id"])
        self.assertFalse(out["ok"])
        self.assertIn("回收站", out["msg"])


if __name__ == "__main__":
    unittest.main()
