# -*- coding: utf-8 -*-
"""桌面端（CivitaiFreeTool，127.0.0.1:47531）增强通道 — cft-image-picker 侧。

桌面端开着时提供：参考图列表/筛选（reference_items）、集合列表、缩略图字节、
媒体资源库列表（lib_list，经 /api/rpc 通用方法通道）、
「打开所在文件夹」（reveal_registered_path，白名单在桌面端侧）、
本地文件入库（POST /api/reference/save 的 localPath 分支，P3）。
桌面端没开 / 超时 / 返回格式不对，一律回 {"ok": False, "desktop": False} 让前端静默降级——
节点的执行只依赖快照路径直读，不依赖这里。

桌面端 RPC 无鉴权（安全模型 = 只绑回环 + Origin 白名单），服务端发起的请求没有
Origin 头，天然在其白名单内（cft-lora-picker 已验证同款模型）。
"""

import json
import time
import urllib.parse
import urllib.request

_BASE = "http://127.0.0.1:47531"
_TTL = 60.0
_cache = {}          # key -> {"at": monotonic, "data": ...}；reference_items 按参数组合缓存
_CACHE_MAX = 16


def rpc(method, args=(), timeout=3.0):
    """POST /api/rpc {"method","args":[...]} → result；失败抛异常（调用方决定降级姿势）。

    桌面端 _rpc 的包形状：成功 {"result": ...} / 失败 {"error": ...}（无 ok 键）。
    """
    req = urllib.request.Request(
        _BASE + "/api/rpc",
        data=json.dumps({"method": method, "args": list(args)}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    if not isinstance(body, dict) or "result" not in body:
        raise ValueError("rpc %s -> %s" % (method, str(body)[:120]))
    return body.get("result")


def _cached(key, fn):
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and now - hit["at"] < _TTL:
        return hit["data"]
    data = fn()
    if len(_cache) >= _CACHE_MAX:            # 参数组合防爆炸：挤掉最旧一条
        oldest = min(_cache, key=lambda k: _cache[k]["at"])
        _cache.pop(oldest, None)
    _cache[key] = {"at": now, "data": data}
    return data


def _empty_items(page, page_size):
    return {"ok": False, "desktop": False, "total": 0, "page": page, "page_size": page_size,
            "items": [], "facets": {"base": {}}}


def reference_items(collection="all", q="", base="", ratio="", starred="",
                    nsfw="show", sort="saved", page=1, page_size=100):
    """桌面端 reference_items（位置参对齐 webui.Api.reference_items 签名）。

    离线 / 失败回 {"ok": False, "desktop": False, ...空壳}——路由层直接透传给前端。
    """
    try:
        page_i, size_i = int(page), int(page_size)
    except (TypeError, ValueError):
        page_i, size_i = 1, 100
    key = ("ref_items", str(collection), str(q), str(base), str(ratio), str(starred),
           str(nsfw), str(sort), page_i, size_i)

    def fetch():
        try:
            result = rpc("reference_items", [str(collection), str(q), str(base), str(ratio),
                                             str(starred), str(nsfw), str(sort), page_i, size_i],
                         timeout=3.0)
            if isinstance(result, dict) and result.get("ok") is True:
                out = dict(result)
                out["desktop"] = True
                return out
        except Exception:
            pass
        return _empty_items(page_i, size_i)

    return _cached(key, fetch)


def reference_collections():
    """集合列表；离线回空壳。返回 (data, online)。"""
    def fetch():
        try:
            result = rpc("reference_collections", [], timeout=3.0)
            if isinstance(result, dict) and result.get("ok") is True:
                return {"ok": True, "collections": result.get("collections") or []}
        except Exception:
            pass
        return {"ok": False, "collections": []}

    data = _cached(("ref_collections",), fetch)
    return data, data.get("ok") is True


def media_list(flt, timeout=3.0):
    """桌面端 lib_list（媒体资源库筛选+分页，webui.Api.lib_list，经 /api/rpc）。

    flt 是 dict（键：limit/offset/sort/kind/starred/q/with_facets…，白名单在 media_library 层），
    经 json.dumps 作为单个位置参传入；桌面端强制覆盖 root_ids（作用域由服务端决定）。
    lib_list 的返回值本身是 JSON **字符串**（方法体内 json.dumps），这里解开后加 desktop:true；
    离线 / 超时 / 形状不对回 {"ok": False, "desktop": False, ...} 空壳（路由层直接判 ok 降级）。
    """
    flt_d = flt if isinstance(flt, dict) else {}
    key = ("lib_list", json.dumps(flt_d, sort_keys=True, ensure_ascii=False))

    def fetch():
        empty = {"ok": False, "desktop": False, "items": [], "total": 0,
                 "offset": int(flt_d.get("offset") or 0),
                 "limit": int(flt_d.get("limit") or 0), "facets": {}}
        try:
            result = rpc("lib_list", [json.dumps(flt_d, ensure_ascii=False)], timeout=timeout)
            if isinstance(result, str):
                result = json.loads(result)
            if isinstance(result, dict) and result.get("ok") is True:
                result["desktop"] = True
                return result
        except Exception:
            pass
        return empty

    return _cached(key, fetch)


def media_detail(item_id, timeout=3.0):
    """桌面端 lib_detail（单条详情：path/exists/kind/尺寸…）。返回值同为 JSON 字符串，这里解开。

    返回语义（resolve 要区分两种失败）：
    · rpc 通了 → 返回解析后的 dict（ok:true 有 path/exists；ok:false = 条目不在库）；
    · rpc 失败（桌面端离线/超时/形状不对）→ None。
    """
    try:
        result = rpc("lib_detail", [int(item_id)], timeout=timeout)
        if isinstance(result, str):
            result = json.loads(result)
        if isinstance(result, dict):
            return result
    except Exception:
        pass
    return None


def save_to_reference(local_path, collection="", timeout=10.0):
    """POST /api/reference/save {localPath, collection} → 桌面端 localPath 分支（P3）。

    写操作不走 _cached（绝不能缓存写结果）。桌面端离线 / 超时 / 非字典回
    {"ok": False, "desktop": False, "reason": "desktop_offline"}——节点据此只警告不报错。
    成功透传 {"ok", "path", "collection", "hasMeta", "already"?, "reason"?}。
    """
    req = urllib.request.Request(
        _BASE + "/api/reference/save",
        data=json.dumps({"localPath": str(local_path), "collection": str(collection or "")},
                        ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(body, dict):
            return body
    except Exception:
        pass
    return {"ok": False, "desktop": False, "reason": "desktop_offline"}


def thumbnail_bytes(image_id, w=440):
    """GET /api/reference/thumbnail?imageId=&w= → JPEG 字节；离线 / 图缺失回 None。

    桌面端对存在的图回裸字节（Content-Type image/jpeg），缺失/离线回 JSON——
    按 Content-Type 区分（browser_bridge._reference 的 {"body": bytes} 直写路径）。
    """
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


def reveal_dir(path):
    """让桌面端在资源管理器里打开目录；白名单校验在桌面端侧（未登记路径回 ok:false）。"""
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


def translate(texts, timeout=60.0):
    """把文本成批交给桌面端翻译（显示用，不写盘、不改提示词）。

    返回 (ok, items|msg)；桌面端离线/翻译服务不可用时 ok=False，由前端明示原因。"""
    try:
        raw = rpc("translate_texts", [[str(t) for t in (texts or [])]], timeout)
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
        failed = raw.get("failed")
        failed_indexes = raw.get("failed_indexes")
        if (type(failed) is int and 0 < failed < expected and isinstance(failed_indexes, list)
                and len(failed_indexes) == failed and len(set(failed_indexes)) == failed
                and all(type(i) is int and 0 <= i < expected for i in failed_indexes)):
            return True, items, {"partial": True, "failed": failed, "failed_indexes": failed_indexes}
        return False, "翻译服务不可用（检查桌面端设置 → 翻译）"
    return True, items
