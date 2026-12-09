"""批量入队回归：200 条 URL 只用一个入队线程，不按条起线程。"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


class BatchEnqueueTests(unittest.TestCase):
    def test_two_hundred_urls_use_one_worker_and_do_not_balloon_threads(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"api_key": "synthetic-test-key"}
        api.log_error = Mock()
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def enqueue_one(url, dest_subdir="", allow_route=True):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.003)
            with lock:
                active["now"] -= 1
            return {"url": url, "ok": True}

        api._enqueue_one = enqueue_one
        before = threading.active_count()
        started = time.time()
        for index in range(200):
            self.assertEqual(api.dl_enqueue_url("https://civitai.red/models/%d" % (1000 + index)),
                             {"started": True})
        submit_s = time.time() - started
        peak = threading.active_count()
        deadline = time.time() + 20
        while time.time() < deadline:
            if api.download_queue_stats()["enqueue_depth"] == 0:
                break
            time.sleep(0.02)
        stats = api.download_queue_stats()
        self.assertEqual(stats["enqueue_depth"], 0)
        self.assertEqual(active["max"], 1, "入队必须串行，不能每条 URL 起线程")
        self.assertLessEqual(peak - before, 3)
        self.assertLess(submit_s, 2.0, "200 次提交本身不能被后台写盘拖慢")
        self.assertEqual(stats["enqueue_workers"], 1)
        self.assertIn("thread_count", stats)


if __name__ == "__main__":
    unittest.main()


class BatchSubmitTests(unittest.TestCase):
    def _api(self, tmp, results=None):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"api_key": "synthetic-test-key", "download_batch_rate_per_s": 10}
        api.log_error = Mock()
        api._download_batches_path = lambda: tmp
        results = results or {}
        api._enqueue_one = lambda url, **kwargs: results.get(url, {"url": url, "ok": True, "task_id": "t-" + url[-1]})
        return api

    def test_batch_submit_records_each_url_and_dedupes(self):
        import download_batches
        tmp = os.path.join(tempfile.mkdtemp(prefix="cft-batch-"), "download_batches.json")
        api = self._api(tmp)
        out = api.dl_submit_urls(["https://civitai.red/models/1",
                                  "https://civitai.red/models/2",
                                  "https://civitai.red/models/1",
                                  "https://example.com/not-model"], rate_per_s=10)
        self.assertTrue(out["ok"])
        self.assertEqual(out["accepted"], 2)
        self.assertEqual(len(out["rejected"]), 1)
        deadline = time.time() + 10
        while time.time() < deadline:
            state = api.download_batch_state(out["batch_id"])["batch"]
            if state["pending"] == 0:
                break
            time.sleep(0.02)
        state = api.download_batch_state(out["batch_id"])["batch"]
        self.assertEqual(state["done"], 2)
        self.assertEqual(state["ok"], 2)
        self.assertEqual(download_batches.get(tmp, out["batch_id"])["state"], "done")

    def test_batch_submit_reports_paid_skip(self):
        tmp = os.path.join(tempfile.mkdtemp(prefix="cft-batch-"), "download_batches.json")
        api = self._api(tmp, {"https://civitai.red/models/9": {
            "url": "https://civitai.red/models/9", "ok": False, "paid": True,
            "msg": "paid"}})
        out = api.dl_submit_urls(["https://civitai.red/models/9"], rate_per_s=10)
        deadline = time.time() + 10
        while time.time() < deadline:
            state = api.download_batch_state(out["batch_id"])["batch"]
            if state["pending"] == 0:
                break
            time.sleep(0.02)
        state = api.download_batch_state(out["batch_id"])["batch"]
        self.assertEqual(state["skipped"], 1)
        self.assertEqual(state["items"][0]["state"], "skipped")
