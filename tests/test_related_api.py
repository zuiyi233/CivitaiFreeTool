# -*- coding: utf-8 -*-
"""关联发现 / 模型目录 RPC 层：异步发现进度与取消、逐项版本切换、入队选项、目录分页清理、设置导入导出。"""
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import webui
from test_related_models import (FakeApi, FakeDownloader, MODEL_PAGE_HTML, make_model,
                                 make_version)


class PausingDownloader(FakeDownloader):
    def __init__(self):
        super().__init__()
        self.paused = []

    def pause_task(self, task):
        self.paused.append(task.id)


class RelatedApiV2Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.app_dir = os.path.join(self._tmp.name, "app")
        os.makedirs(self.app_dir)
        self.download_dir = os.path.join(self._tmp.name, "downloads")
        os.makedirs(self.download_dir)
        patcher = patch.object(config, "APP_DIR", self.app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.saved = []
        save_patcher = patch.object(config, "save", side_effect=lambda cfg: self.saved.append(dict(cfg)))
        save_patcher.start()
        self.addCleanup(save_patcher.stop)
        self.api = FakeApi()
        self.api.models["100"] = make_model(100)
        self.api.versions["1001"] = make_version(1001)
        self.api.models["140686"] = make_model(140686, "SDXL VAE", model_type="VAE", creator="someone",
                                               versions=[make_version(1406861, base="SDXL 1.0")])
        self.api.versions["1406861"] = self.api.models["140686"]["modelVersions"][0]
        self.api.html = MODEL_PAGE_HTML
        self.ui = webui.Api.__new__(webui.Api)
        self.ui.cfg = {"api_key": "test-key", "download_dir": self.download_dir,
                       "site_domain": "civitai.com", "route_by_type": False}
        self.ui.api = self.api
        self.ui.dl = PausingDownloader()
        self.ui.model_rows = []
        self.ui._paid_access_info = lambda version, model=None: None
        self.ui._download_target_state = lambda: ("", "")
        self.ui._route_dest_dir = lambda *a, **k: (None, "未分流", "none")
        self.ui._download_filename = lambda version, f, model_obj=None: (
            f.get("name") or "file.bin", os.path.splitext(f.get("name") or "file.bin")[0],
            os.path.splitext(f.get("name") or "file.bin")[1])
        self.ui._download_duplicate = lambda *a: None
        self.ui._preflight_file_size = lambda f: (0, False)
        self.ui._download_placement_check = lambda *a, **k: ([], [])
        self.ui._prefetch_task_cover = lambda task: None
        self.ui._choose_model_files = lambda version: self.api.model_files(version)
        self.ui._variant_suffix = lambda version, f: ""
        self.ui._download_duplicate_msg = lambda dup: "dup"
        self.ui._safe_archive_path = lambda root, sub: os.path.join(root, sub)
        self.ui._archive_root = lambda: self.app_dir

    def _wait_job(self, job_id, timeout=5):
        deadline = time.time() + timeout
        state = None
        while time.time() < deadline:
            state = self.ui.related_discover_state(job_id)
            if state["status"] != "running":
                return state
            time.sleep(0.02)
        return state

    def test_async_discover_progress_and_result(self):
        self.api.author_models = [make_model(100), make_model(101), make_model(102)]
        started = self.ui.related_discover_start("https://civitai.com/models/100")
        self.assertTrue(started["ok"], started)
        state = self._wait_job(started["job_id"])
        self.assertEqual(state["status"], "done")
        self.assertTrue(state["result"]["ok"], state)
        self.assertEqual(state["result"]["model"]["model_id"], "100")
        self.assertIn("follows", state["result"])
        self.assertEqual(state["progress"]["stage"], "done")
        self.assertFalse(self.ui.related_discover_state("nope")["ok"])
        self.assertFalse(self.ui.related_discover_start("")["ok"])

    def test_async_discover_cancel(self):
        gate = threading.Event()
        original = self.api.get_model

        def slow(model_id):
            gate.wait(3)
            return original(model_id)

        self.api.get_model = slow
        started = self.ui.related_discover_start("https://civitai.com/models/100")
        self.assertTrue(started["ok"])
        cancel = self.ui.related_discover_cancel(started["job_id"])
        self.assertTrue(cancel["ok"])
        gate.set()
        state = self._wait_job(started["job_id"])
        self.assertEqual(state["status"], "cancelled")
        self.assertFalse(self.ui.related_discover_cancel("nope")["ok"])

    def test_related_evaluate_switches_version(self):
        self.api.models["100"] = make_model(100, versions=[
            make_version(1002, base="Anima", published="2026-09-01T00:00:00Z"),
            make_version(1001, base="Anima", published="2026-08-01T00:00:00Z"),
        ])
        self.ui.related_discover("https://civitai.com/models/100")
        out = self.ui.related_evaluate("100", "1001")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["item"]["version_id"], "1001")
        self.assertTrue(out["item"]["manual"])
        self.assertEqual(len(out["item"]["versions"]), 2)
        self.assertFalse(self.ui.related_evaluate("", "")["ok"])
        self.assertFalse(self.ui.related_evaluate("999", "1")["ok"])

    def test_enqueue_max_gb_needs_confirm_and_confirm(self):
        items = [{"model_id": "100", "version_id": "1001", "size_kb": 102400}]
        out = self.ui.related_enqueue(items, {"max_gb": 0.01})
        self.assertFalse(out["ok"])
        self.assertTrue(out["needs_confirm"])
        self.assertEqual(out["msg_code"], "related.msg.planTooLarge")
        self.assertEqual(len(self.ui.dl.tasks), 0)
        out = self.ui.related_enqueue(items, {"max_gb": 0.01, "confirm": True})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["added"], 1)

    def test_enqueue_start_false_keeps_task_paused(self):
        out = self.ui.related_enqueue([{"model_id": "100", "version_id": "1001"}], {"start": False})
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["started"])
        self.assertEqual(self.ui.dl.paused, [self.ui.dl.tasks[0].id])
        self.assertIn("未开始", out["msg"])

    def test_enqueue_writes_task_id_and_reconcile_downloaded(self):
        out = self.ui.related_enqueue([{"model_id": "100", "version_id": "1001"}])
        task_id = out["items"][0]["task_id"]
        row = self.ui.catalog_search("", {"limit": 10})["items"][0]
        self.assertEqual(row["status"], "queued")
        self.assertEqual(row["task_id"], task_id)
        self.ui.dl.tasks[0].status = "done"
        row = self.ui.catalog_search("", {"limit": 10})["items"][0]
        self.assertEqual(row["status"], "downloaded")

    def test_catalog_pagination_and_cleanup(self):
        self.api.author_models = [make_model(i, "Ars Goetia - M%d" % i) for i in range(100, 107)]
        self.ui.related_group("prefix", "Azriaelis|Ars Goetia")
        out = self.ui.catalog_search("", {"page": 2, "page_size": 3})
        self.assertEqual(out["total"], 7)
        self.assertEqual(out["pages"], 3)
        self.assertEqual(len(out["items"]), 3)
        out = self.ui.catalog_cleanup(0, True, False, ["100"])
        self.assertEqual(out["deleted_models"], 1)
        self.assertEqual(self.ui.catalog_search("", {"limit": 50})["total"], 6)
        out = self.ui.catalog_cleanup(0, True, True, None)
        self.assertEqual(out["deleted_models"], 6)
        self.assertEqual(self.ui.catalog_search("", {"limit": 50})["total"], 0)

    def test_catalog_mark_seen(self):
        self.api.author_models = [make_model(100), make_model(101)]
        self.ui.catalog_follow("author", "Azriaelis|", "Azriaelis")
        self.ui.catalog_sync_follows()
        rows = self.ui.catalog_search("", {"limit": 50})["items"]
        self.assertTrue(all(r["is_new"] for r in rows))
        out = self.ui.catalog_mark_seen()
        self.assertEqual(out["cleared"], 2)
        rows = self.ui.catalog_search("", {"limit": 50})["items"]
        self.assertFalse(any(r["is_new"] for r in rows))

    def test_catalog_sync_follows_failure_visible(self):
        self.ui.catalog_follow("prefix", "Azriaelis|Ars Goetia", "Ars Goetia")
        self.api.fail_author = True
        out = self.ui.catalog_sync_follows()
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["synced"], 0)
        self.assertFalse(out["results"][0]["ok"])
        follows = self.ui.catalog_search("", {"limit": 10})["follows"]
        self.assertTrue(follows[0]["last_error"])
        self.assertEqual(self.ui.catalog_search("", {"limit": 10})["stats"]["follows_failed"], 1)

    def test_collection_pagination_and_diff_note(self):
        self.api.fail_collection = False
        self.api.author_models = [make_model(100), make_model(101)]
        self.api.collection["itemCount"] = 5
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["collection_items"]["expected"], 5)
        self.assertEqual(out["collection_items"]["missing"], 3)
        self.assertTrue(any(n["code"] == "related.note.collectionDiff" for n in out["notes"]))

    def test_collection_api_pagination(self):
        self.api.fail_collection = False
        pages = {
            None: {"items": [make_model(100)], "metadata": {"nextCursor": "c2"}},
            "c2": {"items": [make_model(101)], "metadata": {}},
        }
        calls = []

        def list_models(params=None):
            params = dict(params or {})
            calls.append(params)
            if "collectionId" in params:
                return pages.get(params.get("cursor"), {"items": []})
            return {"items": self.api.author_models, "metadata": {}}

        self.api.list_models = list_models
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertEqual(out["collection_items"]["source"], "api")
        self.assertEqual(out["collection_items"]["count"], 2)
        self.assertEqual([c.get("cursor") for c in calls if "collectionId" in c], [None, "c2"])

    def test_settings_options_export_import_reset(self):
        out = self.ui.related_settings()
        self.assertIn("options", out)
        self.assertFalse(out["options"]["catalog_auto_sync"])
        out = self.ui.related_save_settings({"mode": "allow", "list": ["Anima*"]},
                                            {"include_vae": False},
                                            {"max_plan_gb": 12.5, "catalog_auto_sync": True,
                                             "workflow_download_enabled": False})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["options"]["max_plan_gb"], 12.5)
        self.assertTrue(out["options"]["catalog_auto_sync"])
        self.assertFalse(out["options"]["workflow_download_enabled"])
        exported = self.ui.related_export_settings()
        self.assertEqual(exported["policy"]["list"], ["Anima*"])
        self.ui.cfg["base_model_policy"] = {"mode": "deny", "list": ["Pony"]}
        imported = self.ui.related_import_settings(json.dumps(exported))
        self.assertTrue(imported["ok"], imported)
        self.assertEqual(imported["policy"]["list"], ["Anima*"])
        self.assertEqual(imported["options"]["max_plan_gb"], 12.5)
        self.assertFalse(self.ui.related_import_settings("not json")["ok"])
        self.assertFalse(self.ui.related_import_settings("{}")["ok"])
        reset = self.ui.related_reset_settings()
        self.assertTrue(reset["ok"], reset)
        self.assertEqual(len(reset["policy"]["list"]), 10)
        self.assertEqual(reset["options"]["max_plan_gb"], 0)
        self.assertFalse(reset["options"]["catalog_auto_sync"])

    def test_related_group_collection_notes_and_follows(self):
        self.api.fail_collection = False
        self.api.author_models = [make_model(100), make_model(101)]
        out = self.ui.related_group("collection", "17525824")
        self.assertTrue(out["ok"], out)
        self.assertIn("follows", out)
        self.assertEqual(out["collection_items"]["count"], 2)
        out = self.ui.related_group("prefix", "Azriaelis|Ars Goetia", version_overrides={"100": "1001"})
        self.assertTrue(out["ok"], out)
        item = next(i for i in out["plan"]["items"] if i["model_id"] == "100")
        self.assertTrue(item["manual"])

    def test_discover_notes_and_follows_in_result(self):
        self.api.author_models = [make_model(100)]
        self.ui.catalog_follow("author", "Azriaelis|", "Azriaelis")
        out = self.ui.related_discover("https://civitai.com/models/100")
        self.assertEqual(len(out["follows"]), 1)
        self.assertEqual(out["recommended"][0]["kind"], "recommended")
        self.assertIn("options", out)

    def test_author_cache_persisted_in_catalog(self):
        self.api.author_models = [make_model(100), make_model(101)]
        first = self.ui._related_author_models("Azriaelis")
        self.assertEqual(len(first), 2)
        self.ui._related_author_cache = {}
        self.api.fail_author = True
        second = self.ui._related_author_models("Azriaelis")
        self.assertEqual(len(second), 2)
        self.assertFalse(self.ui._related_author_failed)


    def test_evaluate_then_enqueue_reuses_model_cache(self):
        calls = []
        original = self.api.get_model

        def counting(model_id):
            calls.append(str(model_id))
            return original(model_id)

        self.api.get_model = counting
        self.ui.related_evaluate("100", "")
        self.ui.related_enqueue([{"model_id": "100", "version_id": "1001"}])
        self.assertEqual(calls, ["100"])

if __name__ == "__main__":
    unittest.main()
