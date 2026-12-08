# -*- coding: utf-8 -*-
"""应用回收站：批次记录、非 Windows 如实提示、过期记录清理。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import config

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_trash
import webui


class AppTrashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_records_batches_and_dedupes(self):
        count = app_trash.record(self.tmp.name, ["a.txt", "a.txt", "b.txt"],
                                 batch="b1", now=1000000)
        self.assertEqual(count, 2)
        rows = app_trash.list_entries(self.tmp.name)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["batch"] == "b1" for row in rows))

    def test_non_windows_restore_says_system_only(self):
        app_trash.record(self.tmp.name, ["a.txt"], now=1000000)
        with patch.object(app_trash.trash_restore, "available", return_value=False):
            out = app_trash.restore(self.tmp.name, ["a.txt"])
        self.assertFalse(out["ok"])
        self.assertIn("系统回收站", out["msg"])

    def test_prune_only_old_metadata(self):
        app_trash.record(self.tmp.name, ["old.txt"], now=1000000)
        app_trash.record(self.tmp.name, ["new.txt"], now=2172000)
        removed = app_trash.prune(self.tmp.name, keep_days=1, now=2000000 + 2 * 86400)
        self.assertEqual(removed, 1)
        self.assertEqual([row["path"] for row in app_trash.list_entries(self.tmp.name)],
                         ["new.txt"])


    def test_webui_reports_platform_and_records(self):
        api = webui.Api.__new__(webui.Api)
        with patch.object(config, "APP_DIR", self.tmp.name),                 patch.object(app_trash.trash_restore, "available", return_value=False):
            app_trash.record(self.tmp.name, ["a.txt"], now=1000000)
            out = api.trash_entries()
            self.assertFalse(out["available"])
            self.assertIn("系统回收站", out["platform_note"])
            self.assertEqual(out["entries"][0]["path"], "a.txt")


if __name__ == "__main__":
    unittest.main()
