# -*- coding: utf-8 -*-
"""cft-image-picker 新增能力回归：output 目录枚举 / 路径安全 / 设置。"""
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
PLUGIN = ROOT / "comfyui_plugins" / "cft-image-picker"


class _FolderPaths(types.ModuleType):
    def __init__(self, output_dir):
        super().__init__("folder_paths")
        self.output_dir = str(output_dir)
        self.user_dir = str(Path(output_dir).parent / "user")
        Path(self.user_dir).mkdir(parents=True, exist_ok=True)

    def get_output_directory(self):
        return self.output_dir

    def get_user_directory(self):
        return self.user_dir

    def get_input_directory(self):
        return str(Path(self.output_dir).parent / "input")

    def get_filename_list(self, _kind):
        return []


class OutputTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.out = self.root / "output"
        (self.out / "sub").mkdir(parents=True)
        for name, data in (("b.png", b"x" * 30), ("a.jpg", b"y" * 10)):
            (self.out / name).write_bytes(data)
        (self.out / "sub" / "c.webp").write_bytes(b"z" * 20)
        (self.out / "notes.txt").write_text("nope", encoding="utf-8")
        self._saved = {k: sys.modules.get(k) for k in
                       ("folder_paths", "cft_image_picker", "cft_image_picker.output_source",
                        "cft_image_picker.state")}
        sys.modules["folder_paths"] = _FolderPaths(self.out)
        pkg = self.root / "cft_image_picker"
        shutil.copytree(PLUGIN, pkg, ignore=shutil.ignore_patterns("__pycache__", "data"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in list(self._saved):
            if name.startswith("cft_image_picker"):
                sys.modules.pop(name, None)
        pkg_mod = types.ModuleType("cft_image_picker")
        pkg_mod.__path__ = [str(pkg)]
        pkg_mod.VERSION = "0.6.0"
        sys.modules["cft_image_picker"] = pkg_mod
        self.output = importlib.import_module("cft_image_picker.output_source")
        self.state = importlib.import_module("cft_image_picker.state")

    def tearDown(self):
        for name, mod in self._saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def test_lists_only_images_sorted_by_mtime(self):
        os.utime(self.out / "a.jpg", (1000, 1000))
        os.utime(self.out / "b.png", (2000, 2000))
        os.utime(self.out / "sub" / "c.webp", (3000, 3000))
        total, rows, _capped = self.output.list_images(sort="time_desc")
        self.assertEqual(total, 3)
        self.assertEqual([r["rel"] for r in rows], ["sub/c.webp", "b.png", "a.jpg"])
        total, rows, _capped = self.output.list_images(sort="name_asc")
        self.assertEqual([r["rel"] for r in rows], ["a.jpg", "b.png", "sub/c.webp"])
        total, rows, _capped = self.output.list_images(q="sub", page=1, page_size=1)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["rel"], "sub/c.webp")

    def test_pagination(self):
        total, rows, _capped = self.output.list_images(page=2, page_size=2, sort="name_asc")
        self.assertEqual(total, 3)
        self.assertEqual(len(rows), 1)

    def test_resolve_rejects_escape(self):
        self.assertIsNotNone(self.output.resolve("a.jpg"))
        self.assertIsNotNone(self.output.resolve("sub/c.webp"))
        for bad in ("", "../a.jpg", "sub/../../a.jpg", "/etc/passwd", "notes.txt",
                    "missing.png", None):
            self.assertIsNone(self.output.resolve(bad), bad)

    def test_public_row_shape(self):
        _total, rows, _capped = self.output.list_images(q="a.jpg")
        row = self.output.public_row(rows[0])
        self.assertEqual(row["src"], "output")
        self.assertEqual(row["image_id"], "a.jpg")
        self.assertEqual(row["path"], "a.jpg")
        self.assertTrue(row["preview"].startswith("/cftimg/preview?src=output&id="))
        self.assertEqual(row["size"], 10)

    def test_read_meta_parses_sampler_custom_and_prompt_field(self):
        from PIL import Image, PngImagePlugin
        graph = {
            "1": {"class_type": "TextEncodeQwenImage21",
                  "inputs": {"prompt": "neon city", "negative_prompt": ""}},
            "2": {"class_type": "TextEncodeQwenImage21",
                  "inputs": {"prompt": "", "negative_prompt": ""}},
            "3": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "4": {"class_type": "SamplerCustom",
                  "inputs": {"noise_seed": 7, "cfg": 1.0, "positive": ["1", 0],
                             "negative": ["2", 0], "sampler": ["3", 0]}},
        }
        info = PngImagePlugin.PngInfo()
        info.add_text("prompt", json.dumps(graph))
        Image.new("RGB", (32, 32)).save(self.out / "q.png", pnginfo=info)
        meta = self.output.read_meta("q.png")
        self.assertTrue(meta["ok"])
        self.assertEqual(meta["prompt"], "neon city")
        self.assertEqual(meta["negative"], "")
        self.assertEqual(meta["seed"], 7)
        self.assertEqual(meta["sampler"], "euler")
        self.assertIsNone(meta["steps"])
        Image.new("RGB", (8, 8)).save(self.out / "plain.png")
        plain = self.output.read_meta("plain.png")
        self.assertTrue(plain["ok"])
        self.assertEqual(plain["prompt"], "")
        self.assertEqual(plain["loras"], [])
        self.assertFalse(self.output.read_meta("missing.png")["ok"])

    def test_read_meta_negative_slot_of_same_node(self):
        from PIL import Image, PngImagePlugin
        graph = {
            "5": {"class_type": "TextEncodeQwenImage21",
                  "inputs": {"prompt": "只把台灯关掉", "negative_prompt": ""}},
            "8": {"class_type": "SamplerCustom",
                  "inputs": {"noise_seed": 9, "cfg": 1.0, "positive": ["5", 0],
                             "negative": ["5", 1], "sampler": ["6", 0]}},
        }
        info = PngImagePlugin.PngInfo()
        info.add_text("prompt", json.dumps(graph, ensure_ascii=False))
        Image.new("RGB", (16, 16)).save(self.out / "same.png", pnginfo=info)
        same = self.output.read_meta("same.png")
        self.assertEqual(same["prompt"], "只把台灯关掉")
        self.assertEqual(same["negative"], "")

    def test_settings_defaults_and_validation(self):
        cfg = self.state.config()
        self.assertEqual(cfg["output_page_size"], 60)
        self.assertEqual(cfg["compare"], 4)
        cfg = self.state.update_config({"output_page_size": 5, "compare": 2})
        self.assertEqual(cfg["output_page_size"], 12)
        self.assertEqual(cfg["compare"], 2)
        cfg = self.state.update_config({"compare": 3})
        self.assertEqual(cfg["compare"], 4)


if __name__ == "__main__":
    unittest.main()
