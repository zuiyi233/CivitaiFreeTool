# -*- coding: utf-8 -*-
"""更新影响 / 更新日志 / 安全回滚：只读分析、显式确认、回收站与只恢复不删除。"""
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import webui


def write(path, data=b"model"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def usage_report(path, media=2, workflow=1):
    return {
        "ok": True,
        "coverage": {"models": 1, "media_ready": True, "media_scanned": 3,
                     "workflows_scanned": 1, "unused_reliable": True},
        "items": [{
            "path": path, "name": os.path.basename(path), "type": "LORA", "base": "SDXL",
            "media_count": media, "workflow_count": workflow, "usage_count": media + workflow,
            "last_used": 1800, "duplicate_group": "",
            "media_samples": [{"filename": "a.png", "path": "D:/out/a.png", "kind": "media"}],
            "workflow_samples": [{"title": "wf.json", "path": "D:/wf/wf.json", "kind": "workflow"}],
        }],
    }


class UpdateSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app_dir = os.path.join(self.tmp.name, "appdata")
        os.makedirs(self.app_dir, exist_ok=True)
        self.patch = patch.object(config, "APP_DIR", self.app_dir)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.model_dir = os.path.join(self.tmp.name, "models")
        self.old = write(os.path.join(self.model_dir, "base.safetensors"), b"old")
        self.a = self.make_api()

    def make_api(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = copy.deepcopy(config.DEFAULTS)
        a.cfg["api_key"] = "synthetic-test-key"
        a.cfg["site_domain"] = "civitai.red"
        a.model_rows = []
        a._updates = {"items": {}}
        a.dl = SimpleNamespace(tasks=[], history={})
        a._save_updates = Mock(return_value=True)
        return a

    def rec(self, **over):
        rec = {
            "model_id": "1", "model_name": "Alpha", "model_type": "LORA",
            "local_version": "10", "local_name": "v1", "local_base": "SDXL",
            "has_update": True, "latest_version": "20", "latest_name": "v2",
            "latest_base": "Illustrious", "latest_size": 2 * 1024 * 1024,
            "url": "https://civitai.red/models/1?modelVersionId=20",
            "ver_list": [
                {"id": "20", "name": "v2", "base": "Illustrious", "size": 2 * 1024 * 1024,
                 "url": "https://civitai.red/models/1?modelVersionId=20"},
                {"id": "21", "name": "v3", "base": "Illustrious", "size": 3 * 1024 * 1024,
                 "url": "https://civitai.red/models/1?modelVersionId=21"},
            ],
        }
        rec.update(over)
        return rec

    def journal_entry(self, **over):
        entry = {
            "id": "e1", "task_id": "t1", "task_ids": ["t1"], "model_id": "1",
            "model_name": "Alpha", "old_path": self.old, "old_version": "10",
            "old_name": "v1", "old_base": "SDXL", "old_exists": True,
            "new_version": "20", "new_name": "v2", "new_base": "Illustrious",
            "new_url": "https://civitai.red/models/1?modelVersionId=20",
            "target_dir": os.path.dirname(self.old), "new_path": "",
            "created_at": 100, "updated_at": 100, "status": "queued",
        }
        entry.update(over)
        return entry

    def test_impact_reuses_usage_and_reports_compatibility(self):
        self.a._updates = {"items": {self.old: self.rec()}}
        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(self.old)), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=10 ** 10)):
            data = json.loads(self.a.update_impact([self.old]))
        self.assertTrue(data["ok"], data)
        item = data["items"][0]
        self.assertEqual(item["usage"]["usage_count"], 3)
        self.assertEqual(item["usage"]["media_count"], 2)
        self.assertEqual(item["samples"]["media"][0]["filename"], "a.png")
        self.assertEqual(item["new_version"], "20")
        self.assertEqual(item["new_bytes"], 2 * 1024 * 1024)
        self.assertTrue(item["dir_exists"] and item["dir_writable"])
        self.assertTrue(any("底模会从 SDXL 换成 Illustrious" in w for w in item["warnings"]))
        self.assertEqual(data["summary"]["count"], 1)
        self.assertEqual(data["summary"]["referenced"], 1)
        self.assertEqual(data["summary"]["with_warnings"], 1)
        self.assertEqual(data["coverage"]["media_scanned"], 3)

        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(self.old)), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=10 ** 10)):
            picked = json.loads(self.a.update_impact([self.old], "21"))
        self.assertEqual(picked["items"][0]["new_name"], "v3")
        self.assertEqual(picked["items"][0]["new_bytes"], 3 * 1024 * 1024)
        self.assertTrue(any("指定版本" in w for w in picked["items"][0]["warnings"]))

    def test_impact_warns_on_low_disk_and_honest_unknowns(self):
        rec = self.rec(latest_size=None, latest_base="", ver_list=[
            {"id": "20", "name": "v2", "base": "", "size": None}])
        self.a._updates = {"items": {self.old: rec}}
        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(self.old)), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)):
            data = json.loads(self.a.update_impact([self.old]))
        warnings = data["items"][0]["warnings"]
        self.assertTrue(any("体积未知" in w for w in warnings), warnings)
        self.assertTrue(any("新版底模未知" in w for w in warnings), warnings)
        self.assertFalse(any("空间可能不足" in w for w in warnings), "体积未知时不得编造空间结论")

        self.a._updates = {"items": {self.old: self.rec()}}
        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(self.old)), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)):
            low = json.loads(self.a.update_impact([self.old]))
        self.assertTrue(any("空间可能不足" in w for w in low["items"][0]["warnings"]))

    def test_impact_caps_at_fifty_and_marks_missing_records(self):
        paths = [write(os.path.join(self.model_dir, "m%02d.safetensors" % i)) for i in range(51)]
        self.a._updates = {"items": {p: self.rec() for p in paths[:50]}}
        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(paths[0])), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=10 ** 10)):
            data = json.loads(self.a.update_impact(paths))
        self.assertEqual(data["summary"]["count"], 50)
        self.assertTrue(data["summary"]["truncated"])
        self.assertTrue(any("最多分析 50 个" in w for w in data["warnings"]))

        self.a._updates = {"items": {}}
        with patch.object(webui.Api, "_model_usage_data", return_value=usage_report(self.old)), \
             patch.object(webui.shutil, "disk_usage", return_value=SimpleNamespace(free=10 ** 10)):
            one = json.loads(self.a.update_impact([self.old]))
        self.assertTrue(any("没有这个模型的更新检查记录" in w for w in one["items"][0]["warnings"]))

    def test_journal_records_and_backfills_task_status(self):
        new_dir = os.path.join(self.tmp.name, "models")
        self.a._record_update_journal(
            {"task_id": "t1", "task_ids": ["t1"]}, self.old, self.rec(), "20", "v2",
            "https://civitai.red/models/1?modelVersionId=20")
        with open(os.path.join(self.app_dir, "update_journal.json"), encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("token=", raw)
        self.assertNotIn("signature=", raw)
        data = json.loads(self.a.update_journal())
        self.assertEqual(len(data["items"]), 1)
        entry = data["items"][0]
        self.assertEqual(entry["status"], "queued")
        self.assertTrue(entry["old_exists"])
        self.assertEqual(entry["new_url"], "https://civitai.red/models/1?modelVersionId=20")

        new_path = write(os.path.join(new_dir, "new.safetensors"), b"new")
        task = SimpleNamespace(id="t1", dest_dir=new_dir, filename="new.safetensors",
                               status="done", error="")
        self.a._journal_update_status(task, "done")
        done = json.loads(self.a.update_journal())["items"][0]
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["new_path"], os.path.abspath(new_path))
        self.assertTrue(done["new_exists"])

        # 重复入队（同一 task）不产生第二条记录
        self.a._record_update_journal({"task_id": "t1"}, self.old, self.rec(), "20")
        self.assertEqual(len(json.loads(self.a.update_journal())["items"]), 1)

    def test_journal_refresh_reconciles_queue_and_history(self):
        self.a._record_update_journal({"task_id": "t1"}, self.old, self.rec(), "20")
        new_path = write(os.path.join(self.model_dir, "new.safetensors"), b"new")
        self.a.dl = SimpleNamespace(tasks=[
            SimpleNamespace(id="t1", dest_dir=os.path.dirname(new_path),
                            filename=os.path.basename(new_path), status="done", error="")],
            history={})
        self.a.scan_models = Mock()
        data = json.loads(self.a.update_journal(refresh=True))
        self.assertEqual(data["items"][0]["status"], "done")
        self.assertEqual(data["items"][0]["new_path"], os.path.abspath(new_path))

        entry = self.journal_entry(id="e2", task_id="t2", task_ids=["t2"])
        self.a._save_update_journal({"entries": [entry]})
        self.a.dl = SimpleNamespace(tasks=[], history={
            "t2": {"status": "error", "error": "校验失败", "dest_dir": "", "filename": ""}})
        failed = json.loads(self.a.update_journal(refresh=True))["items"][0]
        self.assertEqual(failed["status"], "failed")
        self.assertIn("校验失败", failed["note"])

    def test_rollback_redownload_status_is_reconciled(self):
        entry = self.journal_entry(status="done", new_path=os.path.join(self.model_dir, "new.safetensors"),
                                   rollback={"at": 1, "status": "redownload_queued",
                                             "mode": "redownload_old", "task_id": "r1", "msg": ""})
        self.a._save_update_journal({"entries": [entry]})
        self.a.dl = SimpleNamespace(tasks=[
            SimpleNamespace(id="r1", dest_dir=self.model_dir, filename="base.safetensors",
                            status="done", error="")], history={})
        done = json.loads(self.a.update_journal(refresh=True))["items"][0]
        self.assertEqual(done["rollback"]["status"], "done")
        self.assertIn("旧版文件已恢复", done["rollback"]["msg"])
        self.assertTrue(done["old_exists"])

        task = SimpleNamespace(id="r1", dest_dir=self.model_dir, filename="base.safetensors",
                               status="error", error="校验失败")
        self.a._journal_update_status(task, "failed", "校验失败")
        failed = json.loads(self.a.update_journal())["items"][0]
        self.assertEqual(failed["rollback"]["status"], "failed")
        self.assertIn("校验失败", failed["rollback"]["msg"])
        self.assertIn("新版未被删除", failed["rollback"]["msg"])

    def test_rollback_requires_confirmation_then_recycles_new_only(self):
        new_path = write(os.path.join(self.model_dir, "new.safetensors"), b"new")
        self.a._save_update_journal({"entries": [
            self.journal_entry(new_path=new_path, status="done")]})
        need = json.loads(self.a.rollback_update("e1"))
        self.assertTrue(need["need_confirm"])
        self.assertEqual(need["plan"], "trash_new")
        self.assertTrue(os.path.isfile(new_path))
        self.assertTrue(os.path.isfile(self.old))
        for truthy_string in ("false", "0", "no", ""):
            again = json.loads(self.a.rollback_update("e1", truthy_string))
            self.assertTrue(again["need_confirm"], truthy_string)
            self.assertTrue(os.path.isfile(new_path), truthy_string)

        removed = []
        def fake_rm(path):
            removed.append(path)
            os.remove(path)
            return {"ok": True, "msg": "已移入回收站"}
        self.a.rm_file = fake_rm
        self.a.scan_models = Mock()
        done = json.loads(self.a.rollback_update("e1", True))
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["mode"], "trash_new")
        self.assertEqual(removed, [new_path])
        self.assertTrue(os.path.isfile(self.old), "旧版必须保持原位")
        self.assertFalse(os.path.exists(new_path))
        self.assertEqual(json.loads(self.a.update_journal())["items"][0]["rollback"]["status"], "done")
        self.a.scan_models.assert_called_once()

    def test_rollback_old_present_new_gone_is_a_noop(self):
        self.a._save_update_journal({"entries": [
            self.journal_entry(new_path=os.path.join(self.model_dir, "gone.safetensors"),
                               status="done")]})
        self.a.rm_file = Mock()
        done = json.loads(self.a.rollback_update("e1", True))
        self.assertTrue(done["ok"])
        self.assertEqual(done["mode"], "none")
        self.a.rm_file.assert_not_called()
        self.assertTrue(os.path.isfile(self.old))

    def test_rollback_missing_old_redownloads_without_deleting_new(self):
        new_path = write(os.path.join(self.model_dir, "new.safetensors"), b"new")
        entry = self.journal_entry(new_path=new_path, status="done", old_path="")
        self.a._save_update_journal({"entries": [entry]})
        captured = {}

        def fake_enqueue(url, dest_dir=None, skip_if_exists=False):
            captured.update(url=url, dest_dir=dest_dir, skip=skip_if_exists)
            return {"ok": True, "task_id": "r1"}
        self.a._enqueue_one = fake_enqueue
        self.a.rm_file = Mock()
        done = json.loads(self.a.rollback_update("e1", True))
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["mode"], "redownload_old")
        self.assertEqual(captured["url"], "https://civitai.red/models/1?modelVersionId=10")
        self.assertEqual(captured["dest_dir"], self.model_dir)
        self.assertTrue(captured["skip"])
        self.assertTrue(os.path.isfile(new_path), "旧版缺失时绝不允许删除新版")
        self.a.rm_file.assert_not_called()
        self.assertEqual(done["entry"]["rollback"]["status"], "redownload_queued")

    def test_rollback_refuses_unknown_or_same_path(self):
        self.assertFalse(json.loads(self.a.rollback_update("missing", True))["ok"])
        self.a._save_update_journal({"entries": [
            self.journal_entry(new_path=self.old, status="done")]})
        self.a.rm_file = Mock()
        bad = json.loads(self.a.rollback_update("e1", True))
        self.assertFalse(bad["ok"])
        self.a.rm_file.assert_not_called()

    def test_mm_download_version_records_journal(self):
        self.a._updates = {"items": {self.old: self.rec()}}
        self.a._enqueue_one = Mock(return_value={"ok": True, "task_id": "t7"})
        self.a._mark_replace_old = Mock()
        self.a._record_update_journal = Mock()
        r = self.a.mm_download_version(self.old, "21")
        self.assertTrue(r["ok"], r)
        self.a._record_update_journal.assert_called_once()
        args = self.a._record_update_journal.call_args[0]
        self.assertEqual(args[3], "21")
        self.assertEqual(args[4], "v3")
        self.assertTrue(args[5].endswith("modelVersionId=21"))

    def test_mm_update_models_records_after_enqueue(self):
        self.a._updates = {"items": {self.old: self.rec()}}
        self.a.model_rows = [{"path": self.old, "modelId": "1", "verId": "10"}]
        self.a.mm_progress = {"running": False}
        self.a._enqueue_one = Mock(return_value={"ok": True, "task_id": "t8"})
        self.a._mark_replace_old = Mock()
        self.a._record_update_journal = Mock()
        r = self.a.mm_update_models([self.old])
        self.assertTrue(r["ok"], r)
        for _ in range(100):
            if not self.a.mm_progress.get("running"):
                break
            time.sleep(0.01)
        self.a._record_update_journal.assert_called_once()


if __name__ == "__main__":
    unittest.main()
