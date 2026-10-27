# -*- coding: utf-8 -*-
"""存储占用只读统计：有界目录 walk 与 Top 文件排序。

不读文件内容、不跟随符号链接/junction、不写盘；达到文件数或时间上限即截断并如实标注。
"""
import os
import time

MAX_WALK_FILES = 200000
MAX_WALK_SECONDS = 5.0


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        st = os.stat(path, follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def walk_usage(root, max_files=MAX_WALK_FILES, max_seconds=MAX_WALK_SECONDS):
    """统计目录内普通文件的数量与字节数；root 本身是链接时整体跳过。"""
    text = str(root or "").strip()
    out = {"path": text, "exists": False, "bytes": 0, "files": 0,
           "truncated": False, "warnings": []}
    if not text:
        return out
    target = os.path.abspath(os.path.expanduser(text))
    out["path"] = target
    if not os.path.isdir(target):
        out["warnings"].append("目录不存在")
        return out
    out["exists"] = True
    if _is_reparse(target):
        out["warnings"].append("目录是符号链接或 junction，已跳过")
        return out
    try:
        limit = max(1, int(max_files))
    except (TypeError, ValueError, OverflowError):
        limit = MAX_WALK_FILES
    try:
        seconds = None if max_seconds is None else max(0.0, float(max_seconds))
    except (TypeError, ValueError, OverflowError):
        seconds = MAX_WALK_SECONDS
    started = time.monotonic()
    try:
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in dirnames
                           if not _is_reparse(os.path.join(dirpath, d))]
            for name in filenames:
                if out["files"] >= limit or (seconds is not None
                                             and time.monotonic() - started >= seconds):
                    out["truncated"] = True
                    break
                full = os.path.join(dirpath, name)
                try:
                    if _is_reparse(full) or not os.path.isfile(full):
                        continue
                    size = os.path.getsize(full)
                except OSError:
                    continue
                out["files"] += 1
                out["bytes"] += int(size)
            if out["truncated"]:
                break
    except OSError as e:
        out["warnings"].append("目录读取失败：%s" % type(e).__name__)
    if out["truncated"]:
        out["warnings"].append("达到统计上限，结果已截断")
    return out


def top_items(rows, limit=15):
    """按 size 倒序取前 N 条，只保留展示需要的字段；非法行忽略。"""
    items = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            size = int(row.get("size") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if size <= 0:
            continue
        item = {key: row.get(key) for key in ("path", "name", "filename", "kind", "type", "root")
                if row.get(key) not in (None, "")}
        item["size"] = size
        items.append(item)
    items.sort(key=lambda item: (-item["size"], str(item.get("path") or "").casefold()))
    try:
        limit = max(1, min(100, int(limit or 15)))
    except (TypeError, ValueError, OverflowError):
        limit = 15
    return items[:limit]


def sum_section(items):
    """目录统计列表 → {bytes, files, truncated, warnings}。"""
    total = {"bytes": 0, "files": 0, "truncated": False, "warnings": []}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        total["bytes"] += int(item.get("bytes") or 0)
        total["files"] += int(item.get("files") or 0)
        total["truncated"] = total["truncated"] or bool(item.get("truncated"))
        total["warnings"].extend(str(w) for w in (item.get("warnings") or []) if w)
    return total
