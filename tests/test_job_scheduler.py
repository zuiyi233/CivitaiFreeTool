# -*- coding: utf-8 -*-
"""N2 调度：同资源排队、释放后自动唤醒、排队取消与作业状态一致。"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_scheduler
import job_store


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = job_store.JobStore(os.path.join(self.tmp.name, "jobs.json"))
        self.scheduler = job_scheduler.TaskScheduler(self.store)

    def job(self, label):
        return self.store.create("scan_models", label, 1, status="queued")

    def test_restart_marks_queued_and_paused_interrupted(self):
        queued = self.store.create("scan_models", "queued", 1, status="queued")
        paused = self.store.create("storage_scan", "paused", 1, status="paused")
        changed = self.store.mark_interrupted()
        self.assertEqual(changed, 2)
        row = self.store.get(queued["id"])
        self.assertEqual(row["status"], "interrupted")
        self.assertTrue(row["meta"]["resumable"])
        self.assertEqual(self.store.get(paused["id"])["meta"]["was_status"], "paused")

    def test_restart_capabilities_are_kind_specific(self):
        trial = self.store.create("trial", "trial", 1, status="running",
                                  meta={"payload": {"path": "a.safetensors"}})
        move = self.store.create("storage_move", "move", 1, status="running",
                                 meta={"journal_id": "b1"})
        none = self.store.create("trial", "trial", 1, status="running", meta={})
        self.store.mark_interrupted()
        self.assertTrue(self.store.get(trial["id"])["meta"]["resumable"])
        self.assertEqual(self.store.get(trial["id"])["meta"]["resume_mode"], "replay")
        self.assertTrue(self.store.get(move["id"])["meta"]["resumable"])
        self.assertEqual(self.store.get(move["id"])["meta"]["resume_mode"], "journal")
        self.assertFalse(self.store.get(none["id"])["meta"]["resumable"])
        self.assertIn("放弃", self.store.get(none["id"])["meta"]["resume_hint"])

    def test_queue_and_release_wakes_next(self):
        first, second = self.job("first"), self.job("second")
        self.assertTrue(self.scheduler.acquire("scan", first["id"]))
        self.assertFalse(self.scheduler.acquire("scan", second["id"]))
        self.assertEqual(self.store.get(second["id"])["status"], "queued")
        self.assertEqual(self.scheduler.queued_count("scan"), 1)
        self.assertEqual(self.scheduler.release("scan", first["id"]), second["id"])
        self.assertTrue(self.scheduler.wait("scan", second["id"], timeout=1))
        self.assertEqual(self.store.get(second["id"])["status"], "running")

    def test_cancel_queued_marks_cancelled_and_removes(self):
        first, second = self.job("first"), self.job("second")
        self.scheduler.acquire("scan", first["id"])
        self.scheduler.acquire("scan", second["id"])
        self.assertEqual(self.scheduler.cancel(second["id"]), "scan")
        self.assertEqual(self.scheduler.queued_count("scan"), 0)
        row = self.store.get(second["id"])
        self.assertEqual(row["status"], "cancelled")
        self.assertFalse(self.scheduler.wait("scan", second["id"], timeout=0.2))

    def test_pause_running_blocks_checkpoint_until_resume(self):
        job = self.job("scan")
        self.scheduler.acquire("scan", job["id"])
        self.assertEqual(self.scheduler.pause(job["id"]), "scan")
        self.assertEqual(self.store.get(job["id"])["status"], "paused")
        done = threading.Event()

        def worker():
            self.scheduler.checkpoint(job["id"])
            done.set()

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        time.sleep(0.3)
        self.assertFalse(done.is_set())
        self.assertTrue(self.scheduler.resume(job["id"]))
        self.assertTrue(done.wait(1))
        self.assertEqual(self.store.get(job["id"])["status"], "running")

    def test_pause_queued_then_resume_waits_for_resource(self):
        first, second = self.job("first"), self.job("second")
        self.scheduler.acquire("scan", first["id"])
        self.scheduler.acquire("scan", second["id"])
        self.assertEqual(self.scheduler.pause(second["id"]), "scan")
        self.assertEqual(self.scheduler.queued_count("scan"), 0)
        self.assertEqual(self.store.get(second["id"])["status"], "paused")
        self.assertTrue(self.scheduler.resume(second["id"]))
        self.assertEqual(self.store.get(second["id"])["status"], "queued")
        self.assertEqual(self.scheduler.release("scan", first["id"]), second["id"])
        self.assertEqual(self.store.get(second["id"])["status"], "running")

    def test_cancel_paused_job(self):
        job = self.job("scan")
        self.scheduler.acquire("scan", job["id"])
        self.scheduler.pause(job["id"])
        self.scheduler.cancel(job["id"])
        self.assertEqual(self.store.get(job["id"])["status"], "cancelled")
        self.assertFalse(self.scheduler.is_paused(job["id"]))

    def test_other_resource_not_blocked(self):
        scan = self.job("scan")
        move = self.job("move")
        self.assertTrue(self.scheduler.acquire("scan", scan["id"]))
        self.assertTrue(self.scheduler.acquire("storage", move["id"]))

    def test_wait_timeout_does_not_claim(self):
        first, second = self.job("first"), self.job("second")
        self.scheduler.acquire("scan", first["id"])
        self.scheduler.acquire("scan", second["id"])
        self.assertFalse(self.scheduler.wait("scan", second["id"], timeout=0.1))
        self.assertEqual(self.store.get(second["id"])["status"], "queued")


if __name__ == "__main__":
    unittest.main()
