# -*- coding: utf-8 -*-
"""批次 B 接线：模型档案 / 工作流修复 / 自动化规则 RPC 与事件钩子。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import webui


class WiringTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.app = Path(self._tmp.name) / "app"
        self.app.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def api(self, rows=None):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": [], "models_dir": "", "archive_dir": ""}
        a.model_rows = list(rows or [])
        a.mm_scan_state = {"running": False, "msg": "", "rows": []}
        return a

    def row(self, path="D:/m/cat.safetensors"):
        return {"path": path, "name": os.path.basename(path), "civitai_name": "Cat",
                "type": "LORA", "base": "SDXL 1.0", "size": 1024, "mtime": 3,
                "modelId": "7", "verId": "8", "has_cover": False,
                "info": {"tags": ["anime"], "trainedWords": ["cat"]}}

    def test_model_dossier_rpc(self):
        row = self.row()
        a = self.api([row])
        a._model_usage_data = lambda refresh=False, sample_limit=3: {
            "items": [{"path": row["path"], "usage_count": 2, "media_count": 1,
                       "workflow_count": 1, "last_used": 10,
                       "media_samples": [{"path": "D:/out/a.png"}],
                       "workflow_samples": []}]}
        out = json.loads(a.model_dossier(row["path"]))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["usage"]["usage_count"], 2)
        self.assertEqual(out["usage"]["media"][0]["path"], "D:/out/a.png")
        missing = json.loads(a.model_dossier("D:/none.safetensors"))
        self.assertFalse(missing["ok"])
        empty = json.loads(self.api().model_dossier(row["path"]))
        self.assertFalse(empty["ok"])

    def test_comfy_repair_plan_rpc(self):
        a = self.api()
        a.workflow_prepare = lambda path, refresh=False: json.dumps({
            "ok": True, "paths": {"ok": True, "warnings": []},
            "environment": {"missing_packs": [
                {"title": "Impact", "repo": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
                 "classes": ["FaceDetailer"]}]},
            "nodes": {"missing": ["FaceDetailer"]}, "models": {"items": []},
            "blockers": [], "warnings": [],
        })
        out = json.loads(a.comfy_repair_plan("D:/wf/a.json"))
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["ready"])
        self.assertTrue(out["steps"][0]["command"].startswith("git clone https://"))
        self.assertNotIn("\\", out["steps"][0]["command"])
        bad = json.loads(a.comfy_repair_plan(""))
        self.assertFalse(bad["ok"])

    def rules(self, action="notify", **when):
        return {"version": 1, "rules": [{
            "name": "规则", "on": "download.completed", "when": when,
            "then": {"action": action, "message": "通知我"}, "enabled": True}]}

    def test_automation_save_plan_run_audit(self):
        row = self.row()
        a = self.api([row])
        with patch.object(config, "APP_DIR", str(self.app)):
            saved = json.loads(a.mm_automation("save", {"rules": self.rules(name_contains="cat")}))
            self.assertTrue(saved["ok"], saved)
            status = json.loads(a.mm_automation("status"))
            self.assertEqual(len(status["rules"]), 1)
            plan = json.loads(a.mm_automation(
                "plan", {"event": "download.completed", "path": row["path"]}))
            self.assertEqual(len(plan["actions"]), 1, plan)
            nohit = json.loads(a.mm_automation(
                "plan", {"event": "download.completed", "path": row["path"],
                         "rules": self.rules(name_contains="dog")}))
            self.assertEqual(nohit["actions"], [])
            need = json.loads(a.mm_automation(
                "run", {"event": "download.completed", "path": row["path"]}))
            self.assertTrue(need["need_confirm"], need)
            ran = json.loads(a.mm_automation(
                "run", {"event": "download.completed", "path": row["path"], "confirm": True}))
            self.assertTrue(ran["ok"], ran)
            self.assertEqual(ran["results"][0]["msg"], "通知我")
            audit = json.loads(a.mm_automation("audit"))
        self.assertEqual(audit["rows"][0]["action"], "notify")
        self.assertTrue(audit["rows"][0]["ok"])

    def test_automation_rejects_unknown(self):
        a = self.api()
        with patch.object(config, "APP_DIR", str(self.app)):
            bad = json.loads(a.mm_automation("save", {"rules": {"version": 1, "rules": [
                {"name": "x", "on": "download.completed", "when": {},
                 "then": {"action": "run_shell"}}]}}))
            self.assertFalse(bad["ok"])
            self.assertTrue(bad["errors"])
            event = json.loads(a.mm_automation("plan", {"event": "nope"}))
            self.assertFalse(event["ok"])

    def test_fire_is_idempotent(self):
        row = self.row()
        a = self.api([row])
        calls = []
        a._automation_execute = lambda actions: calls.append(actions) or actions
        with patch.object(config, "APP_DIR", str(self.app)):
            saved = a.mm_automation("save", {"rules": self.rules(name_contains="cat")})
            self.assertTrue(json.loads(saved)["ok"])
            first = a._automation_fire("download.completed", row)
            second = a._automation_fire("download.completed", row)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(len(calls), 1)

    def test_automation_archive_uses_confirmed_chain(self):
        row = self.row()
        a = self.api([row])
        seen = {}

        def archive(paths, confirm=False):
            seen.update({"paths": paths, "confirm": confirm})
            return json.dumps({"ok": True, "msg": "已归档 1 个模型"})

        a.model_archive_apply = archive
        with patch.object(config, "APP_DIR", str(self.app)):
            a.mm_automation("save", {"rules": self.rules(action="archive", name_contains="cat")})
            out = json.loads(a.mm_automation(
                "run", {"event": "download.completed", "path": row["path"], "confirm": True}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen, {"paths": [row["path"]], "confirm": True})


    def test_trial_start_status_image_guard(self):
        a = self.api()
        started = {}

        class FakeClient:
            def __init__(self, base_url, opener=None, timeout=15):
                self.base_url = base_url

            def available(self):
                return {"ok": True, "devices": ["GPU"]}

        def fake_run(record, client, out_dir, cancel=None, on_progress=None, **kwargs):
            record["status"] = "done"
            record["stage"] = "done"
            record["images"] = {"a": [], "b": []}
            if on_progress:
                on_progress(record)
            started["done"] = True
            return record

        with patch.object(config, "APP_DIR", str(self.app)), \
                patch.object(webui.workflow_trial, "ComfyClient", FakeClient), \
                patch.object(webui.workflow_trial, "run_pair", fake_run):
            bad = json.loads(a.trial_start({"checkpoint": ""}))
            self.assertFalse(bad["ok"])
            out = json.loads(a.trial_start({
                "checkpoint": "sdxl.safetensors", "positive": "cat",
                "a": {"seed": 1}, "b": {"seed": 2}}))
            self.assertTrue(out["ok"], out)
            trial_id = out["id"]
            self.assertTrue(os.path.isfile(os.path.join(out["dir"], "trial.json")))
            for _ in range(100):
                status = json.loads(a.trial_status(trial_id))
                if not status["running"]:
                    break
                import time as _time
                _time.sleep(0.01)
            self.assertEqual(status["record"]["status"], "done")
            self.assertTrue(started.get("done"))
            missing = json.loads(a.trial_status("nope"))
            self.assertFalse(missing["ok"])
            for name in ("../trial.json", "a/../trial.json", "x.exe", ""):
                guarded = json.loads(a.trial_image(trial_id, name))
                self.assertFalse(guarded["ok"], name)
            cancel = json.loads(a.trial_cancel())
            self.assertFalse(cancel["ok"])

    def test_trial_resume_reuses_record_and_skips_done(self):
        a = self.api()
        captured = {}

        class FakeClient:
            def __init__(self, base_url, opener=None, timeout=15):
                self.base_url = base_url

            def available(self):
                return {"ok": True, "devices": ["GPU"]}

        def fake_run(record, client, out_dir, cancel=None, on_progress=None, **kwargs):
            captured["resume"] = kwargs.get("resume")
            captured["prompt"] = (record.get("prompts") or {}).get("a")
            record["status"] = "done"
            record["stage"] = "done"
            if on_progress:
                on_progress(record)
            return record

        with patch.object(config, "APP_DIR", str(self.app)):
            folder = self.app / "trial_runs" / "t1"
            folder.mkdir(parents=True)
            params = webui.workflow_trial.normalize({
                "checkpoint": "sdxl.safetensors", "positive": "cat",
                "a": {"seed": 1}, "b": {"seed": 2}})
            record = webui.workflow_trial.new_record("t1", "", params)
            record["status"] = "failed"
            record["stage"] = "failed"
            record["prompts"] = {"a": "p1"}
            webui.workflow_trial.save_record(folder, record)
        with patch.object(config, "APP_DIR", str(self.app)),                 patch.object(webui.workflow_trial, "ComfyClient", FakeClient),                 patch.object(webui.workflow_trial, "run_pair", fake_run):
            out = json.loads(a.trial_resume("t1"))
            self.assertTrue(out["ok"], out)
            for _ in range(100):
                if not getattr(a, "_trial_state", {}).get("running"):
                    break
                import time as _time
                _time.sleep(0.01)
            self.assertTrue(captured.get("resume"))
            self.assertEqual(captured.get("prompt"), "p1")
            saved = json.loads((folder / "trial.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "done")
            again = json.loads(a.trial_resume("t1"))
            self.assertFalse(again["ok"])
            self.assertIn("完成", again["msg"])

    def test_trial_start_reports_unavailable_comfy(self):
        a = self.api()

        class DownClient:
            def __init__(self, base_url, opener=None, timeout=15):
                pass

            def available(self):
                raise webui.workflow_trial.TrialError("ComfyUI 不可用：连接被拒绝")

        with patch.object(config, "APP_DIR", str(self.app)),                 patch.object(webui.workflow_trial, "ComfyClient", DownClient):
            out = json.loads(a.trial_start({"checkpoint": "sdxl.safetensors"}))
        self.assertFalse(out["ok"])
        self.assertIn("不可用", out["msg"])
        self.assertFalse(getattr(a, "_trial_state", {}).get("running"))
        self.assertFalse((self.app / "trial_runs").exists())

    def test_trial_image_reads_only_trial_folder(self):
        a = self.api()
        trial_dir = self.app / "trial_runs" / "t1"
        trial_dir.mkdir(parents=True)
        (trial_dir / "a_01.png").write_bytes(b"png")
        with patch.object(config, "APP_DIR", str(self.app)):
            out = json.loads(a.trial_image("t1", "a_01.png"))
            self.assertTrue(out["ok"], out)
            self.assertTrue(out["dataUri"].startswith("data:image/png;base64,"))
            outside = self.app / "secret.png"
            outside.write_bytes(b"x")
            denied = json.loads(a.trial_image("..", "secret.png"))
            self.assertFalse(denied["ok"])

if __name__ == "__main__":
    unittest.main()
