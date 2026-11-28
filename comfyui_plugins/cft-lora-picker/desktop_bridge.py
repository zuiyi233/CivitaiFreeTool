# -*- coding: utf-8 -*-
"""桌面端（CivitaiFreeTool，127.0.0.1:47531）增强通道。

桌面端开着时多拿到三样东西：模型收藏（model_favorites）、更新标记
（get_scan_rows 的 update 字段）、远程抓图要走的代理配置。
桌面端没开 / 超时 / 返回格式不对，一律回 {"ok": False} 让前端静默降级——
插件的主体功能只依赖本地侧车，不依赖这里。

桌面端 RPC 无鉴权（安全模型 = 只绑回环 + Origin 白名单），服务端发起的
请求没有 Origin 头，天然在其白名单内。
"""

import json
import urllib.request

_BASE = "http://127.0.0.1:47531"
_TTL = 60.0
_cache = {"at": 0.0, "data": None}


def _rpc(method, timeout=2.0):
    req = urllib.request.Request(
        _BASE + "/api/rpc",
        data=json.dumps({"method": method, "args": []}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    # 桌面端 _rpc 的包形状：成功 {"result": ...} / 失败 {"error": ...}（无 ok 键）
    if not isinstance(body, dict) or "result" not in body:
        raise ValueError("rpc %s -> %s" % (method, str(body)[:120]))
    return body.get("result")


def _norm(p):
    return p.replace("/", "\\").lower()


def get_enrichment(force=False):
    """收藏/更新/代理。返回 {"ok": bool, "favorites": [normcase abs], "updates": {...}, "proxy": str}。"""
    import time
    now = time.monotonic()
    if not force and _cache["data"] is not None and now - _cache["at"] < _TTL:
        return _cache["data"]
    data = {"ok": False, "favorites": [], "updates": {}, "proxy": ""}
    try:
        cfg = _rpc("get_config")
        if isinstance(cfg, str):
            cfg = json.loads(cfg)
        favs = cfg.get("model_favorites") if isinstance(cfg, dict) else None
        if isinstance(favs, list):
            data["favorites"] = [_norm(p) for p in favs if isinstance(p, str)]
        if isinstance(cfg, dict) and cfg.get("proxy_enabled") and cfg.get("proxy_address"):
            data["proxy"] = str(cfg["proxy_address"])
        rows = _rpc("get_scan_rows")
        if isinstance(rows, str):
            rows = json.loads(rows)
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict) and r.get("path") and r.get("update"):
                    data["updates"][_norm(r["path"])] = True
        data["ok"] = True
    except Exception:
        data["ok"] = False
    _cache["at"] = now
    _cache["data"] = data
    return data


def reveal_dir(path):
    """让桌面端在资源管理器里打开 LoRA 所在的窝目录。"""
    req = urllib.request.Request(
        _BASE + "/api/reveal",
        data=json.dumps({"path": path}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        return isinstance(body, dict) and body.get("ok") is True
    except Exception:
        return False
