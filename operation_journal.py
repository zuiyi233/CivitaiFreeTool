# -*- coding: utf-8 -*-
"""全局操作历史：记录改名/移动/归档/删除的批次，支持可逆操作撤销。

只存路径与摘要，不存文件内容；删除由调用方走系统回收站，历史明确标记
undoable=false，避免把“能看见”误当成“能恢复”。
"""
import json
import os
import time
import uuid

VERSION = 1
MAX_ENTRIES = 200
ACTIONS = ("rename", "move", "archive", "delete", "restore")


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    entries = data.get("entries") if isinstance(data, dict) else []
    return {"version": VERSION,
            "entries": [item for item in (entries or []) if isinstance(item, dict)]}


def save(path, data):
    entries = (data or {}).get("entries") or []
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"version": VERSION, "entries": entries[-MAX_ENTRIES:]},
                  fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def record(path, action, summary, items=None, undoable=False, extra=None):
    data = load(path)
    entry = {
        "id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6],
        "time": int(time.time()), "action": str(action or ""),
        "summary": str(summary or "")[:300],
        "items": [dict(item) for item in (items or []) if isinstance(item, dict)][:500],
        "undoable": bool(undoable), "undone": False, "undone_at": 0,
        "error": "", "extra": dict(extra or {}),
    }
    data.setdefault("entries", []).append(entry)
    data["entries"] = data["entries"][-MAX_ENTRIES:]
    save(path, data)
    return entry


def get(path, entry_id):
    return next((dict(item) for item in load(path)["entries"]
                 if str(item.get("id")) == str(entry_id)), None)


def mark(path, entry_id, undone=False, error=""):
    data = load(path)
    for item in data["entries"]:
        if str(item.get("id")) == str(entry_id):
            item["undone"] = bool(undone)
            item["undone_at"] = int(time.time()) if undone else 0
            item["error"] = str(error or "")[:300]
            save(path, data)
            return dict(item)
    return None


def clear(path, keep=0):
    data = load(path)
    entries = data["entries"][-keep:] if keep > 0 else []
    save(path, {"version": VERSION, "entries": entries})
    return len(entries)
