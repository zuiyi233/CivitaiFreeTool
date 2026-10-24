# -*- coding: utf-8 -*-
"""依赖配方：纯标准库往返、去路径、去密钥、非法项不拖垮整份。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recipe
import webui


class RecipeUnitTests(unittest.TestCase):
    def refs(self):
        return [
            "watercolor.safetensors",
            {"name": "lora.safetensors", "type": "LORA", "baseModel": "SDXL",
             "modelId": 1, "modelVersionId": 2, "file_ids": [3, 3, "4"], "sha256": "ab" * 32},
            {"name": "x.safetensors", "modelVersionId": 2, "path": "D:/secret/x.safetensors"},
            {"name": "bad"}, {"path": "D:/only-path.safetensors"},
        ]

    def test_build_drops_paths_and_dedups(self):
        rec, warnings = recipe.build_recipe(self.refs(), title="测试", source={"file": "D:/a/b.png"})
        self.assertEqual(rec["schema_version"], 1)
        self.assertEqual(rec["source"], {"file": "b.png"})
        self.assertEqual(len(rec["models"]), 4)
        lora = next(m for m in rec["models"] if m["name"] == "lora.safetensors")
        self.assertEqual(lora["file_ids"], ["3", "4"])
        self.assertEqual(lora["sha256"], "AB" * 32)
        raw = json.dumps(rec, ensure_ascii=False)
        self.assertNotIn("D:/", raw)
        self.assertNotIn("secret", raw)
        self.assertFalse(any("path" in m for m in rec["models"]))
        self.assertEqual(warnings, [])

    def test_markdown_has_table_and_importable_json(self):
        rec, _ = recipe.build_recipe(self.refs(), title="水彩|配方")
        md = recipe.to_markdown(rec)
        self.assertIn("# 水彩\\|配方", md)
        self.assertIn("watercolor.safetensors", md)
        self.assertIn("```json", md)
        parsed = recipe.parse_recipe(md)
        self.assertTrue(parsed["ok"], parsed)
        self.assertEqual(len(parsed["refs"]), 4)
        self.assertEqual(parsed["recipe"]["title"], "水彩|配方")

    def test_bad_version_and_empty_are_rejected(self):
        self.assertFalse(recipe.parse_recipe('{"schema_version": 9, "models": []}')["ok"])
        self.assertFalse(recipe.parse_recipe("no json here")["ok"])
        self.assertFalse(recipe.parse_recipe('{"schema_version": 1, "models": []}')["ok"])

    def test_invalid_entries_are_warned_not_fatal(self):
        out = recipe.parse_recipe(json.dumps({
            "schema_version": 1,
            "models": [{"name": "ok.safetensors"}, {"path": "D:/x.safetensors"}, {"modelId": -1}],
            "nodes": [{"class_type": "KSampler"}, {"class_type": ""}, "Reroute"],
        }))
        self.assertTrue(out["ok"])
        self.assertEqual([m["name"] for m in out["recipe"]["models"]], ["ok.safetensors"])
        self.assertEqual([n["class_type"] for n in out["recipe"]["nodes"]], ["KSampler", "Reroute"])
        self.assertGreaterEqual(len(out["warnings"]), 2)

    def test_filename_is_safe(self):
        rec, _ = recipe.build_recipe([], title="../../a b:c")
        name = recipe.filename_for(rec)
        self.assertTrue(name.startswith("cft-recipe-"))
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertNotIn(":", name)


class RecipeApiTests(unittest.TestCase):
    def make_api(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {}
        a.model_rows = []
        return a

    def test_export_and_import_roundtrip(self):
        a = self.make_api()
        raw = json.loads(a.export_dependency_recipe([
            {"name": "lora.safetensors", "modelId": 1, "modelVersionId": 2, "file_ids": [3]},
        ], title="配方", kind="workflow"))
        self.assertTrue(raw["ok"])
        self.assertIn("json_filename", raw)
        self.assertIn("md_filename", raw)
        self.assertNotIn("D:/", raw["json"])
        imported = json.loads(a.import_dependency_recipe(raw["markdown"]))
        self.assertTrue(imported["ok"])
        self.assertEqual(imported["refs"][0]["modelVersionId"], "2")
        self.assertEqual(imported["refs"][0]["name"], "lora.safetensors")

    @patch("webui.Api.analyze_workflow")
    def test_workflow_export_includes_nodes_and_basename(self, analyze):
        a = self.make_api()
        analyze.return_value = json.dumps({
            "ok": True, "file": "a.png", "models": ["x.safetensors"],
            "nodes": [{"type": "KSampler"}, {"type": "Reroute"}],
        })
        raw = json.loads(a.export_workflow_recipe("D:/out/a.png"))
        self.assertTrue(raw["ok"])
        self.assertEqual(raw["recipe"]["kind"], "workflow")
        self.assertEqual(raw["recipe"]["source"], {"file": "a.png"})
        self.assertEqual([n["class_type"] for n in raw["recipe"]["nodes"]], ["KSampler", "Reroute"])
        self.assertNotIn("D:/out", raw["json"])

    def test_save_recipe_validation_and_browser_mode(self):
        a = self.make_api()
        with patch.object(webui.webview, "windows", []):
            raw = a.save_recipe_file('{"ok":1}', "r.json", "json")
            self.assertFalse(raw["ok"])
            self.assertTrue(raw["browser"])
            self.assertFalse(a.save_recipe_file("", "r.json", "json")["ok"])
            self.assertFalse(a.save_recipe_file("x" * (8 * 1024 * 1024 + 1), "r.json", "json")["ok"])

    def test_save_recipe_writes_utf8_and_sanitizes_name(self):
        import os
        import tempfile
        a = self.make_api()
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "recipe.md")
            win = Mock()
            win.create_file_dialog.return_value = target
            with patch.object(webui.webview, "windows", [win]):
                raw = a.save_recipe_file("# 配方\n中文\n", "../evil name.md", "md")
            self.assertTrue(raw["ok"], raw)
            with open(target, encoding="utf-8") as f:
                self.assertEqual(f.read(), "# 配方\n中文\n")
            kwargs = win.create_file_dialog.call_args.kwargs
            self.assertEqual(kwargs["save_filename"], "evil name.md")
            self.assertIn("Markdown", kwargs["file_types"][0])

    def test_save_recipe_canceled_does_not_touch_disk(self):
        a = self.make_api()
        win = Mock()
        win.create_file_dialog.return_value = None
        with patch.object(webui.webview, "windows", [win]):
            raw = a.save_recipe_file('{"ok":1}', "r.json", "json")
        self.assertFalse(raw["ok"])
        self.assertTrue(raw["canceled"])


if __name__ == "__main__":
    unittest.main()
