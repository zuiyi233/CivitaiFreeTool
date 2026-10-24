# -*- coding: utf-8 -*-
"""模型使用画像：工作流解析、引用计数、覆盖范围与样本上限。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_usage
import webui


def touch(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def ui_workflow(*models):
    return {
        "nodes": [
            {"id": i + 1, "type": "CheckpointLoaderSimple", "widgets_values": [name], "inputs": []}
            for i, name in enumerate(models)
        ],
        "links": [],
    }


class WorkflowParseTests(unittest.TestCase):
    def test_parses_ui_and_api_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui = os.path.join(tmp, "ui.json")
            with open(ui, "w", encoding="utf-8") as f:
                json.dump(ui_workflow("base.safetensors", "lora.safetensors"), f)
            parsed = model_usage.parse_workflow_file(ui)
            self.assertTrue(parsed["ok"], parsed)
            self.assertEqual(parsed["models"], ["base.safetensors", "lora.safetensors"])
            self.assertEqual(parsed["node_count"], 2)

            api = os.path.join(tmp, "api.json")
            with open(api, "w", encoding="utf-8") as f:
                json.dump({"1": {"class_type": "CheckpointLoaderSimple",
                                 "inputs": {"ckpt_name": "api-base.safetensors"}}}, f)
            parsed = model_usage.parse_workflow_file(api)
            self.assertTrue(parsed["ok"], parsed)
            self.assertIn("api-base.safetensors", parsed["models"])

    def test_rejects_non_workflow_and_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = touch(os.path.join(tmp, "bad.json"), b"{not json")
            self.assertFalse(model_usage.parse_workflow_file(bad)["ok"])
            plain = os.path.join(tmp, "plain.json")
            with open(plain, "w", encoding="utf-8") as f:
                json.dump({"hello": "world"}, f)
            self.assertFalse(model_usage.parse_workflow_file(plain)["ok"])

    def test_scan_finds_standard_dirs_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "ComfyUI")
            a = os.path.join(root, "user", "default", "workflows", "a.json")
            b = os.path.join(root, "workflows", "b.json")
            outside = os.path.join(tmp, "outside", "c.json")
            bad = os.path.join(root, "workflows", "bad.json")
            for path, models in ((a, ["a.safetensors"]), (b, ["b.safetensors"]), (outside, ["c.safetensors"])):
                with open(touch(path), "w", encoding="utf-8") as f:
                    json.dump(ui_workflow(*models), f)
            touch(bad, b"{broken")
            scan = model_usage.scan_workflows({"comfyui_root": root}, [outside, a])
            self.assertEqual(scan["files"], 4)
            self.assertEqual(len(scan["dirs"]), 2)
            by_name = {os.path.basename(r["path"]): r for r in scan["items"]}
            self.assertEqual(by_name["a.json"]["models"], ["a.safetensors"])
            self.assertEqual(by_name["c.json"]["source"], "history")
            self.assertEqual(by_name["a.json"]["source"], "directory")
            self.assertTrue(by_name["bad.json"]["error"])
            self.assertEqual(len(scan["errors"]), 1)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "models")
        self.outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(self.root, exist_ok=True)
        os.makedirs(self.outside, exist_ok=True)

    def model(self, name, model_id="", version_id="", size=1024, sidecar=False):
        path = touch(os.path.join(self.root, name), b"x" * 8)
        if sidecar:
            touch(os.path.splitext(path)[0] + ".civitai.info", b"{}")
        return {"path": path, "name": name, "size": size, "type": "LORA", "base": "SDXL",
                "modelId": model_id, "verId": version_id}

    def test_counts_usage_and_flags_groups(self):
        base = self.model("base.safetensors", "10", "100", sidecar=True)
        lora = self.model("lora.safetensors", "11", "110")
        unused = self.model("unused.safetensors", "12", "120")
        dup1 = self.model("dup_v1.safetensors", "20", "201")
        dup2 = self.model("dup_v2.safetensors", "20", "202")
        missing = {"path": os.path.join(self.root, "gone.safetensors"), "name": "gone.safetensors", "size": 1}
        outside = self.model("outside.safetensors", "13", "130")
        outside_path = touch(os.path.join(self.outside, "outside.safetensors"))
        outside["path"] = outside_path
        media = [{
            "id": 7, "path": "D:/out/a.png", "filename": "a.png", "mtime": 1700,
            "checkpoint": "base.safetensors",
            "loras_json": json.dumps(["lora.safetensors"]),
            "models_json": "[]", "extra_json": "{}",
        }]
        workflows = [{"path": "D:/wf/a.json", "title": "a.json", "mtime": 1800,
                      "models": ["base.safetensors"]}]
        coverage = {"media_ready": True, "media_truncated": False, "media_no_meta": 0,
                    "workflows_scanned": 1, "workflow_sources": ["D:/wf"]}
        report = model_usage.build_report(
            [base, lora, unused, dup1, dup2, missing, outside], media, workflows,
            coverage=coverage, roots=[self.root], sample_limit=2)
        items = {os.path.basename(i["path"]): i for i in report["items"]}
        self.assertEqual(items["base.safetensors"]["usage_count"], 2)
        self.assertEqual(items["base.safetensors"]["media_count"], 1)
        self.assertEqual(items["base.safetensors"]["workflow_count"], 1)
        self.assertEqual(items["base.safetensors"]["last_used"], 1800)
        self.assertEqual(items["lora.safetensors"]["usage_count"], 1)
        self.assertEqual(items["unused.safetensors"]["usage_count"], 0)
        self.assertTrue(items["base.safetensors"]["has_sidecar"])
        self.assertFalse(items["lora.safetensors"]["has_sidecar"])
        self.assertEqual(len(report["multi_version"]), 1)
        self.assertEqual(report["multi_version"][0]["versions"], ["201", "202"])
        self.assertEqual(items["dup_v1.safetensors"]["duplicate_group"], items["dup_v2.safetensors"]["duplicate_group"])
        self.assertEqual({os.path.basename(i["path"]) for i in report["unused"]},
                         {"unused.safetensors", "dup_v1.safetensors", "dup_v2.safetensors"})
        self.assertEqual({os.path.basename(i["path"]) for i in report["path_issues"]},
                         {"gone.safetensors", "outside.safetensors"})
        self.assertTrue(report["coverage"]["unused_reliable"])
        self.assertEqual(items["base.safetensors"]["media_samples"][0]["ambiguous"], False)

    def test_partial_coverage_disables_cleanup_confidence(self):
        item = self.model("base.safetensors", "10", "100")
        report = model_usage.build_report([item], [], [], coverage={"media_ready": False},
                                          roots=[self.root])
        self.assertFalse(report["coverage"]["unused_reliable"])
        self.assertTrue(report["coverage"]["notes"])

    def test_ambiguous_filename_counts_all_copies_as_possibly_used(self):
        a = self.model("same.safetensors", "1", "11")
        b = self.model("same.safetensors", "2", "22")
        # 同名文件放在不同子目录
        b["path"] = touch(os.path.join(self.root, "sub", "same.safetensors"))
        media = [{"id": 1, "path": "D:/a.png", "filename": "a.png", "mtime": 1,
                  "checkpoint": "same.safetensors", "loras_json": "[]", "models_json": "[]", "extra_json": "{}"}]
        report = model_usage.build_report([a, b], media, [], coverage={}, roots=[self.root])
        self.assertTrue(all(i["usage_count"] == 1 for i in report["items"]))
        self.assertTrue(all(i["media_samples"][0]["ambiguous"] for i in report["items"]))
        self.assertFalse(report["unused"])

    def test_profile_sample_limit_is_respected(self):
        item = self.model("base.safetensors", "10", "100")
        media = [{"id": i, "path": "D:/a%d.png" % i, "filename": "a%d.png" % i, "mtime": i,
                  "checkpoint": "base.safetensors", "loras_json": "[]", "models_json": "[]", "extra_json": "{}"}
                 for i in range(8)]
        report = model_usage.build_report([item], media, [], coverage={}, roots=[self.root], sample_limit=3)
        self.assertEqual(len(report["items"][0]["media_samples"]), 3)
        self.assertEqual(report["items"][0]["media_count"], 8)


class ApiUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch.object(webui.config, "APP_DIR", self.tmp.name)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.root = os.path.join(self.tmp.name, "ComfyUI")
        os.makedirs(os.path.join(self.root, "user", "default", "workflows"), exist_ok=True)
        self.wf = os.path.join(self.root, "user", "default", "workflows", "wf.json")
        with open(self.wf, "w", encoding="utf-8") as f:
            json.dump(ui_workflow("base.safetensors"), f)
        self.model_path = touch(os.path.join(self.tmp.name, "models", "base.safetensors"))

    def make_api(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"comfyui_root": self.root, "comfyui_models_root": "", "models_dirs": []}
        a.model_rows = [{"path": self.model_path, "name": "base.safetensors", "size": 8,
                         "type": "Checkpoint", "base": "SDXL", "modelId": "1", "verId": "2"}]
        a.media_lib = type("FakeLib", (), {
            "dependency_rows": lambda self, limit=10000: {"items": [], "total": 0, "truncated": False},
            "stats": lambda self: {"total": 0, "no_meta": 0},
        })()
        a._workflow_usage_cache = None
        a._analyzed_workflows = []
        return a

    def test_report_profile_and_refresh(self):
        a = self.make_api()
        with patch.object(webui.Api, "_models_roots", return_value=[os.path.dirname(self.model_path)]):
            raw = json.loads(a.model_usage_report())
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(raw["coverage"]["workflows_scanned"], 1)
            self.assertEqual(raw["items"][0]["workflow_count"], 1)
            self.assertEqual(raw["coverage"]["workflow_sources"], [os.path.join(self.root, "user", "default", "workflows")])
            profile = json.loads(a.model_usage_profile(self.model_path))
            self.assertTrue(profile["ok"], profile)
            self.assertEqual(profile["workflows"][0]["title"], "wf.json")
            refresh = json.loads(a.refresh_workflow_usage())
            self.assertTrue(refresh["ok"])
            self.assertEqual(refresh["workflows_scanned"], 1)

    def test_analyze_workflow_remembers_json_path(self):
        a = self.make_api()
        raw = json.loads(a.analyze_workflow(self.wf))
        self.assertTrue(raw["ok"], raw)
        history = a._load_analyzed_workflows()
        self.assertIn(os.path.abspath(self.wf), history)
        with open(os.path.join(self.tmp.name, "analyzed_workflows.json"), encoding="utf-8") as f:
            self.assertIn(os.path.abspath(self.wf), json.load(f))

    def test_missing_media_db_is_not_ready(self):
        a = self.make_api()
        a.media_lib = None
        media = a._media_usage_rows()
        self.assertFalse(media["ready"])
        self.assertEqual(media["items"], [])


if __name__ == "__main__":
    unittest.main()
