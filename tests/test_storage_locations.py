# -*- coding: utf-8 -*-
"""存储位置巡检：只读、空间 unknown、只读/链接告警与重复配置。"""
import collections
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import storage_locations
import webui

Usage = collections.namedtuple("Usage", "total used free")


class LocationCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.base = base
        self.app = base / "app"
        self.models = base / "models"
        self.media = base / "media"
        self.archive = base / "archive"
        self.recovery = base / "recovery"
        self.comfy_root = base / "ComfyUI"
        self.comfy_models = self.comfy_root / "models"
        for p in (self.app, self.models, self.media, self.archive, self.recovery,
                  self.comfy_models, self.comfy_root / "custom_nodes"):
            p.mkdir(parents=True, exist_ok=True)
        self.cfg = {
            "models_dirs": [str(self.models)],
            "comfyui_models_root": str(self.comfy_models),
            "comfyui_root": str(self.comfy_root),
            "media_roots": [str(self.media)],
            "archive_dir": str(self.archive),
            "recovery_dir": str(self.recovery),
        }
        self.addCleanup(self._tmp.cleanup)

    def inspect(self, cfg=None):
        with patch.object(storage_locations.shutil, "disk_usage",
                          return_value=Usage(1000, 900, 100)):
            return storage_locations.inspect(cfg or self.cfg, str(self.app))

    def item(self, result, key):
        return {row["key"]: row for row in result["items"]}[key]


class InspectTests(LocationCase):
    def test_reports_existing_dirs_and_groups(self):
        before = sorted(os.listdir(str(self.base)))
        result = self.inspect()
        self.assertTrue(result["ok"])
        self.assertEqual(before, sorted(os.listdir(str(self.base))))    # 巡检不建任何目录
        model = self.item(result, "models-0")
        self.assertTrue(model["exists"] and model["is_dir"])
        self.assertTrue(model["writable"])
        self.assertFalse(model["reparse"])
        self.assertEqual((model["free_bytes"], model["total_bytes"]), (100, 1000))
        self.assertAlmostEqual(model["used_ratio"], 0.9)
        drive = os.path.splitdrive(os.path.abspath(str(self.models)))[0]
        if drive:
            self.assertEqual(model["volume"], drive.upper())
        self.assertEqual({g["group"] for g in result["groups"]},
                         {"models", "comfyui", "media", "backup", "app"})
        self.assertEqual(result["unconfigured"], [])
        self.assertEqual(self.item(result, "comfyui-root")["path"], str(self.comfy_root))

    def test_missing_dir_is_not_writable_and_unknown_space(self):
        missing = self.base / "missing"
        cfg = dict(self.cfg, models_dirs=[str(missing)])
        with patch.object(storage_locations.shutil, "disk_usage", side_effect=OSError("no space info")):
            result = storage_locations.inspect(cfg, str(self.app))
        row = self.item(result, "models-0")
        self.assertFalse(row["exists"])
        self.assertIsNone(row["writable"])
        self.assertIsNone(row["free_bytes"])
        self.assertIsNone(row["used_ratio"])
        self.assertTrue(any("不存在" in w for w in row["warnings"]))
        self.assertTrue(any("unknown" in w for w in row["warnings"]))
        self.assertFalse(missing.exists())

    def test_low_space_readonly_and_reparse_warnings(self):
        cfg = dict(self.cfg)
        with patch.object(storage_locations.shutil, "disk_usage",
                          return_value=Usage(1000, 990, 10)), \
             patch.object(storage_locations.image_gallery, "is_reparse_path",
                          side_effect=lambda p: os.path.normcase(os.path.abspath(p)) ==
                          os.path.normcase(os.path.abspath(str(self.models)))), \
             patch.object(storage_locations.os, "access",
                          side_effect=lambda p, mode: os.path.normcase(os.path.abspath(p)) !=
                          os.path.normcase(os.path.abspath(str(self.media)))):
            result = storage_locations.inspect(cfg, str(self.app))
        model = self.item(result, "models-0")
        self.assertTrue(model["reparse"])
        self.assertTrue(any("链接" in w or "junction" in w for w in model["warnings"]))
        self.assertTrue(any("5%" in w for w in model["warnings"]))
        media = self.item(result, "media-0")
        self.assertFalse(media["writable"])
        self.assertTrue(any("只读" in w for w in media["warnings"]))

    def test_duplicate_paths_and_same_volume(self):
        cfg = dict(self.cfg, models_dirs=[str(self.models), str(self.models)],
                   media_roots=[str(self.models)])
        result = self.inspect(cfg)
        self.assertEqual(len(result["duplicate_paths"]), 1)
        self.assertEqual(len(result["duplicate_paths"][0]["path_keys"]), 3)
        self.assertEqual(result["duplicate_paths"][0]["path"],
                         os.path.abspath(str(self.models)))
        keys = {key for group in result["same_volume"] for key in group["path_keys"]}
        self.assertIn("models-0", keys)
        self.assertIn("media-0", keys)
        self.assertTrue(any("重复路径" in w for w in result["warnings"]))

    def test_unset_optional_dirs_are_listed_as_unconfigured(self):
        cfg = dict(self.cfg, archive_dir="", recovery_dir="")
        result = self.inspect(cfg)
        self.assertIn("模型归档目录", result["unconfigured"])
        self.assertIn("恢复点目录", result["unconfigured"])
        self.assertNotIn("archive", {row["key"] for row in result["items"]})
        self.assertNotIn("recovery", {row["key"] for row in result["items"]})

    def test_relative_path_is_reported(self):
        cfg = dict(self.cfg, models_dirs=["relative/models"])
        result = self.inspect(cfg)
        row = self.item(result, "models-0")
        self.assertTrue(any("相对路径" in w for w in row["warnings"]))

    def test_missing_configured_comfyui_root_is_reported(self):
        missing = self.base / "no-comfy"
        cfg = dict(self.cfg, comfyui_root=str(missing))
        result = self.inspect(cfg)
        row = self.item(result, "comfyui-root")
        self.assertEqual(row["path"], os.path.abspath(str(missing)))
        self.assertFalse(row["exists"])
        self.assertTrue(any("不存在" in w for w in row["warnings"]))


class ApiTests(LocationCase):
    def test_api_returns_read_only_report(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = dict(self.cfg)
        with patch.object(config, "APP_DIR", str(self.app)), \
             patch.object(storage_locations.shutil, "disk_usage",
                          return_value=Usage(1000, 900, 100)):
            result = a.storage_locations()
        self.assertTrue(result["ok"])
        self.assertTrue(result["items"])
        self.assertTrue(any(row["key"] == "app-data" for row in result["items"]))
        self.assertIn("generated_at", result)


if __name__ == "__main__":
    unittest.main()
