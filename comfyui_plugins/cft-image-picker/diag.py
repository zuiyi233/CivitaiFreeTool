# -*- coding: utf-8 -*-
"""诊断信息（cft-image-picker）：版本握手 + 契约检查 + 最近错误。

与 cft-lora-picker/diag.py 同一口径；这里只报图片选择器相关的能力
（参考图库 / 媒体库 / input / output / 收藏入库），不输出绝对路径与凭据。
"""

import json
import platform
import sys
import time
import urllib.request

from . import VERSION, state

PROTOCOL = 1


def _comfyui_version():
    try:
        import comfyui_version
        value = getattr(comfyui_version, "__version__", "") or ""
        if value:
            return str(value)[:40]
    except Exception:
        pass
    return ""


def _desktop():
    try:
        with urllib.request.urlopen("http://127.0.0.1:47531/api/health", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict):
            return {"ok": bool(data.get("ok")), "version": str(data.get("version") or "")[:40]}
    except Exception:
        pass
    return {"ok": False, "version": ""}


def collect():
    desktop = _desktop()
    return {
        "ok": True,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "protocol": PROTOCOL,
        "plugin": {"name": "cft-image-picker", "version": VERSION},
        "comfyui": _comfyui_version(),
        "desktop": desktop,
        "runtime": {"python": sys.version.split()[0], "platform": platform.platform()[:80]},
        "settings": state.config(),
        "errors": state.recent_errors(12),
        "checks": [
            {"name": "插件版本", "ok": bool(VERSION), "detail": VERSION},
            {"name": "桌面端在线", "ok": bool(desktop.get("ok")),
             "detail": desktop.get("version") or "未连接（参考图库不可用，input/output 仍可选）"},
        ],
    }
