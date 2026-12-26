# -*- coding: utf-8 -*-
"""资产真相账本：任务/历史/模型行/媒体账本归并与关闭证明。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

import asset_state
import browser_bridge
import config
import webui


class AssetStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cft-asset-")
        self.path = os.path.join(self.tmp, "asset_state.json")
        self.file = os.path.join(self.tmp, "model.safetensors")
        Path(self.file).write_bytes(b"1234")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def task(self, status="error", filename="model.safetensors", verification="unverified"):
        return {"id": "t1", "status": status, "dest_dir": self.tmp, "filename": filename,
                "total": 4, "verification_status": verification,
                "model_id": "11", "version_id": "22", "file_id": "33",
                "modelName": "M", "error": "HTTP 429"}

    def test_error_task_with_file_is_present(self):
        record = asset_state.from_task(self.task())
        self.assertEqual(record["key"], "model:11:22:33")
        self.assertEqual(record["status"], "present_unverified")
        self.assertTrue(record["present"])
        self.assertFalse(record["verified"])

    def test_error_task_without_file_is_failed(self):
        record = asset_state.from_task(self.task(filename="missing.safetensors"))
        self.assertEqual(record["status"], "failed")
        self.assertFalse(record["present"])

    def test_verified_history_is_verified(self):
        row = {"id": "h1", "status": "done", "file_path": self.file,
               "verification_status": "verified", "sha256": "a" * 64,
               "model_id": "11", "version_id": "22"}
        record = asset_state.from_history(row)
        self.assertEqual(record["status"], "verified")
        self.assertTrue(record["verified"])

    def test_model_row_is_disk_proof(self):
        row = {"path": self.file, "name": "model.safetensors", "modelId": "11",
               "versionId": "22", "sha256": "b" * 64}
        record = asset_state.from_model(row)
        self.assertEqual(record["status"], "present_unverified")
        self.assertTrue(record["present"])

    def test_media_ledger_proof_without_path(self):
        record = asset_state.from_media("image", "9", {"status": "downloaded", "downloaded": True})
        self.assertEqual(record["key"], "image:9")
        self.assertEqual(asset_state.proof_status(record), "present_unverified")

    def test_reconcile_preview_does_not_write(self):
        out = asset_state.reconcile(self.path, tasks=[self.task()], preview=True)
        self.assertEqual(out["total"], 1)
        self.assertFalse(os.path.exists(self.path))
        out = asset_state.reconcile(self.path, tasks=[self.task()])
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(asset_state.find(self.path)["total"], 1)

    def test_verified_record_survives_failed_task_for_other_file(self):
        asset_state.reconcile(self.path, history=[{
            "id": "h1", "status": "done", "file_path": self.file,
            "verification_status": "verified", "model_id": "11", "version_id": "22"}])
        asset_state.reconcile(self.path, tasks=[self.task(filename="missing.safetensors")])
        data = json.loads(Path(self.path).read_text(encoding="utf-8"))
        # 历史没有 fileId，键是 model:11:22:*；失败任务有 fileId，键不同，不能互相覆盖
        self.assertEqual(data["records"]["model:11:22:*"]["status"], "verified")
        self.assertEqual(data["records"]["model:11:22:33"]["status"], "failed")

    def test_disk_loss_downgrades_verified(self):
        asset_state.reconcile(self.path, history=[{
            "id": "h1", "status": "done", "file_path": self.file,
            "verification_status": "verified", "model_id": "11", "version_id": "22"}])
        os.remove(self.file)
        asset_state.reconcile(self.path, history=[{
            "id": "h1", "status": "done", "file_path": self.file,
            "verification_status": "verified", "model_id": "11", "version_id": "22"}])
        self.assertEqual(asset_state.find(self.path)["items"][0]["status"], "missing")

    def test_status_map_has_model_and_media_keys(self):
        asset_state.reconcile(self.path, tasks=[self.task()],
                             media_ledger={"image:9": {"status": "downloaded", "downloaded": True}})
        mapping = asset_state.status_map(self.path)
        self.assertIn("model:11:22", mapping)
        self.assertIn("model:11:*", mapping)
        self.assertIn("image:9", mapping)


class AssetAuditTest(unittest.TestCase):
    def test_audit_groups_problems_and_duplicate_sha(self):
        records = {
            "missing-a": {"key": "missing-a", "status": "missing", "path": "C:/gone/a", "title": "A"},
            "missing-b": {"key": "missing-b", "status": "missing", "path": "C:/gone/b", "title": "B"},
            "failed": {"key": "failed", "status": "failed", "path": "C:/gone/c", "note": "HTTP 429"},
            "unverified": {"key": "unverified", "status": "present_unverified", "path": "C:/ok/c",
                           "present": True},
            "verified-1": {"key": "verified-1", "status": "verified", "path": "C:/ok/one",
                           "present": True, "sha256": "A" * 64},
            "verified-2": {"key": "verified-2", "status": "verified", "path": "C:/ok/two",
                           "present": True, "sha256": "a" * 64},
            "active": {"key": "active", "status": "downloading", "path": ""},
        }
        out = asset_state.audit(records, limit=1)
        self.assertTrue(out["ok"])
        self.assertEqual(out["health"], "attention")
        self.assertEqual(out["total"], 7)
        self.assertEqual(out["problems"]["missing"]["count"], 2)
        self.assertEqual(len(out["problems"]["missing"]["items"]), 1)
        self.assertEqual(out["problems"]["failed"]["count"], 1)
        self.assertEqual(out["problems"]["present_unverified"]["count"], 1)
        self.assertEqual(out["duplicates"]["count"], 1)
        self.assertEqual(out["duplicates"]["group_total"], 1)
        self.assertEqual(out["duplicates"]["groups"][0]["count"], 2)
        self.assertEqual(out["problem_total"], 5)
        self.assertEqual(out["active"], 1)
        self.assertEqual(out["limit"], 1)

    def test_empty_library_is_healthy(self):
        out = asset_state.audit({})
        self.assertEqual(out["health"], "ok")
        self.assertEqual(out["problem_total"], 0)
        self.assertEqual(out["total"], 0)


class CloseProofTest(unittest.TestCase):
    def test_model_close_requires_asset_proof(self):
        row = {"tabId": 5, "windowId": 1, "kind": "model", "modelId": "11", "versionId": "22",
               "url": "https://civitai.com/models/11?modelVersionId=22", "tabIds": [5]}
        denied = browser_bridge.plan_tab_close([5], [row], require_downloaded=True)
        self.assertEqual(denied["count"], 0)
        self.assertEqual(denied["refused"][0]["reason"], "not_downloaded")
        allowed = browser_bridge.plan_tab_close([5], [row], require_downloaded=True,
                                                assets={"model:11:22": {"status": "present_unverified"}})
        self.assertEqual(allowed["count"], 1)
        self.assertTrue(allowed["will_close"][0]["downloaded"])

    def test_model_close_accepts_other_version_via_wildcard(self):
        row = {"tabId": 7, "windowId": 1, "kind": "model", "modelId": "11", "versionId": "99",
               "url": "https://civitai.com/models/11?modelVersionId=99", "tabIds": [7]}
        allowed = browser_bridge.plan_tab_close([7], [row], require_downloaded=True,
                                                assets={"model:11:*": {"status": "verified"}})
        self.assertEqual(allowed["count"], 1)
        self.assertTrue(allowed["will_close"][0]["downloaded"])

    def test_media_close_accepts_asset_proof(self):
        row = {"tabId": 6, "windowId": 1, "kind": "image", "imageId": "9",
               "url": "https://civitai.com/images/9", "tabIds": [6]}
        allowed = browser_bridge.plan_tab_close([6], [row], require_downloaded=True,
                                                assets={"image:9": {"status": "archived"}})
        self.assertEqual(allowed["count"], 1)
        self.assertTrue(allowed["will_close"][0]["archived"])


if __name__ == "__main__":
    unittest.main()


class AssetApiTest(unittest.TestCase):
    def test_api_reconcile_and_read(self):
        from unittest.mock import Mock, patch
        import shutil
        tmp = tempfile.mkdtemp(prefix="cft-asset-api-")
        self.addCleanup(shutil.rmtree, tmp, True)
        f = os.path.join(tmp, "model.safetensors")
        Path(f).write_bytes(b"x")
        task = Mock()
        task.to_dict.return_value = {
            "id": "t1", "status": "done", "dest_dir": tmp, "filename": "model.safetensors",
            "total": 1, "verification_status": "verified", "model_id": "1", "version_id": "2",
            "file_id": "3"}
        api = webui.Api.__new__(webui.Api)
        api.dl = Mock(tasks=[task], get_history=Mock(return_value=[]))
        api.model_rows = []
        api._asset_media_ledger = lambda: {}
        with patch.object(config, "APP_DIR", tmp):
            out = api.asset_reconcile()
            self.assertEqual(out["total"], 1)
            got = api.asset_states(kind="model")
            self.assertEqual(got["items"][0]["status"], "verified")
            mapping = api.asset_status_map()
            self.assertIn("model:1:2", mapping)
            audit = api.asset_audit()
            self.assertEqual(audit["total"], 1)
            self.assertEqual(audit["health"], "ok")
            self.assertEqual(audit["summary"]["counts"]["verified"], 1)
            self.assertFalse(audit["persisted"])
            synced = api.asset_sync()
            self.assertTrue(synced["persisted"])
            self.assertEqual(synced["total"], 1)
            self.assertGreaterEqual(synced["added"], 0)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "asset_state.json")))
