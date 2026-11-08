"""批量入队回归：200 条 URL 只用一个入队线程，不按条起线程。"""
import sys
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
