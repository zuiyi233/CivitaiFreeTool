# -*- coding: utf-8 -*-
"""扩展诊断日志环：接收扩展上报，脱敏后限长保存，供支持包读取。

不存网页正文、Cookie、请求头、URL 查询串或密钥。日志只用于定位扩展/桥故障。
"""
import json
import os
import re
import time

FILE = "extension_logs.json"
MAX_ENTRIES = 500
MAX_MSG = 1200
MAX_ERR = 3000

_SECRET_RE = re.compile(
    r"(?i)(authorization|cookie|set-cookie|x-api-key|api[_-]?key|token|secret|password)"
    r"\s*[:=]\s*[^\s,;]+")
_URL_QUERY_RE = re.compile(r"(https?://[^\s?#]+)\?[^\s#]*")
_USER_RE = re.compile(r"(?i)([A-Z]:\\Users\\)[^\\\s]+")
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")


def _clean(value, limit):
    text = str(value or "").replace("\x00", "")
    text = _URL_QUERY_RE.sub(r"\1?…", text)
    text = _SECRET_RE.sub(r"\1=***", text)
    text = _BEARER_RE.sub("Bearer ***", text)
    text = _USER_RE.sub(r"\1<user>", text)
    return text[:limit]


def _entry(raw):
    if not isinstance(raw, dict):
        return None
    msg = _clean(raw.get("msg"), MAX_MSG)
    if not msg:
        return None
    level = str(raw.get("lvl") or "info").lower()
    if level not in ("info", "warn", "error", "debug"):
        level = "info"
    return {
        "t": _clean(raw.get("t"), 40) or time.strftime("%Y-%m-%d %H:%M:%S"),
        "lvl": level,
        "mod": _clean(raw.get("mod"), 80),
        "msg": msg,
        "err": _clean(raw.get("err"), MAX_ERR),
        "source": _clean(raw.get("source"), 40),
        "received_at": int(time.time()),
    }


def append(app_dir, entries, source="extension"):
    path = os.path.join(str(app_dir or ""), FILE)
    cleaned = []
    for raw in entries if isinstance(entries, list) else []:
        item = _entry(dict(raw, source=source) if isinstance(raw, dict) else raw)
        if item:
            cleaned.append(item)
    if not cleaned:
        return {"ok": True, "added": 0}
    data = load_raw(path)
    existing = {(row.get("t"), row.get("lvl"), row.get("mod"), row.get("msg"), row.get("err"))
                for row in data.get("entries") or []}
    unique = []
    for row in cleaned:
        key = (row.get("t"), row.get("lvl"), row.get("mod"), row.get("msg"), row.get("err"))
        if key in existing:
            continue
        existing.add(key)
        unique.append(row)
    cleaned = unique
    # 扩展按“最新在前”上报；存储按时间正序追加，read() 取末尾才是最新。
    rows = (data.get("entries") or []) + list(reversed(cleaned))
    data = {"version": 1, "updated_at": int(time.time()),
            "entries": rows[-MAX_ENTRIES:]}
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return {"ok": True, "added": len(cleaned), "total": len(data["entries"])}


def load_raw(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {"version": 1, "updated_at": 0, "entries": []}
    if not isinstance(data, dict):
        return {"version": 1, "updated_at": 0, "entries": []}
    rows = [item for item in (data.get("entries") or [])[-MAX_ENTRIES:]
            if isinstance(item, dict)]
    return {"version": 1, "updated_at": int(data.get("updated_at") or 0),
            "entries": rows}


def read(app_dir, limit=200):
    limit = max(1, min(MAX_ENTRIES, int(limit or 200)))
    data = load_raw(os.path.join(str(app_dir or ""), FILE))
    rows = data["entries"][-limit:]
    return {"ok": True, "entries": rows, "total": len(data["entries"]),
            "updated_at": data["updated_at"]}


def clear(app_dir):
    path = os.path.join(str(app_dir or ""), FILE)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    return {"ok": True}
