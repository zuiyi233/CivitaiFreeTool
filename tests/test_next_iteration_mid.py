# -*- coding: utf-8 -*-
"""模型档案、Comfy 修复计划、自动化规则。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import automation_rules
import comfy_repair
import model_dossier


class DossierTests(unittest.TestCase):
    def rows(self):
        return [
            {"path": "D:/m/a.safetensors", "name": "a.safetensors", "civitai_name": "A",
             "base": "SDXL 1.0", "type": "LORA", "size": 10, "modelId": "7", "verId": "8",
             "ver": "v1", "author": "u", "has_cover": True,
             "info": {"tags": ["anime"], "trainedWords": ["x"]}},
            {"path": "D:/m/b.safetensors", "name": "b.safetensors", "modelId": "7", "verId": "9",
             "ver": "v2", "size": 11, "mtime": 2},
        ]

    def test_build_includes_lineage_and_usage(self):
        usage = {"items": [{
            "path": "D:/m/a.safetensors", "usage_count": 2, "media_count": 1,
            "workflow_count": 1, "last_used": 100,
            "media_samples": [{"path": "D:/out/a.png"}],
            "workflow_samples": [{"path": "D:/wf/a.json"}],
        }]}
        result = model_dossier.build("D:/m/a.safetensors", self.rows(), usage=usage, risk="good")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["model"]["name"], "A")
        self.assertEqual([v["version_id"] for v in result["lineage"]], ["9", "8"])
        self.assertEqual(result["usage"]["media"][0]["path"], "D:/out/a.png")
        self.assertEqual(result["risk"], "good")
        self.assertEqual(result["pack"]["model_id"], "7")
        self.assertEqual(result["missing"], [])

    def test_missing_row_and_fields(self):
        self.assertFalse(model_dossier.build("D:/none.safetensors", [])["ok"])
        result = model_dossier.build("D:/m/b.safetensors", self.rows())
        self.assertTrue(result["ok"])
        self.assertTrue(any("封面" in item for item in result["missing"]))
        self.assertTrue(result["warnings"])


class RepairTests(unittest.TestCase):
    def test_ready_plan(self):
        result = comfy_repair.plan({"ok": True, "paths": {"ok": True},
                                    "environment": {}, "nodes": {}, "models": {},
                                    "blockers": [], "warnings": []})
        self.assertTrue(result["ready"])
        self.assertEqual(result["steps"], [])

    def test_missing_pack_and_model(self):
        prepare = {
            "ok": True, "paths": {"ok": True},
            "environment": {"missing_packs": [
                {"title": "Impact Pack", "repo": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
                 "classes": ["FaceDetailer"]}]},
            "nodes": {"missing": ["FaceDetailer"]},
            "models": {"items": [
                {"name": "lora.safetensors", "local": False, "can_download": True,
                 "download": {"model_id": "1", "version_id": "2", "file_ids": ["3"]}},
                {"name": "local.safetensors", "local": True}]},
            "blockers": [{"code": "missing_nodes", "label": "有节点缺失"}],
            "warnings": ["w"],
        }
        result = comfy_repair.plan(prepare)
        kinds = [step["kind"] for step in result["steps"]]
        self.assertIn("node_pack", kinds)
        self.assertIn("model", kinds)
        self.assertTrue(any(step.get("command", "").startswith("git clone https://")
                            for step in result["steps"]))
        self.assertIn("有节点缺失", result["blockers"][0]["msg"])
        self.assertFalse(result["ready"])

    def test_bad_paths_block(self):
        result = comfy_repair.plan({"ok": True, "paths": {"ok": False, "warnings": ["缺失"]},
                                    "environment": {}, "nodes": {}, "models": {},
                                    "blockers": []})
        self.assertFalse(result["ready"])
        self.assertEqual(result["blockers"][0]["kind"], "paths")


class AutomationTests(unittest.TestCase):
    def data(self):
        return {"version": 1, "rules": [
            {"name": "新 LoRA 归档", "on": "download.completed",
             "when": {"type": "LORA", "name_contains": "style"},
             "then": {"action": "archive"}},
            {"name": "通知", "on": "scan.finished", "when": {},
             "then": {"action": "notify", "message": "扫描完成"}},
        ]}

    def test_validate_and_plan(self):
        rules, errors = automation_rules.validate(self.data())
        self.assertEqual(errors, [])
        self.assertEqual(len(rules), 2)
        row = {"path": "D:/m/style-x.safetensors", "name": "style-x.safetensors",
               "type": "LORA", "size": 10}
        plan = automation_rules.plan(self.data(), "download.completed", row)
        self.assertEqual(plan["actions"][0]["action"], "archive")
        no_hit = automation_rules.plan(self.data(), "download.completed",
                                       {"name": "other", "type": "Checkpoint"})
        self.assertEqual(no_hit["actions"], [])

    def test_validation_rejects_unknown(self):
        _, errors = automation_rules.validate({"version": 1, "rules": [
            {"name": "x", "on": "download.completed", "when": {},
             "then": {"action": "run_shell"}}]})
        self.assertTrue(errors)
        _, errors = automation_rules.validate({"version": 1, "rules": [
            {"name": "x", "on": "nope", "when": {}, "then": {"action": "notify"}}]})
        self.assertTrue(errors)

    def test_save_load_audit(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "automation_rules.json")
            saved = automation_rules.save(path, self.data())
            self.assertTrue(saved["ok"], saved)
            loaded = automation_rules.load(path)
            self.assertEqual(loaded["rules"][0]["name"], "新 LoRA 归档")
            audit_path = os.path.join(d, "automation_audit.json")
            automation_rules.audit(audit_path, {"event": "download.completed", "ok": True})
            rows = json.loads(Path(audit_path).read_text(encoding="utf-8"))
            self.assertEqual(rows[-1]["event"], "download.completed")
            self.assertFalse(automation_rules.save(path, {"version": 1, "rules": [{"bad": 1}]})["ok"])


if __name__ == "__main__":
    unittest.main()
