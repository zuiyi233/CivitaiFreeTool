# -*- coding: utf-8 -*-
"""N4 作业中心：原子写、上限、启动中断标记与 RPC 快照/取消。"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_store
import webui


class JobStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "jobs.json")

    def test_create_update_finish_and_reload(self):
        store = job_store.JobStore(self.path)
        job = store.create("scan_models", "扫描", 10)
        store.update(job["id"], done=4, message="读取 4/10")
        finished = store.finish(job["id"], "done", "完成")
        self.assertEqual(finished["status"], "done")
        self.assertTrue(finished["finished_at"])
        again = job_store.JobStore(self.path).get(job["id"])
        self.assertEqual(again["done"], 4)
        self.assertEqual(again["message"], "完成")
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_limit_and_newest_first(self):
        store = job_store.JobStore(self.path, limit=3)
        ids = [store.create("t", "job %d" % i)["id"] for i in range(5)]
        rows = store.list(10)
        self.assertEqual([row["id"] for row in rows], ids[::-1][:3])
        self.assertEqual(len(json.loads(Path(self.path).read_text(encoding="utf-8"))["jobs"]), 3)

    def test_mark_interrupted_only_touches_running(self):
        store = job_store.JobStore(self.path)
        running = store.create("t", "running")
        done = store.create("t", "done")
        store.finish(done["id"], "done")
        self.assertEqual(store.mark_interrupted(), 1)
        self.assertEqual(store.get(running["id"])["status"], "interrupted")
        self.assertEqual(store.get(done["id"])["status"], "done")

    def test_corrupt_file_does_not_raise(self):
        Path(self.path).write_text("{bad", encoding="utf-8")
        store = job_store.JobStore(self.path)
        self.assertEqual(store.list(), [])
        job = store.create("t", "ok")
        self.assertIsNotNone(store.get(job["id"]))

    def test_clear_finished(self):
        store = job_store.JobStore(self.path)
        a = store.create("t", "a")
        b = store.create("t", "b")
        store.finish(a["id"], "failed")
        self.assertEqual(store.clear_finished(), 1)
        self.assertIsNone(store.get(a["id"]))
        self.assertIsNotNone(store.get(b["id"]))


class JobRpcTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Path(self.tmp.name)
        self.api = webui.Api.__new__(webui.Api)
        self.api.job_store = job_store.JobStore(str(self.app / "jobs.json"))
        self.api._job_cancel_events = {}
        self.api.mm_progress = {"running": True, "total": 4, "done": 1,
                                "msg": "处理中", "result": None}
        self.api.mm_scan_state = {"running": False, "msg": "", "rows": []}

    def test_attach_snapshot_and_cancel(self):
        job_id = self.api._job_attach("storage_scan", "统计", 4, self.api.mm_progress)
        listed = self.api.jobs_list()
        self.assertEqual(listed["jobs"][0]["id"], job_id)
        self.assertEqual(listed["jobs"][0]["done"], 1)
        self.assertTrue(self.api.job_cancel(job_id)["ok"])
        self.assertTrue(self.api._job_event(job_id).is_set())
        self.api.mm_progress.update({"running": False, "done": 4, "msg": "完成"})
        row = self.api.job_get(job_id)["job"]
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["done"], 4)

    def test_retry_only_scan_and_storage_scan(self):
        self.api.scan_models = lambda: {"started": True, "retry": True}
        job = self.api.job_store.create("scan_models", "扫描")
        self.assertTrue(self.api.job_retry(job["id"])["retry"])
        other = self.api.job_store.create("trial", "试跑")
        self.assertFalse(self.api.job_retry(other["id"])["ok"])

    def test_cancel_marks_scan_event(self):
        self.api._scan_cancel = threading.Event()
        job = self.api.job_store.create("scan_models", "扫描")
        self.api._job_cancel_events[job["id"]] = threading.Event()
        self.api.job_cancel(job["id"])
        self.assertTrue(self.api._scan_cancel.is_set())

    def test_jobs_clear(self):
        job = self.api.job_store.create("t", "x")
        self.api.job_store.finish(job["id"], "done")
        out = self.api.jobs_clear()
        self.assertTrue(out["ok"])
        self.assertEqual(out["remaining"], 0)


if __name__ == "__main__":
    unittest.main()
