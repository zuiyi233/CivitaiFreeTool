# -*- coding: utf-8 -*-
"""缺失依赖的下载队列（落盘、可恢复、可暂停/重试）。

为什么需要它：单条下载只能盯一个任务；一次体检常有十几个缺失模型，用户关掉面板
就丢了进度。这里把「用户明确点过加入下载」的条目排队，后台线程逐条交给桌面端，
状态写进 `queue.json`，ComfyUI 重启后仍能看到上次排到哪。

边界（Debug-First）：
  · 只透传 {model_id, version_id, file_ids}，分流/去重/版本校验仍由桌面端负责；
  · 桌面端离线 → 条目停在 queued 并显式报原因，不假装在下载；
  · 任务失败保留错误信息，`retry` 才重排，不自动无限重试。
"""

import math
import threading
import time
import uuid

from . import desktop_bridge, state

QUEUE_FILE = "queue.json"
_STATUSES = ("queued", "running", "done", "failed", "canceled")
_POLL_MS = 1500.0
_LOCK = threading.RLock()
_WORKER = {"thread": None, "stop": False}
_MAX_ITEMS = 200
AUTOSTART = True   # 测试/离线巡检可关掉后台线程


def _load():
    data = state.load(QUEUE_FILE, {})
    items = data.get("items") if isinstance(data, dict) else None
    return list(items or []) if isinstance(items, list) else []


def _save(items):
    state.save(QUEUE_FILE, {"items": items[-_MAX_ITEMS:], "updated": time.time()})


def _public(item):
    return {k: item.get(k) for k in (
        "id", "key", "name", "type", "model_id", "version_id", "file_ids", "status",
        "task_id", "progress", "msg", "attempts", "created", "updated", "label")}


def list_items():
    with _LOCK:
        items = _load()
    return [_public(i) for i in items]


def enqueue(entries):
    """entries: [{name,type,model_id,version_id,file_ids,key?,label?}] → (added, skipped, items)。"""
    added = skipped = 0
    with _LOCK:
        items = _load()
        live = {}
        for it in items:
            if it.get("status") in ("queued", "running"):
                live[it.get("key") or _fallback_key(it)] = it
        for raw in entries or []:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            item = _normalize(raw)
            if not item:
                skipped += 1
                continue
            if item["key"] in live:
                skipped += 1
                continue
            items.append(item)
            live[item["key"]] = item
            added += 1
        _save(items)
        items = _load()
    if added:
        start()
    return added, skipped, [_public(i) for i in items]


def _fallback_key(item):
    return "%s|%s|%s" % (item.get("model_id"), item.get("version_id"),
                         ",".join(str(x) for x in (item.get("file_ids") or [])))


def _normalize(raw):
    model_id = str(raw.get("model_id") or "").strip()[:32]
    version_id = str(raw.get("version_id") or "").strip()[:32]
    if not model_id or not version_id:
        return None
    file_ids = []
    for fid in raw.get("file_ids") or []:
        text = str(fid or "").strip()[:32]
        if text.isdigit():
            file_ids.append(text)
    if not file_ids:
        return None
    key = str(raw.get("key") or "")[:300] or "%s|%s|%s" % (model_id, version_id, ",".join(file_ids))
    now = time.time()
    return {
        "id": uuid.uuid4().hex[:12],
        "key": key,
        "name": str(raw.get("name") or "")[:300],
        "type": str(raw.get("type") or "")[:40],
        "label": str(raw.get("label") or "")[:120],
        "model_id": model_id,
        "version_id": version_id,
        "file_ids": file_ids,
        "status": "queued",
        "task_id": "",
        "progress": 0.0,
        "msg": "",
        "attempts": 0,
        "created": now,
        "updated": now,
    }


def action(item_id, verb):
    """cancel | retry | remove | clear_done；返回 (ok, msg)。"""
    item_id = str(item_id or "")
    with _LOCK:
        items = _load()
        if verb == "clear_done":
            keep = [i for i in items if i.get("status") not in ("done", "failed", "canceled")]
            removed = len(items) - len(keep)
            _save(keep)
            return True, "已清理 %d 条" % removed
        target = next((i for i in items if i.get("id") == item_id), None)
        if target is None:
            return False, "队列里没有这一条"
        if verb == "cancel":
            if target.get("status") == "running":
                # 桌面端任务不强行杀，只停止跟踪；条目回到 queued 由用户决定是否再来。
                target.update(status="canceled", msg="已停止跟踪（桌面端可能仍在下载）", updated=time.time())
            else:
                target.update(status="canceled", msg="已取消", updated=time.time())
        elif verb == "retry":
            if target.get("status") == "running":
                return False, "正在下载，先取消再重试"
            target.update(status="queued", msg="", progress=0.0, task_id="", updated=time.time())
        elif verb == "remove":
            items = [i for i in items if i.get("id") != item_id]
            _save(items)
            return True, "已移除"
        else:
            return False, "未知操作"
        _save(items)
    if verb == "retry":
        start()
    return True, "ok"


def summary():
    items = list_items()
    counts = {k: 0 for k in _STATUSES}
    for it in items:
        counts[it.get("status") or "queued"] = counts.get(it.get("status") or "queued", 0) + 1
    return {"items": items, "counts": counts, "active": counts.get("queued", 0) + counts.get("running", 0),
            "desktop": _desktop_online()}


def _desktop_online():
    try:
        return bool(desktop_bridge.get_enrichment().get("ok"))
    except Exception:
        return False


def start():
    """惰性启动后台线程（没有排队任务时线程自己退出）。"""
    if not AUTOSTART:
        return
    with _LOCK:
        thread = _WORKER.get("thread")
        if thread and thread.is_alive():
            return
        _WORKER["stop"] = False
        thread = threading.Thread(target=_loop, name="cft-lora-download-queue", daemon=True)
        _WORKER["thread"] = thread
        thread.start()


def stop():
    _WORKER["stop"] = True


def _loop():
    while not _WORKER["stop"]:
        item = _next_queued()
        if not item:
            return
        try:
            _run_item(item)
        except Exception as exc:   # 后台线程绝不能带崩进程
            state.record_error("download-queue", exc)
            _patch(item["id"], status="failed", msg="队列异常：%s" % str(exc)[:200])
        time.sleep(0.2)


def _next_queued():
    with _LOCK:
        for item in _load():
            if item.get("status") == "queued":
                return item
    return None


def _patch(item_id, **fields):
    with _LOCK:
        items = _load()
        for item in items:
            if item.get("id") == item_id:
                item.update(fields)
                item["updated"] = time.time()
                break
        _save(items)
        return next((i for i in items if i.get("id") == item_id), None)


def _run_item(item):
    _patch(item["id"], status="running", msg="已提交给桌面端", attempts=int(item.get("attempts") or 0) + 1)
    payload = [{
        "model_id": item["model_id"],
        "version_id": item["version_id"],
        "file_ids": item["file_ids"],
    }]
    ok, data = desktop_bridge.download_dependencies(payload)
    if not ok:
        attempts = int(item.get("attempts") or 0) + 1
        if attempts >= 3:
            _patch(item["id"], status="failed",
                   msg=str(data)[:180] + "（已重试 3 次，桌面端可用后点重试）")
        else:
            _patch(item["id"], status="queued", msg=str(data)[:200])
            time.sleep(3.0)
        return
    task_id = _task_id_from(data)
    if not task_id:
        note = _paid_note(data)
        if note:
            _patch(item["id"], status="failed", msg=note[:200])
            return
        _patch(item["id"], status="failed", msg="桌面端没有返回任务号：%s" % str(data)[:160])
        return
    _patch(item["id"], task_id=task_id, msg="下载中")
    deadline = time.time() + 6 * 3600
    while time.time() < deadline and not _WORKER["stop"]:
        current = _current(item["id"])
        if current is None or current.get("status") in ("canceled", "failed"):
            return
        ok2, data2 = desktop_bridge.task_status([task_id])
        if not ok2:
            _patch(item["id"], msg="进度查询失败：%s" % str(data2)[:160])
            time.sleep(_POLL_MS / 1000.0)
            continue
        task = _pick_task(data2, task_id)
        if task:
            _patch(item["id"], progress=_progress(task), msg=_task_msg(task))
            text = str(task.get("status") or "").lower()
            if text in ("done", "completed", "success", "finished"):
                _patch(item["id"], status="done", progress=100.0, msg="下载完成")
                return
            if text in ("failed", "error", "canceled", "cancelled"):
                _patch(item["id"], status="failed",
                       msg=str(task.get("error") or task.get("msg") or "下载失败")[:200])
                return
        time.sleep(_POLL_MS / 1000.0)
    _patch(item["id"], status="failed", msg="等待超时（6 小时）")


def _current(item_id):
    with _LOCK:
        for item in _load():
            if item.get("id") == item_id:
                return item
    return None


def _paid_note(data):
    """桌面端对付费/未解锁模型回 {paid:true, kind, deadline(epoch 秒), msg}；翻成一句话。"""
    items = data.get("items") if isinstance(data, dict) else None
    first = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
    if not first or not first.get("paid"):
        return ""
    kind = str(first.get("kind") or "")
    try:
        deadline = int(first.get("deadline") or 0)
    except (TypeError, ValueError):
        deadline = 0
    if kind == "early_access" and deadline > 0:
        if deadline <= time.time():
            return "限时解锁已到期（重新搜索后再试）"
        days = max(1, int(math.ceil((deadline - time.time()) / 86400.0)))
        when = time.strftime("%Y-%m-%d", time.localtime(deadline))
        return "限时解锁 · 约 %d 天后免费（%s）" % (days, when)
    if kind == "paid_permanent":
        return "付费（永久买断，未解锁）"
    if kind == "unavailable":
        return "模型当前不可下载"
    return str(first.get("msg") or "付费/未解锁，未加入下载队列")[:200]


def _task_id_from(data):
    if not isinstance(data, dict):
        return ""
    ids = data.get("task_ids")
    if isinstance(ids, list) and ids:
        return str(ids[0])[:64]
    tasks = data.get("tasks")
    if isinstance(tasks, list) and tasks and isinstance(tasks[0], dict):
        return str(tasks[0].get("task_id") or tasks[0].get("id") or "")[:64]
    if data.get("task_id"):
        return str(data["task_id"])[:64]
    return ""


def _pick_task(data, task_id):
    tasks = (data or {}).get("tasks")
    for task in tasks if isinstance(tasks, list) else []:
        if isinstance(task, dict) and str(task.get("task_id") or task.get("id")) == str(task_id):
            return task
    return tasks[0] if isinstance(tasks, list) and tasks and isinstance(tasks[0], dict) else None


def _progress(task):
    for key in ("progress", "percent", "pct"):
        try:
            value = float(task.get(key))
        except (TypeError, ValueError):
            continue
        return max(0.0, min(100.0, value * (100.0 if value <= 1.0 else 1.0)))
    done = task.get("downloaded") or task.get("bytes_done")
    total = task.get("total") or task.get("bytes_total")
    try:
        if done is not None and float(total) > 0:
            return max(0.0, min(100.0, float(done) * 100.0 / float(total)))
    except (TypeError, ValueError):
        pass
    return 0.0


def _task_msg(task):
    text = str(task.get("status") or "")
    speed = task.get("speed")
    try:
        if speed and float(speed) > 0:
            text += " · %.1f MB/s" % (float(speed) / 1048576.0)
    except (TypeError, ValueError):
        pass
    return text[:200]
