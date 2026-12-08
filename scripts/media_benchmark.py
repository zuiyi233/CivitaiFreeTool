#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""媒体库 10 万行基准：分页首屏与关键词搜索耗时。

    python scripts/media_benchmark.py --rows 100000 --check
只生成临时库，不碰真实媒体文件；默认只打印结果。
"""
import argparse
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import media_library


def _connect(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS items("
        "id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, root_id TEXT NOT NULL,"
        "relpath TEXT NOT NULL, dir_path TEXT NOT NULL, filename TEXT NOT NULL,"
        "ext TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('image','video')),"
        "size INTEGER NOT NULL, mtime REAL NOT NULL, meta_mtime REAL NOT NULL DEFAULT 0,"
        "added_at REAL NOT NULL, missing_since REAL, checkpoint TEXT NOT NULL DEFAULT '',"
        "loras_json TEXT NOT NULL DEFAULT '[]', models_json TEXT NOT NULL DEFAULT '[]',"
        "width INTEGER, height INTEGER, duration REAL, seed INTEGER, steps INTEGER,"
        "cfg REAL, sampler TEXT NOT NULL DEFAULT '', scheduler TEXT NOT NULL DEFAULT '',"
        "fps REAL, prompt TEXT NOT NULL DEFAULT '', negative TEXT NOT NULL DEFAULT '',"
        "search_text TEXT NOT NULL DEFAULT '', has_meta INTEGER NOT NULL DEFAULT 0,"
        "meta_source TEXT NOT NULL DEFAULT '', starred INTEGER NOT NULL DEFAULT 0,"
        "has_poster INTEGER NOT NULL DEFAULT 0, extra_json TEXT NOT NULL DEFAULT '{}')")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_items_mtime ON items(mtime DESC)")
    return conn


def seed(path, count):
    conn = _connect(path)
    rows = []
    for index in range(count):
        rows.append((
            "D:/media/%06d.png" % index, "root", "media/%06d.png" % index,
            "D:/media", "%06d.png" % index, ".png", "image", 1024,
            1700000000 + index, 1700000000 + index, "portrait %06d" % index,
            "tag_%02d" % (index % 50), 1 if index % 2 else 0))
        if len(rows) >= 5000:
            conn.executemany(
                "INSERT OR IGNORE INTO items(path,root_id,relpath,dir_path,filename,ext,kind,"
                "size,mtime,added_at,search_text,checkpoint,starred) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            rows = []
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO items(path,root_id,relpath,dir_path,filename,ext,kind,"
            "size,mtime,added_at,search_text,checkpoint,starred) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=100000)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    count = max(1, args.rows)
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "media_library.db")
        seed(db, count)
        lib = media_library.MediaLibrary(db)
        started = time.perf_counter()
        first = lib.list_items({"limit": 120, "offset": 0, "sort": "time_desc"})
        first_s = time.perf_counter() - started
        search_times = []
        search = {}
        for _ in range(5):
            started = time.perf_counter()
            search = lib.list_items({"q": "portrait", "limit": 120, "offset": 0})
            search_times.append(time.perf_counter() - started)
        search_times.sort()
        search_s = search_times[int(len(search_times) * 0.95) - 1]
        started = time.perf_counter()
        lib.facets()
        facets_s = time.perf_counter() - started
    out = {"rows": count, "first_page_s": round(first_s, 4),
           "search_s": round(search_s, 4), "facets_s": round(facets_s, 4),
           "total": first.get("total"), "items": len(first.get("items") or [])}
    print(json.dumps(out, ensure_ascii=False))
    if args.check and (first_s > 2 or search_s > 0.5):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
