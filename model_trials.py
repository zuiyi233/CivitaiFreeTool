# -*- coding: utf-8 -*-
"""模型试跑标记（model_trial_marks.json）：待测 / 已测 的共享持久状态。

桌面资源库页面与浏览器扩展共用同一份数据：路径键沿用前端 normalizedModelPath
（反斜杠转斜杠 + 小写），值为标记为已测的毫秒时间戳。没有记录表示尚未标记已测；
是否显示「待测」由本地下载时间决定（PENDING_WINDOW_SECONDS 内）。
"""
import json
import os
import threading
import time

import config

NAME = "model_trial_marks.json"
MAX_MARKS = 4000
PENDING_WINDOW_SECONDS = 14 * 86400
_KEY_MAX = 1024

_LOCK = threading.RLock()
_cache = None
_cache_path = ""


def path():
    return os.path.join(config.APP_DIR, NAME)


def normalize_path(value):
    return str(value or "").replace("\\", "/").lower().strip()[:_KEY_MAX]


def _load_locked():
    global _cache, _cache_path
    p = path()
    if _cache is not None and _cache_path == p:
        return _cache
    data = {}
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        src = raw.get("marks") if isinstance(raw, dict) and isinstance(raw.get("marks"), dict) else raw
        if isinstance(src, dict):
            for k, v in src.items():
                key = normalize_path(k)
                try:
                    stamp = int(float(v or 0))
                except (TypeError, ValueError):
                    continue
                if key and stamp > 0:
                    data[key] = stamp
            if len(data) > MAX_MARKS:
                kept = sorted(data.items(), key=lambda kv: kv[1], reverse=True)[:MAX_MARKS]
                data = dict(kept)
    except (OSError, ValueError):
        data = {}
    _cache, _cache_path = data, p
    return _cache


def _save_locked():
    p = path()
    tmp = p + ".tmp"
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "marks": _cache}, f, ensure_ascii=False)
    os.replace(tmp, p)


def all_marks():
    with _LOCK:
        return dict(_load_locked())


def lookup(value):
    key = normalize_path(value)
    if not key:
        return 0
    with _LOCK:
        return int(_load_locked().get(key) or 0)


def set_mark(value, done=True, at=None):
    """标记/取消已测；返回 {path, done, marked_at}。"""
    key = normalize_path(value)
    if not key:
        return {"ok": False, "msg": "路径无效"}
    with _LOCK:
        store = _load_locked()
        prev = store.get(key)
        if done:
            stamp = int(float(at if at is not None else time.time() * 1000))
            store[key] = stamp
            if len(store) > MAX_MARKS:
                for old in sorted(store, key=lambda k: store[k])[:-MAX_MARKS]:
                    store.pop(old, None)
        else:
            stamp = 0
            store.pop(key, None)
        try:
            _save_locked()
        except OSError as exc:
            # 落盘失败时回滚内存状态，避免“界面看似已标记、重启后丢失”
            if prev is None:
                store.pop(key, None)
            else:
                store[key] = prev
            return {"ok": False, "msg": "保存试跑标记失败: %s" % str(exc)[:120]}
    return {"ok": True, "path": key, "done": bool(done), "marked_at": int(stamp // 1000) if stamp else 0}


def import_marks(marks):
    """合并导入旧版 localStorage 标记；同键保留更新时间戳，拒绝非法形状。"""
    if not isinstance(marks, dict):
        return {"ok": False, "msg": "marks 必须是对象"}
    merged = 0
    with _LOCK:
        store = _load_locked()
        for raw_key, raw_val in list(marks.items())[:MAX_MARKS]:
            key = normalize_path(raw_key)
            try:
                stamp = int(float(raw_val or 0))
            except (TypeError, ValueError):
                continue
            if not key or stamp <= 0:
                continue
            prev = int(store.get(key) or 0)
            if stamp > prev:
                store[key] = stamp
            merged += 1
        if len(store) > MAX_MARKS:
            for old in sorted(store, key=lambda k: store[k])[:-MAX_MARKS]:
                store.pop(old, None)
        try:
            _save_locked()
        except OSError as exc:
            return {"ok": False, "msg": "保存试跑标记失败: %s" % str(exc)[:120]}
    return {"ok": True, "imported": merged, "marks": all_marks()}


def trial_view(trial_path, downloaded_at=0, exists=True, downloaded_state=True, now=None):
    """给 /api/model/status 的 trial 子对象：已测 / 14 天内未测（待测）。"""
    key = normalize_path(trial_path)
    if not key:
        return None
    marked_ms = lookup(key)
    try:
        dl = float(downloaded_at or 0)
    except (TypeError, ValueError):
        dl = 0.0
    if dl > 1e12:
        dl /= 1000.0
    cur = float(now if now is not None else time.time())
    recent = bool(dl > 0 and (cur - dl) <= PENDING_WINDOW_SECONDS and cur - dl >= -86400)
    done = bool(marked_ms)
    pending = bool(downloaded_state and exists and not done and recent)
    return {"done": done, "marked_at": int(marked_ms // 1000) if marked_ms else 0,
            "pending": pending, "recent": recent}


def reset_cache():
    """测试/APP_DIR 切换后丢弃内存缓存。"""
    global _cache, _cache_path
    with _LOCK:
        _cache = None
        _cache_path = ""