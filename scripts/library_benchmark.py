#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大库性能基线：合成模型行，测索引同步/搜索与全局搜索的耗时。

用法：
    python scripts/library_benchmark.py --models 10000 --media 100000
默认只打印结果；--check 超过预算时退出 1。
"""
import argparse
import json
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import model_index


def synthetic_rows(count):
    rows = []
    for index in range(count):
        rows.append({
            "path": "D:/models/%05d/model_%05d.safetensors" % (index, index),
            "name": "model_%05d.safetensors" % index,
            "civitai_name": "Model %05d" % index,
            "type": "LORA" if index % 3 else "Checkpoint",
            "base": "SDXL 1.0" if index % 2 else "Pony",
            "author": "author_%03d" % (index % 200),
            "size": 1024 * 1024 * (1 + index % 8),
            "mtime": 1700000000 + index,
            "info": {"tags": ["tag_%d" % (index % 50)]},
        })
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=int, default=10000)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = synthetic_rows(max(1, args.models))
    with tempfile.TemporaryDirectory() as folder:
        path = model_index.db_path(folder)
        started = time.perf_counter()
        sync = model_index.sync(path, rows)
        sync_s = time.perf_counter() - started
        tracemalloc.start()
        timings = []
        for index in range(20):
            query = "model_%03d" % (index * 7)
            started = time.perf_counter()
            result = model_index.search(path, query, limit=50)
            timings.append(time.perf_counter() - started)
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        timings.sort()
        p95 = timings[min(len(timings) - 1, int(len(timings) * 0.95))]
        stats = model_index.stats(path)
    out = {"models": len(rows), "sync_s": round(sync_s, 3),
           "search_p95_s": round(p95, 4), "search_s": round(timings[len(timings) // 2], 4),
           "peak_kb": round(peak / 1024), "count": stats.get("count"),
           "total": result.get("total"), "ok": sync.get("ok")}
    print(json.dumps(out, ensure_ascii=False))
    if args.check and (not out["ok"] or sync_s > 30 or p95 > 0.5):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
