# -*- coding: utf-8 -*-
"""标签页清理的持久化账本、关闭队列、会话与审计。

桥层的标签页索引仍是内存快照；这里只持久化“用户已确认要清理什么、上次清理结果如何”，
避免桌面端重启后丢掉正在执行的关闭指令，也让“只关已下载页”从调用方自律变成可核验状态。

数据文件 `tab_cleanup.json` 由 bridge 注入绝对路径；本模块不 import webui，方便单测。
所有写入用临时文件 + os.replace，进程内用 RLock 串行化；队列有界，历史有界。
"""
import json
import os
import threading
import time

VERSION = 1
MAX_LEDGER = 5000
MAX_QUEUE = 50
MAX_HISTORY = 200
MAX_SESSIONS = 50
MAX_RECENT_CLOSED = 200
QUEUE_TTL_S = 600.0          # pending 未被扩展取走的最长寿命
SENT_TTL_S = 120.0           # 已发指令等回执的最长寿命（扩展下一次上报通常 ≤60s）
KINDS = ("image", "post")
MEDIA_STATUSES = ("downloaded", "archived", "failed", "unknown")
_LOCK = threading.RLock()


def _now(now=None):
    try:
        return float(now if now is not None else time.time())
    except (TypeError, ValueError):
        return time.time()


def _int(value, minimum=0, maximum=None):
    if isinstance(value, bool):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    if value < minimum:
        return None
    if maximum is not None and value > maximum:
        return None
    return value


def _text(value, limit=300):
    return str(value or "").replace("\x00", "")[:limit]


def _key(kind, page_id):
    kind = str(kind or "").strip().lower()
    page_id = str(page_id or "").strip()
    if kind not in KINDS or not page_id.isdigit() or page_id.startswith("0"):
        return ""
    return kind + ":" + page_id


def _row_tab(value):
    return _int(value, minimum=1, maximum=2 ** 53 - 1)


def _clean_row(row):
    if not isinstance(row, dict):
        return None
    tab_id = _row_tab(row.get("tabId"))
    if tab_id is None:
        return None
    kind = str(row.get("kind") or "").strip().lower()
    if kind not in ("image", "post", "model"):
        kind = "model"
    out = {
        "tabId": tab_id,
        "windowId": _int(row.get("windowId"), minimum=0) or 0,
        "kind": kind,
        "title": _text(row.get("title")),
        "url": _text(row.get("url"), 1000),
        "pinned": row.get("pinned") is True,
        "active": row.get("active") is True,
        "audible": row.get("audible") is True,
        "force": row.get("force") is True,
    }
    if kind == "model":
        out["modelId"] = str(row.get("modelId") or "")
        out["versionId"] = str(row.get("versionId") or "")
    else:
        out["pageKey"] = _key(kind, row.get("imageId") if kind == "image" else row.get("postId"))
        if kind == "image":
            out["imageId"] = str(row.get("imageId") or "")
        else:
            out["postId"] = str(row.get("postId") or "")
    return out


def _clean_rows(rows):
    out, seen = [], set()
    for raw in rows if isinstance(rows, list) else []:
        row = _clean_row(raw)
        if row and row["tabId"] not in seen:
            seen.add(row["tabId"])
            out.append(row)
    return out


def empty():
    return {
        "version": VERSION,
        "seq": 0,
        "session_seq": 0,
        "ledger": {},
        "queue": [],
        "history": [],
        "sessions": [],
        "recent_closed": [],
    }


def _clean_ledger_item(item, kind, page_id):
    status = str(item.get("status") or "").strip().lower()
    if status not in MEDIA_STATUSES:
        status = "unknown"
    return {
        "kind": kind,
        "id": str(page_id),
        "url": _text(item.get("url"), 1000),
        "title": _text(item.get("title")),
        "status": status,
        "downloaded": bool(item.get("downloaded") or status in ("downloaded", "archived")),
        "archived": bool(item.get("archived") or status == "archived"),
        "path": _text(item.get("path"), 1000),
        "bytes": _int(item.get("bytes"), minimum=0) or 0,
        "sha256": _text(item.get("sha256"), 128),
        "source": _text(item.get("source"), 64),
        "at": _int(item.get("at"), minimum=0) or 0,
    }


def _normalize(raw):
    data = empty()
    if not isinstance(raw, dict):
        return data
    data["seq"] = _int(raw.get("seq"), minimum=0) or 0
    data["session_seq"] = _int(raw.get("session_seq"), minimum=0) or 0
    ledger = raw.get("ledger")
    if isinstance(ledger, dict):
        for key, item in ledger.items():
            if not isinstance(item, dict):
                continue
            kind, _, page_id = str(key).partition(":")
            if _key(kind, page_id) != key:
                continue
            data["ledger"][key] = _clean_ledger_item(item, kind, page_id)
    for name, cap in (("queue", MAX_QUEUE), ("history", MAX_HISTORY),
                      ("sessions", MAX_SESSIONS), ("recent_closed", MAX_RECENT_CLOSED)):
        value = raw.get(name)
        if isinstance(value, list):
            data[name] = [dict(item) for item in value if isinstance(item, dict)][-cap:]
    return data


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError, TypeError):
        raw = None
    return _normalize(raw)


def save(path, data):
    data = _normalize(data)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return data


def record_media(path, item, now=None):
    """记录一张图片/帖子页已成功落盘；重复记录合并，不新增第二条。"""
    if not isinstance(item, dict):
        raise ValueError("item 必须是对象")
    kind = str(item.get("kind") or "").strip().lower()
    page_id = str(item.get("id") or item.get("imageId") or item.get("postId") or "").strip()
    key = _key(kind, page_id)
    if not key:
        raise ValueError("media kind/id 非法")
    at = _int(now, minimum=0) or int(time.time())
    status = str(item.get("status") or "downloaded").strip().lower()
    if status not in MEDIA_STATUSES:
        status = "downloaded"
    with _LOCK:
        data = load(path)
        old = data["ledger"].get(key) or {}
        merged = {
            "kind": kind, "id": page_id,
            "url": _text(item.get("url") or old.get("url"), 1000),
            "title": _text(item.get("title") or old.get("title")),
            "status": "archived" if status == "archived" or old.get("archived") else status,
            "downloaded": status != "failed" or bool(old.get("downloaded")),
            "archived": bool(old.get("archived") or status == "archived"),
            "path": _text(item.get("path") or old.get("path"), 1000),
            "bytes": _int(item.get("bytes"), minimum=0) or _int(old.get("bytes"), minimum=0) or 0,
            "sha256": _text(item.get("sha256") or old.get("sha256"), 128),
            "source": _text(item.get("source") or old.get("source"), 64),
            "at": at,
        }
        data["ledger"][key] = merged
        if len(data["ledger"]) > MAX_LEDGER:
            oldest = sorted(data["ledger"].items(), key=lambda kv: kv[1].get("at") or 0)
            for drop_key, _value in oldest[:len(data["ledger"]) - MAX_LEDGER]:
                data["ledger"].pop(drop_key, None)
        save(path, data)
        return dict(merged)


def media_state(path, kind, page_id):
    key = _key(kind, page_id)
    if not key:
        return None
    item = load(path)["ledger"].get(key)
    if not item:
        return None
    out = dict(item)
    out["key"] = key
    out["cleanable"] = bool(item.get("downloaded") or item.get("archived"))
    return out


def media_states(path, rows):
    data = load(path)
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        page_id = str(row.get("imageId") if kind == "image" else row.get("postId") if kind == "post" else "").strip()
        key = _key(kind, page_id)
        item = data["ledger"].get(key)
        if item:
            out.append({"kind": kind, "id": page_id, "key": key, "status": item.get("status"),
                        "downloaded": bool(item.get("downloaded")),
                        "archived": bool(item.get("archived")),
                        "at": item.get("at") or 0, "cleanable": bool(item.get("downloaded") or item.get("archived"))})
        else:
            out.append({"kind": kind, "id": page_id, "key": key, "status": "missing",
                        "downloaded": False, "archived": False, "at": 0, "cleanable": False})
    return out


def _append_history(data, cmd):
    entry = {key: cmd.get(key) for key in
             ("id", "kind", "label", "session_id", "count", "created_at", "sent_at",
              "done_at", "expired_at", "state", "result", "force", "require_downloaded")}
    entry["rows"] = list(cmd.get("rows") or [])
    data["history"].append(entry)
    data["history"] = data["history"][-MAX_HISTORY:]


def _expire(data, now):
    keep, expired = [], []
    for cmd in data["queue"]:
        if not isinstance(cmd, dict):
            continue
        state = cmd.get("state") or "pending"
        born = float(cmd.get("created_at") or 0)
        sent = float(cmd.get("sent_at") or 0)
        not_before = float(cmd.get("not_before") or 0)
        ttl = SENT_TTL_S if state == "sent" else QUEUE_TTL_S
        pending_since = max(born, not_before)
        if state in ("pending", "sent") and born and now - (sent or pending_since) > ttl:
            cmd["state"] = "expired"
            cmd["expired_at"] = now
            expired.append(cmd)
        else:
            keep.append(cmd)
    data["queue"] = keep
    for cmd in expired:
        _append_history(data, cmd)
    return data


def _new_cmd(data, rows, label="", session_id="", idempotency_key="",
             force=False, require_downloaded=True, not_before=0, kind="close", safety=None):
    data["seq"] = int(data.get("seq") or 0) + 1
    now = time.time()
    clean = _clean_rows(rows)
    return {
        "id": data["seq"], "kind": kind, "state": "pending",
        "created_at": now, "sent_at": 0, "done_at": 0,
        "not_before": _now(not_before) if not_before else now,
        "label": _text(label, 120), "session_id": _text(session_id, 80),
        "idempotency_key": _text(idempotency_key, 120),
        "force": force is True, "require_downloaded": require_downloaded is not False,
        "safety": dict(safety or {}), "rows": clean, "count": len(clean),
    }


def enqueue(path, rows, label="", session_id="", idempotency_key="",
            force=False, require_downloaded=True, not_before=0, kind="close",
            safety=None, now=None):
    rows = _clean_rows(rows)
    if not rows:
        raise ValueError("没有可入队的标签页")
    with _LOCK:
        data = _expire(load(path), _now(now))
        key = _text(idempotency_key, 120)
        if key:
            for cmd in data["queue"] + data["history"]:
                if cmd.get("idempotency_key") == key and cmd.get("state") in ("pending", "sent", "done"):
                    return dict(cmd), False
        if len(data["queue"]) >= MAX_QUEUE:
            raise ValueError("关闭队列已满，请等待或先查询历史")
        cmd = _new_cmd(data, rows, label, session_id, key, force, require_downloaded,
                       not_before, kind, safety)
        data["queue"].append(cmd)
        save(path, data)
        return dict(cmd), True


def _command_view(cmd):
    if not cmd:
        return None
    out = {key: cmd.get(key) for key in
           ("id", "kind", "state", "created_at", "sent_at", "done_at",
            "label", "session_id", "count", "force", "require_downloaded", "result")}
    out["age_s"] = round(max(0.0, time.time() - float(cmd.get("created_at") or 0)), 1)
    return out


def take(path, now=None):
    """取一条到期的 pending 指令；同一指令只发一次；过期先移入历史。"""
    with _LOCK:
        moment = _now(now)
        data = _expire(load(path), moment)
        chosen = None
        for cmd in data["queue"]:
            if cmd.get("state") != "pending":
                continue
            if float(cmd.get("not_before") or 0) > moment:
                continue
            chosen = cmd
            break
        if not chosen:
            save(path, data)
            return None
        chosen["state"] = "sent"
        chosen["sent_at"] = moment
        chosen["attempts"] = int(chosen.get("attempts") or 0) + 1
        save(path, data)
        out = {"id": chosen["id"], "kind": chosen.get("kind") or "close",
               "count": chosen.get("count") or len(chosen.get("rows") or []),
               "tab_ids": [row["tabId"] for row in chosen.get("rows") or []],
               "force": chosen.get("force") is True,
               "require_downloaded": chosen.get("require_downloaded") is not False,
               "safety": dict(chosen.get("safety") or {})}
        if chosen.get("kind") == "reopen":
            out["rows"] = [{"tabId": row.get("tabId"), "url": row.get("url") or "",
                            "title": row.get("title") or "", "windowId": row.get("windowId") or 0}
                           for row in chosen.get("rows") or []]
        return out


def _result_items(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:500]:
        if isinstance(item, dict):
            tid = _row_tab(item.get("tabId"))
            if tid is not None:
                out.append({"tabId": tid, "reason": _text(item.get("reason"), 40)})
        else:
            tid = _row_tab(item)
            if tid is not None:
                out.append(tid)
    return out


def _session_counts(results):
    counts = {"closed": 0, "skipped": 0, "failed": 0}
    for item in results:
        if item.get("state") != "done":
            continue
        result = item.get("result") or {}
        counts["closed"] += len(result.get("closed") or [])
        counts["skipped"] += len(result.get("skipped") or [])
        counts["failed"] += len(result.get("failed") or [])
    return counts


def _update_sessions(data, cmd):
    sid = cmd.get("session_id")
    if not sid:
        return
    for session in data.get("sessions") or []:
        if session.get("id") != sid:
            continue
        ids = session.get("command_ids") or []
        results = []
        for cid in ids:
            item = next((x for x in data["history"] if x.get("id") == cid), None)
            if item:
                results.append(item)
        session["results"] = results[-20:]
        counts = _session_counts(results)
        session.update(counts)
        session["done"] = min(int(session.get("total") or 0), counts["closed"] + counts["skipped"] + counts["failed"])
        terminal = len(results) == len(ids) and all(item.get("state") in ("done", "expired") for item in results)
        session["state"] = "done" if terminal or (session.get("total") and session["done"] >= session["total"]) else "running"
        return


def record_result(path, payload, now=None):
    if not isinstance(payload, dict):
        return False
    cmd_id = _int(payload.get("id"), minimum=1)
    if cmd_id is None:
        return False
    with _LOCK:
        moment = _now(now)
        data = _expire(load(path), moment)
        cmd = next((item for item in data["queue"] if item.get("id") == cmd_id), None)
        if cmd is None or cmd.get("state") != "sent":
            return False
        result = {
            "id": cmd_id, "at": moment,
            "closed": _result_items(payload.get("closed")),
            "skipped": _result_items(payload.get("skipped")),
            "failed": _result_items(payload.get("failed")),
            "opened": _result_items(payload.get("opened")),
        }
        cmd["state"] = "done"
        cmd["done_at"] = moment
        cmd["result"] = result
        closed_ids = {item for item in result["closed"] if isinstance(item, int)}
        rows = {row.get("tabId"): row for row in cmd.get("rows") or []}
        for tid in closed_ids:
            row = rows.get(tid) or {}
            if row.get("url"):
                data["recent_closed"].append({
                    "tabId": tid, "url": row.get("url"), "title": row.get("title") or "",
                    "windowId": row.get("windowId") or 0, "closed_at": moment,
                    "command_id": cmd_id, "session_id": cmd.get("session_id") or "",
                })
        data["recent_closed"] = data["recent_closed"][-MAX_RECENT_CLOSED:]
        data["queue"] = [item for item in data["queue"] if item.get("id") != cmd_id]
        _append_history(data, cmd)
        _update_sessions(data, cmd)
        save(path, data)
        return True


def state(path, command_id=None):
    with _LOCK:
        data = _expire(load(path), time.time())
        save(path, data)
        items = data["queue"] + data["history"]
        if command_id is not None:
            cid = _int(command_id, minimum=1)
            cmd = next((item for item in items if item.get("id") == cid), None)
            return {"ok": True, "command": _command_view(cmd),
                    "hint": "没有这条指令" if cmd is None else ""}
        cmd = items[-1] if items else None
        return {"ok": True, "command": _command_view(cmd),
                "pending": sum(1 for item in data["queue"] if item.get("state") == "pending")}


def history(path, limit=20):
    try:
        limit = max(1, min(MAX_HISTORY, int(limit)))
    except (TypeError, ValueError):
        limit = 20
    data = load(path)
    return {"ok": True, "items": [_command_view(item) for item in data["history"][-limit:][::-1]]}


def recent_closed(path, limit=20):
    try:
        limit = max(1, min(MAX_RECENT_CLOSED, int(limit)))
    except (TypeError, ValueError):
        limit = 20
    data = load(path)
    return data["recent_closed"][-limit:][::-1]


def enqueue_reopen(path, tab_ids=None, latest=False, idempotency_key=""):
    data = load(path)
    wanted = {str(x) for x in tab_ids or [] if str(x).isdigit()}
    items = data["recent_closed"]
    if wanted:
        items = [item for item in items if str(item.get("tabId")) in wanted]
    elif latest:
        items = items[-1:]
    else:
        items = items[-20:]
    rows = [{"tabId": _int(item.get("tabId"), minimum=1), "kind": "model",
             "url": item.get("url") or "", "title": item.get("title") or "",
             "windowId": item.get("windowId") or 0} for item in items]
    rows = [row for row in rows if row["tabId"] is not None]
    if not rows:
        return None, False
    return enqueue(path, rows, label="重新打开已关闭页面", idempotency_key=idempotency_key, kind="reopen")


def create_session(path, rows, label="", force=False, require_downloaded=True, chunk=500, safety=None):
    rows = _clean_rows(rows)
    if not rows:
        raise ValueError("没有可清理的标签页")
    chunk = max(1, min(500, int(chunk or 500)))
    with _LOCK:
        data = _expire(load(path), time.time())
        data["session_seq"] = int(data.get("session_seq") or 0) + 1
        sid = "s%d" % data["session_seq"]
        session = {"id": sid, "created_at": time.time(), "label": _text(label, 120),
                   "total": len(rows), "done": 0, "state": "running", "command_ids": [], "results": []}
        data["sessions"].append(session)
        data["sessions"] = data["sessions"][-MAX_SESSIONS:]
        save(path, data)
    commands = []
    for start in range(0, len(rows), chunk):
        part = rows[start:start + chunk]
        cmd, _created = enqueue(path, part, label=label, session_id=sid, force=force,
                                require_downloaded=require_downloaded, safety=safety)
        commands.append(cmd)
        with _LOCK:
            data = load(path)
            for item in data["sessions"]:
                if item.get("id") == sid and cmd["id"] not in item["command_ids"]:
                    item["command_ids"].append(cmd["id"])
            save(path, data)
    return session, commands


def session_state(path, session_id):
    data = _expire(load(path), time.time())
    save(path, data)
    session = next((item for item in data["sessions"] if item.get("id") == str(session_id)), None)
    if not session:
        return None
    results = []
    for cid in session.get("command_ids") or []:
        cmd = next((x for x in data["history"] if x.get("id") == cid), None)
        if not cmd:
            cmd = next((x for x in data["queue"] if x.get("id") == cid), None)
        if cmd:
            results.append(_command_view(cmd))
    out = dict(session)
    out["results"] = results
    counts = _session_counts(results)
    out.update(counts)
    out["done"] = min(int(out.get("total") or 0), counts["closed"] + counts["skipped"] + counts["failed"])
    terminal = len(results) == len(out.get("command_ids") or []) and all(
        item.get("state") in ("done", "expired") for item in results)
    out["state"] = "done" if terminal or (out.get("total") and out["done"] >= out["total"]) else "running"
    return out


def list_sessions(path, limit=20):
    data = load(path)
    try:
        limit = max(1, min(MAX_SESSIONS, int(limit or 20)))
    except (TypeError, ValueError):
        limit = 20
    return {"ok": True, "items": data["sessions"][-limit:][::-1]}
