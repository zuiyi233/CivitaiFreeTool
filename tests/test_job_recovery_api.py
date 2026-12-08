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

    def mm_toolbox(self, action="status", payload=None):
        self.started.append(action)
        return '{"ok": true, "started": true, "job_id": "new-3"}'

    def trial_start(self, payload=None):
        self.started.append("trial")
        return '{"ok": true, "job_id": "new-4"}'

    def trial_resume(self, trial_id=""):
        self.started.append("trial-resume:" + str(trial_id))
        return '{"ok": true, "id": "%s"}' % trial_id

    def _storage_move_resume(self, payload):
        self.started.append("move-resume")
        return {"ok": True, "msg": "续跑"}

    def _storage_move_rollback(self, payload):
        self.started.append("move-rollback")
        return {"ok": True, "msg": "回滚"}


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

    def test_restart_replays_enrich_trial_and_move(self):
        enrich = self.store.create("enrich", "enrich", 1, status="running",
                                   meta={"paths": ["D:/a.safetensors"], "only_missing": True})
        trial = self.store.create("trial", "trial", 1, status="running",
                                  meta={"payload": {"path": "D:/b.safetensors"}})
        resumed = self.store.create("trial", "trial", 1, status="running",
                                    meta={"trial_id": "t-old", "payload": {"path": "D:/c.safetensors"}})
        move = self.store.create("storage_move", "move", 1, status="running",
                                 meta={"journal_id": "j1"})
        rollback = self.store.create("storage_move", "rollback", 1, status="running",
                                     meta={"journal_id": "j2", "operation": "rollback"})
        self.store.mark_interrupted()
        api = FakeApi(self.store)
        for job in (enrich, trial, resumed, move, rollback):
            out = api.job_restart(job["id"])
            self.assertTrue(out["ok"], (job["kind"], out))
        self.assertEqual(api.started, ["enrich_start", "trial", "trial-resume:t-old",
                                       "move-resume", "move-rollback"])

    def test_restart_rejects_non_resumable_kind(self):
        job = self.store.create("trial", "trial", 1, status="paused")
        self.store.mark_interrupted()
        api = FakeApi(self.store)
        out = api.job_restart(job["id"])
        self.assertFalse(out["ok"])
        self.assertEqual(api.started, [])


if __name__ == "__main__":
    unittest.main()
