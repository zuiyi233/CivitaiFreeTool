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

    def test_hash_duplicates_totals_and_export(self):
        hashes = {
            model_dossier._norm("D:/m/a.safetensors"): {
                "path": "D:/m/a.safetensors", "sha256": "aa" * 32, "at": 123,
                "size": 10, "mtime": 0},
            model_dossier._norm("D:/m/copy/a.safetensors"): {
                "path": "D:/m/copy/a.safetensors", "sha256": "aa" * 32, "at": 122,
                "size": 10, "mtime": 0},
        }
        result = model_dossier.build("D:/m/a.safetensors", self.rows(), hashes=hashes,
                                     annotations={"original_sha256": "bb" * 32})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["hash"]["sha256"], "aa" * 32)
        self.assertEqual(result["hash"]["original_sha256"], "bb" * 32)
        self.assertEqual(result["hash"]["verified_at"], 123)
        self.assertEqual(len(result["hash"]["duplicate_paths"]), 2)
        self.assertEqual(result["totals"]["lineage_bytes"], 21)
        self.assertEqual(result["totals"]["versions"], 2)
        self.assertEqual(result["model"]["hash_state"], "verified")

        raw = model_dossier.export("D:/m/a.safetensors", self.rows(), hashes=hashes,
                                   annotations={"original_sha256": "bb" * 32})
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["format"], "json")
        self.assertEqual(json.loads(raw["text"])["model"]["name"], "A")
        md = model_dossier.export("D:/m/a.safetensors", self.rows(), hashes=hashes,
                                  annotations={"original_sha256": "bb" * 32},
                                  format="markdown")
        self.assertTrue(md["ok"], md)
        self.assertIn("sha256", md["text"])
        self.assertIn("D:/m/a.safetensors", md["text"])
        self.assertIn("##", md["text"])

    def test_unverified_hash_is_explicit(self):
        result = model_dossier.build("D:/m/b.safetensors", self.rows(), hashes={},
                                     annotations={})
        self.assertEqual(result["model"]["hash_state"], "unverified")
        self.assertEqual(result["hash"]["sha256"], "")
        self.assertEqual(result["hash"]["duplicate_paths"], [])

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

    def test_events_conditions_first_match_and_export(self):
        data = {"version": 1, "rules": [
            {"name": "按作者", "on": "trial.done", "when": {"author": "alice"},
             "then": {"action": "notify", "message": "作者命中"}},
            {"name": "第二条不该跑", "on": "trial.done", "when": {"author": "alice"},
             "then": {"action": "notify", "message": "第二条"}},
            {"name": "按标签", "on": "move.done", "when": {"tag": "anime"},
             "then": {"action": "archive"}},
            {"name": "按哈希", "on": "download.failed", "when": {"hash": "abcdef"},
             "then": {"action": "enrich"}},
            {"name": "移动到旧盘", "on": "scan.finished",
             "when": {"min_free_gb": 1000000}, "then": {"action": "move_to", "path": "D:/old"}},
        ]}
        rules, errors = automation_rules.validate(data)
        self.assertEqual(errors, [])
        self.assertEqual(len(rules), 5)
        row = {"path": "D:/m/a.safetensors", "name": "a.safetensors", "author": "Alice",
               "info": {"tags": ["anime", "girl"], "creator": {"username": "alice"}}}
        plan = automation_rules.plan(data, "trial.done", row)
        self.assertEqual([item["message"] for item in plan["actions"]], ["作者命中"])
        tags = {**row, "base": "SDXL", "type": "LORA"}
        self.assertEqual(automation_rules.plan(data, "move.done", tags)["actions"][0]["action"],
                         "archive")
        hashed = {**row, "sha256": "abcdef" + "0" * 58}
        self.assertEqual(automation_rules.plan(data, "download.failed", hashed)["actions"][0]["action"],
                         "enrich")
        self.assertEqual(automation_rules.plan(data, "download.failed", row)["actions"], [])
        self.assertEqual(automation_rules.plan(data, "scan.finished", row)["actions"], [])
        self.assertTrue(automation_rules.matches(row, {"min_free_gb": 1}, free_gb=2))
        self.assertFalse(automation_rules.matches(row, {"min_free_gb": 5}, free_gb=2))

        exported = automation_rules.export(data)
        self.assertTrue(exported["ok"], exported)
        imported = automation_rules.import_text(exported["text"])
        self.assertTrue(imported["ok"], imported)
        self.assertEqual(imported["count"], 5)
        self.assertTrue(automation_rules.import_text("{bad")["errors"])
        bad = {"version": 1, "rules": [rules[0], {"name": "bad", "on": "x", "when": {},
                                                  "then": {"action": "notify"}}]}
        self.assertTrue(automation_rules.validate(bad)[1])
        self.assertTrue(automation_rules.validate({"version": 1, "rules": [
            {"on": "scan.finished", "when": {}, "then": {"action": "move_to"}}]})[1])

    def test_notifications_are_read_only_view(self):
        rows = [
            {"action": "notify", "message": "a", "time": 1},
            {"action": "archive", "message": "b", "time": 2},
            {"action": "notify", "message": "c", "time": 3},
        ]
        self.assertEqual([row["message"] for row in automation_rules.notifications(rows)], ["a", "c"])

    def test_move_to_execute_requires_confirmation_and_model_root(self):
        from unittest.mock import Mock
        import webui
        api = webui.Api.__new__(webui.Api)
        api._models_roots = lambda: ["D:/models"]
        api._storage_move_apply = Mock(return_value={"ok": True, "msg": "已开始"})
        api._automation_file = lambda name: os.path.join(tempfile.gettempdir(), name)
        action = {"action": "move_to", "path": "D:/models/a.safetensors",
                  "target": "D:/models/old", "event": "scan.finished", "rule": "r"}
        with tempfile.TemporaryDirectory() as folder:
            src = os.path.join(folder, "a.safetensors")
            Path(src).write_bytes(b"x")
            action["path"] = src
            skipped = api._automation_execute([action], allow_move=False)
            self.assertFalse(skipped[0]["ok"])
            self.assertIn("需要手动确认", skipped[0]["msg"])
            outside = dict(action, target="E:/elsewhere")
            rejected = api._automation_execute([outside], allow_move=True)
            self.assertFalse(rejected[0]["ok"])
            self.assertIn("不在模型根", rejected[0]["msg"])
            api._models_roots = lambda: [folder]
            os.makedirs(os.path.join(folder, "old"), exist_ok=True)
            allowed = api._automation_execute(
                [dict(action, target=os.path.join(folder, "old"))], allow_move=True)
            self.assertTrue(allowed[0]["ok"], allowed)
            api._storage_move_apply.assert_called_once()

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
