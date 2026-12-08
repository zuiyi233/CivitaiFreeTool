# -*- coding: utf-8 -*-
"""v13 N2：重启后作业的继续/放弃入口。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_store
import webui


class FakeApi(webui.Api):
    def __init__(self, store):
        self.job_store = store
        self.started = []

    def scan_models(self):
        self.started.append("scan")
        return {"started": True, "job_id": "new-1"}

    def mm_storage(self, action="status", payload=None):
        self.started.append(action)
        return '{"ok": true, "started": true, "job_id": "new-2"}'


class JobRecoveryApiTests(unittest.TestCase):
    def setUp(self):
        self.store = job_store.JobStore.__new__(job_store.JobStore)
        self.store.path = ""
        self.store.limit = 200
        self.store._lock = __import__("threading").RLock()
        self.store._jobs = []
        self.store._write = lambda: None

    def test_restart_scan_marks_old_job_taken_over(self):
        job = self.store.create("scan_models", "scan", 1, status="queued")
        self.store.mark_interrupted()
        api = FakeApi(self.store)
        out = api.job_restart(job["id"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(api.started, ["scan"])
        self.assertEqual(self.store.get(job["id"])["status"], "cancelled")

    def test_discard_only_interrupted(self):
        job = self.store.create("trial", "trial", 1, status="paused")
        self.store.mark_interrupted()
        api = FakeApi(self.store)
        self.assertTrue(api.job_discard(job["id"])["ok"])
        self.assertEqual(self.store.get(job["id"])["status"], "cancelled")
        self.assertFalse(api.job_discard(job["id"])["ok"])

    def test_restart_rejects_non_resumable_kind(self):
        job = self.store.create("trial", "trial", 1, status="paused")
        self.store.mark_interrupted()
        api = FakeApi(self.store)
        out = api.job_restart(job["id"])
        self.assertFalse(out["ok"])
        self.assertEqual(api.started, [])


if __name__ == "__main__":
    unittest.main()
