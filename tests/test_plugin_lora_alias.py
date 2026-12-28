# -*- coding: utf-8 -*-
"""cft-lora-picker 对照名回归：导入英文工作流后，中文改名的本地 LoRA 必须仍能对上。

用 stub 的 folder_paths / ComfyUI nodes 隔离真实环境：只在临时目录造合成权重，
不启动 ComfyUI、不联网、不读真实模型库。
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


def _install_stubs(files):
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_filename_list = lambda _kind: list(files)
    folder_paths.get_full_path = lambda _kind, rel: files.get(rel)
    sys.modules["folder_paths"] = folder_paths

    calls = []
    core = types.ModuleType("nodes")

    class _LoraLoader:
        def load_lora(self, model, clip, name, sm, sc):
            calls.append((name, sm, sc))
            return (model, clip)

    core.LoraLoader = _LoraLoader
    sys.modules["nodes"] = core
    return calls


class LoraAliasTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.loras = self.root / "loras"
        self.loras.mkdir()
        self.files = {}
        self.calls = _install_stubs(self.files)
        self._saved_modules = {k: sys.modules.get(k)
                               for k in ("nodes", "folder_paths", "cft_lora_picker",
                                         "cft_lora_picker.scanner", "cft_lora_picker.nodes")}
        pkg = self.root / "cft_lora_picker"
        shutil.copytree(PLUGIN, pkg, ignore=shutil.ignore_patterns("__pycache__"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in ("cft_lora_picker", "cft_lora_picker.scanner", "cft_lora_picker.nodes"):
            sys.modules.pop(name, None)
        self.pkg = importlib.import_module("cft_lora_picker")
        self.scanner = importlib.import_module("cft_lora_picker.scanner")
        self.nodes = importlib.import_module("cft_lora_picker.nodes")

    def tearDown(self):
        for name, mod in self._saved_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def add_lora(self, filename, info=None, cft=None):
        path = self.loras / filename
        path.write_bytes(b"synthetic-weights")
        trunk = os.path.splitext(str(path))[0]
        if info is not None:
            Path(trunk + ".civitai.info").write_text(json.dumps(info, ensure_ascii=False),
                                                     encoding="utf-8")
        if cft is not None:
            Path(trunk + ".cft.json").write_text(json.dumps(cft, ensure_ascii=False),
                                                 encoding="utf-8")
        self.files[filename] = str(path)
        self.scanner._MEMO.clear()
        return path

    def renamed_fixture(self):
        return self.add_lora(
            "Qwen2.1-白龙娘.safetensors",
            {"name": "White Dragon Girl",
             "files": [{"name": "white_dragon_girl_v2.safetensors"}]},
            {"name_zh": "白龙娘", "aliases": ["white_dragon_girl.safetensors"]})

    def test_every_name_form_resolves_to_the_chinese_file(self):
        target = "Qwen2.1-白龙娘.safetensors"
        self.renamed_fixture()
        for probe in ("white_dragon_girl.safetensors", "White Dragon Girl",
                      "white_dragon_girl_v2.safetensors", "白龙娘", target):
            self.assertEqual(self.scanner.resolve_alias(probe), [target], probe)

    def test_entry_keeps_english_display_and_chinese_label(self):
        self.renamed_fixture()
        entry = next(e for e in self.scanner.list_loras()
                     if e["name"] == "Qwen2.1-白龙娘.safetensors")
        self.assertEqual(entry["display"], "White Dragon Girl")
        self.assertEqual(entry["name_zh"], "白龙娘")
        self.assertEqual(entry["display_zh"], "白龙娘")
        self.assertIn("white_dragon_girl_v2.safetensors", entry["aliases"])

    def test_gallery_archive_images_join_previews_in_manifest_order(self):
        path = self.add_lora("gallery_lora.safetensors", {"name": "Gallery LoRA"})
        trunk = os.path.splitext(str(path))[0]
        Path(trunk + "_gallery_001.jpg").write_bytes(b"jpg1")
        Path(trunk + "_gallery_002.jpg").write_bytes(b"jpg2")
        Path(trunk + "_gallery_003.mp4").write_bytes(b"mp4")
        Path(trunk + "_gallery.json").write_text(json.dumps({
            "v": 1, "items": [
                {"file": "gallery_lora_gallery_002.jpg", "status": "downloaded"},
                {"file": "gallery_lora_gallery_003.mp4", "status": "downloaded"},
                {"file": "gallery_lora_gallery_001.jpg", "status": "downloaded"},
            ]}, ensure_ascii=False), encoding="utf-8")
        self.scanner._MEMO.clear()
        entry = next(e for e in self.scanner.list_loras()
                     if e["name"] == "gallery_lora.safetensors")
        self.assertEqual(entry["n_gallery"], 2)
        local, _remote = self.scanner.preview_sources("gallery_lora.safetensors")
        self.assertEqual([os.path.basename(p) for p in local[-2:]],
                         ["gallery_lora_gallery_002.jpg", "gallery_lora_gallery_001.jpg"])
        self.assertTrue(all(not p.endswith(".mp4") for p in local))

    def test_gallery_previews_fall_back_to_glob_without_manifest(self):
        path = self.add_lora("glob_lora.safetensors", {"name": "Glob LoRA"})
        trunk = os.path.splitext(str(path))[0]
        Path(trunk + "_gallery_001.jpg").write_bytes(b"jpg1")
        Path(trunk + "_gallery_002.png").write_bytes(b"png2")
        self.scanner._MEMO.clear()
        entry = next(e for e in self.scanner.list_loras()
                     if e["name"] == "glob_lora.safetensors")
        self.assertEqual(entry["n_gallery"], 2)

    def test_node_executes_imported_english_reference(self):
        self.renamed_fixture()
        node = self.nodes.CftLoraStack()
        self.calls.clear()
        node.load_loras(None, None, json.dumps(
            [{"name": "white_dragon_girl.safetensors", "sm": 0.8, "sc": 0.7}]))
        self.assertEqual(self.calls, [("Qwen2.1-白龙娘.safetensors", 0.8, 0.7)])

    def test_exact_name_still_wins(self):
        path = self.add_lora("plain_style.safetensors", {"name": "Plain Style"})
        node = self.nodes.CftLoraStack()
        self.calls.clear()
        node.load_loras(None, None, json.dumps([{"name": "plain_style.safetensors"}]))
        self.assertEqual(self.calls, [("plain_style.safetensors", 1.0, 1.0)])
        self.assertTrue(path.is_file())

    def test_two_files_claiming_the_same_alias_refuse_to_guess(self):
        self.add_lora("Qwen2.1-白龙娘.safetensors", {"name": "White Dragon Girl"},
                      {"aliases": ["shared_old_name.safetensors"]})
        self.add_lora("另一个白龙娘.safetensors", {"name": "White Dragon Girl 2"},
                      {"aliases": ["shared_old_name.safetensors"]})
        self.assertEqual(len(self.scanner.resolve_alias("shared_old_name.safetensors")), 2)
        node = self.nodes.CftLoraStack()
        with self.assertRaises(RuntimeError) as ctx:
            node.load_loras(None, None, json.dumps([{"name": "shared_old_name.safetensors"}]))
        self.assertIn("多个本地文件", str(ctx.exception))

    def test_unknown_reference_still_reports_missing(self):
        self.renamed_fixture()
        node = self.nodes.CftLoraStack()
        with self.assertRaises(RuntimeError) as ctx:
            node.load_loras(None, None, json.dumps([{"name": "not_here.safetensors"}]))
        self.assertIn("找不到", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
