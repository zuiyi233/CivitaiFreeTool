#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""队列启动基线：大量已完成历史不应逐条写作业账本。

    python scripts/queue_benchmark.py --tasks 10000 --active 50 --check

只生成临时任务表，不访问网络、不碰真实下载文件。
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config
import downloader
import job_engine


def task_row(index, active):
    return {
        "id": "bench-%d" % index,
        "url": "https://example.invalid/file/%d" % index,
        "dest_dir": "",
        "filename": "model-%d.safetensors" % index,
        "expected_sha256": "",
        "info": {},
        "status": downloader.ST_PAUSED if active else downloader.ST_DONE,
        "downloaded": 1,
        "total": 1,
        "progress": 100,
        "created_at": 1,
        "updated_at": 1,
        "batch_id": "bench",
        "batch_started_at": 1,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=10000)
    parser.add_argument("--active", type=int, default=50)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    tasks = max(1, args.tasks)
    active = max(0, min(tasks, args.active))
    root = Path(tempfile.mkdtemp(prefix="cft-queue-bench-"))
    config.use_data_directory(str(root))
    rows = [task_row(index, index < active) for index in range(tasks)]
    Path(config.TASKS_PATH).write_text(json.dumps(rows, ensure_ascii=False),
                                       encoding="utf-8")
    engine = job_engine.JobEngine(os.path.join(root, "job_engine.sqlite3"))
    started = time.perf_counter()
    with patch.object(downloader.Downloader, "_persist_loop", lambda self: None), \
            patch.object(downloader.Downloader, "_ensure_workers", lambda self: None):
        dl = downloader.Downloader({"max_concurrent_downloads": 1}, job_engine=engine)
        dl.load_tasks(resume=False)
        elapsed = time.perf_counter() - started
        loaded = len(dl.tasks)
        queued = dl._queue.qsize()
        ledger_s = 0.0
        summary = engine.summary()
        dl.close()
    out = {"tasks": tasks, "active": active, "loaded": loaded, "queued": queued,
           "load_s": round(elapsed, 3), "ledger_s": round(ledger_s, 3),
           "ledger_total": summary.get("total"), "ledger_active": summary.get("active"),
           "ok": loaded == tasks and summary.get("total") == active}
    print(json.dumps(out, ensure_ascii=False) if args.json else
          "tasks=%d active=%d loaded=%d load=%.3fs ledger=%d ok=%s" %
          (tasks, active, loaded, elapsed, summary.get("total"), out["ok"]))
    if args.check and (not out["ok"] or elapsed > 1.5):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
