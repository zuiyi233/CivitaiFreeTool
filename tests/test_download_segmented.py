"""分段下载回归：本地 Range 服务器，不发外网、不碰真实模型。"""
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import downloader


class _RangeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = self.server.payload
        requested = self.headers.get("Range")
        with self.server.lock:
            self.server.requests.append(requested or "")
            limited = (getattr(self.server, "rate_limit_once", False)
                       and requested and requested != "bytes=0-"
                       and not getattr(self.server, "rate_limited", False))
            if limited:
                self.server.rate_limited = True
        if limited:
            self.send_response(429)
            self.send_header("Retry-After", "7")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.server.range_support and requested:
            start_raw, end_raw = requested.split("=", 1)[1].split("-", 1)
            start = int(start_raw)
            end = min(int(end_raw) if end_raw else len(payload) - 1, len(payload) - 1)
            body = payload[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(payload)))
        else:
            body = payload
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        try:
            for offset in range(0, len(body), 262144):
                self.wfile.write(body[offset:offset + 262144])
                self.wfile.flush()
                time.sleep(0.002)
        except (ConnectionError, OSError):
            pass


class _RangeServer:
    def __init__(self, payload, range_support=True, rate_limit_once=False):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
        self.httpd.daemon_threads = True
        self.httpd.payload = payload
        self.httpd.range_support = range_support
        self.httpd.rate_limit_once = rate_limit_once
        self.httpd.rate_limited = False
        self.httpd.requests = []
        self.httpd.lock = threading.Lock()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/model.bin" % self.httpd.server_address[1]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class SegmentedDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        patches = [patch.object(config, "TASKS_PATH", os.path.join(self.root, "tasks.json")),
                   patch.object(config, "HISTORY_PATH", os.path.join(self.root, "history.json")),
                   patch.object(config, "load_history", return_value=[]),
                   patch.object(downloader.Downloader, "_persist_loop", lambda self: None)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def manager(self, connections=4):
        return downloader.Downloader({"download_dir": self.root, "max_concurrent_downloads": 1,
                                      "download_connections_per_file": connections,
                                      "download_auto_tune": False, "download_retry": 0})

    def task(self, manager, url, sha=""):
        item = downloader.DownloadTask(url, self.root, "model.bin", sha)
        item._claimed_dest = self.root
        manager.tasks.append(item)
        manager._pause_events[item.id] = threading.Event()
        manager._cancel_events[item.id] = threading.Event()
        return item

    def test_fresh_download_uses_four_parallel_ranges(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE, task.error)
        self.assertEqual(Path(self.root, "model.bin").read_bytes(), payload)
        self.assertFalse(downloader.Downloader._segment_paths(os.path.join(self.root, "model.bin.part")))
        ranged = [r for r in server.httpd.requests if r and r not in ("bytes=0-0", "bytes=0-")]
        self.assertEqual(len(ranged), 4, server.httpd.requests)

    def test_sixteen_parallel_ranges_use_full_per_file_cap(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager(connections=16)
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024 * 1024):
            manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE, task.error)
        self.assertEqual(Path(self.root, "model.bin").read_bytes(), payload)
        ranged = [r for r in server.httpd.requests if r and r not in ("bytes=0-0", "bytes=0-")]
        self.assertEqual(len(ranged), 16, server.httpd.requests)

    def test_segment_429_carries_retry_after(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload, rate_limit_once=True)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_ERROR, task.error)
        self.assertEqual(task._retry_after, 7.0)
        self.assertIn("429", task.error)

    def test_server_without_range_falls_back_to_single_request(self):
        payload = os.urandom(16 * 1024 * 1024)
        server = _RangeServer(payload, range_support=False)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE, task.error)
        self.assertEqual(Path(self.root, "model.bin").read_bytes(), payload)
        self.assertEqual(len(server.httpd.requests), 1, server.httpd.requests)

    def test_pause_keeps_segments_and_resume_completes(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        thread = threading.Thread(target=manager._download_once, args=(task,))
        thread.start()
        deadline = time.time() + 5
        while time.time() < deadline and task.downloaded < 1024 * 1024:
            time.sleep(0.02)
        manager._pause_events[task.id].set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(task.status, downloader.ST_PAUSED, task.error)
        self.assertTrue(downloader.Downloader._segment_paths(os.path.join(self.root, "model.bin.part")))
        manager._pause_events[task.id].clear()
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE, task.error)
        self.assertEqual(Path(self.root, "model.bin").read_bytes(), payload)

    def test_hash_mismatch_never_promotes_and_restarts_once(self):
        payload = os.urandom(16 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, "00" * 32)
        manager._download_once(task)
        self.assertTrue(task.error.startswith("RESUME_RESTART:"), (task.status, task.error))
        self.assertFalse(Path(self.root, "model.bin").exists())
        task._resume_restarted = True
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_ERROR)
        self.assertIn("SHA256", task.error)
        self.assertFalse(Path(self.root, "model.bin").exists())

    def test_resume_rebalances_remaining_segments_into_more_connections(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager(connections=4)
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024 * 1024):
            thread = threading.Thread(target=manager._download_once, args=(task,))
            thread.start()
            deadline = time.time() + 5
            while time.time() < deadline and task.downloaded < 1024 * 1024:
                time.sleep(0.02)
            manager._pause_events[task.id].set()
            thread.join(10)
            self.assertEqual(task.status, downloader.ST_PAUSED, task.error)
            before = len([r for r in server.httpd.requests if r and r not in ("bytes=0-0", "bytes=0-")])
            self.assertEqual(before, 4, server.httpd.requests)
            manager.cfg["download_connections_per_file"] = 8
            manager._pause_events[task.id].clear()
            manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE, task.error)
        self.assertEqual(Path(self.root, "model.bin").read_bytes(), payload)
        ranged = [r for r in server.httpd.requests if r and r not in ("bytes=0-0", "bytes=0-")]
        self.assertEqual(len(ranged) - before, 8, ranged)

    def test_rebalance_segments_splits_only_incomplete_and_keeps_bytes(self):
        manager = self.manager(connections=8)
        tmp = os.path.join(self.root, "model.bin.part")
        meta_path = tmp + ".meta"
        total = 40 * 1024 * 1024
        ranges = [(0, 10 * 1024 * 1024 - 1), (10 * 1024 * 1024, 20 * 1024 * 1024 - 1),
                  (20 * 1024 * 1024, 30 * 1024 * 1024 - 1), (30 * 1024 * 1024, total - 1)]
        existing = [10 * 1024 * 1024, 3 * 1024 * 1024, 0, 0]
        for index, size in enumerate(existing):
            with open(downloader.Downloader._segment_path(tmp, index), "wb") as f:
                f.write(b"\x01" * size)
        downloader.Downloader._write_part_meta(meta_path, {
            "v": 2, "mode": "seg", "total": total, "ranges": [list(r) for r in ranges],
            "url_sha": "x", "expected_sha256": "", "etag": "", "last_modified": "", "updated_at": 0})
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024 * 1024):
            new_ranges, new_existing = manager._rebalance_segments(tmp, meta_path, total, ranges, existing)
        self.assertEqual(len(new_ranges), 9)
        self.assertEqual(new_ranges[0], ranges[0])
        self.assertEqual(new_ranges[-1][1], total - 1)
        cursor = 0
        for start, end in new_ranges:
            self.assertEqual(start, cursor)
            self.assertLessEqual(start, end)
            cursor = end + 1
        self.assertEqual(cursor, total)
        self.assertEqual(new_existing[0], existing[0])
        self.assertEqual(new_existing[1], existing[1])
        self.assertEqual(sum(new_existing), sum(existing))
        self.assertEqual(os.path.getsize(downloader.Downloader._segment_path(tmp, 1)), existing[1])
        self.assertFalse(os.path.exists(downloader.Downloader._segment_path(tmp, 2)))
        meta = downloader.Downloader._read_part_meta(meta_path)
        self.assertEqual([tuple(r) for r in meta["ranges"]], new_ranges)
        self.assertEqual(meta["total"], total)

    def test_rebalance_tail_uses_full_connections_even_with_complete_ranges(self):
        manager = self.manager(connections=16)
        tmp = os.path.join(self.root, "model.bin.part")
        meta_path = tmp + ".meta"
        total = 160 * 1024 * 1024
        step = total // 16
        ranges = [(i * step, (i + 1) * step - 1 if i < 15 else total - 1) for i in range(16)]
        existing = [end - start + 1 for start, end in ranges]
        for index in (12, 13, 14, 15):
            existing[index] = (ranges[index][1] - ranges[index][0] + 1) // 2
        for index, size in enumerate(existing):
            with open(downloader.Downloader._segment_path(tmp, index), "wb") as f:
                f.write(b"\x01" * size)
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024 * 1024):
            new_ranges, new_existing = manager._rebalance_segments(tmp, meta_path, total, ranges, existing)
        self.assertEqual(len(new_ranges), 12 + 16)
        self.assertEqual(sum(1 for have, (s, e) in zip(new_existing, new_ranges)
                             if have < e - s + 1), 16)
        self.assertEqual(sum(new_existing), sum(existing))
        cursor = 0
        for start, end in new_ranges:
            self.assertEqual(start, cursor)
            cursor = end + 1
        self.assertEqual(cursor, total)

    def test_rebalance_skips_when_remaining_below_segment_floor(self):
        manager = self.manager(connections=8)
        tmp = os.path.join(self.root, "model.bin.part")
        meta_path = tmp + ".meta"
        total = 40 * 1024 * 1024
        ranges = [(0, 10 * 1024 * 1024 - 1), (10 * 1024 * 1024, 20 * 1024 * 1024 - 1),
                  (20 * 1024 * 1024, 30 * 1024 * 1024 - 1), (30 * 1024 * 1024, total - 1)]
        existing = [10 * 1024 * 1024, 10 * 1024 * 1024, 10 * 1024 * 1024, 9 * 1024 * 1024]
        for index, size in enumerate(existing):
            with open(downloader.Downloader._segment_path(tmp, index), "wb") as f:
                f.write(b"\x01" * size)
        new_ranges, new_existing = manager._rebalance_segments(tmp, meta_path, total, ranges, existing)
        self.assertEqual(new_ranges, ranges)
        self.assertEqual(new_existing, existing)
        self.assertEqual(os.path.getsize(downloader.Downloader._segment_path(tmp, 3)), existing[3])

    def test_rebalance_rolls_back_when_meta_write_fails(self):
        manager = self.manager(connections=8)
        tmp = os.path.join(self.root, "model.bin.part")
        meta_path = tmp + ".meta"
        total = 40 * 1024 * 1024
        ranges = [(0, 10 * 1024 * 1024 - 1), (10 * 1024 * 1024, 20 * 1024 * 1024 - 1),
                  (20 * 1024 * 1024, 30 * 1024 * 1024 - 1), (30 * 1024 * 1024, total - 1)]
        existing = [10 * 1024 * 1024, 3 * 1024 * 1024, 0, 0]
        for index, size in enumerate(existing):
            with open(downloader.Downloader._segment_path(tmp, index), "wb") as f:
                f.write(b"\x01" * size)
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024 * 1024), \
                patch.object(downloader.Downloader, "_write_part_meta", staticmethod(lambda *a, **k: False)):
            new_ranges, new_existing = manager._rebalance_segments(tmp, meta_path, total, ranges, existing)
        self.assertEqual(new_ranges, ranges)
        self.assertEqual(new_existing, existing)
        for index, size in enumerate(existing):
            path = downloader.Downloader._segment_path(tmp, index)
            self.assertEqual(os.path.getsize(path), size)
        self.assertFalse(os.path.exists(downloader.Downloader._segment_path(tmp, 4)))

    def test_cancel_cleanup_removes_segments_only(self):
        payload = os.urandom(32 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        manager = self.manager()
        task = self.task(manager, server.url, hashlib.sha256(payload).hexdigest())
        thread = threading.Thread(target=manager._download_once, args=(task,))
        thread.start()
        deadline = time.time() + 5
        while time.time() < deadline and task.downloaded < 1024 * 1024:
            time.sleep(0.02)
        manager.remove_task(task)
        thread.join(10)
        self.assertFalse(thread.is_alive())
        manager._cleanup_removed_part(task)   # worker 在写入线程关闭后的同一步
        part = os.path.join(self.root, "model.bin.part")
        self.assertFalse(downloader.Downloader._segment_paths(part))
        self.assertFalse(os.path.exists(part))
        self.assertFalse(os.path.exists(part + ".meta"))


if __name__ == "__main__":
    unittest.main()
