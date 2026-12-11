# -*- coding: utf-8 -*-
"""插件本地状态（cft-image-picker）：设置 + 最近错误环。

与 cft-lora-picker/state.py 同一套原子写与容错口径，按键收窄到图片选择器需要的几项；
两个插件各自落自己的目录，互不读取对方状态。
"""

import json
import os
import threading
import time
from collections import deque

_LOCK = threading.RLock()
_DIR = None
_ERRORS = deque(maxlen=80)

CONFIG_DEFAULTS = {
    "output_page_size": 60,   # output 源每页张数
    "compare": 4,             # 对比视图最多几张（2 / 4）
    "collect_collection": "", # 收藏到参考图库时的默认集合（空 = 桌面端默认）
}


def data_dir():
    global _DIR
    with _LOCK:
        if _DIR:
            return _DIR
        base = ""
        try:
            import folder_paths
            base = folder_paths.get_user_directory()
        except Exception:
            base = ""
        if not base:
            base = os.path.join(os.path.dirname(__file__), "data")
        path = os.path.join(base, "cft-image-picker")
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            path = os.path.join(os.path.dirname(__file__), "data")
            os.makedirs(path, exist_ok=True)
        _DIR = path
        return _DIR


def path_for(name):
    return os.path.join(data_dir(), name)


def _read(name, default):
    try:
        with open(path_for(name), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write(name, data):
    target = path_for(name)
    tmp = "%s.%d.tmp" % (target, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, target)


def load(name, default=None):
    with _LOCK:
        return _read(name, default)


def save(name, data):
    with _LOCK:
        _write(name, data)
    return data


def config():
    stored = load("config.json", {}) or {}
    out = dict(CONFIG_DEFAULTS)
    if isinstance(stored, dict):
        for key in CONFIG_DEFAULTS:
            if key in stored:
                out[key] = stored[key]
    try:
        out["output_page_size"] = max(12, min(500, int(out.get("output_page_size") or 60)))
    except (TypeError, ValueError):
        out["output_page_size"] = CONFIG_DEFAULTS["output_page_size"]
    out["compare"] = 2 if int(out.get("compare") or 4) == 2 else 4
    out["collect_collection"] = str(out.get("collect_collection") or "")[:120]
    return out


def update_config(patch):
    if not isinstance(patch, dict):
        return config()
    with _LOCK:
        stored = _read("config.json", {})
        stored = stored if isinstance(stored, dict) else {}
        for key in CONFIG_DEFAULTS:
            if key in patch:
                stored[key] = patch[key]
        _write("config.json", stored)
    return config()


def record_error(source, message):
    _ERRORS.appendleft({
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": str(source or "")[:40],
        "msg": str(message or "")[:400],
    })


def recent_errors(limit=20):
    return list(_ERRORS)[:max(1, min(80, int(limit or 20)))]
