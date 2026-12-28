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
import os
import time
import urllib.error
import urllib.parse
import urllib.request

_BASE = "http://127.0.0.1:47531"
_TTL = 60.0
_cache = {"at": 0.0, "data": None}


def _rpc(method, args=None, timeout=2.0):
    req = urllib.request.Request(
        _BASE + "/api/rpc",
        data=json.dumps({"method": method, "args": list(args or [])}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        raise ValueError("rpc %s -> HTTP %s %s" % (method, exc.code, detail[:200]))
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


def search_candidates(query, limit=8, nsfw=False, types="", cursor="", sort=""):
    """按名字搜 C 站候选（只读，不入队）。返回 (ok, payload|原因)。

    走桌面端 `search_model_candidates`：同一套搜索词清洗与字段裁剪，
    插件不自己拼 Civitai 请求，也就不会长出第二套限流/代理口径。
    `cursor` 非空时取下一页；旧桌面端没有这个形参，此时退回第一页而不是报错。"""
    base = [str(query or ""), int(limit or 8), bool(nsfw), str(types or "")]
    args = list(base)
    if str(cursor or "").strip() or str(sort or "").strip():
        args = base + ["", str(cursor or "").strip()[:40], str(sort or "").strip()[:32]]
    raw = None
    # 逐级退让：新桌面端 7 参 → 只有 cursor 的 6 参 → 旧桌面端 4 参。
    # 只有「形参不匹配」才降档（老 EXE），C 站报错之类的真实失败原样抛出，不重复请求。
    for attempt in (args, base + ["", str(cursor or "").strip()[:40]], base):
        try:
            raw = _rpc("search_model_candidates", attempt, 25.0)
            break
        except Exception as exc:
            raw = None
            text = str(exc)
            if "positional" not in text and "takes" not in text and "参数" not in text:
                break
    if raw is None:
        return False, "桌面端未运行或搜索不可用（127.0.0.1:47531）"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False, "搜索返回格式异常"
    if not isinstance(raw, dict):
        return False, "搜索返回格式异常"
    return True, raw


def task_status(task_ids):
    """按 task_id 取下载任务进度（只读）。返回 (ok, {"ok": True, "tasks": [...]})。"""
    ids = {str(x) for x in (task_ids or []) if str(x or "").strip()}
    if not ids:
        return True, {"ok": True, "tasks": []}
    try:
        raw = _rpc("get_tasks", [], 8.0)
    except Exception:
        return False, "桌面端未运行或下载队列不可用（127.0.0.1:47531）"
    rows = raw if isinstance(raw, list) else (raw.get("tasks") if isinstance(raw, dict) else None)
    if not isinstance(rows, list):
        return False, "下载队列返回格式异常"
    keys = ("task_id", "filename", "status", "progress", "speed", "eta_s", "error",
            "dest_dir", "routed_dir", "model_id", "version_id")
    tasks = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("task_id") or row.get("id") or "") not in ids:
            continue
        item = {k: row.get(k) for k in keys}
        item["task_id"] = str(item.get("task_id") or row.get("id") or "")
        tasks.append(item)
    return True, {"ok": True, "tasks": tasks}


def resolve_local(refs):
    """名字/版本号 → 本地是否已有（桌面端模型索引，只读）。返回 (ok, payload)。"""
    if not isinstance(refs, list) or not refs:
        return True, {"ok": True, "items": []}
    try:
        raw = _rpc("resolve_model_dependencies", [refs[:50]], 20.0)
    except Exception:
        return False, "桌面端未运行或本地模型索引不可用（127.0.0.1:47531）"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False, "本地索引返回格式异常"
    if not isinstance(raw, dict):
        return False, "本地索引返回格式异常"
    return True, raw


def download_dependencies(items):
    """把用户明确选中的 {model_id, version_id, file_ids} 交给桌面端下载队列。

    只透传选择结果；分流、防重复、版本校验仍由桌面端 `download_model_dependencies` 负责。"""
    if not isinstance(items, list) or not items:
        return False, "items 不能为空"
    try:
        raw = _rpc("download_model_dependencies", [items], 90.0)
    except Exception:
        return False, "桌面端未运行或下载接口不可用（127.0.0.1:47531）"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False, "下载返回格式异常"
    if not isinstance(raw, dict):
        return False, "下载返回格式异常"
    return True, raw


def reference_items(q="", page_size=60, timeout=5.0):
    """桌面端 reference_items（参考图库筛选+分页，位置参对齐 webui.Api.reference_items）。

    离线 / 超时 / 形状不对回 None（调用方按桌面端离线降级）。"""
    try:
        raw = _rpc("reference_items", ["all", str(q), "", "", "", "show", "saved", 1,
                                       int(page_size)], timeout)
        if isinstance(raw, dict) and raw.get("ok") is True:
            return raw
    except Exception:
        pass
    return None


def reference_thumbnail(image_id, w=440):
    """GET /api/reference/thumbnail?imageId=&w= → JPEG 字节；离线 / 图缺失回 None。"""
    try:
        url = "%s/api/reference/thumbnail?%s" % (
            _BASE, urllib.parse.urlencode({"imageId": int(image_id), "w": int(w)}))
        with urllib.request.urlopen(url, timeout=8.0) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            if not ctype.startswith("image/"):
                return None
            return resp.read()
    except Exception:
        return None


def import_testrun(run_id="", output_dir="", timeout=120.0):
    """让桌面端把试跑结果纳入资源库（资源库页可见）。

    优先走桌面端 `lib_import_testrun`（新版本：增量扫描 + 试跑标签）；旧桌面端没有该 RPC 时
    退回 get_config / save_config / lib_scan：把 <output>/cft_test 加进 media_roots 并触发扫描。
    返回 (ok, payload|msg)。"""
    rid = str(run_id or "").strip()
    try:
        raw = _rpc("lib_import_testrun", [rid], timeout)
        if isinstance(raw, str):
            raw = json.loads(raw)
        if isinstance(raw, dict):
            return True, raw
    except Exception as exc:
        text = str(exc)
        old_desktop = any(token in text for token in (
            "方法不存在", "not found", "positional", "takes", "参数", "attribute"))
        if not old_desktop:
            return False, "桌面端入库失败：%s" % text[:160]
    out = str(output_dir or "").strip()
    if not out:
        return False, "桌面端版本过旧且未提供输出目录，无法入库"
    cft = os.path.join(out, "cft_test")
    if not os.path.isdir(cft):
        return False, "还没有试跑结果（%s 不存在）" % cft
    try:
        cfg = _rpc("get_config")
        if isinstance(cfg, str):
            cfg = json.loads(cfg)
        if not isinstance(cfg, dict):
            return False, "桌面端配置返回格式异常"
        roots = cfg.get("media_roots") or []
        if isinstance(roots, str):
            roots = [roots]
        norm = lambda value: os.path.normcase(os.path.abspath(str(value)))
        keys = {norm(r) for r in roots if str(r or "").strip()}
        added = ""
        if norm(out) not in keys and norm(cft) not in keys:
            roots = list(roots) + [cft]
            _rpc("save_config", [{"media_roots": roots}], 15.0)
            added = cft
        _rpc("lib_scan", [], 15.0)
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            st = _rpc("lib_scan_state", [], 8.0)
            if isinstance(st, str):
                st = json.loads(st)
            if isinstance(st, dict) and not st.get("running"):
                msg = "已触发资源库扫描" + ("（已把 %s 加入扫描目录）" % added if added else "")
                return True, {"ok": True, "msg": msg, "added_root": added, "scan": st}
            time.sleep(0.5)
        return True, {"ok": True, "msg": "已触发资源库扫描（仍在进行，稍后自动完成）",
                      "added_root": added}
    except Exception as exc:
        return False, "桌面端未运行或入库失败：%s" % str(exc)[:160]


def translate(texts, timeout=60.0):
    """把文本成批交给桌面端翻译（显示用，不写盘、不改工作流）。

    返回 (ok, items|msg)；桌面端离线/翻译服务不可用时 ok=False，由前端给明确提示，
    绝不用原文冒充译文。"""
    try:
        raw = _rpc("translate_texts", [[str(t) for t in (texts or [])]], timeout)
    except Exception:
        return False, "桌面端未运行或翻译服务不可用"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False, "翻译返回格式异常"
    if not isinstance(raw, dict):
        return False, "翻译服务不可用（检查桌面端设置 → 翻译）"
    items = raw.get("items")
    expected = len(texts or [])
    if not isinstance(items, list) or len(items) != expected or any(not isinstance(x, str) for x in items):
        return False, "翻译返回格式异常"
    if raw.get("ok") is not True:
        # 部分失败：桌面端仍返回同长 items（失败项保持原文）并列出 failed_indexes；
        # 只有至少译出一条时才允许部分展示，全部失败仍按整体失败处理。
        failed = raw.get("failed")
        failed_indexes = raw.get("failed_indexes")
        if (type(failed) is int and 0 < failed < expected and isinstance(failed_indexes, list)
                and len(failed_indexes) == failed and len(set(failed_indexes)) == failed
                and all(type(i) is int and 0 <= i < expected for i in failed_indexes)):
            return True, items, {"partial": True, "failed": failed, "failed_indexes": failed_indexes}
        return False, "翻译服务不可用（检查桌面端设置 → 翻译）"
    return True, items
