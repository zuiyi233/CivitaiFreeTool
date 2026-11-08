"""有界自适应并发的档位与控制逻辑；不发起网络、不启动真实 worker。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import downloader


class DownloadTuneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        patches = [
            patch.object(config, "TASKS_PATH", os.path.join(self.root, "tasks.json")),
            patch.object(config, "HISTORY_PATH", os.path.join(self.root, "history.json")),
            patch.object(config, "load_history", return_value=[]),
            patch.object(downloader.Downloader, "_persist_loop", lambda self: None),
            patch.object(downloader.Downloader, "_tune_loop", lambda self: None),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def manager(self, files=10, conns=16, auto=True):
        d = downloader.Downloader({
            "download_dir": self.root,
            "max_concurrent_downloads": files,
            "download_connections_per_file": conns,
            "download_auto_tune": auto,
            "download_retry": 0,
        })
        self.addCleanup(d.close)
        d._ensure_workers = lambda: None
        d._active_ids.add("active-fixture")
        d._queue.put(object())
        return d

    def window(self, d, mbytes, now, started=0):
        d._tune_window_start = now - downloader.TUNE_WINDOW_S - 1
        d._tune_window_bytes = int(mbytes * 1024 * 1024)
        d._tune_task_seq += started
        d._tune_tick(now)

    def test_manual_mode_uses_configured_limits_and_hard_cap(self):
        d = self.manager(files=10, conns=16, auto=False)
        self.assertFalse(d.tuning_snapshot()["enabled"])
        self.assertEqual((d._max_active_downloads(), d._connections_per_file()), (10, 16))
        self.assertEqual(d._connection_limit(), 160)
        snap = d.tuning_snapshot()
        self.assertEqual((snap["files"], snap["connections"]), (10, 16))

    def test_ramps_from_5x8_to_10x16_only_when_throughput_improves(self):
        d = self.manager()
        self.assertEqual((d._max_active_downloads(), d._connections_per_file()), (5, 8))
        t0 = time.monotonic()

        self.window(d, 100, t0 + 1)
        snap = d.tuning_snapshot()
        self.assertTrue(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (10, 8))

        self.window(d, 200, t0 + 100, started=1)
        snap = d.tuning_snapshot()
        self.assertFalse(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (10, 8))

        self.window(d, 200, t0 + 200, started=1)
        snap = d.tuning_snapshot()
        self.assertTrue(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (10, 16))

        self.window(d, 300, t0 + 300, started=1)
        snap = d.tuning_snapshot()
        self.assertFalse(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (10, 16))
        self.assertEqual(d._connection_limit(), 160)

    def test_reverts_and_cools_down_when_probe_is_not_faster(self):
        d = self.manager()
        t0 = time.monotonic()
        self.window(d, 100, t0 + 1)
        self.assertEqual(d.tuning_snapshot()["files"], 10)
        self.window(d, 50, t0 + 100, started=1)
        snap = d.tuning_snapshot()
        self.assertFalse(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (5, 8))
        self.assertGreater(snap["blocked_s"], 0)

    def test_429_backs_off_one_tier_and_blocks_upward_probes(self):
        d = self.manager()
        d._note_download_error("HTTP 429: Too Many Requests")
        snap = d.tuning_snapshot()
        self.assertEqual((snap["files"], snap["connections"]), (5, 4))
        self.assertGreater(snap["blocked_s"], 0)

    def test_403_is_not_treated_as_throttling(self):
        d = self.manager()
        d._note_download_error("HTTP 403: Forbidden")
        snap = d.tuning_snapshot()
        self.assertEqual((snap["files"], snap["connections"]), (5, 8))
        self.assertEqual(snap["reason"], "reset")

    def test_three_network_failures_back_off(self):
        d = self.manager()
        d._note_tune_failure("network")
        d._note_tune_failure("network")
        self.assertEqual(d.tuning_snapshot()["connections"], 8)
        d._note_tune_failure("network")
        snap = d.tuning_snapshot()
        self.assertEqual((snap["files"], snap["connections"]), (5, 4))
        self.assertGreater(snap["blocked_s"], 0)

    def test_new_tier_is_cancelled_if_no_task_uses_it(self):
        d = self.manager()
        t0 = time.monotonic()
        self.window(d, 100, t0 + 1)
        self.assertTrue(d.tuning_snapshot()["probing"])
        for offset in (100, 200, 300):
            self.window(d, 100, t0 + offset)
        snap = d.tuning_snapshot()
        self.assertFalse(snap["probing"])
        self.assertEqual((snap["files"], snap["connections"]), (5, 8))


if __name__ == "__main__":
    unittest.main()
