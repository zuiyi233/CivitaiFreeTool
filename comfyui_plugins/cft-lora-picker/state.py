# -*- coding: utf-8 -*-
"""插件本地状态：设置 / 快照 / 预设 / 下载队列 / 错误环。

落点：`<ComfyUI 用户目录>/cft-lora-picker/`，取不到用户目录时退回插件自己的 `data/`。
写入一律「临时文件 + os.replace」，进程内用一把 RLock 串行化；读坏了回默认值并留痕，
绝不让状态文件拖垮节点加载或请求处理。
"""

import json
import os
import tempfile
import threading
import time
from collections import deque

_LOCK = threading.RLock()
_DIR = None
_ERRORS = deque(maxlen=80)

# 设置项白名单与默认值：前端只提交这些键，值域在这里收口。
CONFIG_DEFAULTS = {
    "preflight": "warn",        # off | warn | strict
    "preflight_types": [],      # 额外纳入体检的 folder_paths 类型（如自定义包目录）
    "queue_auto_recheck": True, # 队列全部完成后提示前端重检
    "snapshots_max": 20,        # 保留的工作流快照个数
    "thumb_cache_mb": 256,      # 缩略图磁盘缓存上限
}
PREFLIGHT_MODES = ("off", "warn", "strict")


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
        path = os.path.join(base, "cft-lora-picker")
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
            data = json.load(fh)
    except (OSError, ValueError):
        return default
    return data


def _write(name, data):
    target = path_for(name)
    tmp = "%s.%d.%d.tmp" % (target, os.getpid(), int(time.time() * 1000) % 100000)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, target)


def load(name, default=None):
    with _LOCK:
        data = _read(name, default)
    return data


def save(name, data):
    with _LOCK:
        _write(name, data)
    return data


def config():
    """当前设置（缺键补默认、非法值回默认）。"""
    stored = load("config.json", {}) or {}
    out = dict(CONFIG_DEFAULTS)
    if isinstance(stored, dict):
        for key in CONFIG_DEFAULTS:
            if key in stored:
                out[key] = stored[key]
    if out.get("preflight") not in PREFLIGHT_MODES:
        out["preflight"] = CONFIG_DEFAULTS["preflight"]
    try:
        out["snapshots_max"] = max(1, min(100, int(out.get("snapshots_max") or 20)))
    except (TypeError, ValueError):
        out["snapshots_max"] = CONFIG_DEFAULTS["snapshots_max"]
    try:
        out["thumb_cache_mb"] = max(16, min(4096, int(out.get("thumb_cache_mb") or 256)))
    except (TypeError, ValueError):
        out["thumb_cache_mb"] = CONFIG_DEFAULTS["thumb_cache_mb"]
    if not isinstance(out.get("preflight_types"), list):
        out["preflight_types"] = []
    out["preflight_types"] = [str(x)[:60] for x in out["preflight_types"] if str(x or "").strip()][:20]
    out["queue_auto_recheck"] = bool(out.get("queue_auto_recheck", True))
    return out


def update_config(patch):
    """合并设置补丁；只接受白名单键，未知键原样忽略。"""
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
    """诊断环：最近 80 条错误（脱敏由调用方负责，这里只存来源与摘要）。"""
    _ERRORS.appendleft({
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": str(source or "")[:40],
        "msg": str(message or "")[:400],
    })


def recent_errors(limit=20):
    return list(_ERRORS)[:max(1, min(80, int(limit or 20)))]


def stats():
    """状态目录的体积/文件数（诊断面板用）。"""
    root = data_dir()
    files = bytes_total = 0
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            try:
                bytes_total += os.path.getsize(os.path.join(dirpath, name))
                files += 1
            except OSError:
                continue
    return {"dir": root, "files": files, "bytes": bytes_total}
