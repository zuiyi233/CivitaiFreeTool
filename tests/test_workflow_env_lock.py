# -*- coding: utf-8 -*-
"""工作流环境锁：导出无本机路径/密钥、上限截断、格式校验、差异计数与离线 unknown。"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_deps
import webui
import workflow_env_lock


def status_fixture(reachable=True):
    return {
        "reachable": reachable,
        "mode": "object_info" if reachable else "manager-map",
        "available": {"KSampler", "CLIPTextEncode", "AnimaLoader", "Reroute"} if reachable
        else {"AnimaLoader"},
        "manager": {
            "found": True,
            "class_map": {
                "AnimaLoader": [{"title": "Anima Pack",
                                 "url": "https://github.com/example/anima"}],
                "GoneNode": [{"title": "Gone Pack",
                              "url": "https://github.com/example/gone"}],
            },
        },
        "packs": {
            "installed": [{
                "name": "ComfyUI-Anima", "title": "Anima Pack",
                "repo": "https://github.com/example/anima",
                "commit": "abc1234def", "version": "1.2",
                "requirements": ["torch>=2.0", "C:/wheels/local.whl"],
                "requirements_status": "declared",
                "nodes": ["AnimaLoader", "AnimaSampler"],
            }],
            "disabled": [{
                "name": "ComfyUI-Old.disabled", "title": "Old Pack",
                "repo": "https://github.com/example/old",
                "commit": "999", "version": "0.1",
                "requirements": [], "requirements_status": "unknown", "nodes": [],
            }],
        },
    }


def row_fixture():
    return {
        "path": "D:/workflows/anima.json",
        "title": "D:/workflows/anima.json",
        "node_count": 4,
        "node_types": ["KSampler", "AnimaLoader", "GoneNode", "Reroute"],
        "models": ["a.safetensors", "C:/models/b.safetensors"],
    }


def matches_fixture():
    return [
        {"name": "a.safetensors", "type": "Checkpoint", "base": "SDXL",
         "match": "local", "model_id": "100", "version_id": "200"},
        {"name": "C:/models/b.safetensors", "match": "exact",
         "model_id": "101", "version_id": "201"},
    ]


class BuildLockTests(unittest.TestCase):
    def build(self, status=None, row=None, matches=None, now=1700000000):
        return workflow_env_lock.build_lock(row or row_fixture(), status or status_fixture(),
                                            matches if matches is not None else matches_fixture(),
                                            now=now)

    def test_lock_has_no_local_paths_or_secrets(self):
        lock = self.build()
        text = json.dumps(lock, ensure_ascii=False)
        self.assertEqual(lock["format"], "cft-env-lock")
        self.assertEqual(lock["version"], 1)
        self.assertEqual(lock["workflow"]["name"], "anima.json")
        self.assertEqual(lock["created_at"], 1700000000)
        for needle in ("D:/workflows", "D:\\workflows", "C:/models", "C:\\models",
                       "C:/wheels", "api_key", "cookie"):
            self.assertNotIn(needle, text)
        self.assertEqual([m["name"] for m in lock["models"]],
                         ["a.safetensors", "b.safetensors"])
        self.assertNotIn("path", lock["models"][0])

    def test_classes_packs_and_models(self):
        lock = self.build()
        classes = {row["class_type"]: row for row in lock["classes"]}
        self.assertEqual(classes["KSampler"]["status"], "available")
        self.assertEqual(classes["Reroute"]["status"], "frontend")
        self.assertEqual(classes["GoneNode"]["status"], "missing")
        self.assertEqual(classes["GoneNode"]["packs"][0]["title"], "Gone Pack")

        packs = {pack["title"]: pack for pack in lock["packs"]}
        self.assertIn("Anima Pack", packs)
        self.assertIn("Gone Pack", packs)
        self.assertNotIn("Old Pack", packs)
        anima = packs["Anima Pack"]
        self.assertTrue(anima["installed"])
        self.assertEqual(anima["commit"], "abc1234def")
        self.assertEqual(anima["version"], "1.2")
        self.assertEqual(anima["requirements"], ["torch>=2.0"])
        self.assertEqual(anima["nodes"], ["AnimaLoader"])
        self.assertFalse(packs["Gone Pack"]["installed"])
        self.assertEqual(packs["Gone Pack"]["nodes"], ["GoneNode"])

    def test_limits_and_notes(self):
        row = row_fixture()
        row["node_types"] = ["Core%d" % i for i in range(600)]
        lock = self.build(row=row)
        self.assertEqual(len(lock["classes"]), workflow_env_lock.MAX_CLASSES)
        self.assertTrue(lock["truncated"]["classes"])
        self.assertTrue(any("上限" in note for note in lock["notes"]))

    def test_offline_marks_nodes_unknown(self):
        lock = self.build(status=status_fixture(False))
        classes = {row["class_type"]: row["status"] for row in lock["classes"]}
        self.assertEqual(classes["KSampler"], "unknown")
        self.assertFalse(lock["comfyui"]["reachable"])
        self.assertTrue(any("未连接" in note for note in lock["notes"]))


class ValidateLockTests(unittest.TestCase):
    def lock(self):
        return workflow_env_lock.build_lock(row_fixture(), status_fixture(),
                                            matches_fixture(), now=1700000000)

    def test_round_trip_and_normalization(self):
        raw = json.dumps(self.lock())
        checked = workflow_env_lock.validate_lock(raw)
        self.assertTrue(checked["ok"], checked)
        self.assertEqual(checked["lock"]["workflow"]["name"], "anima.json")
        self.assertEqual(len(checked["lock"]["classes"]), 4)
        self.assertEqual(checked["lock"]["packs"][0]["requirements"], ["torch>=2.0"])

    def test_rejects_bad_format_version_and_oversize(self):
        bad = self.lock()
        bad["format"] = "other"
        self.assertIn("format", workflow_env_lock.validate_lock(bad)["msg"])
        bad = self.lock()
        bad["version"] = 99
        self.assertIn("版本", workflow_env_lock.validate_lock(bad)["msg"])
        self.assertFalse(workflow_env_lock.validate_lock("{not json")["ok"])
        huge = json.dumps({"format": "cft-env-lock", "version": 1,
                           "notes": ["x" * (workflow_env_lock.MAX_LOCK_BYTES + 10)]})
        self.assertIn("1MB", workflow_env_lock.validate_lock(huge)["msg"])

    def test_truncates_oversized_import(self):
        raw = self.lock()
        raw["packs"] = [{"title": "p%d" % i, "repo": ""} for i in range(150)]
        raw["models"] = [{"name": "m%d" % i} for i in range(250)]
        raw["classes"] = ["C%d" % i for i in range(600)]
        checked = workflow_env_lock.validate_lock(raw)
        self.assertTrue(checked["ok"])
        self.assertEqual(len(checked["lock"]["packs"]), workflow_env_lock.MAX_PACKS)
        self.assertEqual(len(checked["lock"]["models"]), workflow_env_lock.MAX_MODELS)
        self.assertEqual(len(checked["lock"]["classes"]), workflow_env_lock.MAX_CLASSES)
        self.assertTrue(any("截断" in w for w in checked["warnings"]))


class DiffLockTests(unittest.TestCase):
    def setUp(self):
        self.lock = workflow_env_lock.build_lock(
            row_fixture(), status_fixture(), matches_fixture(), now=1700000000)
        self.index = model_deps.build_index([
            {"path": "D:/models/a.safetensors", "name": "a.safetensors", "type": "Checkpoint"},
        ])

    def local_status(self, commit="abc1234def", version="1.2", reachable=True):
        status = status_fixture(reachable)
        anima = dict(status["packs"]["installed"][0])
        anima["commit"] = commit
        anima["version"] = version
        status["packs"]["installed"] = [anima]
        return status

    def test_sha256_mismatch_is_visible_not_silently_replaced(self):
        digest = "a" * 64
        lock = workflow_env_lock.build_lock(
            row_fixture(), status_fixture(),
            [{"name": "a.safetensors", "match": "local",
              "model_id": "101", "version_id": "202", "sha256_full": digest}],
            now=1700000000)
        self.assertEqual(lock["models"][0]["sha256"], digest)
        index = model_deps.build_index([{
            "path": "D:/models/a.safetensors", "name": "a.safetensors",
            "modelId": "101", "verId": "202",
            "info": {"files": [{"name": "a.safetensors",
                                "hashes": {"SHA256": digest.upper()}}]},
        }])
        out = workflow_env_lock.diff_lock(lock, status_fixture(), index)
        self.assertEqual(out["models"][0]["hash_state"], "match")
        lock["models"][0]["sha256"] = "b" * 64
        out = workflow_env_lock.diff_lock(lock, status_fixture(), index)
        self.assertEqual(out["models"][0]["hash_state"], "mismatch")
        self.assertEqual(out["models"][0]["state"], "hash_mismatch")

    def test_counts_missing_pack_and_model(self):
        out = workflow_env_lock.diff_lock(self.lock, self.local_status(), self.index)
        packs = {row["title"]: row for row in out["packs"]}
        self.assertEqual(packs["Anima Pack"]["state"], "same")
        self.assertEqual(packs["Gone Pack"]["state"], "missing")
        models = {row["name"]: row for row in out["models"]}
        self.assertEqual(models["a.safetensors"]["state"], "local")
        self.assertEqual(models["b.safetensors"]["state"], "exact")
        self.assertEqual(out["summary"]["differences"], 3)

    def test_pack_changes_and_missing_models(self):
        out = workflow_env_lock.diff_lock(
            self.lock, self.local_status(commit="ffff000", version="2.0"), self.index)
        anima = {row["title"]: row for row in out["packs"]}["Anima Pack"]
        self.assertEqual(anima["state"], "changed")
        self.assertIn("commit 变了", anima["problems"])
        self.assertIn("版本变了", anima["problems"])
        self.assertTrue(any("Anima Pack" in s for s in out["suggestions"]) is False)
        self.assertTrue(any("缺少模型" in s for s in out["suggestions"]))

    def test_offline_classes_are_unknown_not_missing(self):
        status = self.local_status(reachable=False)
        out = workflow_env_lock.diff_lock(self.lock, status, self.index)
        states = {row["class_type"]: row["state"] for row in out["classes"]}
        self.assertEqual(states["KSampler"], "unknown")
        self.assertEqual(states["AnimaLoader"], "available")
        self.assertEqual(states["GoneNode"], "missing")
        self.assertEqual(states["Reroute"], "frontend")
        self.assertEqual(out["summary"]["classes"]["missing"], 1)
        self.assertTrue(any("unknown" in note for note in out["notes"]))


class EnvLockApiTests(unittest.TestCase):
    def setUp(self):
        self.api = webui.Api.__new__(webui.Api)
        self.row = row_fixture()
        self.patches = [
            patch.object(webui.Api, "_workflow_usage_scan",
                         return_value={"items": [dict(self.row)]}),
            patch.object(webui.Api, "_comfy_runtime_status",
                         return_value=status_fixture()),
            patch.object(webui.Api, "_model_index",
                         return_value=model_deps.build_index([])),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()

    def test_export_is_read_only_and_matches_path(self):
        out = json.loads(self.api.workflow_environment_lock("d:/workflows/anima.json"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["lock"]["format"], "cft-env-lock")
        self.assertEqual(out["lock"]["workflow"]["name"], "anima.json")
        self.assertNotIn("D:/workflows", json.dumps(out["lock"], ensure_ascii=False))

    def test_export_rejects_unknown_workflow(self):
        out = json.loads(self.api.workflow_environment_lock("D:/workflows/other.json"))
        self.assertFalse(out["ok"])
        self.assertIn("不在当前扫描结果", out["msg"])

    def test_diff_api_validates_and_reports(self):
        lock = workflow_env_lock.build_lock(self.row, status_fixture(), matches_fixture())
        out = json.loads(self.api.workflow_environment_diff(json.dumps(lock)))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["summary"]["packs"]["missing"], 1)
        self.assertEqual(out["summary"]["models"]["exact"], 2)
        bad = json.loads(self.api.workflow_environment_diff("{}"))
        self.assertFalse(bad["ok"])
        self.assertIn("format", bad["msg"])


if __name__ == "__main__":
    unittest.main()
