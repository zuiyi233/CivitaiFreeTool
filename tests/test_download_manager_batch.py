# -*- coding: utf-8 -*-
"""下载管理批量操作：错误分类、状态保护、429 错峰重试与历史筛选/跨页选择。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import download_diagnosis
import downloader
import webui
from webui import Api


class DownloadClassificationTests(unittest.TestCase):
    def test_paid_and_restricted_errors_are_not_retryable(self):
        meta = download_diagnosis.task_meta("error", "HTTP 403: 需付费/未解锁")
        self.assertEqual(meta["error_category"], "restricted")
        self.assertFalse(meta["retryable"])
        self.assertEqual(meta["error_label"], "下载受限")
        self.assertEqual(download_diagnosis.classify("HTTP 403: 未解锁"), "restricted")

    def test_rate_limit_and_bad_gateway_are_retryable(self):
        self.assertTrue(download_diagnosis.task_meta("error", "HTTP 429: Too Many Requests")["retryable"])
        self.assertTrue(download_diagnosis.task_meta("error", "HTTP 502: Bad Gateway")["retryable"])
        self.assertFalse(download_diagnosis.task_meta("error", "HTTP 401: Unauthorized")["retryable"])
        self.assertTrue(download_diagnosis.task_meta("canceled")["retryable"])
        self.assertFalse(download_diagnosis.task_meta("done")["retryable"])

    def test_task_row_exposes_error_metadata(self):
        api = Api.__new__(Api)
        task = downloader.DownloadTask("https://example.invalid/file", "D:/models", "paid.safetensors")
        task.status = downloader.ST_ERROR
        task.error = "HTTP 403: 需付费/未解锁"
        row = api._task_row(task)
        self.assertEqual(row["error_category"], "restricted")
        self.assertFalse(row["retryable"])
        self.assertEqual(row["error_label"], "下载受限")
        task.status = downloader.ST_ERROR
        task.error = "HTTP 429: Too Many Requests"
        row = api._task_row(task)
        self.assertEqual(row["error_category"], "http_429")
        self.assertTrue(row["retryable"])


def make_task(task_id, status, error=""):
    task = downloader.DownloadTask("https://example.invalid/file", "D:/models", task_id + ".safetensors")
    task.id = task_id
    task.status = status
    task.error = error
    return task


class DownloadBatchActionTests(unittest.TestCase):
    def make_api(self, tasks, api_key="test-key"):
        api = Api.__new__(Api)
        api.cfg = {"api_key": api_key}
        api.dl = SimpleNamespace(
            tasks=tasks,
            retry_task=Mock(),
            resume_task=Mock(),
            pause_task=Mock(),
            remove_task=Mock(return_value={"ok": True}),
            _ensure_workers=Mock(),
            clear_completed=Mock(return_value=True),
            clear_finished=Mock(return_value=True),
            save_tasks=Mock(return_value=True),
        )
        return api

    def test_batch_retry_staggers_large_429_groups(self):
        tasks = [make_task("e%d" % i, downloader.ST_ERROR, "HTTP 429") for i in range(5)]
        api = self.make_api(tasks)
        out = api.dl_action("retry", None, [t.id for t in tasks])
        self.assertTrue(out["ok"])
        self.assertEqual((out["requested"], out["changed"], out["skipped"], out["failed"]), (5, 5, 0, 0))
        self.assertTrue(out["staggered"])
        self.assertEqual(out["stagger_seconds"], webui.DL_RETRY_STAGGER_SECONDS)
        self.assertEqual(out["delayed"], 3)
        delays = [call.kwargs.get("delay", 0) for call in api.dl.retry_task.call_args_list]
        self.assertEqual(delays, [0, 0, 2.0, 2.0, 4.0])

    def test_small_retry_batch_is_not_delayed(self):
        tasks = [make_task("e%d" % i, downloader.ST_ERROR, "HTTP 500") for i in range(3)]
        api = self.make_api(tasks)
        out = api.dl_action("retry_all")
        self.assertFalse(out["staggered"])
        self.assertEqual(api.dl.retry_task.call_count, 3)
        self.assertTrue(all("delay" not in c.kwargs for c in api.dl.retry_task.call_args_list))

    def test_retry_skips_non_failed_states_and_reports_items(self):
        tasks = [
            make_task("err", downloader.ST_ERROR),
            make_task("canceled", downloader.ST_CANCELED),
            make_task("done", downloader.ST_DONE),
            make_task("active", downloader.ST_DOWNLOADING),
        ]
        api = self.make_api(tasks)
        out = api.dl_action("retry", None, [t.id for t in tasks])
        self.assertEqual((out["changed"], out["skipped"]), (2, 2))
        self.assertEqual([t.id for t in [c.args[0] for c in api.dl.retry_task.call_args_list]], ["err", "canceled"])
        self.assertEqual([item["id"] for item in out["items"] if item.get("skipped")], ["done", "active"])

    def test_start_only_touches_startable_states(self):
        tasks = [
            make_task("err", downloader.ST_ERROR),
            make_task("paused", downloader.ST_PAUSED),
            make_task("pending", downloader.ST_PENDING),
            make_task("done", downloader.ST_DONE),
            make_task("active", downloader.ST_DOWNLOADING),
        ]
        api = self.make_api(tasks)
        out = api.dl_action("start_all")
        self.assertEqual((out["changed"], out["skipped"]), (3, 2))
        self.assertEqual(api.dl.retry_task.call_args.args[0].id, "err")
        self.assertEqual(api.dl.resume_task.call_args.args[0].id, "paused")
        api.dl._ensure_workers.assert_called_once()

    def test_pause_archive_remove_have_strict_state_guards(self):
        tasks = [
            make_task("err", downloader.ST_ERROR),
            make_task("done", downloader.ST_DONE),
            make_task("active", downloader.ST_DOWNLOADING),
            make_task("paused", downloader.ST_PAUSED),
        ]
        api = self.make_api(tasks)
        paused = api.dl_action("pause", None, ["err", "done", "active", "paused"])
        self.assertEqual((paused["changed"], paused["skipped"]), (1, 3))
        self.assertEqual(api.dl.pause_task.call_args.args[0].id, "active")

        api.dl.remove_task.reset_mock()
        archived = api.dl_action("archive", None, ["err", "done", "active"])
        self.assertEqual((archived["changed"], archived["skipped"]), (2, 1))
        self.assertEqual([c.args[0].id for c in api.dl.remove_task.call_args_list], ["err", "done"])
        self.assertTrue(all(c.kwargs == {"cleanup_partial": False} for c in api.dl.remove_task.call_args_list))

        api.dl.remove_task.reset_mock()
        removed = api.dl_action("remove", None, ["active", "paused"])
        self.assertEqual(removed["changed"], 2)
        self.assertEqual([c.args[0].id for c in api.dl.remove_task.call_args_list], ["active", "paused"])

    def test_dl_action_requires_api_key_for_network_actions(self):
        tasks = [make_task("err", downloader.ST_ERROR)]
        api = self.make_api(tasks, api_key="")
        for action in ("start", "start_all", "retry", "retry_all"):
            self.assertIs(api.dl_action(action), False, action)
        api.dl.retry_task.assert_not_called()
        self.assertEqual(api.dl_action("remove", None, ["err"])["changed"], 1)
        api.dl.remove_task.assert_called_once()
        self.assertIs(api.dl_action("unknown_action"), False)

    def test_item_failure_is_counted_without_aborting_batch(self):
        tasks = [make_task("a", downloader.ST_ERROR), make_task("b", downloader.ST_ERROR)]
        api = self.make_api(tasks)
        api.dl.retry_task.side_effect = [RuntimeError("fixture boom"), None]
        out = api.dl_action("retry", None, ["a", "b"])
        self.assertEqual((out["changed"], out["failed"]), (1, 1))
        self.assertEqual(out["items"][0]["reason"], "fixture boom")


class DownloadHistoryFilterTests(unittest.TestCase):
    def make_api(self, rows):
        api = Api.__new__(Api)
        api.cfg = {}
        api._history_migration_started = True
        api.dl = SimpleNamespace(
            tasks=[], _active_ids=set(), persistence_error="",
            get_history=lambda: [dict(row) for row in rows],
            drop_history=Mock(return_value={"removed": [], "missing": [], "skipped": []}),
        )
        return api

    def rows(self):
        return [
            {"id": "restricted", "filename": "paid.safetensors", "status": "error",
             "error": "HTTP 403: 需付费/未解锁", "dest_dir": "D:/models"},
            {"id": "rate", "filename": "busy.safetensors", "status": "error",
             "error": "HTTP 429: Too Many Requests", "dest_dir": "D:/models"},
            {"id": "net", "filename": "drop.safetensors", "status": "error",
             "error": "网络中断（连接被掐断）", "dest_dir": "D:/models"},
            {"id": "done", "filename": "ok.safetensors", "status": "done",
             "error": "", "dest_dir": "D:/models"},
            {"id": "cancel", "filename": "canceled.safetensors", "status": "canceled",
             "error": "", "dest_dir": "D:/models"},
            {"id": "auth", "filename": "auth.safetensors", "status": "error",
             "error": "HTTP 401: Unauthorized", "dest_dir": "D:/models"},
        ]

    def test_history_filters_by_category_retryable_and_label(self):
        api = self.make_api(self.rows())
        out = api.get_download_history(page=1, page_size=100, enrich=False, category="restricted")
        self.assertEqual([row["id"] for row in out["items"]], ["restricted"])
        self.assertEqual(out["category"], "restricted")
        out = api.get_download_history(page=1, page_size=100, enrich=False, category="retryable")
        self.assertEqual([row["id"] for row in out["items"]], ["rate", "net", "cancel"])
        out = api.get_download_history(page=1, page_size=100, status="error", enrich=False, category="retryable")
        self.assertEqual([row["id"] for row in out["items"]], ["rate", "net"])
        out = api.get_download_history(page=1, page_size=100, q="下载受限", enrich=False)
        self.assertEqual([row["id"] for row in out["items"]], ["restricted"])
        out = api.get_download_history(page=1, page_size=100, q="http_429", enrich=False)
        self.assertEqual([row["id"] for row in out["items"]], ["rate"])
        self.assertEqual(out["all_total"], 6)
        self.assertEqual(out["total"], 1)

    def test_history_ids_for_cross_page_selection_respect_limit(self):
        api = self.make_api(self.rows())
        out = api.get_download_history_ids(status="error", category="retryable", limit=1)
        self.assertTrue(out["ok"])
        self.assertEqual(out["ids"], ["rate"])
        self.assertEqual((out["total"], out["all_total"], out["limit"]), (2, 6, 1))
        self.assertTrue(out["truncated"])
        out = api.get_download_history_ids(status="error", category="retryable")
        self.assertEqual(out["ids"], ["rate", "net"])
        self.assertFalse(out["truncated"])

    def test_history_batch_delete_only_removes_visible_not_active(self):
        api = self.make_api(self.rows())
        api.dl.tasks = [make_task("restricted", downloader.ST_DOWNLOADING)]
        api.dl.drop_history.return_value = {"ok": True, "removed": ["rate"], "missing": [], "skipped": ["restricted"]}
        out = api.remove_download_history(None, ["restricted", "rate"], False, False)
        self.assertTrue(out["ok"])
        api.dl.drop_history.assert_called_once_with(["restricted", "rate"])
        self.assertIn("已清理 1 条历史记录", out["msg"])
        self.assertIn("仍在队列中已跳过", out["msg"])


class DelayedRetryTimerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(config, "APP_DIR", str(self.root)),
            patch.object(config, "CONFIG_PATH", str(self.root / "user_config.json")),
            patch.object(config, "TASKS_PATH", str(self.root / "tasks.json")),
            patch.object(config, "HISTORY_PATH", str(self.root / "history.json")),
            patch.object(downloader.Downloader, "_ensure_workers"),
            patch.object(downloader.Downloader, "_persist_loop", lambda self: None),
        ]
        for p in self.patches:
            p.start()
        self.dl = downloader.Downloader({"max_concurrent_downloads": 1})

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def task(self, task_id):
        task = downloader.DownloadTask("https://example.invalid/file", str(self.root), task_id + ".safetensors")
        task.id = task_id
        self.dl.add_task(task)
        self.dl._queue.get_nowait()
        task.status = downloader.ST_ERROR
        task.error = "HTTP 429"
        return task

    def wait_dead(self, timer):
        deadline = time.time() + 1
        while timer.is_alive() and time.time() < deadline:
            time.sleep(0.01)
        self.assertFalse(timer.is_alive())

    def test_delayed_retry_wakes_and_queues_task(self):
        task = self.task("delayed")
        self.dl.retry_task(task, delay=0.05)
        self.assertEqual(task.status, downloader.ST_RETRYING)
        deadline = time.time() + 2
        while time.time() < deadline and task.status == downloader.ST_RETRYING:
            time.sleep(0.02)
        self.assertEqual(task.status, downloader.ST_PENDING)
        self.assertFalse(self.dl._queue.empty())
        self.assertEqual(self.dl._queue.get_nowait().id, "delayed")

    def test_pause_cancels_delayed_retry_timer(self):
        task = self.task("pause-delayed")
        self.dl.retry_task(task, delay=30)
        self.assertEqual(task.status, downloader.ST_RETRYING)
        timer = task._retry_timer
        self.dl.pause_task(task)
        self.assertEqual(task.status, downloader.ST_PAUSED)
        self.assertIsNone(getattr(task, "_retry_timer", None))
        self.wait_dead(timer)
        time.sleep(0.05)
        self.assertEqual(task.status, downloader.ST_PAUSED)
        self.assertTrue(self.dl._queue.empty())

    def test_remove_cancels_delayed_retry_timer(self):
        task = self.task("remove-delayed")
        self.dl.retry_task(task, delay=30)
        timer = task._retry_timer
        self.dl.remove_task(task)
        self.wait_dead(timer)
        self.assertIsNone(getattr(task, "_retry_timer", None))
        self.assertTrue(all(t.id != "remove-delayed" for t in self.dl.tasks))
        self.assertEqual(len(self.dl.get_history()), 1)

    def test_persisted_retrying_task_is_recoverable_after_restart(self):
        task = self.task("restart-delayed")
        self.dl.retry_task(task, delay=30)
        self.dl.save_tasks()
        other = downloader.Downloader({})
        other.load_tasks(resume=True)
        self.assertEqual([(t.id, t.status) for t in other.tasks], [("restart-delayed", downloader.ST_PENDING)])
        self.assertFalse(other._queue.empty())


if __name__ == "__main__":
    unittest.main()