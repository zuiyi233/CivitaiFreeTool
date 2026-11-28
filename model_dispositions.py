# -*- coding: utf-8 -*-
"""模型处置标记（model_dispositions.json）：付费闸拦下的版本留痕。

为什么独立成状态文件而不进下载历史：付费跳过不产生任务，任务表/历史里都没有它；而用户需要
「下次看到别再点进去」的长期记忆——重启不丢、与任务表解耦。消费方是 /api/model/status
（扩展「¥ 永久买断 / EA 未解锁」标识的数据源），契约见 docs/extension-model-status.md。

键设计：v:<version_id> 精确键 + m:<model_id> 模型键。永久买断是模型级约束（C 站按模型购买），
所以 paid_permanent 双写两个键；early_access 是版本级的，只写 v: 键。查询先 v: 后 m:。
"""
import json
import os
import threading
import time

import config

NAME = "model_dispositions.json"
MAX_ENTRIES = 500
KINDS = ("paid_permanent", "early_access", "unavailable")
_ID_MAX = 16
_TEXT_MAX = 300

_LOCK = threading.Lock()
_cache = None  # {"v:<vid>"|"m:<mid>": rec}


def path():
    return os.path.join(config.APP_DIR, NAME)


def _load():
    global _cache
    if _cache is None:
        try:
            with open(path(), encoding="utf-8") as f:
                data = json.load(f)
            _cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save_locked():
    tmp = path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False)
    os.replace(tmp, path())


def key_of(version_id, model_id):
    vid = str(version_id or "").strip()
    if vid.isdigit():
        return "v:" + vid[:_ID_MAX]
    mid = str(model_id or "").strip()
    if mid.isdigit():
        return "m:" + mid[:_ID_MAX]
    return ""


def _clean(value, limit=_TEXT_MAX):
    return str(value if value is not None else "").replace("\x00", "").strip()[:limit]


def record(version_id, model_id, name="", kind="", deadline=0, url="", at=None):
    """upsert 一条处置标记；kind 不在 KINDS 或无有效键时返回 None（调用方无需预检）。"""
    kind = kind if kind in KINDS else ""
    key = key_of(version_id, model_id)
    if not key or not kind:
        return None
    rec = {
        "version_id": _clean(version_id, _ID_MAX), "model_id": _clean(model_id, _ID_MAX),
        "name": _clean(name), "kind": kind,
        "deadline": int(deadline or 0), "url": _clean(url),
        "at": float(at if at is not None else time.time()),
    }
    with _LOCK:
        store = _load()
        store[key] = rec
        if len(store) > MAX_ENTRIES:
            for old in sorted(store, key=lambda x: store[x].get("at") or 0)[:-MAX_ENTRIES]:
                store.pop(old, None)
        _save_locked()
    return dict(rec)


def lookup(version_id, model_id):
    """先精确版本键后模型键；命中返回副本，未命中 None。"""
    with _LOCK:
        store = _load()
        for key in (key_of(version_id, ""), key_of("", model_id)):
            if key and key in store:
                return dict(store[key])
    return None


def all_records():
    with _LOCK:
        return {k: dict(v) for k, v in _load().items()}


def counts_by_kind():
    with _LOCK:
        store = _load()
    out = {}
    for rec in store.values():
        kind = str(rec.get("kind") or "")
        out[kind] = out.get(kind, 0) + 1
    return out


def reset_cache():
    """测试/APP_DIR 切换后丢弃内存缓存，下次读写按新目录重载。"""
    global _cache
    with _LOCK:
        _cache = None
