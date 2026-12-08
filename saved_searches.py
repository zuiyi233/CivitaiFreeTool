# -*- coding: utf-8 -*-
"""保存的搜索：名称 + 查询 + 可选类型，原子写、最近 100 条。"""
import json
import os
import time
import uuid

MAX = 100


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    rows = data.get("items") if isinstance(data, dict) else []
    return {"items": [row for row in (rows or []) if isinstance(row, dict) and row.get("query")]}


def save(path, data):
    rows = (data or {}).get("items") or []
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"items": rows[-MAX:]}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def add(path, name, query, kinds=""):
    data = load(path)
    query = str(query or "").strip()[:100]
    if not query:
        raise ValueError("查询不能为空")
    existing = next((row for row in data["items"]
                     if row.get("query", "").casefold() == query.casefold()), None)
    item = {"id": (existing or {}).get("id") or uuid.uuid4().hex[:12],
            "name": str(name or query)[:80],
            "query": query, "kinds": str(kinds or "")[:200], "created_at": int(time.time())}
    data["items"] = [row for row in data["items"] if row.get("query").casefold() != query.casefold()]
    data["items"].append(item)
    save(path, data)
    return item


def rename(path, entry_id, name):
    text = str(name or "").strip()[:80]
    if not text:
        raise ValueError("名称不能为空")
    data = load(path)
    for row in data["items"]:
        if str(row.get("id")) == str(entry_id):
            row["name"] = text
            save(path, data)
            return row
    return None


def remove(path, entry_id):
    data = load(path)
    before = len(data["items"])
    data["items"] = [row for row in data["items"] if str(row.get("id")) != str(entry_id)]
    save(path, data)
    return before - len(data["items"])
