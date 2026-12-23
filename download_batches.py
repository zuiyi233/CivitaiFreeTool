# -*- coding: utf-8 -*-
"""下载批次账本：一次提交的 URL 名单、逐条入队结果与批次级汇总。

任务表只记录真正建出来的下载任务；付费跳过、重复跳过、无权重等不会进任务表。
批次账本补这一层，让“提交 100 条到底成了多少”有单一答案。
"""
import json
import os
import threading
import time
import uuid

VERSION = 1
MAX_BATCHES = 50
MAX_URLS = 500
MAX_ITEM_MSG = 300
_LOCK = threading.RLock()


def _now(now=None):
    try:
        return float(now if now is not None else time.time())
    except (TypeError, ValueError):
        return time.time()


def _text(value, limit=MAX_ITEM_MSG):
    return str(value or "").replace("\x00", "")[:limit]


def empty():
    return {"version": VERSION, "batches": {}}


def load(path):
    with _LOCK:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError, TypeError):
            return empty()
    if not isinstance(data, dict) or not isinstance(data.get("batches"), dict):
        return empty()
    return data


def save(path, data):
    with _LOCK:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    return data


def create(path, urls, batch_id="", label="", now=None):
    clean, seen = [], set()
    for raw in urls if isinstance(urls, list) else []:
        url = _text(raw, 1000).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        clean.append(url)
    if not clean:
        raise ValueError("没有有效 URL")
    if len(clean) > MAX_URLS:
        raise ValueError("单批最多 %d 条 URL" % MAX_URLS)
    bid = _text(batch_id, 80).strip() or uuid.uuid4().hex
    moment = _now(now)
    batch = {
        "id": bid, "label": _text(label, 120), "created_at": moment, "updated_at": moment,
        "urls": clean, "total": len(clean), "pending": len(clean), "done": 0,
        "ok": 0, "skipped": 0, "failed": 0, "state": "queued",
        "items": [{"url": url, "state": "queued"} for url in clean],
    }
    with _LOCK:
        data = load(path)
        data["batches"][bid] = batch
        if len(data["batches"]) > MAX_BATCHES:
            oldest = sorted(data["batches"].values(), key=lambda item: item.get("created_at") or 0)
            for old in oldest[:len(data["batches"]) - MAX_BATCHES]:
                data["batches"].pop(old.get("id"), None)
        save(path, data)
    return dict(batch)


def _summarize(batch):
    items = batch.get("items") if isinstance(batch.get("items"), list) else []
    counts = {"queued": 0, "ok": 0, "skipped": 0, "failed": 0}
    for item in items:
        state = str(item.get("state") or "queued")
        counts[state] = counts.get(state, 0) + 1
    batch["done"] = counts["ok"] + counts["skipped"] + counts["failed"]
    batch["pending"] = max(0, int(batch.get("total") or 0) - batch["done"])
    batch["ok"], batch["skipped"], batch["failed"] = counts["ok"], counts["skipped"], counts["failed"]
    batch["state"] = "done" if batch["pending"] == 0 else ("running" if batch["done"] else "queued")
    return batch


def record(path, batch_id, item):
    if not batch_id or not isinstance(item, dict):
        return None
    url = _text(item.get("url"), 1000).strip()
    if not url:
        return None
    with _LOCK:
        data = load(path)
        batch = data["batches"].get(str(batch_id))
        if not isinstance(batch, dict):
            return None
        for row in batch.get("items") or []:
            if row.get("url") != url:
                continue
            if item.get("ok"):
                row["state"] = "ok"
            elif item.get("skipped") or item.get("cancelled") or item.get("paid"):
                row["state"] = "skipped"
            else:
                row["state"] = "failed"
            row["msg"] = _text(item.get("msg"))
            row["task_id"] = _text(item.get("task_id"), 120)
            row["model_id"] = _text(item.get("model_id"), 40)
            row["version_id"] = _text(item.get("version_id"), 40)
            batch["updated_at"] = _now()
            _summarize(batch)
            save(path, data)
            return dict(batch)
    return None


def get(path, batch_id, limit=500):
    data = load(path)
    batch = data["batches"].get(str(batch_id or ""))
    if not isinstance(batch, dict):
        return None
    out = dict(batch)
    items = list(out.get("items") or [])
    try:
        limit = max(1, min(MAX_URLS, int(limit)))
    except (TypeError, ValueError):
        limit = MAX_URLS
    out["items"] = items[:limit]
    out["items_truncated"] = len(items) > limit
    _summarize(out)
    return out
