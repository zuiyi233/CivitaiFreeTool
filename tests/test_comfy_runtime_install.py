# -*- coding: utf-8 -*-
"""v12 N1：ComfyUI 运行时归属、受控安装 journal 与回滚。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_install
import comfy_service
import config


class FakeProc:
    pid = 4321


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "ComfyUI")
        os.makedirs(self.root)
        open(os.path.join(self.root, "main.py"), "w").close()
        self.patches = [
            patch.object(config, "APP_DIR", self.tmp.name),
            patch.object(comfy_service.comfy_runtime, "discover_root",
                         return_value={"root": self.root, "warnings": []}),
            patch.object(comfy_service, "find_python", return_value="python.exe"),
            patch.object(comfy_service, "port_open", return_value=False),
            patch.object(comfy_service, "health", return_value={"ok": False}),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_status_reports_root_and_saved_pid(self):
        out = comfy_service.status({"comfyui_url": "http://127.0.0.1:8199"})
        self.assertTrue(out["root_found"])
        self.assertEqual(out["port"], 8199)
        self.assertFalse(out["managed"])
        self.assertFalse(out["reachable"])

    def test_start_requires_confirmation_and_records_pid(self):
        self.assertTrue(comfy_service.start({}, confirm=False)["need_confirm"])
        started = comfy_service.start({}, confirm=True, popen=lambda *a, **k: FakeProc(),
                                      health_fn=lambda url: {"ok": True})
        self.assertTrue(started["ok"], started)
        state = comfy_service._load_state()
        self.assertEqual(state["pid"], 4321)
        self.assertEqual(state["root"], self.root)

    def test_start_refuses_occupied_port(self):
        with patch.object(comfy_service, "port_open", return_value=True):
            out = comfy_service.start({}, confirm=True)
        self.assertFalse(out["ok"])
        self.assertIn("端口", out["msg"])

    def test_stop_refuses_unknown_owner(self):
        comfy_service._save_state({"pid": 4321, "root": self.root, "port": 8188})
        with patch.object(comfy_service, "_owns_process", return_value=False):
            out = comfy_service.stop({}, confirm=True)
        self.assertFalse(out["ok"])
        self.assertIn("拒绝", out["msg"])
        self.assertTrue(os.path.isfile(comfy_service._state_path()))

    def test_stop_removes_owned_process(self):
        comfy_service._save_state({"pid": 4321, "root": self.root, "port": 8188})
        with patch.object(comfy_service, "_owns_process", return_value=True), \
                patch.object(comfy_service.subprocess, "run") as run:
            out = comfy_service.stop({}, confirm=True)
        self.assertTrue(out["ok"], out)
        run.assert_called_once()
        self.assertFalse(os.path.isfile(comfy_service._state_path()))


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "ComfyUI")
        os.makedirs(os.path.join(self.root, "custom_nodes"))
        open(os.path.join(self.root, "main.py"), "w").close()
        self.patches = [
            patch.object(config, "APP_DIR", self.tmp.name),
            patch.object(comfy_install.comfy_runtime, "discover_root",
                         return_value={"root": self.root, "url": "http://127.0.0.1:8188"}),
        ]
        for item in self.patches:
            item.start()
        self.plan = {"ok": True, "steps": [
            {"id": "s1", "kind": "node_pack", "title": "Pack", "repo": "https://github.com/u/pack"},
            {"id": "s2", "kind": "model", "title": "Model", "version_id": "1"},
        ], "blockers": []}

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_execute_requires_confirmation(self):
        with patch.object(comfy_install.comfy_repair, "plan", return_value=self.plan):
            out = comfy_install.execute({}, {}, confirm=False)
        self.assertTrue(out["need_confirm"])
        self.assertEqual(len(out["preview"]["executable"]), 2)

    def test_execute_writes_journal_and_new_dirs(self):
        def installer(url, repo):
            os.makedirs(os.path.join(self.root, "custom_nodes", "pack"))
            return {"ok": True, "status": 200}

        with patch.object(comfy_install.comfy_repair, "plan", return_value=self.plan):
            out = comfy_install.execute(
                {}, {}, confirm=True, urlopen=installer,
                download_fn=lambda step: {"ok": True, "task_ids": ["t1"]})
        self.assertTrue(out["ok"], out)
        self.assertEqual([row["kind"] for row in out["results"]], ["node_pack", "model"])
        self.assertEqual(out["new_dirs"], ["pack"])
        journal = comfy_install.load_journal()
        self.assertEqual(journal["entries"][0]["id"], out["id"])
        self.assertEqual(journal["entries"][0]["status"], "done")

    def test_rollback_only_moves_new_dirs_to_trash(self):
        os.makedirs(os.path.join(self.root, "custom_nodes", "keep"))
        before = ["keep"]
        new_dir = os.path.join(self.root, "custom_nodes", "new")
        os.makedirs(new_dir)
        journal = {"entries": [{"id": "e1", "root": self.root, "before": before,
                                 "new_dirs": ["keep", "new"], "status": "failed"}]}
        comfy_install._save_journal(journal)
        moved = []
        out = comfy_install.rollback("e1", confirm=True, trash_fn=lambda paths: moved.extend(paths) or True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(moved, [new_dir])
        self.assertEqual(comfy_install.load_journal()["entries"][0]["status"], "rolled_back")

    def test_no_executable_steps_stays_manual(self):
        plan = {"ok": True, "steps": [{"id": "m1", "kind": "model", "title": "M"}],
                "blockers": []}
        with patch.object(comfy_install.comfy_repair, "plan", return_value=plan):
            out = comfy_install.execute({}, {}, confirm=True)
        self.assertFalse(out["ok"])
        self.assertIn("没有可通过 Manager", out["msg"])


if __name__ == "__main__":
    unittest.main()
