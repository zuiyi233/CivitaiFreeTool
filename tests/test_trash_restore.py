# -*- coding: utf-8 -*-
"""v13 N3：系统回收站 $I/$R 还原与操作历史撤销。"""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import operation_journal
import trash_restore
import webui


class TrashRestoreTests(unittest.TestCase):
    def test_refuses_existing_target(self):
        with patch.object(trash_restore, "available", return_value=True), \
                patch.object(trash_restore.os.path, "lexists", return_value=True):
            out = trash_restore.restore(["D:/models/a.safetensors"])
        self.assertFalse(out["ok"])
        self.assertIn("同名", out["msg"])

    def test_restores_index_and_data_file(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "models", "a.safetensors")
            data = os.path.join(folder, "R.bin")
            index = os.path.join(folder, "I.bin")
            with open(data, "wb") as fh:
                fh.write(b"payload")
            with open(index, "wb") as fh:
                fh.write(b"x")
            with patch.object(trash_restore, "available", return_value=True), \
                    patch.object(trash_restore, "_find_index", return_value=(index, data)):
                result = trash_restore.restore([target])
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["restored"], [target])
            self.assertTrue(os.path.isfile(target))
            self.assertFalse(os.path.exists(data))

    def test_parse_index_reads_utf16_path(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "a.safetensors")
            raw = target.encode("utf-16le")
            body = b"\x02" + b"\x00" * 7 + struct.pack("<Q", len(target))
            body += b"\x00" * 8 + struct.pack("<I", len(target)) + raw + b"\x00\x00"
            path = os.path.join(folder, "I")
            with open(path, "wb") as fh:
                fh.write(body)
            self.assertEqual(trash_restore._parse_index(path), target)

    @unittest.skipUnless(os.name == "nt", "Windows $Recycle.Bin layout")
    def test_windows_find_index_accepts_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            sid = os.path.join(folder, "$Recycle.Bin", "S-1-5-21")
            os.makedirs(sid)
            target = os.path.join(folder, "models", "cache.images")
            data = os.path.join(sid, "$Rabc")
            os.makedirs(data)
            raw = target.encode("utf-16le")
            body = b"\x02" + b"\x00" * 7 + struct.pack("<Q", len(target))
            body += b"\x00" * 8 + struct.pack("<I", len(target)) + raw + b"\x00\x00"
            index = os.path.join(sid, "$Iabc")
            with open(index, "wb") as fh:
                fh.write(body)
            with patch.object(trash_restore.os.path, "splitdrive",
                              return_value=(folder, os.path.relpath(target, folder))):
                found_index, found_data = trash_restore._find_index(target)
            self.assertEqual(found_index, index)
            self.assertEqual(found_data, data)

    def test_linux_trashinfo_is_parsed_and_found(self):
        with tempfile.TemporaryDirectory() as folder:
            data_root = os.path.join(folder, "data")
            info = os.path.join(data_root, "Trash", "info")
            files = os.path.join(data_root, "Trash", "files")
            os.makedirs(info)
            os.makedirs(files)
            target = os.path.join(folder, "models", "a.safetensors")
            with open(os.path.join(files, "a.safetensors"), "wb") as fh:
                fh.write(b"payload")
            with open(os.path.join(info, "a.safetensors.trashinfo"), "w",
                      encoding="utf-8") as fh:
                fh.write("[Trash Info]\nPath=%s\n" % target.replace("\\", "/"))
            with patch.dict(os.environ, {"XDG_DATA_HOME": data_root}):
                index, data = trash_restore._find_linux_index(target)
            self.assertTrue(index.endswith(".trashinfo"))
            self.assertTrue(data.endswith("a.safetensors"))

    def test_macos_trash_falls_back_to_basename(self):
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.join(folder, "home")
            trash = os.path.join(home, ".Trash")
            os.makedirs(trash)
            target = os.path.join(folder, "models", "a.safetensors")
            with open(os.path.join(trash, "a.safetensors"), "wb") as fh:
                fh.write(b"payload")
            with patch.object(trash_restore.sys, "platform", "darwin"),                     patch.object(trash_restore.os.path, "expanduser",
                                 lambda p: home if p == "~" else p):
                index, data = trash_restore._find_index(target)
                result = trash_restore.restore([target])
            self.assertEqual(index, "")
            self.assertTrue(data.endswith("a.safetensors"))
            self.assertTrue(result["ok"], result)
            self.assertTrue(os.path.isfile(target))

    def test_empty_restore_reports_failure_without_scan(self):
        with patch.object(trash_restore, "available", return_value=True), \
                patch.object(trash_restore, "_find_index") as find:
            out = trash_restore.restore([])
        self.assertFalse(out["ok"])
        find.assert_not_called()


class OperationDeleteUndoTests(unittest.TestCase):
    def test_delete_entry_undo_uses_trash_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "ops.json")
            entry = operation_journal.record(
                path, "delete", "删除 a.bin", [{"old": "D:/models/a.bin"}],
                True, {"trash": "system"})
            api = webui.Api.__new__(webui.Api)
            api.operation_journal_path = path
            with patch.object(trash_restore, "restore", return_value={
                    "ok": True, "msg": "已还原", "restored": ["D:/models/a.bin"],
                    "failed": []}) as restore:
                out = api.operation_undo(entry["id"])
            self.assertTrue(out["ok"], out)
            restore.assert_called_once_with(["D:/models/a.bin"])
            self.assertTrue(operation_journal.get(path, entry["id"])["undone"])


if __name__ == "__main__":
    unittest.main()
