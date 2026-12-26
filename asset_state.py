# -*- coding: utf-8 -*-
"""资产真相账本：把任务、历史、模型行与媒体账本归并成一份可核验状态。

标签页清理的“只关已下载”证明只覆盖图片/帖子；模型页仍依赖模型索引。
本模块为所有资产提供同一套状态，下载器/桥/扩展都从这里读“到底有没有文件”。

状态优先级（高 → 低）：
verified > present_unverified > archived > downloading > queued > skipped_paid > failed > missing > unknown
`verified` 只表示 SHA256 已核对；`present_unverified` 表示磁盘上有文件但未核对或核对未完成，
足以阻止重复下载，但 UI 不能写成“已校验”。`archived` 也算可证明存在。
"""
import json
import os
import threading
import time

VERSION = 1
MAX_RECORDS = 20000
STATUSES = ("unknown", "missing", "failed", "skipped_paid", "queued", "downloading",
            "present_unverified", "archived", "verified")
_PROOF = ("verified", "present_unverified", "archived")
_RANK = {status: index for index, status in enumerate(STATUSES)}
_LOCK = threading.RLock()


def _now(now=None):
    try:
        return float(now if now is not None else time.time())
    except (TypeError, ValueError):
        return time.time()


def _text(value, limit=1000):
    return str(value or "").replace("\x00", "")[:limit]


def _int(value, minimum=0):
    if isinstance(value, bool):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value >= minimum else None


def _norm(value):
    return os.path.normcase(os.path.normpath(str(value or ""))) if value else ""


def _first(row, *keys):
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return ""


def empty():
    return {"version": VERSION, "updated_at": 0, "records": {}}


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return empty()
    if not isinstance(data, dict) or not isinstance(data.get("records"), dict):
        return empty()
    return data


def save(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return data


def key_for(kind, model_id="", version_id="", file_id="", page_id="", path="", task_id=""):
    """稳定键：有 C 站身份用身份，没有身份才退回路径/任务 id。"""
    kind = str(kind or "").strip().lower()
    if kind == "model":
        model_id, version_id, file_id = _text(model_id, 40), _text(version_id, 40), _text(file_id, 40)
        if model_id or version_id:
            return "model:%s:%s:%s" % (model_id, version_id, file_id or "*")
        if path:
            return "model:path:%s" % _norm(path)
        return "task:%s" % _text(task_id, 120) if task_id else ""
    if kind in ("image", "post"):
        page_id = _text(page_id, 40)
        return "%s:%s" % (kind, page_id) if page_id else ""
    if path:
        return "file:%s" % _norm(path)
    return "task:%s" % _text(task_id, 120) if task_id else ""


def _disk(path):
    if not path:
        return {"present": False, "size": 0}
    try:
        stat = os.stat(path)
    except OSError:
        return {"present": False, "size": 0}
    return {"present": True, "size": int(stat.st_size)}


def _record(kind, key, status, row=None, now=None):
    row = row if isinstance(row, dict) else {}
    path = _text(_first(row, "path", "file_path", "local_path"), 1000)
    if not path and row.get("dest_dir") and row.get("filename"):
        path = os.path.join(_text(row.get("dest_dir"), 1000), _text(row.get("filename"), 300))
    disk = _disk(path)
    status = str(status or "unknown")
    if status not in STATUSES:
        status = "unknown"
    if status in _PROOF and path and not disk["present"]:
        status = "missing"
    return {
        "key": key,
        "kind": kind,
        "modelId": _text(_first(row, "modelId", "model_id"), 40),
        "versionId": _text(_first(row, "versionId", "version_id"), 40),
        "fileId": _text(_first(row, "fileId", "file_id"), 40),
        "pageId": _text(_first(row, "pageId", "imageId", "image_id", "postId", "post_id"), 40),
        "title": _text(_first(row, "title", "modelName", "name"), 300),
        "filename": _text(_first(row, "filename", "name"), 300),
        "path": path,
        "size": _int(_first(row, "size", "total", "bytes"), 0) or disk["size"],
        "sha256": _text(_first(row, "sha256", "actual_sha256", "hash"), 128),
        "expected_sha256": _text(_first(row, "expected_sha256", "expectedSha256"), 128),
        "status": status,
        "present": bool(disk["present"]),
        "verified": status == "verified",
        "taskId": _text(_first(row, "task_id", "id"), 120),
        "batchId": _text(_first(row, "batch_id", "batchId"), 120),
        "source": _text(row.get("source"), 80),
        "note": _text(row.get("note") or row.get("error"), 500),
        "updated_at": _now(now),
    }


def _merge(old, new):
    if not isinstance(old, dict):
        return new
    if not isinstance(new, dict):
        return old
    out = dict(old)
    for key, value in new.items():
        if value not in (None, "", 0, False) or key not in out:
            out[key] = value
    # 状态只升不降；但 missing 不应覆盖曾经 verified 的陈旧记录，除非新记录带磁盘检查
    old_status = old.get("status") or "unknown"
    new_status = new.get("status") or "unknown"
    if new_status == "missing":
        # 历史/模型行的磁盘检查明确说文件不在了：这是唯一允许把 verified 降级的情况
        out["status"] = "missing"
        out["present"] = False
        out["verified"] = False
        out["size"] = 0
        return out
    if _RANK.get(new_status, 0) >= _RANK.get(old_status, 0):
        out["status"] = new_status
    else:
        out["status"] = old_status
    out["present"] = bool(old.get("present") or new.get("present"))
    out["verified"] = bool(old.get("verified") or new.get("verified"))
    if old.get("size") and not new.get("size"):
        out["size"] = old["size"]
    return out


def from_task(task, now=None):
    if not isinstance(task, dict):
        return None
    info = task.get("info") if isinstance(task.get("info"), dict) else {}
    mid = task.get("model_id") or info.get("model_id") or info.get("modelId")
    vid = task.get("version_id") or info.get("version_id") or info.get("versionId")
    file_id = task.get("file_id") or task.get("fileId") or info.get("fileId") or info.get("file_id")
    status_raw = str(task.get("status") or "").strip().lower()
    path = (os.path.join(_text(task.get("dest_dir"), 1000), _text(task.get("filename"), 300))
            if task.get("dest_dir") and task.get("filename") else "")
    disk = _disk(path)
    verification = str(task.get("verification_status") or "").strip().lower()
    if status_raw == "done":
        status = "verified" if verification == "verified" else ("present_unverified" if disk["present"] else "missing")
    elif status_raw in ("pending", "retrying", "paused"):
        status = "queued" if not disk["present"] else "present_unverified"
    elif status_raw == "downloading":
        status = "downloading" if not disk["present"] else "present_unverified"
    elif status_raw in ("error", "canceled"):
        status = "present_unverified" if disk["present"] else "failed"
    else:
        status = "unknown"
    kind = str(task.get("kind") or ("model" if mid or vid else "file"))
    key = key_for(kind, model_id=mid, version_id=vid, file_id=file_id, path=path, task_id=task.get("id"))
    if not key:
        return None
    row = dict(task)
    row.update(path=path, size=task.get("total") or disk["size"], source="task",
               model_id=mid, version_id=vid, file_id=file_id)
    return _record("model" if kind == "model" else kind, key, status, row, now)


def from_history(row, now=None):
    if not isinstance(row, dict):
        return None
    path = _first(row, "file_path", "path")
    if not path and row.get("dest_dir") and row.get("filename"):
        path = os.path.join(_text(row.get("dest_dir"), 1000), _text(row.get("filename"), 300))
    disk = _disk(path)
    verification = str(row.get("verification_status") or "").strip().lower()
    raw = str(row.get("status") or "").strip().lower()
    if disk["present"]:
        status = "verified" if verification == "verified" else "present_unverified"
    elif raw in ("done", "error", "canceled"):
        status = "missing"
    else:
        status = "unknown"
    kind = "model" if row.get("model_id") or row.get("version_id") else "file"
    key = key_for(kind, model_id=row.get("model_id"), version_id=row.get("version_id"),
                  file_id=row.get("file_id") or row.get("fileId"), path=path, task_id=row.get("id"))
    if not key:
        return None
    item = dict(row)
    item.update(path=path, size=row.get("total") or disk["size"], source="history")
    return _record(kind, key, status, item, now)


def from_model(row, now=None):
    if not isinstance(row, dict):
        return None
    path = _text(_first(row, "path", "file_path", "local_path"), 1000)
    disk = _disk(path)
    if not disk["present"]:
        return None
    key = key_for("model", model_id=_first(row, "modelId", "model_id"),
                  version_id=_first(row, "versionId", "version_id"),
                  file_id=_first(row, "fileId", "file_id"), path=path)
    if not key:
        return None
    item = dict(row)
    item.update(path=path, size=row.get("size") or disk["size"], source="model_row")
    return _record("model", key, "present_unverified", item, now)


def from_media(kind, page_id, item, now=None):
    if not isinstance(item, dict):
        return None
    status = str(item.get("status") or "").strip().lower()
    if status == "archived" or item.get("archived"):
        state = "archived"
    elif status in ("downloaded", "verified") or item.get("downloaded"):
        state = "verified" if item.get("sha256") and status == "verified" else "present_unverified"
    elif status == "failed":
        state = "failed"
    else:
        state = "unknown"
    key = key_for(kind, page_id=page_id)
    if not key:
        return None
    row = dict(item)
    row.update(pageId=page_id, source="media_ledger")
    row.setdefault("title", item.get("title") or "")
    return _record(kind, key, state, row, now)


def reconcile(path, tasks=None, history=None, models=None, media_ledger=None,
              now=None, preview=False, check_disk=True):
    """归并所有来源。`preview=True` 只返回结果，不写盘。"""
    moment = _now(now)
    data = load(path)
    records = dict(data.get("records") or {})
    added = updated = 0
    for task in tasks if isinstance(tasks, list) else []:
        record = from_task(task, moment)
        if not record:
            continue
        old = records.get(record["key"])
        records[record["key"]] = _merge(old, record)
        updated += 1 if old else 0
        added += 0 if old else 1
    for row in history if isinstance(history, list) else []:
        record = from_history(row, moment)
        if not record:
            continue
        old = records.get(record["key"])
        records[record["key"]] = _merge(old, record)
        updated += 1 if old else 0
        added += 0 if old else 1
    for row in models if isinstance(models, list) else []:
        record = from_model(row, moment)
        if not record:
            continue
        old = records.get(record["key"])
        records[record["key"]] = _merge(old, record)
        updated += 1 if old else 0
        added += 0 if old else 1
    ledger = media_ledger if isinstance(media_ledger, dict) else {}
    for key, item in ledger.items():
        if not isinstance(key, str) or ":" not in key:
            continue
        kind, page_id = key.split(":", 1)
        if kind not in ("image", "post"):
            continue
        record = from_media(kind, page_id, item, moment)
        if not record:
            continue
        old = records.get(record["key"])
        records[record["key"]] = _merge(old, record)
        updated += 1 if old else 0
        added += 0 if old else 1
    if len(records) > MAX_RECORDS:
        keep = sorted(records.values(), key=lambda item: item.get("updated_at") or 0)[-MAX_RECORDS:]
        records = {item["key"]: item for item in keep}
    data = {"version": VERSION, "updated_at": moment, "records": records}
    if not preview:
        with _LOCK:
            save(path, data)
    return {"ok": True, "preview": bool(preview), "total": len(records),
            "added": added, "updated": updated, "records": records,
            "summary": summarize(records)}


def summarize(records):
    counts = {}
    present = verified = 0
    for item in (records or {}).values():
        status = item.get("status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
        present += 1 if item.get("present") else 0
        verified += 1 if item.get("verified") else 0
    return {"counts": counts, "present": present, "verified": verified,
            "total": sum(counts.values())}


_AUDIT_STATUSES = ("missing", "failed", "present_unverified", "unknown")


def _audit_item(item):
    return {key: item.get(key) for key in
            ("key", "kind", "status", "title", "filename", "path", "size", "sha256",
             "expected_sha256", "modelId", "versionId", "fileId", "pageId", "taskId",
             "note", "updated_at")}


def _audit_limit(limit):
    try:
        return max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        return 20


def audit(records, limit=20):
    """库级只读体检：按状态分组，并找出同一 SHA256 落在多个路径的疑似副本。

    不删文件、不改记录；调用方负责决定如何修复。
    """
    records = records if isinstance(records, dict) else {}
    summary = summarize(records)
    limit = _audit_limit(limit)
    groups = {status: [] for status in _AUDIT_STATUSES}
    active = 0
    by_sha = {}
    for item in records.values():
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "unknown")
        if status in groups:
            groups[status].append(item)
        if status in ("queued", "downloading"):
            active += 1
        sha = str(item.get("sha256") or "").strip().lower()
        path = item.get("path") or item.get("key") or ""
        if sha and item.get("present") and path:
            by_sha.setdefault(sha, {}).setdefault(_norm(path), item)
    problems = {}
    for status in _AUDIT_STATUSES:
        rows = sorted(groups[status], key=lambda item: (item.get("updated_at") or 0, item.get("key") or ""),
                      reverse=True)
        problems[status] = {"count": len(rows), "items": [_audit_item(item) for item in rows[:limit]]}
    duplicate_groups = []
    duplicate_extra = 0
    for sha, paths in by_sha.items():
        if len(paths) < 2:
            continue
        rows = list(paths.values())
        duplicate_extra += len(rows) - 1
        duplicate_groups.append({"sha256": sha, "count": len(rows),
                                 "items": [_audit_item(item) for item in rows[:limit]]})
    duplicate_groups.sort(key=lambda group: (-group["count"], group["sha256"]))
    problem_total = sum(problems[status]["count"] for status in _AUDIT_STATUSES) + duplicate_extra
    return {
        "ok": True,
        "checked_at": _now(),
        "total": summary["total"],
        "health": "attention" if problem_total else "ok",
        "summary": summary,
        "problems": problems,
        "problem_total": problem_total,
        "duplicates": {"count": duplicate_extra, "group_total": len(duplicate_groups),
                       "groups": duplicate_groups[:limit]},
        "active": active,
        "limit": limit,
    }


def find(path, kind="", query="", status="", limit=50):
    data = load(path)
    records = list((data.get("records") or {}).values())
    kind = str(kind or "").strip().lower()
    status = str(status or "").strip().lower()
    tokens = [token for token in str(query or "").casefold().split() if token]
    out = []
    for item in records:
        if kind and item.get("kind") != kind:
            continue
        if status and item.get("status") != status:
            continue
        if tokens:
            hay = " ".join(str(item.get(key) or "") for key in
                           ("key", "title", "filename", "path", "modelId", "versionId", "pageId")).casefold()
            if not all(token in hay for token in tokens):
                continue
        out.append(item)
    out.sort(key=lambda item: (item.get("updated_at") or 0, item.get("key") or ""), reverse=True)
    try:
        limit = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        limit = 50
    return {"ok": True, "total": len(out), "items": out[:limit],
            "summary": summarize(data.get("records") or {})}


def _prefer(old, new):
    if not old:
        return new
    old_rank = _RANK.get(str(old.get("status") or "unknown"), 0)
    new_rank = _RANK.get(str(new.get("status") or "unknown"), 0)
    if new_rank != old_rank:
        return new if new_rank > old_rank else old
    if bool(new.get("present")) != bool(old.get("present")):
        return new if new.get("present") else old
    return new if (new.get("updated_at") or 0) > (old.get("updated_at") or 0) else old


def status_map(path):
    """给桥用的轻量证明表：model:<mid>:<vid> 与 image/post:<id> → 最佳记录。

    同一模型/版本可能有多个文件（不同 fileId）：只要任一文件有 verified/present 证明，
    模型页就应算已下载；不能让后写入的失败记录把已验证文件降级。
    """
    records = load(path).get("records") or {}
    out = {}
    for key, item in records.items():
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "model":
            mid, vid = str(item.get("modelId") or ""), str(item.get("versionId") or "")
            if mid or vid:
                aggregate = "model:%s:%s" % (mid, vid)
                out[aggregate] = _prefer(out.get(aggregate), item)
                if mid:
                    wildcard = "model:%s:*" % mid
                    out[wildcard] = _prefer(out.get(wildcard), item)
            if item.get("path"):
                path_key = "path:%s" % _norm(item["path"])
                out[path_key] = _prefer(out.get(path_key), item)
        elif item.get("kind") in ("image", "post"):
            out[key] = _prefer(out.get(key), item)
    return out


def proof_status(item):
    """返回可关闭证明：verified/present_unverified/archived 或空串。"""
    if not isinstance(item, dict):
        return ""
    status = str(item.get("status") or "")
    return status if status in _PROOF else ""
