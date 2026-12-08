# -*- coding: utf-8 -*-
"""N5 修复会话：稳定步骤 id、勾选持久化与 RPC 往返。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_repair
import config
import webui


def prepare():
    return {
        "ok": True,
        "environment": {"missing_packs": [
            {"title": "Impact Pack", "repo": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
             "classes": ["FaceDetailer"]},
            {"title": "Impact Pack", "repo": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
             "classes": ["FaceDetailer"]},
        ]},
        "nodes": {"missing": []},
        "models": {"items": [{"name": "cat.safetensors", "local": False, "can_download": True,
                              "download": {"model_id": "1", "version_id": "2",
                                           "file_ids": ["3"]}}]},
        "paths": {"ok": True, "warnings": []},
        "blockers": [], "warnings": [],
    }


class RepairSessionTests(unittest.TestCase):
    def test_step_ids_are_stable_and_unique(self):
        first = comfy_repair.plan(prepare())
        second = comfy_repair.plan(prepare())
        ids = [step["id"] for step in first["steps"]]
        self.assertEqual(ids, [step["id"] for step in second["steps"]])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(step_id.startswith("step-") for step_id in ids))

    def test_session_roundtrip_and_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, comfy_repair.SESSION_FILE)
            data = comfy_repair.load_sessions(path)
            comfy_repair.session_set(data, "C:/wf/a.json", "step-1", "done")
            comfy_repair.session_set(data, "C:/wf/a.json", "step-2", "skipped")
            comfy_repair.save_sessions(path, data)
            again = comfy_repair.load_sessions(path)
            self.assertEqual(comfy_repair.session_get(again, "C:/wf/a.json"),
                             {"step-1": "done", "step-2": "skipped"})
            comfy_repair.session_clear(again, "C:/wf/a.json")
            comfy_repair.save_sessions(path, again)
            self.assertEqual(comfy_repair.session_get(
                comfy_repair.load_sessions(path), "C:/wf/a.json"), {})
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_session_rejects_bad_status(self):
        with self.assertRaises(ValueError):
            comfy_repair.session_set({}, "x", "step-1", "running")
        with self.assertRaises(ValueError):
            comfy_repair.session_set({}, "x", "", "done")

    def test_rpc_get_set_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            api = webui.Api.__new__(webui.Api)
            with patch.object(config, "APP_DIR", folder):
                self.assertTrue(api.repair_session_set("C:/wf/a.json", "step-1", "skipped")["ok"])
                got = api.repair_session_get("C:/wf/a.json")
                self.assertEqual(got["steps"], {"step-1": "skipped"})
                self.assertTrue(api.repair_session_clear("C:/wf/a.json")["ok"])
                self.assertEqual(api.repair_session_get("C:/wf/a.json")["steps"], {})
                self.assertTrue(os.path.isfile(os.path.join(folder, comfy_repair.SESSION_FILE)))


if __name__ == "__main__":
    unittest.main()
