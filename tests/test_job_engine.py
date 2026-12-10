# -*- coding: utf-8 -*-
"""持久作业账本：状态迁移、幂等、事件、租约和孤儿对账。"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_engine


class JobEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "jobs.sqlite3")
        self.engine = job_engine.JobEngine(self.path)

    def test_lifecycle_survives_reopen_and_keeps_events(self):
        job = self.engine.create("download", "model.safetensors", total=100,
                                 payload={"url": "https://example.invalid/file"})
        self.engine.transition(job["id"], "running", event="started")
        self.engine.transition(job["id"], "waiting_retry", event="retry",
                               error="429")
        self.engine.transition(job["id"], "running", event="resumed")
        self.engine.transition(job["id"], "done", event="verified",
                               result={"sha256": "a" * 64, "size": 100})
        reopened = job_engine.JobEngine(self.path)
        row = reopened.get(job["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["result"]["size"], 100)
        self.assertEqual([e["event"] for e in reopened.events(job["id"])],
                         ["created", "started", "retry", "resumed", "verified"])
        self.assertGreaterEqual(row["revision"], 4)

    def test_idempotency_key_returns_existing_job(self):
        first = self.engine.create("download", "a", idempotency_key="download:t1")
        second = self.engine.create("download", "a", idempotency_key="download:t1")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.engine.summary()["total"], 1)

    def test_stale_transition_is_rejected(self):
        job = self.engine.create("download", "a", status="queued")
        with self.assertRaises(job_engine.JobConflict):
            self.engine.transition(job["id"], "running", expected_status="paused")
        self.assertEqual(self.engine.get(job["id"])["status"], "queued")

    def test_terminal_state_can_be_reopened_without_losing_history(self):
        job = self.engine.create("download", "a", status="queued")
        self.engine.transition(job["id"], "failed", error="bad")
        reopened = self.engine.transition(job["id"], "queued", event="user_retry")
        self.assertEqual(reopened["status"], "queued")
        self.assertEqual(reopened["finished_at"], 0)
        self.assertEqual([e["event"] for e in self.engine.events(job["id"])],
                         ["created", "update", "user_retry"])

    def test_lease_expiry_marks_interrupted(self):
        job = self.engine.create("download", "a", status="queued")
        claimed = self.engine.claim(job["id"], "worker-1", ttl=1)
        self.assertEqual(claimed["status"], "running")
        self.assertGreater(claimed["lease_until"], 0)
        self.assertEqual(self.engine.recover_expired(now=claimed["lease_until"] + 1), 1)
        row = self.engine.get(job["id"])
        self.assertEqual(row["status"], "interrupted")
        self.assertFalse(self.engine.heartbeat(job["id"], "worker-1"))

    def test_orphan_active_jobs_are_marked_interrupted(self):
        known = self.engine.create("download", "known", status="running")
        orphan = self.engine.create("download", "orphan", status="queued")
        count = self.engine.mark_orphans([known["id"]])
        self.assertEqual(count, 1)
        self.assertEqual(self.engine.get(known["id"])["status"], "running")
        self.assertEqual(self.engine.get(orphan["id"])["status"], "interrupted")

    def test_progress_and_summary(self):
        job = self.engine.create("download", "a", total=1000)
        self.engine.update_progress(job["id"], 250, 1000)
        row = self.engine.get(job["id"])
        self.assertEqual((row["done"], row["total"]), (250, 1000))
        self.engine.create("scan", "b", status="running")
        summary = self.engine.summary()
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["counts"]["running"], 1)
        self.assertEqual(summary["active"], 2)

    def test_bulk_snapshots_are_idempotent_and_keep_events(self):
        items = [
            {"id": "a", "kind": "download", "label": "a", "status": "queued",
             "total": 10, "done": 2, "payload": {"url": "https://x/a"}},
            {"id": "b", "kind": "download", "label": "b", "status": "done",
             "total": 20, "done": 20, "result": {"sha256": "b" * 64}},
        ]
        self.assertEqual(self.engine.import_snapshots(items), 2)
        self.assertEqual(self.engine.import_snapshots(items), 2)
        self.assertEqual(self.engine.summary()["total"], 2)
        self.assertEqual([e["event"] for e in self.engine.events("a")], ["created"])
        items[1]["status"] = "paused"
        self.engine.import_snapshots(items)
        self.assertEqual(self.engine.get("b")["status"], "paused")
        self.assertEqual([e["event"] for e in self.engine.events("b")],
                         ["created", "import_paused"])

    def test_concurrent_create_is_idempotent(self):
        results = []
        lock = threading.Lock()

        def worker():
            job = self.engine.create("download", "same", idempotency_key="same-key")
            with lock:
                results.append(job["id"])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.engine.summary()["total"], 1)


if __name__ == "__main__":
    unittest.main()
