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
        self.assertIn(journal["entries"][0]["status"], ("installing", "submitted"))
        self.assertTrue(out["restart_required"])

    def test_execute_uses_configured_manager_url_when_discovery_lacks_it(self):
        seen = {}

        def poster(url, repo):
            seen.update({"url": url, "repo": repo})
            return {"ok": True, "status": 200}

        plan = {"ok": True, "steps": [self.plan["steps"][0]], "blockers": []}
        with patch.object(comfy_install.comfy_repair, "plan", return_value=plan),                 patch.object(comfy_install.comfy_runtime, "discover_root",
                             return_value={"root": self.root, "url": ""}):
            out = comfy_install.execute({"comfyui_url": "http://127.0.0.1:8199"},
                                        {}, confirm=True, urlopen=poster)
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen["url"], "http://127.0.0.1:8199")
        journal = comfy_install.load_journal()["entries"][-1]
        self.assertEqual(journal["url"], "http://127.0.0.1:8199")

    def test_manager_payloads_use_real_fields_not_repository(self):
        payloads = comfy_install._payloads("https://github.com/u/pack.git")
        self.assertEqual(payloads[0]["id"], "pack")
        self.assertEqual(payloads[0]["selected_version"], "latest")
        self.assertEqual(payloads[1]["files"], ["https://github.com/u/pack"])
        self.assertNotIn("repository", payloads[0])

    def test_manager_status_reads_queue_counts(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self):
                return json.dumps({"total_count": 2, "done_count": 1,
                                   "in_progress_count": 1,
                                   "is_processing": True}).encode("utf-8")

        out = comfy_install.manager_status("http://127.0.0.1:8188",
                                           urlopen=lambda url, timeout=0: Response())
        self.assertTrue(out["ok"])
        self.assertEqual(out["total"], 2)
        self.assertTrue(out["processing"])

    def test_refresh_marks_done_when_manager_queue_is_idle(self):
        comfy_install._save_journal({"entries": [{
            "id": "e1", "root": self.root, "results": [{
                "kind": "node_pack", "ok": True, "classes": ["DemoNode"]}],
            "status": "installing", "new_dirs": []}]})
        os.makedirs(os.path.join(self.root, "custom_nodes", "pack"))
        out = comfy_install.refresh("e1", status_fn=lambda url: {
            "ok": True, "total": 0, "done": 0, "processing": False})
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "done")
        self.assertTrue(out["restart_required"])
        self.assertEqual(out["new_dirs"], ["pack"])

    def test_verify_reports_missing_classes(self):
        comfy_install._save_journal({"entries": [{
            "id": "e2", "root": self.root, "results": [{
                "kind": "node_pack", "ok": True, "classes": ["DemoNode", "OtherNode"]}],
            "status": "done", "new_dirs": []}]})

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return b'{"DemoNode": {}}'

        out = comfy_install.verify("e2", urlopen=lambda url, timeout=0: Response())
        self.assertFalse(out["ok"])
        self.assertEqual(out["missing"], ["OtherNode"])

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
