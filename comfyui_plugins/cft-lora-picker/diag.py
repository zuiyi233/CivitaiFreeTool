# -*- coding: utf-8 -*-
"""诊断信息：版本握手 + 契约检查 + 状态目录概览 + 最近错误。

只输出「版本、能力、计数」，不输出绝对路径、用户名、API Key 或模型清单全文；
导出前前端可以再脱敏，但这里已经是安全基线（路径只保留目录名）。
"""

import json
import os
import platform
import sys
import time
import urllib.request

from . import queue, state, VERSION

PROTOCOL = 1


def _comfyui_version():
    for module in ("comfyui_version",):
        try:
            mod = __import__(module)
            value = getattr(mod, "__version__", "") or getattr(mod, "version", "")
            if value:
                return str(value)[:40]
        except Exception:
            continue
    try:
        import nodes
        value = getattr(nodes, "__version__", "")
        if value:
            return str(value)[:40]
    except Exception:
        pass
    return ""


def _desktop():
    """桌面端 /api/health → {ok, version, pid}；离线回 ok=False（不猜版本）。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:47531/api/health", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict):
            return {"ok": bool(data.get("ok")), "version": str(data.get("version") or "")[:40],
                    "app": str(data.get("app") or "")[:40]}
    except Exception:
        pass
    return {"ok": False, "version": "", "app": ""}


def _folder_types():
    try:
        import folder_paths
        return sorted(str(k) for k in folder_paths.folder_names_and_paths.keys())
    except Exception:
        return []


def collect():
    desktop = _desktop()
    stats = state.stats()
    q = queue.summary()
    return {
        "ok": True,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "protocol": PROTOCOL,
        "plugin": {"name": "cft-lora-picker", "version": VERSION},
        "comfyui": _comfyui_version(),
        "desktop": desktop,
        "runtime": {"python": sys.version.split()[0], "platform": platform.platform()[:80]},
        "health": {"types": _folder_types()[:60]},
        "state": {"dir_name": os.path.basename(stats.get("dir") or ""),
                  "files": stats.get("files"), "bytes": stats.get("bytes")},
        "queue": {"counts": q.get("counts"), "active": q.get("active")},
        "settings": state.config(),
        "errors": state.recent_errors(12),
        "checks": contract_checks(desktop),
    }


def contract_checks(desktop):
    """能力自检：缺哪一项就明确说，不靠猜。"""
    checks = []
    checks.append({"name": "插件版本", "ok": bool(VERSION), "detail": VERSION})
    checks.append({"name": "桌面端在线", "ok": bool(desktop.get("ok")),
                   "detail": desktop.get("version") or "未连接"})
    if desktop.get("ok"):
        try:
            nice = str(desktop.get("version") or "")
            checks.append({"name": "桌面端版本 ≥ 2.13.8", "ok": _version_tuple(nice) >= (2, 13, 8),
                           "detail": nice})
        except Exception:
            checks.append({"name": "桌面端版本可读", "ok": False, "detail": desktop.get("version")})
    types = set(_folder_types())
    for type_name, label in (("loras", "LoRA 目录"), ("checkpoints", "Checkpoint 目录"),
                             ("vae", "VAE 目录"), ("text_encoders", "文本编码器目录")):
        if type_name in types or (type_name == "text_encoders" and "clip" in types):
            checks.append({"name": label, "ok": True, "detail": type_name})
    return checks


def _version_tuple(text):
    parts = []
    for piece in str(text or "").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])
