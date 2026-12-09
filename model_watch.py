# -*- coding: utf-8 -*-
"""模型更新订阅：只写本地清单与通知状态，绝不自动下载或购买。

清单结构：
{version, subscriptions:[{id, kind, model_id, author, name, local_version_id,
 include_early_access, interval_hours, created_at, last_checked_at, stale,
 last_error, baseline_pending, updates:[...]}]}
"""
import json
import os
import time
import uuid

VERSION = 1
MAX_SUBSCRIPTIONS = 200
MAX_UPDATES = 50
MAX_IGNORED = 500


def _text(value, limit=500):
    return str(value or "").replace("\x00", "").strip()[:limit]


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, TypeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    subs = []
    for item in (raw.get("subscriptions") or [])[:MAX_SUBSCRIPTIONS]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        if kind not in ("model", "author"):
            continue
        if not (item.get("model_id") or item.get("author")):
            continue
        updates = []
        for update in (item.get("updates") or [])[:MAX_UPDATES]:
            cleaned = _clean_update(update) if isinstance(update, dict) else None
            if cleaned:
                updates.append(cleaned)
        subs.append({
            "id": _text(item.get("id"), 80) or uuid.uuid4().hex[:12],
            "kind": kind,
            "model_id": _text(item.get("model_id"), 80),
            "author": _text(item.get("author"), 200),
            "name": _text(item.get("name"), 300),
            "local_version_id": _text(item.get("local_version_id"), 80),
            "local_versions": {str(k): _text(v, 80) for k, v in
                               (item.get("local_versions") or {}).items()
                               if str(k or "").strip() and _text(v, 80)},
            "include_early_access": bool(item.get("include_early_access")),
            "interval_hours": _bounded(item.get("interval_hours"), 24, 1, 720),
            "created_at": _int(item.get("created_at")),
            "last_checked_at": _int(item.get("last_checked_at")),
            "last_success_at": _int(item.get("last_success_at")),
            "stale": bool(item.get("stale")),
            "last_error": _text(item.get("last_error"), 300),
            "baseline_pending": bool(item.get("baseline_pending")),
            "ignored_versions": [_text(v, 80) for v in (item.get("ignored_versions") or [])
                                 if _text(v, 80)][:MAX_IGNORED],
            "updates": updates,
        })
    return {"version": VERSION, "subscriptions": subs,
            "updated_at": _int(raw.get("updated_at"))}


def _save(path, data, now=None):
    payload = {"version": VERSION,
               "updated_at": int(now or time.time()),
               "subscriptions": (data or {}).get("subscriptions") or []}
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return payload


def _int(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _bounded(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def add(path, model_id="", author="", name="", local_version_id="",
        include_early_access=False, interval_hours=24, now=None, local_versions=None):
    model_id = _text(model_id, 80)
    author = _text(author, 200)
    if not model_id and not author:
        raise ValueError("至少需要 model_id 或 author")
    kind = "model" if model_id else "author"
    data = load(path)
    existing = next((item for item in data["subscriptions"]
                     if item["kind"] == kind and
                     item["model_id"] == model_id and
                     (not author or not item["author"] or item["author"] == author)), None)
    if existing:
        existing.update({"name": name or existing.get("name"),
                         "author": author or existing.get("author"),
                         "local_version_id": local_version_id or existing.get("local_version_id"),
                         "include_early_access": bool(include_early_access),
                         "local_versions": dict(local_versions or existing.get("local_versions") or {})})
        _save(path, data, now)
        return existing
    if len(data["subscriptions"]) >= MAX_SUBSCRIPTIONS:
        raise ValueError("订阅数量已达上限 %d" % MAX_SUBSCRIPTIONS)
    item = {
        "id": uuid.uuid4().hex[:12], "kind": kind, "model_id": model_id,
        "author": author, "name": _text(name, 300),
        "local_version_id": _text(local_version_id, 80),
        "local_versions": {str(k): _text(v, 80) for k, v in
                           (local_versions or {}).items()
                           if str(k or "").strip() and _text(v, 80)},
        "include_early_access": bool(include_early_access),
        "interval_hours": _bounded(interval_hours, 24, 1, 720),
        "created_at": int(now or time.time()), "last_checked_at": 0,
        "last_success_at": 0, "stale": False, "last_error": "",
        "baseline_pending": not bool(local_version_id),
        "ignored_versions": [], "updates": [],
    }
    data["subscriptions"].append(item)
    _save(path, data, now)
    return item


def remove(path, watch_id):
    data = load(path)
    before = len(data["subscriptions"])
    data["subscriptions"] = [item for item in data["subscriptions"]
                             if item["id"] != str(watch_id)]
    if len(data["subscriptions"]) != before:
        _save(path, data)
    return before - len(data["subscriptions"])


def get(path, watch_id):
    return next((item for item in load(path)["subscriptions"]
                 if item["id"] == str(watch_id)), None)


def ignore_version(path, watch_id, version_id):
    version_id = _text(version_id, 80)
    data = load(path)
    item = next((row for row in data["subscriptions"] if row["id"] == str(watch_id)), None)
    if not item:
        return {"ok": False, "msg": "订阅不存在"}
    if not version_id:
        return {"ok": False, "msg": "version_id 不能为空"}
    if version_id not in item["ignored_versions"]:
        item["ignored_versions"].append(version_id)
        item["ignored_versions"] = item["ignored_versions"][-MAX_IGNORED:]
    before = len(item["updates"])
    item["updates"] = [row for row in item["updates"]
                       if str(row.get("version_id")) != version_id]
    _save(path, data)
    return {"ok": True, "removed": before - len(item["updates"]), "subscription": item}


def acknowledge(path, watch_id, version_ids=None):
    wanted = {_text(v, 80) for v in (version_ids or []) if _text(v, 80)}
    data = load(path)
    item = next((row for row in data["subscriptions"] if row["id"] == str(watch_id)), None)
    if not item:
        return {"ok": False, "msg": "订阅不存在"}
    count = 0
    for update in item["updates"]:
        if not wanted or str(update.get("version_id")) in wanted:
            if not update.get("read"):
                update["read"] = True
                update["read_at"] = int(time.time())
                count += 1
    _save(path, data)
    return {"ok": True, "acknowledged": count, "subscription": item}


def due(path, now=None, force=False):
    now = int(now or time.time())
    out = []
    for item in load(path)["subscriptions"]:
        last = int(item.get("last_checked_at") or 0)
        interval = max(1, int(item.get("interval_hours") or 24)) * 3600
        if force or not last or now - last >= interval:
            out.append(item)
    return out


def _clean_update(raw):
    version_id = _text(raw.get("version_id"), 80)
    if not version_id:
        return None
    try:
        size = max(0, int(raw.get("size_bytes") or 0))
    except (TypeError, ValueError, OverflowError):
        size = 0
    return {
        "version_id": version_id, "model_id": _text(raw.get("model_id"), 80),
        "model_name": _text(raw.get("model_name"), 300),
        "version_name": _text(raw.get("version_name"), 300),
        "published_at": _text(raw.get("published_at"), 80),
        "base_model": _text(raw.get("base_model"), 120),
        "base_changed": bool(raw.get("base_changed")),
        "size_bytes": size, "change_summary": _text(raw.get("change_summary"), 1000),
        "early_access": bool(raw.get("early_access")),
        "first_seen_at": _int(raw.get("first_seen_at")),
        "read": bool(raw.get("read")), "read_at": _int(raw.get("read_at")),
        "url": _text(raw.get("url"), 500),
    }


def _version_sort(value):
    text = str(value or "")
    published = text[:19]
    return published, text


def _version_payload(version, local_base=""):
    files = version.get("files") if isinstance(version.get("files"), list) else []
    main = next((row for row in files if isinstance(row, dict) and row.get("primary")),
                files[0] if files and isinstance(files[0], dict) else {})
    try:
        size = int(float(main.get("sizeKB") or 0) * 1024)
    except (TypeError, ValueError, OverflowError):
        size = 0
    base = _text(version.get("baseModel"), 120)
    early = bool(version.get("earlyAccessEndsAt") or version.get("earlyAccess"))
    name = _text(version.get("name"), 300)
    published = _text(version.get("publishedAt") or version.get("createdAt"), 80)
    changes = []
    if local_base and base and base != local_base:
        changes.append("底模 %s → %s" % (local_base, base))
    if size:
        changes.append("主文件 %.1f MB" % (size / 1048576.0))
    if early:
        changes.append("Early Access")
    return {
        "version_id": str(version.get("id") or ""),
        "model_id": str(version.get("modelId") or ""),
        "version_name": name,
        "published_at": published,
        "base_model": base,
        "base_changed": bool(local_base and base and base != local_base),
        "size_bytes": size,
        "change_summary": "；".join(changes),
        "early_access": early,
        "url": "https://civitai.com/models/%s?modelVersionId=%s" % (
            version.get("modelId") or "", version.get("id") or ""),
    }


def _collect(versions, item, local_id, local_base, local_index, now, model_meta=None):
    ignored = set(item.get("ignored_versions") or [])
    existing = {str(row.get("version_id")): row for row in item.get("updates") or []}
    updates = []
    for index, version in enumerate(versions):
        if not isinstance(version, dict):
            continue
        version_id = str(version.get("id") or "")
        if not version_id or version_id in ignored:
            continue
        if version_id == str(local_id or ""):
            continue
        if local_index >= 0 and index >= local_index:
            continue
        early = bool(version.get("earlyAccessEndsAt") or version.get("earlyAccess"))
        if early and not item.get("include_early_access"):
            continue
        payload = _version_payload(version, local_base)
        old = existing.get(version_id)
        payload["first_seen_at"] = int((old or {}).get("first_seen_at") or now)
        payload["read"] = bool((old or {}).get("read"))
        payload["read_at"] = int((old or {}).get("read_at") or 0)
        if model_meta:
            payload.update(model_meta)
        updates.append(payload)
    return updates


def _local_position(versions, local_id):
    for index, version in enumerate(versions):
        if isinstance(version, dict) and str(version.get("id")) == str(local_id):
            return index, _text(version.get("baseModel"), 120)
    return -1, ""


def check_model(path, watch_id, model, now=None):
    """用一次 C 站模型响应更新订阅；失败由调用方传入异常并保留旧结果。"""
    now = int(now or time.time())
    data = load(path)
    item = next((row for row in data["subscriptions"] if row["id"] == str(watch_id)), None)
    if not item:
        return {"ok": False, "msg": "订阅不存在"}
    versions = model.get("modelVersions") if isinstance(model, dict) else None
    if not isinstance(versions, list) or not versions:
        item.update({"last_checked_at": now, "stale": True,
                     "last_error": "接口未返回版本列表"})
        _save(path, data, now)
        return {"ok": False, "msg": "接口未返回版本列表", "subscription": item}
    local_id = str(item.get("local_version_id") or "")
    if item.get("baseline_pending") and not local_id:
        newest = next((version for version in versions if isinstance(version, dict)), {})
        item["local_version_id"] = str(newest.get("id") or "")
        item["baseline_pending"] = False
        local_id = item["local_version_id"]
    if not local_id:
        newest = next((version for version in versions if isinstance(version, dict)), {})
        if newest:
            item["local_version_id"] = str(newest.get("id") or "")
            local_id = item["local_version_id"]
    local_index, local_base = _local_position(versions, local_id)
    updates = _collect(versions, item, local_id, local_base, local_index, now)
    updates.sort(key=lambda row: _version_sort(row.get("published_at")), reverse=True)
    item["updates"] = updates[:MAX_UPDATES]
    item.update({"last_checked_at": now, "last_success_at": now, "stale": False,
                 "last_error": ""})
    _save(path, data, now)
    return {"ok": True, "subscription": item,
            "new": len([row for row in item["updates"] if not row.get("read")])}


def check_author(path, watch_id, models, now=None):
    """作者订阅：只比较本地已有模型；每个模型按自己的本地版本取更新，不把旧历史当新版本。"""
    now = int(now or time.time())
    data = load(path)
    item = next((row for row in data["subscriptions"] if row["id"] == str(watch_id)), None)
    if not item:
        return {"ok": False, "msg": "订阅不存在"}
    if not isinstance(models, list) or not models:
        item.update({"last_checked_at": now, "stale": True,
                     "last_error": "没有可核对的本地模型"})
        _save(path, data, now)
        return {"ok": False, "msg": "没有可核对的本地模型", "subscription": item}
    locals_map = item.get("local_versions") or {}
    updates, errors = [], []
    for model in models:
        if not isinstance(model, dict):
            continue
        versions = model.get("modelVersions")
        if not isinstance(versions, list) or not versions:
            continue
        model_id = str(model.get("id") or "")
        local_id = str(locals_map.get(model_id) or "")
        if not local_id and len(models) == 1:
            local_id = str(item.get("local_version_id") or "")
        local_index, local_base = _local_position(versions, local_id)
        if local_index < 0:
            # 本地版本不在该模型版本表里：只把最新一版当基线，避免整表灌进通知。
            local_index = 0
            newest = next((version for version in versions if isinstance(version, dict)), {})
            local_base = _text((newest or {}).get("baseModel"), 120)
        updates.extend(_collect(versions, item, local_id, local_base, local_index, now,
                                {"model_id": model_id,
                                 "model_name": _text(model.get("name"), 300)}))
    updates.sort(key=lambda row: _version_sort(row.get("published_at")), reverse=True)
    item["updates"] = updates[:MAX_UPDATES]
    item.update({"last_checked_at": now, "last_success_at": now, "stale": bool(errors),
                 "last_error": "；".join(errors)[:300]})
    _save(path, data, now)
    return {"ok": True, "subscription": item,
            "new": len([row for row in item["updates"] if not row.get("read")])}


def check_failed(path, watch_id, error, now=None):
    now = int(now or time.time())
    data = load(path)
    item = next((row for row in data["subscriptions"] if row["id"] == str(watch_id)), None)
    if not item:
        return {"ok": False, "msg": "订阅不存在"}
    item.update({"last_checked_at": now, "stale": True,
                 "last_error": _text(error, 300) or "检查失败"})
    _save(path, data, now)
    return {"ok": False, "msg": item["last_error"], "subscription": item}


def summary(path):
    data = load(path)
    unread = sum(1 for item in data["subscriptions"]
                 for update in item.get("updates") or [] if not update.get("read"))
    stale = sum(1 for item in data["subscriptions"] if item.get("stale"))
    return {"ok": True, "subscriptions": data["subscriptions"],
            "total": len(data["subscriptions"]), "unread": unread, "stale": stale,
            "updated_at": data.get("updated_at") or 0}


def to_json(data):
    return json.dumps(data, ensure_ascii=False)
