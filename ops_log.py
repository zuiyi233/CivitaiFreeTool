# -*- coding: utf-8 -*-
"""轻量运行日志：记录 AI/桥调用与翻译的耗时、状态，供诊断面板与支持包读取。

只记端点名、工具名、耗时与状态，不记参数、URL 查询串、文件路径、正文或密钥。
文件按 512KB 轮转一份 .1，内存里保留最近 600 条，读统计不必反复扫盘。
"""
import json
import os
import re
import threading
import time
from collections import deque

import config

FILE = "ops_log.jsonl"
MAX_BYTES = 512 * 1024
KEEP = 600
MAX_NAME = 120
MAX_NOTE = 200

_SECRET_RE = re.compile(
    r"(?i)(authorization|cookie|set-cookie|x-api-key|api[_-]?key|token|secret|password)"
    r"\s*[:=]\s*[^\s,;]+")

_LOCK = threading.Lock()
_ENTRIES = deque(maxlen=KEEP)
_PATH = None
_LOADED = False


def set_path(path):
    """测试用：切换落盘位置并清空内存。"""
    global _PATH, _LOADED
    _PATH = str(path) if path else None
    _ENTRIES.clear()
    _LOADED = False


def _load_tail():
    """进程重启后把文件尾部读回内存，支持包/诊断面板不显示成“空的”。"""
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    try:
        with open(_log_path(), encoding='utf-8', errors='replace') as fh:
            for line in fh.read().splitlines()[-KEEP:]:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    _ENTRIES.append(row)
    except OSError:
        pass


def _log_path():
    return _PATH or os.path.join(config.APP_DIR, FILE)


def _clean(value, limit):
    text = _SECRET_RE.sub(r"\1=***", str(value or ""))
    return " ".join(text.split())[:limit]


def record(kind, name, ms, ok=True, status=0, note=""):
    """追加一条；失败绝不影响调用方。"""
    try:
        entry = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ts": round(time.time(), 3),
            "kind": _clean(kind, 24) or "other",
            "name": _clean(name, MAX_NAME) or "?",
            "ms": round(max(0.0, float(ms or 0)), 1),
            "ok": bool(ok),
            "status": int(status or 0),
            "note": _clean(note, MAX_NOTE),
        }
        with _LOCK:
            _load_tail()
            _ENTRIES.append(entry)
            _append(entry)
        return entry
    except Exception:
        return None


def _append(entry):
    path = _log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path) and os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(limit=100, kind=""):
    limit = max(1, min(KEEP, int(limit or 100)))
    want = str(kind or "").strip()
    with _LOCK:
        _load_tail()
        rows = [row for row in list(_ENTRIES) if not want or row.get("kind") == want]
    return rows[-limit:][::-1]


def _percentile(sorted_values, ratio):
    if not sorted_values:
        return 0
    index = min(len(sorted_values) - 1, max(0, int(round((len(sorted_values) - 1) * ratio))))
    return sorted_values[index]


def summary(limit=KEEP):
    """按 kind 聚合；p50/p95 用当前内存窗口，重启后从空开始。"""
    with _LOCK:
        _load_tail()
        rows = list(_ENTRIES)[-max(1, min(KEEP, int(limit or KEEP))):]
    groups = {}
    for row in rows:
        kind = row.get("kind") or "other"
        group = groups.setdefault(kind, {"kind": kind, "count": 0, "errors": 0, "ms": []})
        group["count"] += 1
        group["errors"] += 0 if row.get("ok") else 1
        group["ms"].append(float(row.get("ms") or 0))
    out = []
    for group in groups.values():
        values = sorted(group.pop("ms"))
        group["p50_ms"] = _percentile(values, 0.5)
        group["p95_ms"] = _percentile(values, 0.95)
        group["max_ms"] = values[-1] if values else 0
        out.append(group)
    out.sort(key=lambda row: (-row["p95_ms"], row["kind"]))
    return {"ok": True, "window": len(rows), "kinds": out}


def clear():
    global _LOADED
    with _LOCK:
        _ENTRIES.clear()
        _LOADED = True
        path = _log_path()
        for target in (path, path + ".1"):
            try:
                os.remove(target)
            except OSError:
                pass
