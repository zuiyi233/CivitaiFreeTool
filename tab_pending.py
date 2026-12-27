# -*- coding: utf-8 -*-
"""新开模型标签页的待确认队列：打开标签页只是候选，不等于下载指令。

- 首次收到标签页索引只建立基线（seen），不把当时已打开的标签页当成新标签页；
- 之后索引里新出现的模型 ID 进入 items（status=pending），由用户确认下载或忽略；
- 自动下载（默认关闭）只对满足过滤条件的待确认条目生效，由 related_api 的评估逻辑判定。
"""
import json
import os
import tempfile
import time

FILE_NAME = "tab_pending.json"
MAX_ITEMS = 500
MAX_SEEN = 20000
STATUSES = ("pending", "ignored", "queued", "skipped_paid", "skipped_noversion", "not_found")


def default_state():
    return {"v": 1, "seen": [], "items": {}, "updated_at": 0.0}


def _clean_tab_ids(values):
    out = []
    for value in values or []:
        if isinstance(value, bool):
            continue
        try:
            num = int(value)
        except (TypeError, ValueError):
            continue
        if num > 0 and num not in out:
            out.append(num)
    return sorted(out)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default_state()
    if not isinstance(data, dict):
        return default_state()
    seen = [str(x) for x in data.get("seen") or [] if str(x).isdigit()]
    items = {}
    raw_items = data.get("items") if isinstance(data.get("items"), dict) else {}
    for mid, item in raw_items.items():
        if not str(mid).isdigit() or not isinstance(item, dict):
            continue
        clean = dict(item)
        clean["model_id"] = str(mid)
        clean["status"] = clean.get("status") if clean.get("status") in STATUSES else "pending"
        clean["tab_ids"] = _clean_tab_ids(clean.get("tab_ids"))
        clean["title"] = str(clean.get("title") or "")[:200]
        clean["url"] = str(clean.get("url") or "")[:500]
        items[str(mid)] = clean
    return {"v": 1, "seen": seen[-MAX_SEEN:], "items": items,
            "updated_at": float(data.get("updated_at") or 0)}


def save(path, data):
    data["updated_at"] = time.time()
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="tab-pending-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def observe(data, rows, now=None):
    """把一次标签页索引上报并入待确认队列；返回新进入 pending 的模型 ID 列表。

    首次观察（seen 与 items 都为空）只建立基线，不产生待确认条目。
    """
    now = time.time() if now is None else now
    seen_list = [str(x) for x in data.get("seen") or []]
    seen = set(seen_list)
    items = data.get("items") or {}
    rows_by_model = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("modelId") or "").strip()
        if not mid.isdigit():
            continue
        rows_by_model.setdefault(mid, []).append(row)
    baseline = not seen and not items
    added = []
    for mid, group in rows_by_model.items():
        if mid not in seen:
            seen.add(mid)
            seen_list.append(mid)
            if not baseline and mid not in items:
                first = group[0]
                items[mid] = {
                    "model_id": mid,
                    "title": str(first.get("title") or "")[:200],
                    "url": str(first.get("url") or "")[:500],
                    "tab_ids": _clean_tab_ids(r.get("tabId") for r in group),
                    "first_seen": now, "last_seen": now,
                    "status": "pending", "eval": None, "task_id": "", "decided_at": 0,
                }
                added.append(mid)
        if mid in items and items[mid].get("status") == "pending":
            items[mid]["tab_ids"] = _clean_tab_ids(r.get("tabId") for r in group)
            items[mid]["last_seen"] = now
            if group[0].get("title"):
                items[mid]["title"] = str(group[0].get("title") or "")[:200]
    open_ids = set()
    for group in rows_by_model.values():
        open_ids.update(_clean_tab_ids(r.get("tabId") for r in group))
    for item in items.values():
        if item.get("status") == "pending":
            item["tab_ids"] = [t for t in item.get("tab_ids") or [] if t in open_ids]
    data["seen"] = seen_list[-MAX_SEEN:]
    data["items"] = items
    if len(items) > MAX_ITEMS:
        ordered = sorted(items.values(), key=lambda x: (
            0 if x.get("status") == "pending" else 1, x.get("first_seen") or 0))
        keep = {x["model_id"] for x in ordered[:MAX_ITEMS]}
        data["items"] = {k: v for k, v in items.items() if k in keep}
    return added


def pending_items(data):
    items = (data or {}).get("items") or {}
    return sorted((x for x in items.values() if x.get("status") == "pending"),
                  key=lambda x: x.get("first_seen") or 0)


def decide(data, model_id, status, now=None, **extra):
    """更新条目状态；返回更新后的条目（不存在返回 None）。"""
    items = (data or {}).get("items") or {}
    item = items.get(str(model_id))
    if item is None:
        return None
    item["status"] = status if status in STATUSES else "ignored"
    item["decided_at"] = time.time() if now is None else now
    for key, value in extra.items():
        if key in ("task_id", "eval", "reason"):
            item[key] = value
    return item


def prune(data, days=30, now=None):
    """清理超过 days 天且已处理（非 pending）的条目；返回删除数量。"""
    now = time.time() if now is None else now
    cutoff = now - max(0, days) * 86400
    items = (data or {}).get("items") or {}
    removed = 0
    for mid in list(items):
        item = items[mid]
        if item.get("status") == "pending":
            continue
        if (item.get("decided_at") or item.get("first_seen") or 0) < cutoff:
            items.pop(mid, None)
            removed += 1
    return removed
