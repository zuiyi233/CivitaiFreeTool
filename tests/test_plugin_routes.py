# -*- coding: utf-8 -*-
"""插件 HTTP 路由回归：用 stub 的 aiohttp.web / server 直接调 handler。

不启动 ComfyUI、不联网；桌面端未运行（urlopen 直接失败）时验证降级响应。
"""
import asyncio
import importlib
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LORA = ROOT / "comfyui_plugins" / "cft-lora-picker"
IMG = ROOT / "comfyui_plugins" / "cft-image-picker"


class _Resp(dict):
    def __init__(self, data, status=200, body=None, content_type=None, headers=None):
        super().__init__(data=data, status=status, body=body,
                         content_type=content_type, headers=headers or {})


class _Web(types.ModuleType):
    def json_response(self, data=None, status=200, **kw):
        return _Resp(data, status, **kw)

    def Response(self, body=b"", content_type="", headers=None, status=200):  # noqa: N802
        return _Resp({}, status, body=body, content_type=content_type, headers=headers or {})


def _aiohttp():
    web = _Web("aiohttp.web")
    mod = types.ModuleType("aiohttp")
    mod.web = web
    return mod, web


class _Routes:
    def __init__(self):
        self.registered = {}

    def _decorator(self, method):
        def deco(path):
            def wrap(fn):
                self.registered[(method, path)] = fn
                return fn
            return wrap
        return deco

    def get(self, path):
        return self._decorator("GET")(path)

    def post(self, path):
        return self._decorator("POST")(path)


class _FolderPaths(types.ModuleType):
    def __init__(self, root):
        super().__init__("folder_paths")
        self.root = Path(root)
        (self.root / "user").mkdir(parents=True, exist_ok=True)
        (self.root / "temp").mkdir(parents=True, exist_ok=True)
        (self.root / "output").mkdir(parents=True, exist_ok=True)
        (self.root / "loras").mkdir(parents=True, exist_ok=True)
        self.files = {"loras": {}}
        self.folder_names_and_paths = {"loras": ([str(self.root / "loras")], set())}

    def get_user_directory(self):
        return str(self.root / "user")

    def get_temp_directory(self):
        return str(self.root / "temp")

    def get_output_directory(self):
        return str(self.root / "output")

    def get_input_directory(self):
        return str(self.root / "input")

    def get_filename_list(self, kind):
        return list(self.files.get(kind) or {})

    def get_full_path(self, kind, rel):
        return (self.files.get(kind) or {}).get(rel)

    def get_folder_paths(self, kind):
        return [str(self.root / kind)] if (self.root / kind).is_dir() else []

    def filter_files_content_types(self, names, _types):
        return list(names)


class _Req:
    def __init__(self, body=None, query=None, method="POST"):
        self._body = json.dumps(body).encode("utf-8") if body is not None else b""
        self.rel_url = types.SimpleNamespace(query=query or {})
        self.method = method

    async def read(self):
        return self._body


class _Nodes(types.ModuleType):
    def __init__(self):
        super().__init__("nodes")

        class _LoraLoader:
            def load_lora(self, model, clip, name, sm, sc):
                return (model, clip)

        self.LoraLoader = _LoraLoader
        self.NODE_CLASS_MAPPINGS = {}


class RouteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        saved = {}
        for name in ("folder_paths", "nodes", "aiohttp", "aiohttp.web", "server",
                     "cft_lora_picker", "cft_image_picker"):
            saved[name] = sys.modules.get(name)
        self._saved = saved
        self.addCleanup(self._restore)
        sys.modules["folder_paths"] = _FolderPaths(self.root)
        sys.modules["nodes"] = _Nodes()
        aiohttp, web = _aiohttp()
        sys.modules["aiohttp"] = aiohttp
        sys.modules["aiohttp.web"] = web
        self.routes = _Routes()
        server = types.ModuleType("server")
        server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=self.routes))
        sys.modules["server"] = server
        # 把插件拷到临时目录，避免状态写进仓库
        self.pkg_lora = self.root / "cft_lora_picker"
        shutil.copytree(LORA, self.pkg_lora, ignore=shutil.ignore_patterns("__pycache__", "data"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in [k for k in list(sys.modules) if k.startswith("cft_")]:
            sys.modules.pop(name, None)
        self.lora = importlib.import_module("cft_lora_picker")
        self.routes_lora = importlib.import_module("cft_lora_picker.server_routes")

    def _restore(self):
        for name, mod in self._saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def call(self, method, path, body=None, query=None):
        handler = self.routes.registered.get((method, path))
        self.assertIsNotNone(handler, "路由未注册：%s %s" % (method, path))
        return asyncio.run(handler(_Req(body, query, method)))

    # ---- 通用 ----

    def test_hello_and_settings(self):
        hello = self.call("GET", "/cft/hello")
        self.assertTrue(hello["data"]["ok"])
        self.assertEqual(hello["data"]["plugin"]["version"], self.lora.VERSION)
        settings = self.call("GET", "/cft/settings")
        self.assertEqual(settings["data"]["settings"]["preflight"], "warn")
        saved = self.call("POST", "/cft/settings", {"settings": {"preflight": "strict"}})
        self.assertEqual(saved["data"]["settings"]["preflight"], "strict")
        bad = self.call("POST", "/cft/settings", {"preflight": "nope"})
        self.assertEqual(bad["status"], 400)

    def test_presets_crud(self):
        created = self.call("POST", "/cft/presets", {"name": "人像", "items": [{"name": "a.safetensors"}]})
        self.assertTrue(created["data"]["ok"])
        preset_id = created["data"]["preset"]["id"]
        listed = self.call("GET", "/cft/presets")
        self.assertEqual([p["id"] for p in listed["data"]["items"]], [preset_id])
        renamed = self.call("POST", "/cft/presets/rename", {"id": preset_id, "name": "风景"})
        self.assertTrue(renamed["data"]["ok"])
        self.assertEqual(renamed["data"]["items"][0]["name"], "风景")
        deleted = self.call("POST", "/cft/presets/delete", {"id": preset_id})
        self.assertTrue(deleted["data"]["ok"])
        self.assertEqual(self.call("GET", "/cft/presets")["data"]["items"], [])

    def test_snapshots_roundtrip(self):
        created = self.call("POST", "/cft/snapshots",
                            {"workflow": {"nodes": [{"id": 1}]}, "label": "修复前"})
        snap = created["data"]["snapshot"]
        listed = self.call("GET", "/cft/snapshots")
        self.assertEqual(listed["data"]["items"][0]["id"], snap["id"])
        got = self.call("GET", "/cft/snapshots/get", query={"id": snap["id"]})
        self.assertEqual(got["data"]["snapshot"]["workflow"]["nodes"][0]["id"], 1)
        missing = self.call("GET", "/cft/snapshots/get", query={"id": "../../x"})
        self.assertEqual(missing["status"], 404)
        deleted = self.call("POST", "/cft/snapshots/delete", {"id": snap["id"]})
        self.assertTrue(deleted["data"]["ok"])

    def test_report_from_refs_and_workflow(self):
        good = self.root / "loras" / "ok.safetensors"
        good.write_bytes(b"x")
        sys.modules["folder_paths"].files["loras"]["ok.safetensors"] = str(good)
        out = self.call("POST", "/cft/report", {"refs": [
            {"type": "loras", "name": "missing.safetensors"},
            {"type": "loras", "name": "ok.safetensors"},
        ]})
        self.assertEqual(out["data"]["problems"], 1)
        self.assertIn("missing.safetensors", out["data"]["markdown"])
        wf = self.call("POST", "/cft/report", {"workflow": {"nodes": [
            {"id": 1, "type": "VAELoader", "widgets_values": ["vae.safetensors"]},
        ]}})
        self.assertEqual(wf["data"]["problems"], 0)
        self.assertEqual(wf["data"]["counts"]["unsupported"], 1)

    def test_queue_enqueue_and_list(self):
        self.routes_lora.queue.AUTOSTART = False
        self.addCleanup(setattr, self.routes_lora.queue, "AUTOSTART", True)
        enq = self.call("POST", "/cft/deps/queue", {"items": [
            {"model_id": "1", "version_id": "2", "file_ids": ["3"], "name": "m"}]})
        self.assertEqual(enq["data"]["added"], 1)
        listed = asyncio.run(self.routes.registered[("GET", "/cft/deps/queue")](
            _Req(None, None, "GET")))
        self.assertEqual(len(listed["data"]["items"]), 1)
        action = self.call("POST", "/cft/deps/queue/action", {"action": "cancel",
                                                              "id": enq["data"]["items"][0]["id"]})
        self.assertTrue(action["data"]["ok"])

    def test_cache_stats(self):
        cache = self.call("GET", "/cft/cache")
        self.assertTrue(cache["data"]["ok"])
        self.assertIn("files", cache["data"]["stats"])

    def test_translate_failure_is_not_reported_as_translation(self):
        bridge = self.routes_lora.desktop_bridge
        with patch.object(bridge, "_rpc", return_value='{"ok": false, "items": ["Hello"], "msg": "translation.failed"}'):
            ok, data = bridge.translate(["Hello"])
        self.assertFalse(ok)
        self.assertIn("翻译服务不可用", data)

        with patch.object(bridge, "translate", return_value=(False, "翻译服务不可用")):
            route = self.call("POST", "/cft/translate", {"texts": ["Hello"]})
        self.assertFalse(route["data"]["ok"])
        self.assertFalse(route["data"]["desktop"])
        self.assertEqual(route["data"]["msg"], "翻译服务不可用")

    def test_translate_success_returns_items(self):
        bridge = self.routes_lora.desktop_bridge
        with patch.object(bridge, "translate", return_value=(True, ["你好"])):
            route = self.call("POST", "/cft/translate", {"texts": ["Hello"]})
        self.assertTrue(route["data"]["ok"])
        self.assertEqual(route["data"]["items"], ["你好"])

    def test_translate_rejects_invalid_payloads(self):
        for payload in ({"texts": "Hello"}, {"texts": []}, {"texts": ["a"] * 21},
                        {"texts": [1]}, {"texts": ["Hello", None]}, {"texts": ["x" * 4001]}):
            with self.subTest(payload=str(payload)[:40]):
                route = self.call("POST", "/cft/translate", payload)
                self.assertEqual(route["status"], 400)
                self.assertFalse(route["data"]["ok"])

    def test_translate_bridge_rejects_malformed_partial(self):
        bridge = self.routes_lora.desktop_bridge
        cases = [
            {"ok": True, "items": ["你好"]},
            {"ok": True, "items": ["你好", 1]},
            {"ok": False, "items": ["你好", "World"], "failed": True, "failed_indexes": [1]},
            {"ok": False, "items": ["你好", "World"], "failed": 1, "failed_indexes": [0, 0]},
            {"ok": False, "items": ["你好", "World"], "failed": 1, "failed_indexes": [2]},
            {"ok": False, "items": ["你好", "World"], "failed": 1, "failed_indexes": [1, 0]},
            {"ok": False, "items": ["你好", "World"], "failed": 0, "failed_indexes": []},
            {"ok": False, "items": ["你好", "World"], "failed": 2, "failed_indexes": [0, 1]},
            {"ok": False, "items": "你好", "failed": 1, "failed_indexes": [1]},
        ]
        for raw in cases:
            with self.subTest(raw=raw), patch.object(bridge, "_rpc", return_value=json.dumps(raw)):
                ok, data = bridge.translate(["Hello", "World"])
                self.assertFalse(ok)
                self.assertIsInstance(data, str)
                self.assertTrue("翻译返回格式异常" in data or "翻译服务不可用" in data)

    def test_translate_route_ignores_malformed_partial_meta(self):
        bridge = self.routes_lora.desktop_bridge
        cases = [
            {"partial": True, "failed": 1, "failed_indexes": [0, 0]},
            {"partial": True, "failed": 2, "failed_indexes": [0, 1]},
            {"partial": True, "failed": True, "failed_indexes": [1]},
            {"partial": True, "failed": 1, "failed_indexes": [2]},
            {"partial": True, "failed": 1},
        ]
        for meta in cases:
            with self.subTest(meta=meta), patch.object(
                    bridge, "translate", return_value=(True, ["你好", "World"], meta)):
                route = self.call("POST", "/cft/translate", {"texts": ["Hello", "World"]})
                self.assertTrue(route["data"]["ok"])
                self.assertNotIn("partial", route["data"])
                self.assertNotIn("failed_indexes", route["data"])
                self.assertEqual(route["data"]["items"], ["你好", "World"])

    def test_translate_partial_failure_returns_items_and_failed_count(self):
        bridge = self.routes_lora.desktop_bridge
        partial = {"ok": False, "items": ["你好", "World"], "failed": 1,
                   "failed_indexes": [1], "msg": "translation.partial"}
        with patch.object(bridge, "_rpc", return_value=json.dumps(partial)):
            ok, data, meta = bridge.translate(["Hello", "World"])
        self.assertTrue(ok)
        self.assertEqual(data, ["你好", "World"])
        self.assertEqual(meta, {"partial": True, "failed": 1, "failed_indexes": [1]})
        with patch.object(bridge, "translate",
                          return_value=(True, ["你好", "World"],
                                        {"partial": True, "failed": 1, "failed_indexes": [1]})):
            route = self.call("POST", "/cft/translate", {"texts": ["Hello", "World"]})
        self.assertTrue(route["data"]["ok"])
        self.assertEqual(route["data"]["items"], ["你好", "World"])
        self.assertTrue(route["data"]["partial"])
        self.assertEqual(route["data"]["failed"], 1)
        self.assertEqual(route["data"]["failed_indexes"], [1])

    def _add_lora(self, rel="white_dragon.safetensors"):
        path = self.root / "loras" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"weights")
        sys.modules["folder_paths"].files["loras"][rel] = str(path)
        self.routes_lora.scanner._MEMO.clear()
        return path

    def test_loras_exposes_gallery_count(self):
        path = self._add_lora("gallery_lora.safetensors")
        trunk = path.with_suffix("")
        Path(str(trunk) + "_gallery_001.jpg").write_bytes(b"jpg")
        Path(str(trunk) + "_gallery.json").write_text(json.dumps({
            "v": 1, "items": [{"file": "gallery_lora_gallery_001.jpg", "status": "downloaded"}],
        }), encoding="utf-8")
        self.routes_lora.scanner._MEMO.clear()
        with patch.object(self.routes_lora.desktop_bridge, "get_enrichment",
                          return_value={"ok": False, "favorites": [], "updates": {}, "proxy": ""}):
            route = self.call("GET", "/cft/loras")
        item = next(it for it in route["data"]["items"] if it["name"] == "gallery_lora.safetensors")
        self.assertEqual(item["n_gallery"], 1)
        self.assertEqual(item["n_imgs"], 1)

    def test_refcases_matches_reference_library_items(self):
        self._add_lora("white_dragon.safetensors")
        bridge = self.routes_lora.desktop_bridge
        payload = {"ok": True, "items": [
            {"image_id": 11, "filename": "a.png", "collection": "收藏", "base_model": "SDXL",
             "prompt": "white dragon girl", "saved_at": 100,
             "loras": [{"name": "White_Dragon_Girl", "weight": 0.8}]},
            {"image_id": 12, "filename": "b.png", "prompt": "other", "saved_at": 200,
             "loras": [{"name": "unrelated_lora"}]},
        ]}
        with patch.object(bridge, "reference_items", return_value=payload) as mocked:
            route = self.call("GET", "/cft/refcases",
                              query={"p": self.routes_lora._b64e("white_dragon.safetensors")})
        self.assertTrue(route["data"]["ok"])
        self.assertEqual([it["image_id"] for it in route["data"]["items"]], [11])
        self.assertEqual(route["data"]["items"][0]["prompt"], "white dragon girl")
        self.assertTrue(mocked.called)
        with patch.object(bridge, "reference_items", return_value=None):
            offline = self.call("GET", "/cft/refcases",
                                query={"p": self.routes_lora._b64e("white_dragon.safetensors")})
        self.assertFalse(offline["data"]["ok"])
        self.assertFalse(offline["data"]["desktop"])
        missing = self.call("GET", "/cft/refcases",
                            query={"p": self.routes_lora._b64e("nope.safetensors")})
        self.assertEqual(missing["status"], 404)

    def test_refthumb_proxies_bytes_and_offline_404(self):
        self._add_lora("white_dragon.safetensors")
        bridge = self.routes_lora.desktop_bridge
        p = self.routes_lora._b64e("white_dragon.safetensors")
        with patch.object(bridge, "reference_thumbnail", return_value=b"\xff\xd8\xff\xd9"):
            ok = self.call("GET", "/cft/refthumb", query={"p": p, "id": "11"})
        self.assertEqual(ok["status"], 200)
        self.assertEqual(ok["body"], b"\xff\xd8\xff\xd9")
        self.assertEqual(ok["content_type"], "image/jpeg")
        with patch.object(bridge, "reference_thumbnail", return_value=None):
            gone = self.call("GET", "/cft/refthumb", query={"p": p, "id": "11"})
        self.assertEqual(gone["status"], 404)
        bad = self.call("GET", "/cft/refthumb", query={"p": p, "id": "0"})
        self.assertEqual(bad["status"], 400)


class ImageRouteTests(RouteTests):
    def setUp(self):
        super().setUp()
        self.pkg_img = self.root / "cft_image_picker"
        shutil.copytree(IMG, self.pkg_img, ignore=shutil.ignore_patterns("__pycache__", "data"))
        for name in [k for k in list(sys.modules) if k.startswith("cft_image_picker")]:
            sys.modules.pop(name, None)
        pkg_mod = types.ModuleType("cft_image_picker")
        pkg_mod.__path__ = [str(self.pkg_img)]
        pkg_mod.VERSION = "0.6.0"
        sys.modules["cft_image_picker"] = pkg_mod
        self.img = pkg_mod
        self.routes_img = importlib.import_module("cft_image_picker.server_routes")
        self.routes_img.register_routes()

    def test_hello_and_output_library(self):
        hello = self.call("GET", "/cftimg/hello")
        self.assertEqual(hello["data"]["plugin"]["version"], self.img.VERSION)
        (self.root / "output" / "a.png").write_bytes(b"x" * 12)
        lib = self.call("GET", "/cftimg/library", query={"src": "output"})
        self.assertEqual(lib["data"]["src"], "output")
        self.assertEqual(lib["data"]["total"], 1)
        self.assertEqual(lib["data"]["items"][0]["src"], "output")

    def test_translate_rejects_invalid_payloads(self):
        for payload in ({"texts": "Hello"}, {"texts": []}, {"texts": ["a"] * 21},
                        {"texts": [1]}, {"texts": ["x" * 4001]}):
            with self.subTest(payload=str(payload)[:40]):
                route = self.call("POST", "/cftimg/translate", payload)
                self.assertEqual(route["status"], 400)
                self.assertFalse(route["data"]["ok"])

    def test_collect_missing_file_is_explicit(self):
        out = self.call("POST", "/cftimg/collect", {"items": [
            {"src": "output", "id": "missing.png"}]})
        self.assertTrue(out["data"]["ok"])
        self.assertEqual(out["data"]["saved"], 0)
        self.assertEqual(out["data"]["results"][0]["reason"], "missing")

    def test_output_meta_reads_png_prompt_graph(self):
        from PIL import Image, PngImagePlugin
        graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "m.safetensors"}},
            "2": {"class_type": "LoraLoaderModelOnly",
                  "inputs": {"model": ["1", 0], "lora_name": "style\\a.safetensors",
                             "strength_model": 0.7}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "a cat"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry"}},
            "5": {"class_type": "KSampler",
                  "inputs": {"seed": 42, "steps": 8, "cfg": 2.5, "sampler_name": "euler",
                             "positive": ["3", 0], "negative": ["4", 0]}},
        }
        info = PngImagePlugin.PngInfo()
        info.add_text("prompt", json.dumps(graph, ensure_ascii=False))
        Image.new("RGB", (64, 48)).save(self.root / "output" / "gen.png", pnginfo=info)
        route = self.call("GET", "/cftimg/output_meta", query={"id": "gen.png"})
        data = route["data"]
        self.assertTrue(data["ok"])
        self.assertEqual((data["width"], data["height"]), (64, 48))
        self.assertEqual(data["prompt"], "a cat")
        self.assertEqual(data["negative"], "blurry")
        self.assertEqual(data["loras"], [{"name": "style\\a.safetensors", "weight": 0.7}])
        self.assertEqual((data["seed"], data["steps"], data["cfg"], data["sampler"]),
                         (42, 8, 2.5, "euler"))
        missing = self.call("GET", "/cftimg/output_meta", query={"id": "nope.png"})
        self.assertEqual(missing["status"], 404)


if __name__ == "__main__":
    unittest.main()
