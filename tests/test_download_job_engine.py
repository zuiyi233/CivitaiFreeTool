# -*- coding: utf-8 -*-
"""下载任务与持久账本的接线：完成证据、崩溃恢复、孤儿对账。"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import downloader
import job_engine


class DownloadJobEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks_path = self.root / "tasks.json"
        self.history_path = self.root / "history.json"
        self.patches = [
            patch.object(config, "TASKS_PATH", str(self.tasks_path)),
            patch.object(config, "HISTORY_PATH", str(self.history_path)),
            patch.object(downloader.Downloader, "_persist_loop", lambda self: None),
            patch.object(downloader.Downloader, "_ensure_workers", lambda self: None),
        ]
        for item in self.patches:
            item.start()
        self.engine = job_engine.JobEngine(str(self.root / "jobs.sqlite3"))
        self.dl = downloader.Downloader({"max_concurrent_downloads": 1},
                                        job_engine=self.engine)

    def tearDown(self):
        self.dl.close()
        for item in reversed(self.patches):
            item.stop()

    def task(self, name="model.safetensors"):
        return downloader.DownloadTask("https://example.invalid/file?token=secret",
                                       str(self.root), name,
                                       expected_sha256="a" * 64,
                                       info={"model_id": "1", "version_id": "2"})

    def test_completion_records_evidence_without_signed_url(self):
        task = self.task()
        self.dl.add_task(task)
        (self.root / task.filename).write_bytes(b"model")
        task.status = downloader.ST_DONE
        task.downloaded = task.total = 5
        task.actual_sha256 = "a" * 64
        task.verification_status = "verified"
        self.dl._notify(task)
        job = self.engine.get(task.id)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"]["size"], 5)
        self.assertEqual(job["result"]["sha256"], "a" * 64)
        self.assertEqual(job["payload"]["url"], "https://example.invalid/file")
        self.assertNotIn("token", json.dumps(job))

    def test_failed_then_retry_reopens_job(self):
        task = self.task()
        self.dl.add_task(task)
        task.status = downloader.ST_ERROR
        task.error = "HTTP 429"
        self.dl._notify(task)
        self.assertEqual(self.engine.get(task.id)["status"], "failed")
        task.status = downloader.ST_PENDING
        task.error = ""
        self.dl._notify(task)
        self.assertEqual(self.engine.get(task.id)["status"], "queued")

    def test_crashed_download_is_requeued_and_resumed(self):
        payload = {
            "id": "crashed-1", "url": "https://example.invalid/file",
            "dest_dir": str(self.root), "filename": "crashed.safetensors",
            "expected_sha256": "a" * 64, "info": {},
            "status": downloader.ST_DOWNLOADING, "downloaded": 100,
            "total": 1000, "progress": 10, "created_at": 1, "updated_at": 1,
            "batch_id": "crashed-1", "batch_started_at": 1,
        }
        self.tasks_path.write_text(json.dumps([payload]), encoding="utf-8")
        self.engine.create("download", payload["filename"], total=1000,
                           status="running", job_id="crashed-1",
                           payload={"url": payload["url"]})
        self.dl.load_tasks(resume=True)
        task = self.dl.tasks[0]
        self.assertEqual(task.status, downloader.ST_PENDING)
        self.assertEqual(task.downloaded, 100)
        self.assertEqual(self.engine.get(task.id)["status"], "queued")
        self.assertEqual(self.dl._queue.get_nowait().id, task.id)

    def test_paused_job_stays_paused_across_restart(self):
        payload = {
            "id": "paused-1", "url": "https://example.invalid/file",
            "dest_dir": str(self.root), "filename": "paused.safetensors",
            "expected_sha256": "", "info": {}, "status": downloader.ST_PAUSED,
            "downloaded": 100, "total": 1000, "progress": 10,
            "created_at": 1, "updated_at": 1, "batch_id": "paused-1",
            "batch_started_at": 1,
        }
        self.tasks_path.write_text(json.dumps([payload]), encoding="utf-8")
        self.dl.load_tasks(resume=True)
        self.assertEqual(self.dl.tasks[0].status, downloader.ST_PAUSED)
        self.assertEqual(self.engine.get("paused-1")["status"], "paused")
        self.assertTrue(self.dl._queue.empty())

    def test_orphan_active_job_is_marked_interrupted(self):
        self.engine.create("download", "gone", status="queued", job_id="gone-1")
        self.dl.load_tasks(resume=True)
        self.assertEqual(self.engine.get("gone-1")["status"], "interrupted")

    def test_existing_verified_file_is_recovered_without_network(self):
        data = b"already complete"
        path = self.root / "complete.safetensors"
        path.write_bytes(data)
        task = downloader.DownloadTask(
            "https://example.invalid/should-not-be-requested", str(self.root),
            path.name, hashlib.sha256(data).hexdigest())
        self.dl.add_task(task)
        task.status = downloader.ST_PENDING
        self.dl._download_impl(task)
        self.assertEqual(task.status, downloader.ST_DONE)
        self.assertEqual(task.verification_status, "verified")
        self.assertEqual(task.downloaded, len(data))
        self.assertFalse((self.root / (path.name + ".part")).exists())
        self.assertEqual(self.engine.get(task.id)["status"], "done")

    def test_existing_mismatched_file_is_not_overwritten(self):
        path = self.root / "conflict.safetensors"
        path.write_bytes(b"other content")
        task = downloader.DownloadTask(
            "https://example.invalid/should-not-be-requested", str(self.root),
            path.name, hashlib.sha256(b"wanted").hexdigest())
        self.dl.add_task(task)
        task.status = downloader.ST_PENDING
        self.dl._download_impl(task)
        self.assertEqual(task.status, downloader.ST_ERROR)
        self.assertEqual(task.verification_status, "mismatch")
        self.assertEqual(path.read_bytes(), b"other content")

    def test_evidence_imports_legacy_history_only_once(self):
        task_id = "legacy-history-1"
        self.dl.history[task_id] = {
            "id": task_id, "filename": "legacy.safetensors",
            "dest_dir": str(self.root), "file_path": str(self.root / "legacy.safetensors"),
            "status": downloader.ST_ERROR, "error": "HTTP 429",
            "downloaded": 12, "total": 24, "created_at": 1, "updated_at": 2,
            "finished_at": 3, "expected_sha256": "", "actual_sha256": "",
            "verification_status": "unverified", "batch_id": task_id,
            "batch_started_at": 1,
        }
        first = self.dl.job_evidence(task_id)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["job"]["status"], "failed")
        self.assertTrue(first["asset"], first)
        self.assertEqual(first["asset"]["status"], "missing")
        self.assertIn("history_import", [event["event"] for event in first["events"]])
        second = self.dl.job_evidence(task_id)
        self.assertEqual([event["event"] for event in second["events"]].count("history_import"), 1)

    def test_webui_exposes_evidence_with_limit(self):
        import webui
        task = self.task()
        self.dl.add_task(task)
        api = webui.Api.__new__(webui.Api)
        api.dl = self.dl
        out = api.download_evidence(task.id, 2)
        self.assertTrue(out["ok"], out)
        self.assertLessEqual(len(out["events"]), 2)

    def test_evidence_missing_task_returns_code(self):
        out = self.dl.job_evidence("does-not-exist")
        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "not_found")

    def test_ledger_failure_does_not_block_download_state(self):
        class Broken:
            def get(self, *_args, **_kwargs):
                raise OSError("ledger unavailable")

        self.dl.job_engine = Broken()
        task = self.task()
        self.dl.add_task(task)
        task.status = downloader.ST_DONE
        task.downloaded = task.total = 5
        self.dl._notify(task)
        self.assertEqual(task.status, downloader.ST_DONE)
        self.assertIn("ledger unavailable", self.dl.job_engine_error)


if __name__ == "__main__":
    unittest.main()
