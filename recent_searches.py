# -*- coding: utf-8 -*-
"""最近搜索：只存查询文本，最多 12 条，原子写。"""
import json
import os

MAX = 12


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    rows = data.get("items") if isinstance(data, dict) else []
    return [str(item)[:100] for item in (rows or []) if str(item or "").strip()][:MAX]


def _save(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"items": rows[:MAX]}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def record(path, query):
    text = str(query or "").strip()[:100]
    if not text:
        return load(path)
    rows = [text] + [row for row in load(path) if row.casefold() != text.casefold()]
    rows = rows[:MAX]
    _save(path, rows)
    return rows


def clear(path):
    _save(path, [])
    return []
