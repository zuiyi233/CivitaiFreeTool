#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wave 0 下载可靠性基线：本机故障服务器，不访问外网、不碰真实模型。

覆盖：正常 Range 下载、连接中途被掐断后续传、429 后重试、哈希不符不冒充完成、
进程被杀后重启自动续传。输出 JSON，失败返回非 0；不替代完整测试套件。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
import downloader
import job_engine

CHUNK = 64 * 1024
PAYLOAD_SIZE = 6 * 1024 * 1024
SLOW_DELAY = 0.008
TOTAL_TIMEOUT = 45.0


def payload_bytes():
    return bytes((index * 37 + 11) % 251 for index in range(PAYLOAD_SIZE))


class FaultHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _range(self):
        raw = str(self.headers.get("Range") or "").strip()
        if not raw.startswith("bytes="):
            return None
        spec = raw[6:].split(",", 1)[0].strip()
        if "-" not in spec:
            return None
        start, end = spec.split("-", 1)
        try:
            start = int(start) if start else 0
            end = int(end) if end else len(self.server.payload) - 1
        except ValueError:
            return None
        if start < 0 or end < start:
            return None
        return start, min(end, len(self.server.payload) - 1)

    def _headers(self, status, length, start=0, end=None, total=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", '"cft-fixture-v1"')
        self.send_header("Last-Modified", "Wed, 01 Jan 2025 00:00:00 GMT")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" %
                             (start, end, total if total is not None else len(self.server.payload)))

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        mode = str((query.get("mode") or ["normal"])[0])
        with self.server.lock:
            if mode == "429" and not self.server.limited:
                self.server.limited = True
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            drop = mode == "drop" and not self.server.dropped
            if drop:
                self.server.dropped = True
        data = self.server.payload
        if mode == "corrupt":
            data = bytearray(data)
            data[len(data) // 2] ^= 0xFF
            data = bytes(data)
        span = self._range()
        if span is None:
            start, end, status = 0, len(data) - 1, 200
        else:
            start, end, status = span[0], span[1], 206
        if start >= len(data):
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % len(data))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = data[start:end + 1]
        if drop:
            body = body[:max(1, len(body) // 3)]
        advertised = len(data) - start if drop else len(body)
        self._headers(status, advertised, start, end, len(data))
        if status == 200:
            self.send_header("X-Fixture-Status", "full")
        self.end_headers()
        try:
            for offset in range(0, len(body), CHUNK):
                self.wfile.write(body[offset:offset + CHUNK])
                self.wfile.flush()
                if mode == "slow":
                    time.sleep(SLOW_DELAY)
        except (BrokenPipeError, ConnectionResetError):
            return
        if drop:
            self.close_connection = True


class FaultServer:
    def __init__(self):
        self.payload = payload_bytes()
        self.lock = threading.Lock()
        self.dropped = False
        self.limited = False
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FaultHandler)
        self.httpd.daemon_threads = True
        self.httpd.lock = self.lock
        self.httpd.payload = self.payload
        self.httpd.dropped = False
        self.httpd.limited = False
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/fixture.bin" % self.httpd.server_address[1]

    def reset(self):
        with self.lock:
            self.httpd.dropped = False
            self.httpd.limited = False

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def expected_sha(server):
    return hashlib.sha256(server.payload).hexdigest()


def wait_terminal(dl, task, timeout=TOTAL_TIMEOUT):
    """错误可能是重试前的瞬时态；连续 2 秒不再变化才算真正终态。"""
    deadline = time.time() + timeout
    stable_since = None
    while time.time() < deadline:
        with dl._lock:
            status = task.status
        if status in (downloader.ST_DONE, downloader.ST_ERROR, downloader.ST_CANCELED):
            stable_since = stable_since or time.monotonic()
            if time.monotonic() - stable_since >= 2.0:
                return status
        else:
            stable_since = None
        time.sleep(0.02)
    return task.status


def run_download(server, mode, expected, data_dir, retry=3):
    config.use_data_directory(data_dir)
    engine = job_engine.JobEngine(os.path.join(data_dir, "job_engine.sqlite3"))
    dl = downloader.Downloader({
        "download_dir": data_dir,
        "download_target_dir": data_dir,
        "download_retry": retry,
        "download_timeout": 10,
        "max_concurrent_downloads": 1,
    }, job_engine=engine)
    url = server.url + "?mode=" + mode
    task = downloader.DownloadTask(url, data_dir, "fixture.bin", expected)
    dl.add_task(task)
    dl.save_tasks()
    status = wait_terminal(dl, task)
    result = {
        "status": status,
        "error": task.error,
        "downloaded": task.downloaded,
        "total": task.total,
        "verification": task.verification_status,
        "file_exists": os.path.isfile(os.path.join(data_dir, "fixture.bin")),
        "job": (engine.get(task.id) or {}).get("status"),
        "events": [event["event"] for event in engine.events(task.id)],
    }
    dl.close()
    downloader.Downloader.close_all()
    return result


def scenario_normal(server):
    data_dir = tempfile.mkdtemp(prefix="cft-rel-normal-")
    out = run_download(server, "normal", expected_sha(server), data_dir)
    path = os.path.join(data_dir, "fixture.bin")
    ok = (out["status"] == downloader.ST_DONE and out["verification"] == "verified"
          and out["file_exists"] and os.path.getsize(path) == PAYLOAD_SIZE
          and out["job"] == "done")
    return ok, out


def scenario_drop(server):
    server.reset()
    data_dir = tempfile.mkdtemp(prefix="cft-rel-drop-")
    out = run_download(server, "drop", expected_sha(server), data_dir)
    ok = (out["status"] == downloader.ST_DONE and out["verification"] == "verified"
          and out["downloaded"] == PAYLOAD_SIZE and "download_waiting_retry" in out["events"])
    return ok, out


def scenario_429(server):
    server.reset()
    data_dir = tempfile.mkdtemp(prefix="cft-rel-429-")
    out = run_download(server, "429", expected_sha(server), data_dir)
    ok = (out["status"] == downloader.ST_DONE and out["verification"] == "verified"
          and "download_waiting_retry" in out["events"])
    return ok, out


def scenario_corrupt(server):
    data_dir = tempfile.mkdtemp(prefix="cft-rel-corrupt-")
    out = run_download(server, "corrupt", expected_sha(server), data_dir)
    part = os.path.join(data_dir, "fixture.bin.part")
    ok = (out["status"] == downloader.ST_ERROR and out["verification"] == "mismatch"
          and not out["file_exists"] and os.path.isfile(part))
    return ok, out


def child(args):
    data_dir, url, expected = args
    config.use_data_directory(data_dir)
    engine = job_engine.JobEngine(os.path.join(data_dir, "job_engine.sqlite3"))
    dl = downloader.Downloader({
        "download_dir": data_dir,
        "download_target_dir": data_dir,
        "download_retry": 1,
        "download_timeout": 10,
        "max_concurrent_downloads": 1,
    }, job_engine=engine)
    dl.load_tasks(resume=True)
    with dl._lock:
        task = dl.tasks[0] if dl.tasks else None
    if task is None:
        task = downloader.DownloadTask(url, data_dir, "fixture.bin", expected)
        dl.add_task(task)
        dl.save_tasks()
    status = wait_terminal(dl, task)
    out = {
        "status": status,
        "downloaded": task.downloaded,
        "total": task.total,
        "verification": task.verification_status,
        "job": (engine.get(task.id) or {}).get("status"),
        "events": [event["event"] for event in engine.events(task.id)],
    }
    print("CFT_CHILD " + json.dumps(out, ensure_ascii=False), flush=True)
    dl.close()
    return 0 if status == downloader.ST_DONE and out["verification"] == "verified" else 1


def scenario_kill_restart(server):
    server.reset()
    data_dir = tempfile.mkdtemp(prefix="cft-rel-kill-")
    url = server.url + "?mode=slow"
    expected = expected_sha(server)
    child_cmd = [sys.executable, str(Path(__file__).resolve()), "--child",
                 data_dir, url, expected]
    first = subprocess.Popen(child_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    part = os.path.join(data_dir, "fixture.bin.part")
    deadline = time.time() + 20
    while time.time() < deadline:
        if os.path.isfile(part) and os.path.getsize(part) > 0:
            break
        if first.poll() is not None:
            break
        time.sleep(0.01)
    first.kill()
    first.wait(timeout=5)
    second = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--resume",
         data_dir, url, expected],
        capture_output=True, text=True, timeout=TOTAL_TIMEOUT + 30)
    lines = [line for line in (second.stdout or "").splitlines() if line.startswith("CFT_CHILD ")]
    out = json.loads(lines[-1][10:]) if lines else {"stderr": second.stderr[-500:]}
    path = os.path.join(data_dir, "fixture.bin")
    ok = (second.returncode == 0 and out.get("status") == downloader.ST_DONE
          and out.get("verification") == "verified" and os.path.isfile(path)
          and os.path.getsize(path) == PAYLOAD_SIZE and out.get("job") == "done")
    return ok, {"child": out, "returncode": second.returncode}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", nargs=3, metavar=("DATA_DIR", "URL", "SHA256"))
    parser.add_argument("--resume", nargs=3, metavar=("DATA_DIR", "URL", "SHA256"))
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.child:
        return child(args.child)
    if args.resume:
        return child(args.resume)

    server = FaultServer()
    scenarios = [
        ("normal", scenario_normal),
        ("drop_then_resume", scenario_drop),
        ("429_then_retry", scenario_429),
        ("hash_mismatch_not_done", scenario_corrupt),
        ("kill_then_restart", scenario_kill_restart),
    ]
    results = []
    try:
        for name, runner in scenarios:
            started = time.perf_counter()
            try:
                ok, detail = runner(server)
            except Exception as exc:
                ok, detail = False, {"error": "%s: %s" % (type(exc).__name__, exc)}
            results.append({"name": name, "ok": bool(ok),
                            "seconds": round(time.perf_counter() - started, 3),
                            "detail": detail})
            print(("PASS " if ok else "FAIL ") + name, flush=True)
    finally:
        server.close()
        downloader.Downloader.close_all()
    out = {"ok": all(item["ok"] for item in results), "payload_bytes": PAYLOAD_SIZE,
           "scenarios": results}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
