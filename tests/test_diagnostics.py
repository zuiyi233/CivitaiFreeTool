# -*- coding: utf-8 -*-
"""v12 N9：诊断包脱敏、慢操作聚合与错误日志体积上限。"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import diagnostics


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(config, "APP_DIR", self.tmp.name),
            patch.object(config, "load", return_value={
                "api_key": "SECRET-KEY", "webhook_secret": "HOOK",
                "proxy_address": "http://user:pass@127.0.0.1:7897",
                "theme": "dark", "download_dir": "D:/models"}),
        ]
        for item in self.patches:
            item.start()
        with open(os.path.join(self.tmp.name, "error.log"), "w", encoding="utf-8") as fh:
            fh.write("boom SECRET-KEY\n")

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_support_package_contains_no_secrets(self):
        import ops_log
        ops_log.set_path(os.path.join(self.tmp.name, "ops.jsonl"))
        ops_log.clear()
        ops_log.record("ai", "translate:deepseek", 88, True, 0, "api_key=secret")
        try:
            out = diagnostics.build_support_package(os.path.join(self.tmp.name, "support.zip"))
        finally:
            ops_log.clear()
            ops_log.set_path(None)
        self.assertTrue(out["ok"], out)
        with zipfile.ZipFile(out["path"]) as zf:
            self.assertEqual(sorted(zf.namelist()), ["README.txt", "support.json"])
            text = zf.read("support.json").decode("utf-8")
        self.assertNotIn("SECRET-KEY", text)
        self.assertNotIn("user:pass", text)
        payload = json.loads(text)
        self.assertEqual(payload["format"], "cft-support")
        self.assertEqual(payload["config"]["values"]["api_key"], "***")
        self.assertEqual(payload["config"]["values"]["theme"], "dark")
        self.assertIn("errors", payload)
        self.assertEqual(payload["ops_log"]["summary"]["kinds"][0]["kind"], "ai")
        self.assertNotIn("secret", json.dumps(payload["ops_log"], ensure_ascii=False))

    def test_support_files_lists_generated_packages(self):
        out = diagnostics.build_support_package(
            os.path.join(self.tmp.name, "CFT-support-one.zip"))
        self.assertTrue(out["ok"], out)
        files = diagnostics.support_files()
        self.assertEqual([row["name"] for row in files["items"]], ["CFT-support-one.zip"])

    def test_slow_operations_aggregate_without_parameters(self):
        self.assertIsNone(diagnostics.record_slow("global_search", 12))
        row = diagnostics.record_slow("global_search", 1500)
        self.assertEqual(row["name"], "global_search")
        self.assertNotIn("query", row)
        report = diagnostics.slow_report()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["items"][0]["ms"], 1500)


if __name__ == "__main__":
    unittest.main()
