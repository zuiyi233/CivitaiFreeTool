# -*- coding: utf-8 -*-
"""gallery_download.SegmentedFetcher 单测：本地 127.0.0.1 HTTP 服务器，全程无外网。

覆盖：分段 Range 并发下载、小文件/不支持 Range 的回退、体积上限、503 重试、取消清理、
进程级预算单例。"""
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gallery_download

SIZE = 10 * 1024 * 1024
DATA = bytes((i * 37 + 11) % 251 for i in range(SIZE))


class RangeHandler(BaseHTTPRequestHandler):
    data = DATA
    range_enabled = True
    fail_first = 0
    slow = False
    stall = False
    cut_first = 0
    requests = []
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def _send(self, with_body):
        cls = type(self)
        rng = self.headers.get("Range")
        fail = False
        with cls.lock:
            cls.requests.append((self.command, rng))
            if (cls.fail_first > 0 and self.command == "GET" and rng
                    and not rng.startswith("bytes=0-0")):
                cls.fail_first -= 1
                fail = True
        if fail:
            self.send_response(503)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if cls.range_enabled and rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(cls.data) - 1
            end = min(end, len(cls.data) - 1)
            chunk = cls.data[start:end + 1]
            self.send_response(206)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(cls.data)))
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            if with_body:
                self._write(chunk)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(cls.data)))
        if cls.range_enabled:
            self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if with_body:
            self._write(cls.data)

    def _write(self, chunk):
        cls = type(self)
        if cls.cut_first > 0 and len(chunk) > 65536:
            with cls.lock:
                cut = cls.cut_first > 0
                if cut:
                    cls.cut_first -= 1
            if cut:
                try:
                    self.wfile.write(chunk[:32768])
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.6)
                return
        if cls.stall:
            time.sleep(10)
            return
        if type(self).slow:
            step = 64 * 1024
            for i in range(0, len(chunk), step):
                try:
                    self.wfile.write(chunk[i:i + step])
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
            return
        try:
            self.wfile.write(chunk)
        except OSError:
            pass

    def do_HEAD(self):
        self._send(False)

    def do_GET(self):
        self._send(True)


@pytest.fixture()
def server():
    RangeHandler.data = DATA
    RangeHandler.range_enabled = True
    RangeHandler.fail_first = 0
    RangeHandler.slow = False
    RangeHandler.stall = False
    RangeHandler.cut_first = 0
    RangeHandler.requests = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d/video.mp4" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def make_fetcher(**kw):
    opts = dict(budget=8, timeout=10.0, retries=2,
                segment_min=2 * 1024 * 1024, max_segments=4)
    opts.update(kw)
    return gallery_download.SegmentedFetcher(**opts)


def opener():
    return urllib.request.build_opener()


def leftovers(dest):
    return [p for p in (str(dest) + ".tmp",) + tuple(
        str(dest) + ".tmp.seg%d" % i for i in range(8)) if os.path.exists(p)]


def test_segmented_fetch_downloads_full_file(server, tmp_path):
    dest = tmp_path / "out.mp4"
    fetcher = make_fetcher()
    res = fetcher.fetch(opener(), server, str(dest))
    assert res["ok"] and res["reason"] == ""
    assert res["segments"] == 4 and res["bytes"] == SIZE
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []
    ranges = [rng for cmd, rng in RangeHandler.requests if cmd == "GET" and rng]
    assert len(ranges) == 4


def test_small_size_hint_uses_fallback_without_network(server, tmp_path):
    dest = tmp_path / "small.mp4"
    calls = []

    def fallback():
        calls.append(1)
        dest.write_bytes(b"small")
        return True

    res = make_fetcher().fetch(opener(), server, str(dest), size_hint=1024, fallback=fallback)
    assert res["ok"] and calls == [1]
    assert RangeHandler.requests == []
    assert dest.read_bytes() == b"small"


def test_large_size_hint_segments_instead_of_fallback(server, tmp_path):
    dest = tmp_path / "big-hint.mp4"
    calls = []

    def fallback():
        calls.append(1)
        return True

    res = make_fetcher().fetch(opener(), server, str(dest), size_hint=SIZE, fallback=fallback)
    assert res["ok"] and res["segments"] == 4
    assert calls == []
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []


def test_unknown_size_probes_then_segments_with_fallback(server, tmp_path):
    dest = tmp_path / "unknown-size.mp4"
    calls = []

    def fallback():
        calls.append(1)
        return True

    res = make_fetcher().fetch(opener(), server, str(dest), size_hint=0, fallback=fallback)
    assert res["ok"] and res["segments"] == 4
    assert calls == []
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []


def test_fallback_shares_global_budget(server, tmp_path):
    dest = tmp_path / "budget.mp4"
    fetcher = make_fetcher(budget=1)
    started = threading.Event()
    done = threading.Event()

    def fallback():
        started.set()
        dest.write_bytes(b"ok")
        return True

    def work():
        res = fetcher.fetch(opener(), server, str(dest), size_hint=1024, fallback=fallback)
        assert res["ok"]
        done.set()

    with fetcher.slot():
        t = threading.Thread(target=work)
        t.start()
        assert not started.wait(0.5)
    assert started.wait(3)
    t.join(5)
    assert done.is_set()
    assert dest.read_bytes() == b"ok"


def test_too_large_rejected_before_and_after_probe(server, tmp_path):
    dest = tmp_path / "big.mp4"
    fetcher = make_fetcher()
    res = fetcher.fetch(opener(), server, str(dest), max_bytes=1024, size_hint=5000)
    assert not res["ok"] and res["reason"] == "too_large"
    assert RangeHandler.requests == []
    res = fetcher.fetch(opener(), server, str(dest), max_bytes=1024)
    assert not res["ok"] and res["reason"] == "too_large"
    assert not dest.exists()


def test_non_range_server_falls_back_to_single_stream(server, tmp_path):
    RangeHandler.range_enabled = False
    dest = tmp_path / "plain.mp4"
    res = make_fetcher().fetch(opener(), server, str(dest))
    assert res["ok"] and res["segments"] == 1
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []


def test_retry_after_503_then_succeeds(server, tmp_path):
    RangeHandler.fail_first = 1
    dest = tmp_path / "retry.mp4"
    res = make_fetcher().fetch(opener(), server, str(dest))
    assert res["ok"], res
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []


def test_cancel_stops_and_cleans_up(server, tmp_path):
    RangeHandler.slow = True
    dest = tmp_path / "cancel.mp4"
    fetcher = make_fetcher()
    cancel = threading.Event()
    result = {}

    def work():
        result.update(fetcher.fetch(opener(), server, str(dest), cancel=cancel))

    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.4)
    cancel.set()
    t.join(15)
    assert not t.is_alive()
    assert result.get("reason") == "canceled"
    assert not dest.exists()
    assert leftovers(dest) == []


def test_cancel_aborts_stalled_segment_reads(server, tmp_path):
    RangeHandler.stall = True
    dest = tmp_path / "stalled.mp4"
    fetcher = make_fetcher(timeout=15.0)
    cancel = threading.Event()
    result = {}

    def work():
        result.update(fetcher.fetch(opener(), server, str(dest), cancel=cancel))

    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.5)
    t0 = time.time()
    cancel.set()
    t.join(5)
    assert not t.is_alive()
    assert time.time() - t0 < 3.0
    assert result.get("reason") == "canceled"
    assert leftovers(dest) == []


def test_stalled_read_times_out_and_cleans_up(server, tmp_path):
    RangeHandler.stall = True
    dest = tmp_path / "stall-timeout.mp4"
    res = make_fetcher(timeout=1.0, retries=1).fetch(opener(), server, str(dest))
    assert not res["ok"] and res["reason"] == "failed"
    assert leftovers(dest) == []


def test_poll_timeout_reconnects_and_resumes_segments(server, tmp_path, monkeypatch):
    monkeypatch.setattr(gallery_download, "POLL_TIMEOUT", 0.05)
    RangeHandler.cut_first = 4
    dest = tmp_path / "resume.mp4"
    res = make_fetcher(timeout=5.0, retries=1).fetch(opener(), server, str(dest))
    assert res["ok"], res
    assert dest.read_bytes() == DATA
    assert leftovers(dest) == []
    gets = [rng for cmd, rng in RangeHandler.requests if cmd == "GET" and rng]
    assert len(gets) >= 8


def test_single_stream_resumes_after_poll_timeout(server, tmp_path, monkeypatch):
    monkeypatch.setattr(gallery_download, "POLL_TIMEOUT", 0.05)
    RangeHandler.cut_first = 1
    dest = tmp_path / "single.mp4"
    res = make_fetcher(timeout=5.0)._single_stream(
        opener(), server, str(dest), {"User-Agent": "test"}, 0, None, None)
    assert res["ok"], res
    assert dest.read_bytes() == DATA
    gets = [rng for cmd, rng in RangeHandler.requests if cmd == "GET"]
    assert gets[0] is None and gets[1] == "bytes=32768-"


def test_single_stream_restarts_when_server_ignores_range(server, tmp_path, monkeypatch):
    monkeypatch.setattr(gallery_download, "POLL_TIMEOUT", 0.05)
    RangeHandler.range_enabled = False
    RangeHandler.cut_first = 1
    dest = tmp_path / "single-restart.mp4"
    res = make_fetcher(timeout=5.0)._single_stream(
        opener(), server, str(dest), {"User-Agent": "test"}, 0, None, None)
    assert res["ok"], res
    assert dest.read_bytes() == DATA


def test_get_fetcher_is_shared_per_budget():
    a = gallery_download.get_fetcher(64)
    b = gallery_download.get_fetcher(64)
    c = gallery_download.get_fetcher(32)
    assert a is b and a is not c
    assert a.budget == 64 and c.budget == 32
