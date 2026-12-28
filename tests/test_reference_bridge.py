# -*- coding: utf-8 -*-
"""/api/reference/* 桥分发单测。

两个套件：
· DispatchTests —— 假 api（只有 reference_* 方法）验证「(method, path) → Api 方法名」的映射、
  查询串/请求体的透传形状、404/400/500 分支、缩略图二进制响应。
· RealFlowTests —— 真 webui.Api 的 reference_* 方法（__new__ 跳过 __init__，元数据与下载顶掉），
  走桥全链路验证 save/check/items/collections/update/delete/thumbnail 的契约形状。

fixture 搭法参照 tests/test_automation_sse.py：没服务器才启动（owned），_api 保存并在 tearDown 恢复。
"""
import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import browser_bridge
import civitai_api
import config
import reference_library
import webui

PORT = 0   # 由 BridgeBase.setUpClass 写回实际端口（test_browser_bridge.boot_bridge 同款思路）


def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def make_png(dest, w=64, h=48):
    from PIL import Image
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    Image.new("RGB", (w, h), (30, 120, 200)).save(dest, "PNG")
    return dest


def req(path, method="GET", body=None, raw=False):
    """打桥：body=None 的 GET 不带请求体；raw=True 返回原始字节与 Content-Type。"""
    url = "http://127.0.0.1:%d%s" % (PORT, path)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            payload = resp.read()
            if raw:
                return resp.status, payload, resp.headers.get("Content-Type") or ""
            return resp.status, json.loads(payload.decode("utf-8")), ""
    except urllib.error.HTTPError as e:
        payload = e.read()
        if raw:
            return e.code, payload, ""
        try:
            return e.code, json.loads(payload.decode("utf-8")), ""
        except ValueError:
            return e.code, {"_raw": payload.decode("utf-8", "replace")}, ""


class FakeReferenceApi(object):
    """只有 reference_* 方法的最小替身：映射对了形状才对得上；业务正确性归 RealFlowTests。"""

    def __init__(self):
        self.calls = []

    def reference_save(self, body):
        self.calls.append(("save", body))
        if str(body.get("imageId")) == "bad":
            return {"ok": False, "reason": "bad_ref"}
        return {"ok": True, "path": "R:/refs/未分类/未标注/2026-11/9_a.jpg",
                "collection": "未分类", "hasMeta": True}

    def reference_check(self, imageId=""):
        self.calls.append(("check", imageId))
        return {"ok": True, "saved": imageId == "1", "collection": "风景" if imageId == "1" else None}

    def reference_items(self, **kw):
        self.calls.append(("items", kw))
        return {"ok": True, "total": 0, "page": 1, "page_size": 100, "items": []}

    def reference_collections(self):
        self.calls.append(("collections", None))
        return {"ok": True, "collections": [{"id": 1, "name": "风景", "count": 0}]}

    def reference_collections_post(self, body):
        self.calls.append(("collections_post", body))
        return {"ok": True, "id": 3}

    def reference_update(self, body):
        self.calls.append(("update", body))
        return {"ok": True, "path": "R:/refs/moved.png"}

    def reference_delete(self, body):
        self.calls.append(("delete", body))
        return {"ok": True}

    def reference_thumbnail(self, imageId="", w=""):
        self.calls.append(("thumbnail", imageId, w))
        return {"ok": True, "body": b"\xff\xd8fake-jpeg", "mime": "image/jpeg"}

    def reference_import_user_start(self, body):
        self.calls.append(("import_user_start", body))
        if str(body.get("author")) == "bad":
            return {"ok": False, "reason": "bad_author", "msg": "无法识别作者链接或用户名"}
        return {"ok": True, "started": True, "job_id": "job-1", "queued": False,
                "root": "R:/refs", "free_bytes": 1 << 30, "username": "6vidit9",
                "collection": "未分类", "max_count": 0, "nsfw": "all"}

    def reference_import_user_state(self, jobId=""):
        self.calls.append(("import_user_state", jobId))
        return {"ok": True, "state": {"running": False, "saved": 2, "skipped": 1, "failed": 0,
                                      "no_meta": 0, "pages": 1, "scanned": 3}}

    def reference_import_user_cancel(self, body):
        self.calls.append(("import_user_cancel", body))
        return {"ok": True, "msg": "已请求停止；当前下载完成后停止"}


class BridgeBase(unittest.TestCase):
    """没服务器才启动（避免与别的桥测试抢端口/重复起服）；_api 保存、tearDown 恢复。"""

    @classmethod
    def setUpClass(cls):
        global PORT
        cls.owned_server = browser_bridge._server is None
        cls.prev_api = browser_bridge._api
        cls.port = browser_bridge.start(version="test", port=_free_port()) or browser_bridge.port()
        if not cls.port:
            raise RuntimeError("bridge did not start")
        PORT = cls.port
        browser_bridge.set_api(cls._make_api())

    @classmethod
    def tearDownClass(cls):
        browser_bridge._api = cls.prev_api
        if cls.owned_server:
            browser_bridge.stop()

    @classmethod
    def _make_api(cls):
        raise NotImplementedError


class DispatchTests(BridgeBase):
    _fake = None

    @classmethod
    def _make_api(cls):
        cls._fake = FakeReferenceApi()
        return cls._fake

    def test_post_save_passthrough(self):
        status, body, _ct = req("/api/reference/save", method="POST",
                                body={"imageId": "https://civitai.com/images/9", "collection": "风景"})
        self.assertEqual(status, 200)
        self.assertEqual(body["path"], "R:/refs/未分类/未标注/2026-11/9_a.jpg")
        self.assertEqual(self._fake.calls[-1],
                         ("save", {"imageId": "https://civitai.com/images/9", "collection": "风景"}))

    def test_bad_ref_body_passthrough(self):
        _status, body, _ct = req("/api/reference/save", method="POST", body={"imageId": "bad"})
        self.assertEqual(body, {"ok": False, "reason": "bad_ref"})

    def test_get_check_receives_query_param(self):
        status, body, _ct = req("/api/reference/check?imageId=1")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "saved": True, "collection": "风景"})
        self.assertEqual(self._fake.calls[-1], ("check", "1"))

    def test_get_items_receives_all_query_params(self):
        _status, body, _ct = req("/api/reference/items?collection=all&q=cat&base=Pony%20XL"
                                 "&ratio=16%3A9&starred=1&nsfw=hide&sort=created&page=2&page_size=50")
        self.assertEqual(body["ok"], True)
        self.assertEqual(self._fake.calls[-1][1],
                         {"collection": "all", "q": "cat", "base": "Pony XL", "ratio": "16:9",
                          "starred": "1", "nsfw": "hide", "sort": "created",
                          "page": "2", "page_size": "50"})

    def test_collections_get_and_post(self):
        _status, body, _ct = req("/api/reference/collections")
        self.assertEqual(body, {"ok": True, "collections": [{"id": 1, "name": "风景", "count": 0}]})
        _status, body, _ct = req("/api/reference/collections", method="POST",
                                 body={"action": "create", "name": "人物"})
        self.assertEqual(body, {"ok": True, "id": 3})
        self.assertEqual(self._fake.calls[-1], ("collections_post", {"action": "create", "name": "人物"}))

    def test_update_and_delete_pass_body(self):
        _status, body, _ct = req("/api/reference/update", method="POST",
                                 body={"imageId": "1", "starred": 1})
        self.assertEqual(body, {"ok": True, "path": "R:/refs/moved.png"})
        _status, body, _ct = req("/api/reference/delete", method="POST", body={"imageId": "1"})
        self.assertEqual(body, {"ok": True})
        self.assertEqual(self._fake.calls[-1], ("delete", {"imageId": "1"}))

    def test_import_user_endpoints(self):
        _status, body, _ct = req("/api/reference/import-user", method="POST",
                                 body={"author": "https://civitai.com/user/6vidit9",
                                       "nsfw": "safe", "max_count": 10, "collection": "风景"})
        self.assertTrue(body.get("ok"))
        self.assertEqual(self._fake.calls[-1],
                         ("import_user_start", {"author": "https://civitai.com/user/6vidit9",
                                                "nsfw": "safe", "max_count": 10,
                                                "collection": "风景"}))
        _status, body, _ct = req("/api/reference/import-user/state?jobId=job-1")
        self.assertEqual(body["state"]["saved"], 2)
        self.assertEqual(self._fake.calls[-1], ("import_user_state", "job-1"))
        _status, body, _ct = req("/api/reference/import-user/cancel", method="POST",
                                 body={"jobId": "job-1"})
        self.assertTrue(body.get("ok"))
        self.assertEqual(self._fake.calls[-1], ("import_user_cancel", {"jobId": "job-1"}))
        _status, body, _ct = req("/api/reference/import-user", method="POST", body={"author": "bad"})
        self.assertEqual(body.get("reason"), "bad_author")

    def test_thumbnail_comes_back_as_raw_bytes(self):
        status, payload, ctype = req("/api/reference/thumbnail?imageId=1&w=64", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "image/jpeg")
        self.assertEqual(payload, b"\xff\xd8fake-jpeg")

    def test_unknown_path_and_wrong_method_are_404(self):
        status, body, _ct = req("/api/reference/nope")
        self.assertEqual(status, 404)
        status, body, _ct = req("/api/reference/save")            # save 只收 POST
        self.assertEqual(status, 404)
        status, body, _ct = req("/api/reference/check", method="POST", body={})  # check 只收 GET
        self.assertEqual(status, 404)

    def test_bad_json_body_is_400(self):
        r = urllib.request.Request("http://127.0.0.1:%d/api/reference/save" % PORT,
                                   data=b"not-json", method="POST")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
        self.assertEqual(status, 400)

    def test_get_unknown_query_param_is_400(self):
        """GET 参数形状错（未知键）回 400：bind 预检失败，与执行体内 TypeError（500）区分。
        打 reference_check 是因为替身 items 是 **kw 签名，bind 对任意键都成功。"""
        status, body, _ct = req("/api/reference/check?bogus=1")
        self.assertEqual(status, 400)
        self.assertEqual(body["msg"], "参数不合法")
        self.assertFalse(body["ok"])

    def test_handler_exception_is_500(self):
        def boom(body):
            raise RuntimeError("炸了")
        prev = self._fake.reference_save
        self._fake.reference_save = boom
        try:
            status, body, _ct = req("/api/reference/save", method="POST", body={"imageId": "1"})
        finally:
            self._fake.reference_save = prev
        self.assertEqual(status, 500)
        self.assertIn("炸了", body["msg"])

    def test_no_api_is_500_not_ready(self):
        prev = browser_bridge._api
        browser_bridge._api = None
        try:
            status, body, _ct = req("/api/reference/collections")
        finally:
            browser_bridge._api = prev
        self.assertEqual(status, 500)
        self.assertFalse(body["ok"])


class RealFlowTests(BridgeBase):
    """桥 → webui.reference_* → reference_library 全链路（零网络：元数据与下载都顶掉）。"""

    META = {
        "id": 123,
        "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/0000abc/original=true/123.png",
        "postId": 77, "modelVersionIds": [456], "baseModel": "Pony XL", "username": "alice",
        "nsfwLevel": 4, "width": 1920, "height": 1080, "hash": "SHA256:abc",
        "stats": {"thumbsUp": 3}, "tags": ["tag1"], "createdAt": "2026-01-02T03:04:05.000Z",
        "meta": {"prompt": "masterpiece, a cat in garden", "negativePrompt": "bad hands",
                 "Model": "Pony Diffusion V6 XL",
                 "resources": [{"type": "LORA", "model": "Detail Tweaker",
                                "modelVersion": {"hash": "deadbeef"}, "weight": 0.8}],
                 "seed": 12345, "steps": 30, "cfgScale": 7.0, "sampler": "DPM++ 2M"},
    }

    @classmethod
    def _make_api(cls):
        cls._tmp = TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.app_dir = os.path.join(cls._tmp.name, "app")
        os.makedirs(cls.app_dir)
        cls.refs_root = os.path.join(cls._tmp.name, "refs")
        patcher = patch.object(config, "APP_DIR", cls.app_dir)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        api = webui.Api.__new__(webui.Api)      # 跳过 __init__：只要 cfg 与 reference_* 方法
        api.cfg = {"reference_dir": cls.refs_root, "api_key": "", "proxy_enabled": False,
                   "ssl_verify": True, "site_domain": "civitai.red"}
        api._reference_fetch_meta = lambda image_id, _m=dict(cls.META): dict(_m)
        cls.api_obj = api
        return api

    def _patch_download(self, fail_first_too_large=False):
        """顶掉 webui._download_image_limited：写真 PNG 落盘；too_large 先失败一次验降档重试。"""
        calls = []

        def stub(url, dest, timeout=60, proxy=None, verify=True, max_bytes=None, deadline=None,
                 meta=None):
            calls.append({"url": url, "dest": dest})
            if fail_first_too_large and len(calls) == 1:
                if meta is not None:
                    meta.clear()
                    meta.update({"reason": "too_large", "size": 1 << 25, "limit": 1 << 24})
                return False
            make_png(dest)
            if meta is not None:
                meta.clear()
                meta.update({"reason": ""})
            return True

        p = patch.object(webui, "_download_image_limited", stub)
        p.start()
        self.addCleanup(p.stop)
        return calls

    def _save(self, image_id, collection="", original_url=None):
        body = {"imageId": str(image_id)}
        if collection:
            body["collection"] = collection
        if original_url:
            body["originalUrl"] = original_url
        status, out, _ct = req("/api/reference/save", method="POST", body=body)
        self.assertEqual(status, 200, out)
        self.assertTrue(out.get("ok"), out)
        return out

    def test_bad_ref(self):
        _status, body, _ct = req("/api/reference/save", method="POST", body={"imageId": "abc!!"})
        self.assertEqual(body, {"ok": False, "reason": "bad_ref"})

    def test_save_full_flow_then_already(self):
        calls = self._patch_download()
        body = self._save(123, collection="风景")
        path = body["path"]
        self.assertTrue(body["hasMeta"])
        self.assertEqual(body["collection"], "风景")
        self.assertTrue(os.path.isfile(path))
        # 三级目录形状：<集合>/<底模家族>/<YYYY-MM>/<imageId>_<短标题>.<ext>
        rel = os.path.relpath(path, self.refs_root).split(os.sep)
        self.assertEqual(len(rel), 4)
        self.assertEqual(rel[0], "风景")
        self.assertEqual(rel[1], "Pony XL")
        self.assertRegex(rel[2], r"^\d{4}-\d{2}$")
        self.assertTrue(rel[3].startswith("123_masterpiece"))
        self.assertTrue(os.path.isfile(path + ".json"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["url"], self.META["url"])
        sidecar = json.load(open(path + ".json", encoding="utf-8"))
        self.assertEqual(sidecar["version"], 1)
        self.assertEqual(sidecar["imageId"], 123)
        self.assertEqual(sidecar["collection"], "风景")
        self.assertEqual(sidecar["postId"], 77)
        self.assertEqual(sidecar["baseModel"], "Pony XL")
        self.assertEqual(sidecar["meta"], self.META)
        self.assertTrue(sidecar["savedAt"])
        # 幂等：同 imageId 再存 → already:true，不重复下载
        _status, again, _ct = req("/api/reference/save", method="POST", body={"imageId": "123"})
        self.assertTrue(again["ok"])
        self.assertTrue(again["already"])
        self.assertEqual(again["path"], path)
        self.assertEqual(again["hasMeta"], True)
        self.assertEqual(len(calls), 1)

    def test_too_large_falls_back_to_display_tier(self):
        calls = self._patch_download(fail_first_too_large=True)
        body = self._save(124)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0]["url"], calls[1]["url"])   # 第二次走显示档直链
        self.assertTrue(os.path.isfile(body["path"]))

    def test_empty_meta_only_stores_image(self):
        self._patch_download()
        prev = self.api_obj._reference_fetch_meta
        self.api_obj._reference_fetch_meta = lambda image_id: {}
        self.addCleanup(setattr, self.api_obj, "_reference_fetch_meta", prev)
        body = self._save(555, collection="未分类",
                          original_url="https://image.civitai.com/x/y/original=true/555.png")
        self.assertFalse(body["hasMeta"])
        self.assertEqual(body["reason"], "no_meta")
        self.assertEqual(body["collection"], "未分类")
        sidecar = json.load(open(body["path"] + ".json", encoding="utf-8"))
        self.assertIsNone(sidecar["meta"])
        self.assertIsNone(sidecar["baseModel"])
        _status, items, _ct = req("/api/reference/items?collection=all")
        row = [r for r in items["items"] if r["image_id"] == 555][0]
        self.assertEqual(row["has_meta"], 0)
        # 没 originalUrl 且 C 站也没给：明确失败，绝不编造
        _status, out, _ct = req("/api/reference/save", method="POST", body={"imageId": "556"})
        self.assertFalse(out["ok"])

    def test_check_url_form_and_unknown(self):
        self._patch_download()
        self._save(131, collection="风景")
        import urllib.parse
        ref = urllib.parse.quote("https://civitai.com/images/131", safe="")
        _status, body, _ct = req("/api/reference/check?imageId=" + ref)
        self.assertEqual(body, {"ok": True, "saved": True, "collection": "风景"})
        _status, body, _ct = req("/api/reference/check?imageId=999")
        self.assertEqual(body, {"ok": True, "saved": False})
        _status, body, _ct = req("/api/reference/check?imageId=nope")
        self.assertEqual(body, {"ok": False, "reason": "bad_ref"})

    def test_items_collections_and_star(self):
        # 用本测例专属集合名，断言不依赖类里其它测例存过什么
        self._patch_download()
        self._save(141, collection="星野合集")
        self._save(142, collection="银河合集", original_url="https://image.civitai.com/x/y/142.png")
        _status, collections, _ct = req("/api/reference/collections")
        names = {c["name"]: c for c in collections["collections"]}
        self.assertEqual(names["星野合集"]["count"], 1)
        self.assertEqual(names["银河合集"]["count"], 1)
        sid = names["星野合集"]["id"]
        _status, items, _ct = req("/api/reference/items?collection=%d" % sid)
        self.assertEqual(items["total"], 1)
        self.assertEqual(items["items"][0]["image_id"], 141)
        _status, items, _ct = req("/api/reference/items?starred=1")
        self.assertEqual(items["total"], 0)
        _status, body, _ct = req("/api/reference/update", method="POST",
                                 body={"imageId": "141", "starred": 1})
        self.assertTrue(body["ok"])
        _status, items, _ct = req("/api/reference/items?starred=1")
        self.assertEqual([r["image_id"] for r in items["items"]], [141])
        _status, items, _ct = req("/api/reference/items?starred=0")
        self.assertIn(141, [r["image_id"] for r in items["items"]])   # "0"＝不过滤：星标项不从默认视图消失
        _status, plain, _ct = req("/api/reference/items")
        self.assertEqual(items["total"], plain["total"])              # 与缺省同义
        _status, items, _ct = req("/api/reference/items?collection=%d&q=masterpiece" % sid)
        self.assertEqual(items["total"], 1)
        # 142 走的是类级 META（带 prompt），q= 命中；真正「无 meta 搜不到参数」的形态
        # 由 test_empty_meta（fetch_meta 顶掉成 {}）与库级 test_no_meta_row 覆盖
        _status, items, _ct = req("/api/reference/items?collection=%d&q=masterpiece"
                                  % names["银河合集"]["id"])
        self.assertEqual(items["total"], 1)
        _status, items, _ct = req("/api/reference/items?base=Pony%20XL&starred=1")
        self.assertEqual(items["total"], 1)

    def test_update_moves_file_between_collections(self):
        self._patch_download()
        body = self._save(151, collection="风景")
        status, created, _ct = req("/api/reference/collections", method="POST",
                                   body={"action": "create", "name": "人物"})
        self.assertTrue(created["ok"])
        _status, moved, _ct = req("/api/reference/update", method="POST",
                                  body={"imageId": "151", "collection_id": str(created["id"])})
        self.assertTrue(moved["ok"])
        self.assertTrue(moved["path"].startswith(self.refs_root))
        self.assertTrue(os.path.isfile(moved["path"]))
        self.assertFalse(os.path.exists(body["path"]))
        rel = os.path.relpath(moved["path"], self.refs_root).split(os.sep)
        self.assertEqual(rel[0], "人物")
        self.assertEqual(rel[1], "Pony XL")                     # 底模/年月段保住，只换集合段
        sidecar = json.load(open(moved["path"] + ".json", encoding="utf-8"))
        self.assertEqual(sidecar["collection"], "人物")
        _status, check, _ct = req("/api/reference/check?imageId=151")
        self.assertEqual(check["collection"], "人物")
        # 非空集合不可删
        _status, out, _ct = req("/api/reference/collections", method="POST",
                                body={"action": "delete", "id": created["id"]})
        self.assertFalse(out["ok"])

    def test_delete_removes_index_and_files(self):
        self._patch_download()
        body = self._save(161)
        self.assertTrue(os.path.isfile(body["path"]))
        _status, out, _ct = req("/api/reference/delete", method="POST", body={"imageId": "161"})
        self.assertTrue(out["ok"])
        self.assertFalse(os.path.exists(body["path"]))
        self.assertFalse(os.path.exists(body["path"] + ".json"))
        _status, check, _ct = req("/api/reference/check?imageId=161")
        self.assertFalse(check["saved"])

    def test_thumbnail_endpoint(self):
        self._patch_download()
        self._save(171)
        status, payload, ctype = req("/api/reference/thumbnail?imageId=171&w=64", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "image/jpeg")
        from PIL import Image
        from io import BytesIO
        with Image.open(BytesIO(payload)) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertTrue(max(im.size) <= 64)
        # 坏 imageId：契约 reason:bad_ref
        _status, body, _ct = req("/api/reference/thumbnail?imageId=nope")
        self.assertEqual(body, {"ok": False, "reason": "bad_ref"})

    def test_thumbnail_b64_data_uri(self):
        """契约 v1.1 第 3 条：窗口模式 b64 备选——同一数据面，JPEG 字节编成 data URI。"""
        self._patch_download()
        self._save(811)
        out = self.api_obj.reference_thumbnail_b64("811", "64")
        self.assertTrue(out["ok"])
        self.assertTrue(out["dataUri"].startswith("data:image/jpeg;base64,"))
        import base64
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(base64.b64decode(out["dataUri"].split(",", 1)[1]))) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertTrue(max(im.size) <= 64)
        self.assertEqual(self.api_obj.reference_thumbnail_b64("nope"),
                         {"ok": False, "reason": "bad_ref"})

    def test_items_new_fields_and_facets_over_bridge(self):
        """契约 v1.1 第 1 条：行内新字段 + 顶层 facets（只随 collection 收窄）。"""
        self._patch_download()
        saved = self._save(801, collection="字段合集")
        _status, cols, _ct = req("/api/reference/collections")
        sid = next(c["id"] for c in cols["collections"] if c["name"] == "字段合集")
        _status, page, _ct = req("/api/reference/items?collection=%d" % sid)
        row = [r for r in page["items"] if r["image_id"] == 801][0]
        self.assertEqual(row["negative"], "bad hands")
        self.assertEqual(row["sampler"], "DPM++ 2M")
        self.assertEqual(row["steps"], 30)
        self.assertEqual(row["cfg"], 7.0)
        self.assertEqual(row["seed"], "12345")
        self.assertEqual(row["loras"],
                         [{"name": "Detail Tweaker", "hash": "deadbeef", "weight": 0.8}])
        self.assertEqual(row["username"], "alice")
        self.assertEqual(row["path"], saved["path"])
        base = page["facets"]["base"]
        self.assertGreaterEqual(base.get("Pony XL", 0), 1)
        # q/starred/page 全部不影响 facets
        _status, filtered, _ct = req("/api/reference/items?collection=%d"
                                     "&q=zzz-no-hit&starred=1&page=9" % sid)
        self.assertEqual(filtered["facets"], page["facets"])
        _status, whole, _ct = req("/api/reference/items?collection=all")
        self.assertGreaterEqual(whole["facets"]["base"].get("Pony XL", 0),
                                base.get("Pony XL", 0))

    def test_save_deadline_note_differs_from_autofill(self):
        """契约 v1.1 第 4 条：deadline 文案按调用方区分——参考图保存 vs 补帧。"""
        def stub(url, dest, timeout=60, proxy=None, verify=True, max_bytes=None,
                 deadline=None, meta=None):
            if meta is not None:
                meta.clear()
                meta.update({"reason": "deadline"})
            return False
        p = patch.object(webui, "_download_image_limited", stub)
        p.start()
        self.addCleanup(p.stop)
        _status, out, _ct = req("/api/reference/save", method="POST", body={"imageId": "901"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["msg"], "保存超时，请重试")
        self.assertEqual(webui._image_download_note({"reason": "deadline"}, self.api_obj.cfg),
                         "超出单帧时限，下次打开继续")          # 补帧文案保持不动

    def test_concurrent_save_same_id_downloads_once(self):
        """契约 v1.1 第 6 条：两线程同 imageId 并发 save——只下载一次、只落一份文件。"""
        calls = self._patch_download()
        orig = webui._download_image_limited

        def slow(url, dest, **kw):
            time.sleep(0.4)                     # 拉开窗口：没有锁就会双双进下载
            return orig(url, dest, **kw)

        p = patch.object(webui, "_download_image_limited", slow)
        p.start()
        self.addCleanup(p.stop)
        results = []

        def hit():
            results.append(req("/api/reference/save", method="POST",
                               body={"imageId": "777"}))

        threads = [threading.Thread(target=hit) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 2)
        outs = [r[1] for r in results]
        self.assertTrue(all(o.get("ok") for o in outs), outs)
        self.assertEqual(sorted(bool(o.get("already")) for o in outs), [False, True])
        self.assertEqual(len({o["path"] for o in outs}), 1)
        self.assertEqual(len(calls), 1)                 # 双双下载 = 竞态没锁住
        hits = []
        for root_dir, _dirs, files in os.walk(self.refs_root):
            hits.extend(f for f in files if f.startswith("777"))
        self.assertEqual(len([f for f in hits if not f.endswith(".json")]), 1)  # 一份原图
        self.assertEqual(len([f for f in hits if f.endswith(".json")]), 1)      # 一份 sidecar

    # ------------------------------------------------------ localPath 分支（v1.2 契约 §5.1）
    def test_save_localpath_flow_then_already(self):
        """localPath 全链路：PIL 校验 → 复制（源文件不动）→ sidecar（含 localPath）→ 登记。
        幂等：同路径+mtime+size 再存 → already:true 且不改已落盘文件。"""
        src = make_png(os.path.join(self._tmp.name, "comfy_out", "cft_saved_00001_.png"), 320, 200)
        body = {"localPath": src, "collection": "ComfyUI 出图"}
        _status, out, _ct = req("/api/reference/save", method="POST", body=body)
        self.assertEqual(_status, 200, out)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["collection"], "ComfyUI 出图")
        self.assertFalse(out["hasMeta"])
        self.assertEqual(out.get("reason"), "no_meta")       # 本地分支恒无 C 站元数据
        path = out["path"]
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.isfile(src))                 # 只复制不移动
        # 三级目录形状：<集合>/未标注/<YYYY-MM>/<16位 9 开头 local_id>_image.png
        rel = os.path.relpath(path, self.refs_root).split(os.sep)
        self.assertEqual(rel[0], "ComfyUI 出图")
        self.assertEqual(rel[1], "未标注")
        self.assertRegex(rel[2], r"^\d{4}-\d{2}$")
        local_id_str = rel[3].split("_", 1)[0]
        self.assertTrue(local_id_str.startswith("9"))
        self.assertEqual(len(local_id_str), 16)
        self.assertTrue(rel[3].endswith(".png"))
        expect_id = reference_library.local_id_for_path(src)
        self.assertEqual(int(local_id_str), expect_id)
        self.assertGreaterEqual(expect_id, reference_library.LOCAL_ID_BASE)   # 9e15 段：永不撞真实 C 站 id
        sidecar = json.load(open(path + ".json", encoding="utf-8"))
        self.assertIsNone(sidecar["meta"])                   # 本地分支不编造 C 站参数
        self.assertEqual(sidecar["collection"], "ComfyUI 出图")
        self.assertEqual(sidecar["localPath"], os.path.abspath(src))
        self.assertEqual(sidecar["width"], 320)
        # items 行：has_meta=0、尺寸取自 PIL
        _status, items, _ct = req("/api/reference/items?collection=all")
        row = [r for r in items["items"] if r["image_id"] == expect_id][0]
        self.assertEqual(row["has_meta"], 0)
        self.assertEqual(row["width"], 320)
        self.assertEqual(row["height"], 200)
        self.assertEqual(row["base_model"], "未标注")
        # 幂等：同文件再存 → already:true，落盘文件未被改动
        st1 = os.stat(path).st_mtime_ns
        _status, again, _ct = req("/api/reference/save", method="POST", body=dict(body))
        self.assertTrue(again["ok"], again)
        self.assertTrue(again["already"])
        self.assertEqual(again["path"], path)
        self.assertFalse(again.get("reason"))                # already 响应不带 no_meta（对齐 imageId 分支）
        self.assertEqual(os.stat(path).st_mtime_ns, st1)
        # 文件被重新生成（mtime 变）→ 新图新条目
        make_png(src, 321, 201)
        _status, fresh, _ct = req("/api/reference/save", method="POST", body=dict(body))
        self.assertTrue(fresh["ok"], fresh)
        self.assertNotIn("already", fresh)
        self.assertNotEqual(fresh["path"], path)

    def test_save_localpath_both_fields_local_wins(self):
        """localPath 与 imageId 同给：localPath 优先（reason:local_path_priority），
        绝不触发下载链路（calls==0），imageId 分支语义不受影响。"""
        calls = self._patch_download()
        src = make_png(os.path.join(self._tmp.name, "comfy_out", "both_fields.png"))
        _status, out, _ct = req("/api/reference/save", method="POST",
                                body={"localPath": src, "imageId": "123", "collection": "双给"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["reason"], "local_path_priority")
        self.assertEqual(out["collection"], "双给")
        self.assertEqual(len(calls), 0)
        rel = os.path.relpath(out["path"], self.refs_root).split(os.sep)
        self.assertEqual(rel[0], "双给")
        self.assertEqual(rel[1], "未标注")                    # 本地分支不进 Pony XL 段

    def test_save_localpath_errors(self):
        """显式失败集合：文件不存在 bad_local_path / 非 PIL 图 not_an_image；
        都缺仍是 bad_ref（imageId 分支语义未动）。"""
        _status, out, _ct = req("/api/reference/save", method="POST",
                                body={"localPath": os.path.join(self._tmp.name, "nope.png")})
        self.assertEqual(out, {"ok": False, "reason": "bad_local_path"})
        text = os.path.join(self._tmp.name, "not_image.txt")
        with open(text, "w", encoding="utf-8") as f:
            f.write("这不是图片")
        _status, out, _ct = req("/api/reference/save", method="POST", body={"localPath": text})
        self.assertEqual(out, {"ok": False, "reason": "not_an_image"})
        _status, out, _ct = req("/api/reference/save", method="POST", body={})
        self.assertEqual(out, {"ok": False, "reason": "bad_ref"})
        _status, out, _ct = req("/api/reference/save", method="POST", body={"imageId": "abc!!"})
        self.assertEqual(out, {"ok": False, "reason": "bad_ref"})

    def test_local_id_for_path_shapes(self):
        """local_id_for_path：同参数幂等、None 传播、9e15 段不重叠真实 C 站 id 量级。"""
        p = os.path.join(self._tmp.name, "idkey", "a.png")
        make_png(p)
        a = reference_library.local_id_for_path(p)
        b = reference_library.local_id_for_path(p)
        self.assertEqual(a, b)
        self.assertTrue(reference_library.LOCAL_ID_BASE <= a
                        < reference_library.LOCAL_ID_BASE + reference_library.LOCAL_ID_SPAN)
        self.assertLess(a, 10 ** 16)
        self.assertIsNone(reference_library.local_id_for_path(os.path.join(self._tmp.name, "ghost.png")))
        # 显式传 mtime/size 也能算（stat 之外来源，节点侧/测试侧复用）
        c = reference_library.local_id_for_path(p, mtime=os.path.getmtime(p), size=os.path.getsize(p))
        self.assertEqual(c, a)

    def _import_item(self, image_id, nsfw="None"):
        return {
            "id": image_id, "url": "https://image.civitai.com/x/%d.png" % image_id,
            "type": "image", "nsfwLevel": nsfw, "baseModel": "Pony XL",
            "username": "6vidit9", "width": 1024, "height": 1024,
            "postId": 900 + image_id, "createdAt": "2026-01-02T03:04:05.000Z",
            "meta": {"prompt": "masterpiece, cat %d" % image_id, "seed": image_id,
                     "steps": 30, "cfgScale": 7.0, "sampler": "Euler", "Model": "Pony"},
        }

    def _wait_import_done(self, job_id="", timeout=10):
        deadline = time.time() + timeout
        state = None
        while time.time() < deadline:
            path = "/api/reference/import-user/state"
            if job_id:
                path += "?jobId=" + job_id
            _status, out, _ct = req(path)
            state = out.get("state")
            if state and not state.get("running"):
                return state
            time.sleep(0.05)
        self.fail("import did not finish: %r" % (state,))

    def test_import_user_flow(self):
        calls = self._patch_download()
        pages = {"": {"items": [self._import_item(1901), self._import_item(1902, "Mature")],
                      "metadata": {"nextCursor": ""}}}

        class FakeCivitai(object):
            def __init__(self, *a, **kw):
                pass

            def get_user_images(self, username, cursor="", limit=200, **kw):
                self.username = username
                return pages[cursor]

        with patch.object(civitai_api, "CivitaiAPI", FakeCivitai):
            status, body, _ct = req("/api/reference/import-user", method="POST",
                                    body={"author": "https://civitai.com/user/6vidit9",
                                          "collection": "风景", "nsfw": "safe", "max_count": 0})
            self.assertEqual(status, 200, body)
            self.assertTrue(body.get("ok"), body)
            self.assertEqual(body["username"], "6vidit9")
            self.assertEqual(body["collection"], "风景")
            self.assertEqual(body["nsfw"], "safe")
            state = self._wait_import_done(body.get("job_id") or "")
        self.assertEqual(state["saved"], 1)
        self.assertEqual(state["skipped"], 0)
        self.assertEqual(state["failed"], 0)
        self.assertEqual(state["pages"], 1)
        self.assertEqual(state["scanned"], 2)
        self.assertEqual(state["result"]["saved"], 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue(os.path.isfile(calls[0]["dest"]))
        lib = self.api_obj._reference_lib()
        row = lib.get(1901)
        self.assertIsNotNone(row)
        self.assertEqual(row["collection_name"], "风景")
        self.assertEqual(row["username"], "6vidit9")
        self.assertIsNone(lib.get(1902))

    def test_import_user_bad_author(self):
        _status, body, _ct = req("/api/reference/import-user", method="POST",
                                 body={"author": "https://example.com/user/6vidit9"})
        self.assertFalse(body.get("ok"))
        self.assertEqual(body.get("reason"), "bad_author")

    def test_import_user_busy_and_cancel(self):
        self._patch_download()
        gate = threading.Event()
        started = threading.Event()

        class SlowCivitai(object):
            def __init__(self, *a, **kw):
                pass

            def get_user_images(self, username, cursor="", limit=200, **kw):
                started.set()
                gate.wait(5)
                return {"items": [], "metadata": {"nextCursor": ""}}

        with patch.object(civitai_api, "CivitaiAPI", SlowCivitai):
            _status, body, _ct = req("/api/reference/import-user", method="POST",
                                     body={"author": "6vidit9"})
            self.assertTrue(body.get("ok"), body)
            self.assertTrue(started.wait(5))
            _status, busy, _ct = req("/api/reference/import-user", method="POST",
                                     body={"author": "6vidit9"})
            self.assertFalse(busy.get("ok"))
            self.assertEqual(busy.get("reason"), "busy")
            _status, cancel, _ct = req("/api/reference/import-user/cancel", method="POST",
                                       body={"jobId": body.get("job_id") or ""})
            self.assertTrue(cancel.get("ok"), cancel)
            gate.set()
            state = self._wait_import_done()
        self.assertTrue(state.get("cancelled"))
        self.assertEqual(state["saved"], 0)

    def test_import_user_cancel_when_idle(self):
        _status, body, _ct = req("/api/reference/import-user/cancel", method="POST", body={})
        self.assertFalse(body.get("ok"))

    def test_reveal_whitelist_reference_dir(self):
        """契约 v1.1 第 2 条：realpath 落在 reference_dir 内放行（文件与目录），根外拒绝。"""
        self._patch_download()
        saved = self._save(821, collection="展示")
        opened = []
        self.api_obj.open_in_folder = lambda p: (opened.append(p) or {"ok": True})
        r = self.api_obj.reveal_registered_path(saved["path"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["path"], os.path.abspath(saved["path"]))
        self.assertEqual(opened, [os.path.abspath(saved["path"])])
        # 目录（图片所在夹，前端现版就传目录）同样放行
        self.assertTrue(self.api_obj.reveal_registered_path(
            os.path.dirname(saved["path"]))["ok"])
        # 根外未登记路径拒绝（走原登记白名单，需要 dl 状态存在）
        self.api_obj.dl = SimpleNamespace(tasks=[], get_history=lambda: [])
        outside = os.path.join(self.app_dir, "outside.bin")
        with open(outside, "wb") as f:
            f.write(b"x")
        r3 = self.api_obj.reveal_registered_path(outside)
        self.assertFalse(r3["ok"])
        self.assertIn("未登记", r3["msg"])
        # 根内但不存在的路径：白名单过，存在性拦
        r4 = self.api_obj.reveal_registered_path(
            os.path.join(self.refs_root, "ghost.png"))
        self.assertFalse(r4["ok"])
        self.assertIn("不存在", r4["msg"])


if __name__ == "__main__":
    unittest.main()
