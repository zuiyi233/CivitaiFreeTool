# -*- coding: utf-8 -*-
"""应用侧回收站索引：记录本应用移入系统回收站的原路径与批次。

文件本身仍由系统回收站保管；这里只保存有限的元数据，用于按批次查看、还原和
清理过期记录。非 Windows 上没有自动还原能力，会如实返回系统回收站提示。
"""
import json
import os
import time
import uuid

import trash_restore

FILE = "app_trash.json"
MAX_ENTRIES = 2000
KEEP_DAYS = 90


def _path(app_dir):
    return os.path.join(str(app_dir or ""), FILE)


def load(app_dir):
    try:
        with open(_path(app_dir), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    rows = data.get("entries") if isinstance(data, dict) else data
    return {"entries": [row for row in (rows or []) if isinstance(row, dict)
                        and row.get("path")]}


def _save(app_dir, data):
    path = _path(app_dir)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def record(app_dir, paths, batch="", now=None):
    rows = []
    seen = set()
    for path in paths or []:
        text = str(path or "").strip()
        key = os.path.normcase(os.path.abspath(text)) if text else ""
        if not text or key in seen:
            continue
        seen.add(key)
        rows.append({"id": uuid.uuid4().hex[:12], "path": text, "batch": str(batch or ""),
                     "deleted_at": int(now or time.time()), "status": "trashed",
                     "restorable": bool(trash_restore.available())})
    if not rows:
        return 0
    data = load(app_dir)
    data["entries"] = (data.get("entries") or []) + rows
    data["entries"] = data["entries"][-MAX_ENTRIES:]
    _save(app_dir, data)
    return len(rows)


def list_entries(app_dir, limit=200):
    return load(app_dir)["entries"][::-1][:max(1, min(MAX_ENTRIES, int(limit or 200)))]


def restore(app_dir, paths=None):
    entries = load(app_dir)["entries"]
    chosen = list(dict.fromkeys(str(path) for path in (paths or []) if str(path or "").strip()))
    if not chosen:
        chosen = [row["path"] for row in entries if row.get("status") == "trashed"]
    if not chosen:
        return {"ok": True, "restored": [], "failed": [], "msg": "应用回收站没有可还原记录"}
    out = trash_restore.restore(chosen)
    restored = set(out.get("restored") or [])
    if restored:
        by_norm = {os.path.normcase(os.path.abspath(row["path"])): row for row in entries}
        for path in restored:
            row = by_norm.get(os.path.normcase(os.path.abspath(path)))
            if row:
                row["status"] = "restored"
                row["restored_at"] = int(time.time())
        _save(app_dir, {"entries": entries})
    out["app_restored"] = len(restored)
    return out


def prune(app_dir, keep_days=KEEP_DAYS, now=None):
    """只清理应用侧记录，不删除系统回收站；返回被清理的元数据条数。"""
    try:
        days = max(1, min(3650, int(keep_days or KEEP_DAYS)))
    except (TypeError, ValueError, OverflowError):
        days = KEEP_DAYS
    cutoff = float(now or time.time()) - days * 86400
    data = load(app_dir)
    kept = [row for row in data["entries"]
            if float(row.get("deleted_at") or 0) >= cutoff]
    removed = len(data["entries"]) - len(kept)
    if removed:
        data["entries"] = kept
        _save(app_dir, data)
    return removed
