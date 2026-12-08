# -*- coding: utf-8 -*-
"""v12 N7：扩展/桌面共用的任务取消、重试、暂停与继续。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import downloader
import webui


class FakeTask:
    def __init__(self, task_id, status):
        self.id = task_id
        self.status = status
        self.info = {}


class FakeDownloader:
    def __init__(self, tasks):
        self.tasks = list(tasks)
        self.calls = []

    def remove_task(self, task):
        self.calls.append(("remove", task.id))
        self.tasks.remove(task)
        return {"ok": True, "msg": "任务已移除；历史保留"}

    def retry_task(self, task):
        self.calls.append(("retry", task.id))
        task.status = downloader.ST_PENDING

    def pause_task(self, task):
        self.calls.append(("pause", task.id))
        task.status = downloader.ST_PAUSED

    def resume_task(self, task):
        self.calls.append(("resume", task.id))
        task.status = downloader.ST_PENDING


def make_api(tasks):
    api = webui.Api.__new__(webui.Api)
    api.dl = FakeDownloader(tasks)
    return api


class DownloadTaskActionTests(unittest.TestCase):
    def test_cancel_running_task_removes_queue_row(self):
        task = FakeTask("t1", downloader.ST_DOWNLOADING)
        api = make_api([task])
        out = api.download_task_action("t1", "cancel")
        self.assertTrue(out["ok"], out)
        self.assertEqual(api.dl.calls, [("remove", "t1")])
        self.assertEqual(api.dl.tasks, [])

    def test_cancel_terminal_task_is_rejected(self):
        api = make_api([FakeTask("t1", downloader.ST_DONE)])
        out = api.download_task_action("t1", "cancel")
        self.assertFalse(out["ok"])
        self.assertEqual(api.dl.calls, [])

    def test_retry_only_failed_or_canceled(self):
        failed = FakeTask("t1", downloader.ST_ERROR)
        done = FakeTask("t2", downloader.ST_DONE)
        api = make_api([failed, done])
        self.assertTrue(api.download_task_action("t1", "retry")["ok"])
        self.assertFalse(api.download_task_action("t2", "retry")["ok"])
        self.assertEqual(api.dl.calls, [("retry", "t1")])

    def test_pause_and_resume(self):
        task = FakeTask("t1", downloader.ST_DOWNLOADING)
        api = make_api([task])
        self.assertTrue(api.download_task_action("t1", "pause")["ok"])
        self.assertEqual(task.status, downloader.ST_PAUSED)
        self.assertTrue(api.download_task_action("t1", "resume")["ok"])
        self.assertEqual(task.status, downloader.ST_PENDING)
        self.assertEqual(api.dl.calls, [("pause", "t1"), ("resume", "t1")])

    def test_unknown_action_and_task(self):
        api = make_api([])
        self.assertFalse(api.download_task_action("t1", "explode")["ok"])
        self.assertFalse(api.download_task_action("t1", "cancel")["ok"])


if __name__ == "__main__":
    unittest.main()
