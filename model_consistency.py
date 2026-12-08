# -*- coding: utf-8 -*-
"""模型一致性报告：哈希新鲜度、侧车、重复组与孤儿侧车。

只读；修复动作由 webui 走既有回收站/归档/索引链路。"""
import os

WEIGHT_EXT = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft")
MAX_ORPHAN_FILES = 50000
SIDECAR_SUFFIXES = (".civitai.info", ".json", ".preview.png", ".preview.jpg",
                    ".preview.webp", ".txt")


def norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except (OSError, ValueError):
        return str(path or "")


def _stem(path):
    base = os.path.basename(str(path or ""))
    for suffix in SIDECAR_SUFFIXES:
        if base.lower().endswith(suffix):
            return base[:-len(suffix)]
    return os.path.splitext(base)[0]


def is_weight(path):
    return str(path or "").lower().endswith(WEIGHT_EXT)


def report(rows, hashes=None, roots=None, limit=500):
    rows = [row for row in (rows or []) if isinstance(row, dict)]
    hashes = hashes if isinstance(hashes, dict) else {}
    weights = [row for row in rows if is_weight(row.get("path"))]
    by_sha = {}
    for entry in hashes.values():
        if not isinstance(entry, dict):
            continue
        sha = str(entry.get("sha256") or "").lower()
        if sha:
            by_sha.setdefault(sha, []).append(entry)

    items, duplicates = [], []
    counters = {"verified": 0, "unverified": 0, "stale": 0, "duplicate": 0,
                "missing_sidecar": 0}
    for row in weights[:limit]:
        path = str(row.get("path") or "")
        entry = hashes.get(norm(path)) or {}
        sha = str(entry.get("sha256") or "").lower()
        state = "unverified"
        if sha:
            try:
                size = int(row.get("size") or 0)
            except (TypeError, ValueError, OverflowError):
                size = 0
            if size and int(entry.get("size") or 0) != size:
                state = "stale"
            else:
                state = "verified"
        group = by_sha.get(sha, []) if sha else []
        duplicate = len(group) > 1
        stem = os.path.splitext(path)[0]
        sidecar = any(os.path.isfile(stem + suffix) for suffix in SIDECAR_SUFFIXES)
        counters[state] = counters.get(state, 0) + 1
        if duplicate:
            counters["duplicate"] += 1
            duplicates.append({"sha256": sha, "paths": [item.get("path") for item in group]})
        if not sidecar:
            counters["missing_sidecar"] += 1
        if state != "verified" or duplicate or not sidecar:
            items.append({"path": path, "name": row.get("name") or os.path.basename(path),
                          "hash_state": state, "duplicate": duplicate,
                          "duplicate_paths": [item.get("path") for item in group],
                          "sidecar": sidecar, "size": row.get("size") or 0})

    orphans = []
    seen_dirs = set()
    scanned_files = 0
    capped = False

    def scan_folder(folder):
        nonlocal scanned_files, capped
        key = norm(folder)
        if not folder or key in seen_dirs or not os.path.isdir(folder):
            return
        seen_dirs.add(key)
        try:
            names = os.listdir(folder)
        except OSError:
            return
        scanned_files += len(names)
        if scanned_files > MAX_ORPHAN_FILES:
            capped = True
            return
        stems = {_stem(name) for name in names if is_weight(name)}
        for name in names:
            if not name.lower().endswith(SIDECAR_SUFFIXES):
                continue
            if _stem(name) in stems:
                continue
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                orphans.append(path)

    for row in rows[:limit]:
        scan_folder(os.path.dirname(str(row.get("path") or "")))
    for root in roots or []:
        if not root or not os.path.isdir(root):
            continue
        for current, dirs, _names in os.walk(root):
            if capped:
                break
            scan_folder(current)
            dirs[:] = [name for name in dirs if not name.startswith(".")]
    deleted = set()
    unique_orphans = []
    for path in orphans:
        if norm(path) not in deleted:
            deleted.add(norm(path))
            unique_orphans.append(path)
    return {"ok": True, "items": items[:limit], "duplicates": duplicates[:200],
            "orphans": unique_orphans[:500], "counters": counters,
            "total": len(weights), "scanned": min(len(weights), limit),
            "roots_scanned": len([root for root in roots or [] if os.path.isdir(root)]),
            "orphan_scan_capped": capped,
            "truncated": len(weights) > limit}
