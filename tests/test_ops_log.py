# -*- coding: utf-8 -*-
"""运行日志：轮转、脱敏、p50/p95 与 automation/logs 的 ops 通道。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import automation_api
import ops_log


class OpsLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "ops_log.jsonl")
        ops_log.set_path(self.path)
        ops_log.clear()

    def tearDown(self):
        ops_log.clear()
        ops_log.set_path(None)
        self.tmp.cleanup()

    def test_summary_percentiles_and_recent_order(self):
        for ms in (10, 20, 30, 40):
            ops_log.record("rpc", "get_tasks", ms, True, 200)
        ops_log.record("ai", "translate:deepseek", 900, False, 0, "timeout")
        summary = ops_log.summary()
        rpc = next(row for row in summary["kinds"] if row["kind"] == "rpc")
        self.assertEqual((rpc["count"], rpc["errors"], rpc["p50_ms"], rpc["p95_ms"]),
                         (4, 0, 30, 40))
        recent = ops_log.recent(2)
        self.assertEqual([row["kind"] for row in recent], ["ai", "rpc"])
        self.assertEqual(recent[0]["ms"], 900)

    def test_secret_values_are_masked_and_files_rotate(self):
        ops_log.record("ai", "translate", 12, True, 0, "api_key=sk-secret")
        self.assertNotIn("sk-secret", ops_log.recent(1)[0]["note"])
        with patch.object(ops_log, "MAX_BYTES", 300):
            for index in range(20):
                ops_log.record("rpc", "method-%d" % index, index, True, 200, "x" * 60)
        self.assertTrue(os.path.isfile(self.path))
        self.assertTrue(os.path.isfile(self.path + ".1"))
        self.assertLessEqual(os.path.getsize(self.path), 1024)

    def test_logs_route_exposes_ops_without_reading_history(self):
        ops_log.record("automation", "tool:cft_describe_model", 42, True, 200)
        status, body = automation_api._logs(None, {}, {"source": ["ops"], "tail": ["5"]})
        self.assertEqual(status, 200)
        self.assertEqual(body["ops"]["recent"][0]["name"], "tool:cft_describe_model")
        self.assertEqual(body["ops"]["summary"]["kinds"][0]["kind"], "automation")

    def test_file_tail_is_reloaded_after_restart(self):
        ops_log.record("rpc", "before_restart", 7, True, 200)
        ops_log._ENTRIES.clear()
        ops_log._LOADED = False
        self.assertEqual(ops_log.recent(1)[0]["name"], "before_restart")

    def test_clear_removes_both_files(self):
        ops_log.record("rpc", "x", 1, True, 200)
        os.replace(self.path, self.path + ".1")
        ops_log.record("rpc", "y", 1, True, 200)
        ops_log.clear()
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(self.path + ".1"))


if __name__ == "__main__":
    unittest.main()
