# -*- coding: utf-8 -*-
"""全类型模型体检回归：工作流引用 → 本地文件 / 对照名侧车，以及桌面端搜索/下载透传。

用 stub 的 folder_paths 隔离真实 ComfyUI：临时目录造合成权重与 `.cft.json`，
不启动 ComfyUI、不联网、不碰真实模型库。
"""
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "comfyui_plugins" / "cft-lora-picker"


class _FolderPaths(types.ModuleType):
    """最小 folder_paths：类型 → 根目录 / 文件名列表 / 绝对路径。"""

    def __init__(self):
        super().__init__("folder_paths")
        self.roots = {}
        self.files = {}
        self.folder_names_and_paths = {}

    def add_type(self, kind, root):
        self.roots[kind] = str(root)
        self.files.setdefault(kind, {})
        self.folder_names_and_paths[kind] = ([str(root)], set())

    def add(self, kind, rel, path):
        self.files[kind][rel] = str(path)

    def get_filename_list(self, kind):
        return list(self.files.get(kind) or {})

    def get_full_path(self, kind, rel):
        return (self.files.get(kind) or {}).get(rel)

    def get_folder_paths(self, kind):
        root = self.roots.get(kind)
        return [root] if root else []


class ModelHealthTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.folder_paths = _FolderPaths()
        self._saved = {k: sys.modules.get(k) for k in
                       ("folder_paths", "nodes", "cft_lora_picker",
                        "cft_lora_picker.scanner", "cft_lora_picker.model_health",
                        "cft_lora_picker.desktop_bridge")}
        sys.modules["folder_paths"] = self.folder_paths
        core = types.ModuleType("nodes")

        class _LoraLoader:
            def load_lora(self, model, clip, name, sm, sc):
                return (model, clip)

        core.LoraLoader = _LoraLoader
        sys.modules["nodes"] = core

        pkg = self.root / "cft_lora_picker"
        shutil.copytree(PLUGIN, pkg, ignore=shutil.ignore_patterns("__pycache__"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in ("cft_lora_picker", "cft_lora_picker.scanner",
                     "cft_lora_picker.model_health", "cft_lora_picker.desktop_bridge"):
            sys.modules.pop(name, None)
        self.pkg = importlib.import_module("cft_lora_picker")
        self.health = importlib.import_module("cft_lora_picker.model_health")
        self.scanner = importlib.import_module("cft_lora_picker.scanner")
        self.bridge = importlib.import_module("cft_lora_picker.desktop_bridge")
        self.loras = self.root / "loras"
        self.checkpoints = self.root / "checkpoints"
        self.loras.mkdir()
        self.checkpoints.mkdir()
        self.folder_paths.add_type("loras", self.loras)
        self.folder_paths.add_type("checkpoints", self.checkpoints)

    def tearDown(self):
        for name, mod in self._saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def add_model(self, kind, rel, sidecar=None):
        root = self.loras if kind == "loras" else self.checkpoints
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic-weights")
        if sidecar is not None:
            trunk = os.path.splitext(str(path))[0]
            Path(trunk + ".cft.json").write_text(json.dumps(sidecar, ensure_ascii=False),
                                                 encoding="utf-8")
        self.folder_paths.add(kind, rel, path)
        self.scanner._MEMO.clear()
        return path

    # ---- 判定 ----

    def test_exact_local_name_is_ok(self):
        self.add_model("checkpoints", "SDXL/base.safetensors")
        result = self.health.resolve("checkpoints", "SDXL/base.safetensors")
        self.assertEqual(result["status"], "ok")

    def test_sidecar_alias_resolves_renamed_checkpoint(self):
        self.add_model("checkpoints", "SDXL/风格模型.safetensors", sidecar={
            "source_name": "style_v2", "name_zh": "风格模型",
            "aliases": ["style_v2.safetensors", "style-v2"],
        })
        self.assertEqual(self.health.resolve("checkpoints", "style_v2.safetensors"),
                         {"status": "alias", "to": "SDXL/风格模型.safetensors"})
        # 归一化口径：分隔符/大小写/扩展名都不影响
        self.assertEqual(self.health.resolve("checkpoints", "STYLE_v2")["status"], "alias")

    def test_two_matches_are_ambiguous_not_guessed(self):
        self.add_model("checkpoints", "A/same.safetensors", sidecar={"aliases": ["shared_name"]})
        self.add_model("checkpoints", "B/same2.safetensors", sidecar={"aliases": ["shared_name"]})
        result = self.health.resolve("checkpoints", "shared-name.safetensors")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(sorted(result["hits"]), ["A/same.safetensors", "B/same2.safetensors"])

    def test_missing_and_unsupported(self):
        self.add_model("checkpoints", "A/known.safetensors")
        self.assertEqual(self.health.resolve("checkpoints", "gone.safetensors")["status"], "missing")
        self.assertEqual(self.health.resolve("not_a_folder", "x")["status"], "unsupported")
        self.assertEqual(self.health.resolve("checkpoints", "  ")["status"], "empty")

    def _register(self, kind, rel):
        root = self.root / kind
        root.mkdir(exist_ok=True)
        path = root / rel
        path.write_bytes(b"synthetic-weights")
        self.folder_paths.add_type(kind, root)
        self.folder_paths.add(kind, rel, path)

    def test_legacy_folder_names_fall_back_to_registered_aliases(self):
        """老版本 ComfyUI 只注册 clip / unet 时，text_encoders / diffusion_models 仍能判定。"""
        self._register("clip", "t5xxl.safetensors")
        self._register("unet", "flux1-dev.safetensors")
        self.assertTrue(self.health.supported("text_encoders"))
        self.assertTrue(self.health.supported("unet"))
        self.assertEqual(self.health.resolve("text_encoders", "t5xxl.safetensors")["status"], "ok")
        self.assertEqual(self.health.resolve("diffusion_models", "flux1-dev.safetensors")["status"], "ok")
        self.assertEqual(self.health.resolve("text_encoders", "gone.safetensors")["status"], "missing")

    def test_new_folder_names_fall_back_from_legacy_aliases(self):
        """反过来：只注册 text_encoders / diffusion_models 时，clip / unet 也能判定。"""
        self._register("text_encoders", "t5xxl.safetensors")
        self._register("diffusion_models", "flux1-dev.safetensors")
        self.assertEqual(self.health.resolve("clip", "t5xxl.safetensors")["status"], "ok")
        self.assertEqual(self.health.resolve("unet", "flux1-dev.safetensors")["status"], "ok")
        self.assertEqual(self.health.resolve("unet", "gone.safetensors")["status"], "missing")

    def test_stale_sidecar_for_deleted_model_is_ignored(self):
        path = self.checkpoints / "A" / "deleted.safetensors"
        path.parent.mkdir(parents=True, exist_ok=True)
        Path(os.path.splitext(str(path))[0] + ".cft.json").write_text(
            json.dumps({"aliases": ["old_name"]}), encoding="utf-8")
        self.assertFalse(path.exists())
        self.assertEqual(self.health.resolve("checkpoints", "old_name")["status"], "missing")

    def test_lora_alias_uses_scanner_rich_index(self):
        self.add_model("loras", "中文/白龙娘.safetensors", sidecar={
            "source_name": "white_dragon_girl", "aliases": ["white_dragon_girl.safetensors"],
        })
        result = self.health.resolve("loras", "White_Dragon_Girl.safetensors")
        self.assertEqual(result["status"], "alias")
        self.assertEqual(result["to"], "中文/白龙娘.safetensors")

    def test_civitai_info_name_also_matches_loras(self):
        self.add_model("loras", "中文/白龙娘.safetensors", sidecar={"name_zh": "白龙娘"})
        trunk = os.path.splitext(str(self.loras / "中文/白龙娘.safetensors"))[0]
        Path(trunk + ".civitai.info").write_text(json.dumps({
            "name": "White Dragon Girl Chat GPT", "files": [{"name": "wdg_v2.safetensors"}],
        }, ensure_ascii=False), encoding="utf-8")
        self.scanner._MEMO.clear()
        result = self.health.resolve("loras", "wdg_v2.safetensors")
        self.assertEqual(result["status"], "alias")
        self.assertEqual(result["to"], "中文/白龙娘.safetensors")

    def test_resolve_many_keeps_order_and_type(self):
        self.add_model("checkpoints", "known.safetensors")
        self.add_model("loras", "中文/白龙娘.safetensors", sidecar={"aliases": ["wdg"]})
        out = self.health.resolve_many([
            {"type": "checkpoints", "name": "known.safetensors"},
            {"type": "loras", "name": "wdg"},
            {"type": "checkpoints", "name": "gone.safetensors"},
        ])
        self.assertEqual([r["status"] for r in out], ["ok", "alias", "missing"])
        self.assertEqual([r["type"] for r in out], ["checkpoints", "loras", "checkpoints"])
        self.assertEqual(out[1]["to"], "中文/白龙娘.safetensors")

    # ---- 桌面端透传（不联网：mock _rpc） ----

    def test_search_candidates_passes_through_desktop_payload(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append((method, args, timeout))
            return {"ok": True, "query": "wdg", "items": [{"id": 1, "name": "WDG"}]}

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        try:
            ok, payload = self.bridge.search_candidates("wdg", 8, False, "LORA")
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(payload["items"][0]["name"], "WDG")
        self.assertEqual(calls[0][0], "search_model_candidates")
        self.assertEqual(calls[0][1], ["wdg", 8, False, "LORA"])

    def test_search_candidates_passes_cursor_and_falls_back_for_old_desktop(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append(list(args or []))
            if len(args or []) > 4:
                raise TypeError("search_model_candidates() takes 5 positional arguments")
            return {"ok": True, "items": [{"id": 1}], "next_cursor": ""}

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        try:
            ok, payload = self.bridge.search_candidates("wdg", 8, False, "LORA", "20")
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(calls[0], ["wdg", 8, False, "LORA", "", "20", ""])  # 新桌面端（含 sort）
        self.assertEqual(calls[-1], ["wdg", 8, False, "LORA"])               # 旧桌面端只剩 4 参
        self.assertEqual(payload["items"][0]["id"], 1)

    def test_search_candidates_passes_sort_and_keeps_fallback(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append(list(args or []))
            return {"ok": True, "items": [], "next_cursor": ""}

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        try:
            ok, _payload = self.bridge.search_candidates("wdg", 12, False, "LORA", "", "Most Downloaded")
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(calls[0], ["wdg", 12, False, "LORA", "", "", "Most Downloaded"])

    def test_task_status_filters_ids_and_trims_fields(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append(method)
            return [
                {"task_id": "t1", "filename": "a.safetensors", "status": "downloading",
                 "progress": 42.5, "speed": 1000, "eta_s": 3, "error": "", "dest_dir": "",
                 "routed_dir": "", "model_id": "1", "version_id": "2", "extra": "drop me"},
                {"task_id": "t2", "filename": "b.safetensors", "status": "done", "progress": 100},
            ]

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        try:
            ok, data = self.bridge.task_status(["t1"])
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(calls[0], "get_tasks")
        self.assertEqual([t["task_id"] for t in data["tasks"]], ["t1"])
        self.assertEqual(data["tasks"][0]["progress"], 42.5)
        self.assertNotIn("extra", data["tasks"][0])

    def test_task_status_empty_and_offline(self):
        ok, data = self.bridge.task_status([])
        self.assertTrue(ok)
        self.assertEqual(data["tasks"], [])

        def broken_rpc(*_a, **_kw):
            raise OSError("connection refused")

        original = self.bridge._rpc
        self.bridge._rpc = broken_rpc
        try:
            ok, msg = self.bridge.task_status(["t1"])
        finally:
            self.bridge._rpc = original
        self.assertFalse(ok)
        self.assertIn("桌面端未运行", msg)

    def test_resolve_local_parses_desktop_json(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append((method, args))
            return json.dumps({"ok": True, "items": [
                {"local": True, "local_name": "SDXL/base.safetensors"}]})

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        try:
            ok, data = self.bridge.resolve_local([{"name": "base.safetensors", "version_id": "2"}])
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(calls[0][0], "resolve_model_dependencies")
        self.assertEqual(data["items"][0]["local_name"], "SDXL/base.safetensors")

    def test_search_and_download_report_desktop_offline(self):
        def broken_rpc(*_a, **_kw):
            raise OSError("connection refused")

        original = self.bridge._rpc
        self.bridge._rpc = broken_rpc
        try:
            ok, msg = self.bridge.search_candidates("x")
            self.assertFalse(ok)
            self.assertIn("桌面端未运行", msg)
            ok, msg = self.bridge.download_dependencies([{"model_id": 1, "version_id": 2}])
            self.assertFalse(ok)
            self.assertIn("桌面端未运行", msg)
            ok, msg = self.bridge.download_dependencies([])
            self.assertFalse(ok)
            self.assertIn("不能为空", msg)
        finally:
            self.bridge._rpc = original

    def test_download_dependencies_forwards_selected_items(self):
        calls = []

        def fake_rpc(method, args=None, timeout=2.0):
            calls.append((method, args))
            return {"ok": True, "items": [{"ok": True, "task_id": "t1"}], "task_ids": ["t1"]}

        original = self.bridge._rpc
        self.bridge._rpc = fake_rpc
        items = [{"model_id": 10, "version_id": 20, "file_ids": [30]}]
        try:
            ok, payload = self.bridge.download_dependencies(items)
        finally:
            self.bridge._rpc = original
        self.assertTrue(ok)
        self.assertEqual(payload["task_ids"], ["t1"])
        self.assertEqual(calls[0][0], "download_model_dependencies")
        self.assertEqual(calls[0][1], [items])


if __name__ == "__main__":
    unittest.main()
