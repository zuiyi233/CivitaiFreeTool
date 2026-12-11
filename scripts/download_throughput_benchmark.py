#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载吞吐基准：本机 Range 服务器，比较每文件并发连接数；不访问外网。

跑法：
    python scripts/download_throughput_benchmark.py --connections 2,4,8

服务器对每个连接按固定节拍发送 64 KiB，让连接数成为可控变量；结果只代表本机
CPU/磁盘/回环测试，不等于 Civitai 线路实测，不能据此承诺真实下载速度。
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config
import downloader

BLOCK = 64 * 1024


class RangeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = self.server.payload
        requested = self.headers.get("Range")
        if requested:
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
            for offset in range(0, len(body), BLOCK):
                self.wfile.write(body[offset:offset + BLOCK])
                self.wfile.flush()
                time.sleep(self.server.block_delay)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


def run_one(conns, payload, delay):
    root = tempfile.mkdtemp(prefix="cft-throughput-")
    server = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    server.daemon_threads = True
    server.payload = payload
    server.block_delay = delay
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/model.bin" % server.server_address[1]
    try:
        with patch.object(config, "TASKS_PATH", os.path.join(root, "tasks.json")), \
                patch.object(config, "HISTORY_PATH", os.path.join(root, "history.json")), \
                patch.object(config, "load_history", return_value=[]), \
                patch.object(downloader.Downloader, "_persist_loop", lambda self: None), \
                patch.object(downloader.Downloader, "_tune_loop", lambda self: None):
            manager = downloader.Downloader({
                "download_dir": root, "max_concurrent_downloads": 1,
                "download_connections_per_file": conns,
                "download_auto_tune": False, "download_retry": 0,
            })
            manager._ensure_workers = lambda: None
            task = downloader.DownloadTask(url, root, "model.bin", hashlib.sha256(payload).hexdigest())
            task._claimed_dest = root
            manager.tasks.append(task)
            manager._pause_events[task.id] = threading.Event()
            manager._cancel_events[task.id] = threading.Event()
            started = time.perf_counter()
            manager._download_once(task)
            elapsed = max(0.001, time.perf_counter() - started)
            manager.close()
            if task.status != downloader.ST_DONE:
                raise RuntimeError("conns=%s failed: %s" % (conns, task.error))
            if Path(root, "model.bin").read_bytes() != payload:
                raise RuntimeError("conns=%s payload mismatch" % conns)
            mb = len(payload) / 1024.0 / 1024.0
            return {"connections": conns, "mb": round(mb, 1), "seconds": round(elapsed, 2),
                    "mb_per_s": round(mb / elapsed, 2)}
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="本机下载吞吐基准（Range 服务器，不联网）")
    parser.add_argument("--connections", default="2,4,8,16", help="逗号分隔的连接数")
    parser.add_argument("--payload-mb", type=int, default=64)
    parser.add_argument("--block-delay-ms", type=float, default=20.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    conns = [max(1, min(16, int(value))) for value in args.connections.split(",") if value.strip()]
    size = max(8, args.payload_mb) * 1024 * 1024
    delay = max(0.0, args.block_delay_ms) / 1000.0
    payload = bytes((index * 37 + 11) % 251 for index in range(size))
    rows = [run_one(value, payload, delay) for value in dict.fromkeys(conns)]
    if args.json:
        print(json.dumps({"payload_mb": args.payload_mb, "block_delay_ms": args.block_delay_ms,
                          "rows": rows}, ensure_ascii=False))
    else:
        print("payload=%dMB block_delay=%.1fms" % (args.payload_mb, args.block_delay_ms))
        for row in rows:
            print("%2d 连接  %6.2f MB/s  %.2fs" % (row["connections"], row["mb_per_s"], row["seconds"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
