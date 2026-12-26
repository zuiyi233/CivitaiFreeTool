# -*- coding: utf-8 -*-
"""关联模型发现 / 底模白名单 / 下载计划 / 本地模型目录 / 工作流落点。"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import civitai_api
import config
import model_catalog
import related_models
import webui


MODEL_PAGE_HTML = """
<html><body>
<div class="mantine-Stack-root">
  <a href="/collections/17525824">Ars Goetia</a>
  <span>Collection - 53 items</span>
</div>
<h3>Optional Files</h3>
<div class="mantine-Card-root">
  <a href="/models/140686/foo">SDXL VAE</a>
  <span class="mantine-Badge-label">VAE</span>
  <div>v1.0 <!-- -->•<!-- --> sdxl_vae.safetensors</div>
  <div>334.64 MB</div>
  <a href="/api/download/models/155933?fileId=233666">Download</a>
</div>
<div class="mantine-Card-root">
  <a href="/models/200001/bar">Upscaler Pack</a>
  <span class="mantine-Badge-label">Upscaler</span>
  <div>v2.0 <!-- -->•<!-- --> 4x.pth</div>
  <div>67.2 MB</div>
  <a href="/api/download/models/200002?fileId=200003">Download</a>
</div>
<h3>Required Resources</h3>
<div class="mantine-Card-root">
  <a href="/models/300001/baz">Text Encoder</a>
  <span class="mantine-Badge-label">Text Encoder</span>
  <div>v1.0 <!-- -->•<!-- --> te.safetensors</div>
  <div>1.2 GB</div>
  <a href="/api/download/models/300002?fileId=300003">Download</a>
</div>
</body></html>
"""


def make_model(model_id=100, name="Ars Goetia - Bael", model_type="LORA", creator="Azriaelis",
               versions=None, tags=None, downloads=1200):
    if versions is None:
        versions = [{
            "id": model_id * 10 + 1, "name": "v1.0", "baseModel": "Anima",
            "publishedAt": "2026-06-01T00:00:00Z", "availability": "Public",
            "stats": {"downloadCount": 500},
            "files": [{"id": model_id * 100 + 1, "name": "bael.safetensors", "type": "Model",
                       "sizeKB": 102400.0, "primary": True, "hashes": {"SHA256": "a" * 64}}],
        }]
    return {
        "id": model_id, "name": name, "type": model_type,
        "creator": {"username": creator}, "tags": tags or ["ars goetia", "anima"],
        "stats": {"downloadCount": downloads}, "nsfw": False,
        "hasActivePaidAccess": False, "modelVersions": versions,
    }


def make_version(version_id=1001, base="Anima", published="2026-06-01T00:00:00Z",
                 availability="Public", files=None, downloads=500):
    return {
        "id": version_id, "modelId": 100, "name": "v1.0", "baseModel": base,
        "publishedAt": published, "availability": availability,
        "stats": {"downloadCount": downloads},
        "files": files if files is not None else [{
            "id": version_id * 10, "name": "model.safetensors", "type": "Model",
            "sizeKB": 2048.0, "primary": True, "hashes": {"SHA256": "b" * 64},
        }],
    }


class SeedParsingTests(unittest.TestCase):
    def test_parse_seed_kinds(self):
        self.assertEqual(related_models.parse_seed("https://civitai.com/models/123/foo")["kind"], "model")
        self.assertEqual(related_models.parse_seed("https://civitai.red/models/123?modelVersionId=9")["id"], "123")
        self.assertEqual(related_models.parse_seed("https://civitai.com/collections/17525824")["kind"], "collection")
        self.assertEqual(related_models.parse_seed("https://civitai.com/user/Azriaelis")["kind"], "author")
        self.assertEqual(related_models.parse_seed("https://civitai.com/images/555")["kind"], "image")
        self.assertEqual(related_models.parse_seed("https://civitai.com/api/download/models/77")["kind"], "download")
        self.assertEqual(related_models.parse_seed("https://example.com/models/1")["kind"], "unknown")
        self.assertEqual(related_models.parse_seed("")["kind"], "unknown")


class ModelPageParsingTests(unittest.TestCase):
    def test_collections_and_recommended(self):
        page = related_models.parse_model_page(MODEL_PAGE_HTML)
        self.assertEqual(page["collections"], [{"id": "17525824", "name": "Ars Goetia", "item_count": 53}])
        recs = page["recommended"]
        self.assertEqual(len(recs), 3)
        vae = recs[0]
        self.assertEqual(vae["model_id"], "140686")
        self.assertEqual(vae["version_id"], "155933")
        self.assertEqual(vae["file_id"], "233666")
        self.assertEqual(vae["component_type"], "VAE")
        self.assertTrue(vae["is_vae"])
        self.assertFalse(vae["is_required"])
        self.assertTrue(vae["default_checked"])
        self.assertEqual(vae["file_name"], "sdxl_vae.safetensors")
        self.assertAlmostEqual(vae["size_kb"], 334.64 * 1024, places=1)
        optional = recs[1]
        self.assertFalse(optional["is_vae"])
        self.assertFalse(optional["default_checked"])
        required = recs[2]
        self.assertTrue(required["is_required"])
        self.assertTrue(required["default_checked"])

    def test_empty_html_is_safe(self):
        self.assertEqual(related_models.parse_model_page(""), {"collections": [], "recommended": []})
        self.assertEqual(related_models.parse_model_page(None), {"collections": [], "recommended": []})


class PolicyTests(unittest.TestCase):
    def test_default_policy_contains_user_allowlist(self):
        policy = related_models.normalize_policy(None)
        self.assertEqual(policy["mode"], "allow")
        for name in ("Krea 2", "Anima", "MOSS Image", "Qwen 2.1", "MiniMax H3", "MiniMax H3 Image"):
            self.assertIn(name, policy["list"])
        self.assertIn("Krea 2 Turbo", policy["list"])
        self.assertIn("Anima Turbo", policy["list"])
        self.assertIn("MOSS Image Turbo", policy["list"])
        self.assertIn("Qwen 2.1 Turbo", policy["list"])
        self.assertEqual(len(policy["list"]), 10)

    def test_policy_normalization(self):
        policy = related_models.normalize_policy({"mode": "deny", "list": "Anima, Pony\nAnima",
                                                  "version_pick": "bogus", "max_age_months": "-3"})
        self.assertEqual(policy["mode"], "deny")
        self.assertEqual(policy["list"], ["Anima", "Pony"])
        self.assertEqual(policy["version_pick"], "newest_allowed_base")
        self.assertEqual(policy["max_age_months"], 0)
        self.assertEqual(related_models.normalize_policy({"mode": "weird"})["mode"], "allow")

    def test_choose_version_skips_disallowed_and_paid(self):
        model = make_model(versions=[
            make_version(3, base="Pony", published="2026-09-01T00:00:00Z"),
            make_version(2, base="Anima", availability="EarlyAccess", published="2026-08-01T00:00:00Z"),
            make_version(1, base="Anima", published="2026-07-01T00:00:00Z"),
        ])
        version, reason = related_models.choose_version(model, None)
        self.assertEqual(version["id"], 1)
        self.assertEqual(reason, "ok")

    def test_choose_version_latest_only_if_allowed(self):
        model = make_model(versions=[
            make_version(2, base="Pony", published="2026-09-01T00:00:00Z"),
            make_version(1, base="Anima", published="2026-07-01T00:00:00Z"),
        ])
        policy = {"version_pick": "latest_only_if_allowed"}
        version, reason = related_models.choose_version(model, policy)
        self.assertIsNone(version)
        self.assertEqual(reason, "base_not_allowed")

    def test_choose_version_age_and_downloads(self):
        old = make_version(1, base="Anima", published="2020-01-01T00:00:00Z", downloads=5)
        model = make_model(versions=[old])
        version, reason = related_models.choose_version(model, {"max_age_months": 6})
        self.assertIsNone(version)
        self.assertEqual(reason, "too_old")
        version, reason = related_models.choose_version(model, {"min_downloads": 100})
        self.assertIsNone(version)
        self.assertEqual(reason, "low_downloads")

    def test_deny_mode_and_off_mode(self):
        model = make_model(versions=[make_version(1, base="Anima")])
        self.assertIsNone(related_models.choose_version(model, {"mode": "deny", "list": ["Anima"]})[0])
        self.assertEqual(related_models.choose_version(model, {"mode": "off", "list": []})[0]["id"], 1)


class EvaluateAndPlanTests(unittest.TestCase):
    def test_evaluate_statuses(self):
        policy = None
        eligible = related_models.evaluate_model(make_model(1), policy, {})
        self.assertEqual(eligible["status"], "eligible")
        self.assertTrue(eligible["default_checked"])
        self.assertEqual(eligible["base_model"], "Anima")
        self.assertEqual(eligible["file_id"], "101")

        local = related_models.evaluate_model(
            make_model(2), policy, {"2": [{"version_id": "21", "path": "D:/m/x.safetensors"}]})
        self.assertEqual(local["status"], "local")
        self.assertFalse(local["default_checked"])
        self.assertEqual(local["local_path"], "D:/m/x.safetensors")

        update = related_models.evaluate_model(
            make_model(3), policy, {"3": [{"version_id": "999", "path": "D:/m/old.safetensors"}]})
        self.assertEqual(update["status"], "update_available")
        self.assertFalse(update["default_checked"])
        self.assertEqual(update["local_version_id"], "999")

        blocked = related_models.evaluate_model(
            make_model(4, versions=[make_version(41, base="Pony")]), policy, {})
        self.assertEqual(blocked["status"], "skipped_base")
        self.assertEqual(blocked["reason"], "base_not_allowed")
        self.assertFalse(blocked["default_checked"])

        paid = related_models.evaluate_model(
            make_model(5, versions=[make_version(51, base="Anima", availability="EarlyAccess")]), policy, {})
        self.assertEqual(paid["status"], "skipped_paid")
        self.assertFalse(paid["default_checked"])

    def test_build_plan_summary(self):
        models = [make_model(1), make_model(2, versions=[make_version(21, base="Pony")])]
        plan = related_models.build_plan(models, None, {})
        self.assertEqual(plan["summary"]["total"], 2)
        self.assertEqual(plan["summary"]["eligible"], 1)
        self.assertEqual(plan["summary"]["skipped"], 1)
        self.assertEqual(plan["summary"]["by_base"]["Anima"]["eligible"], 1)
        self.assertEqual(plan["summary"]["by_base"]["Pony"]["skipped"], 1)

    def test_recommended_plan_items_defaults(self):
        recs = related_models.parse_recommended(MODEL_PAGE_HTML)
        items = related_models.recommended_plan_items(recs, None)
        by_id = {item["model_id"]: item for item in items}
        self.assertTrue(by_id["140686"]["default_checked"])
        self.assertFalse(by_id["200001"]["default_checked"])
        self.assertTrue(by_id["300001"]["default_checked"])
        self.assertEqual(by_id["140686"]["reason"], "vae")
        self.assertEqual(by_id["300001"]["reason"], "required")

        off = related_models.recommended_plan_items(
            recs, {"include_required": False, "include_vae": False, "include_optional": True})
        by_id = {item["model_id"]: item for item in off}
        self.assertFalse(by_id["140686"]["default_checked"])
        self.assertTrue(by_id["200001"]["default_checked"])
        self.assertFalse(by_id["300001"]["default_checked"])


class SeriesGroupingTests(unittest.TestCase):
    def test_series_prefix(self):
        self.assertEqual(related_models.series_prefix("Ars Goetia - Bael"), "Ars Goetia")
        self.assertEqual(related_models.series_prefix("Ars Goetia: Bael"), "Ars Goetia")
        self.assertEqual(related_models.series_prefix("Ars Goetia [Anima]"), "Ars Goetia")
        self.assertEqual(related_models.series_prefix("Bael"), "")
        self.assertEqual(related_models.series_prefix("A - B"), "")

    def test_group_and_filter(self):
        models = [
            make_model(1, "Ars Goetia - Bael", tags=["ars goetia", "demon"]),
            make_model(2, "Ars Goetia - Paimon", tags=["ars goetia"]),
            make_model(3, "Ars Goetia - Agares", tags=["demon"]),
            make_model(4, "Other Model", tags=["demon"]),
        ]
        groups = related_models.group_author_series(models, models[0])
        kinds = {(g["kind"], g["name"]): g["count"] for g in groups}
        self.assertEqual(kinds[("prefix", "Ars Goetia")], 3)
        self.assertEqual(kinds[("tag", "demon")], 3)
        self.assertEqual(kinds[("author", "")], 4)
        prefix_group = next(g for g in groups if g["kind"] == "prefix")
        self.assertEqual([m["id"] for m in related_models.filter_group(models, prefix_group)], [1, 2, 3])
        tag_group = next(g for g in groups if g["kind"] == "tag" and g["name"] == "demon")
        self.assertEqual([m["id"] for m in related_models.filter_group(models, tag_group)], [1, 3, 4])
        self.assertEqual(len(related_models.filter_group(models, {"kind": "author"})), 4)

    def test_collection_fallback(self):
        models = [
            make_model(1, "Ars Goetia - Bael", tags=["ars goetia"]),
            make_model(2, "Ars Goetia - Paimon", tags=[]),
            make_model(3, "Unrelated", tags=["other"]),
        ]
        picked, confidence = related_models.collection_fallback_models(models, "Ars Goetia", models[0], 2)
        self.assertEqual([m["id"] for m in picked], [1, 2])
        self.assertEqual(confidence, "high")
        picked, confidence = related_models.collection_fallback_models(models, "Nothing", models[2], 0)
        self.assertEqual(picked, [])
        self.assertEqual(confidence, "none")


class WorkflowFileTests(unittest.TestCase):
    def test_workflow_model_detection_and_files(self):
        self.assertTrue(related_models.is_workflow_model({"type": "Workflows"}))
        self.assertFalse(related_models.is_workflow_model({"type": "LORA"}))
        self.assertFalse(related_models.is_workflow_model(None))
        version = make_version(9, files=[
            {"id": 1, "name": "preview.png", "type": "Image", "primary": False},
            {"id": 2, "name": "flow.zip", "type": "Archive", "primary": True, "sizeKB": 12.0},
            {"id": 3, "name": "notes.txt", "type": "Other", "primary": False},
        ])
        files = related_models.workflow_files(version)
        self.assertEqual([f["id"] for f in files], [2])
        no_primary = make_version(9, files=[
            {"id": 3, "name": "notes.txt", "type": "Other", "primary": False},
            {"id": 4, "name": "flow.json", "type": "Workflow", "primary": False},
        ])
        self.assertEqual([f["id"] for f in related_models.workflow_files(no_primary)], [3, 4])
        self.assertEqual(related_models.primary_file(version, "Workflows")["id"], 2)
        self.assertEqual(related_models.primary_file(version, "LORA")["id"], 2)

    def test_primary_file_prefers_weight(self):
        version = make_version(9, files=[
            {"id": 1, "name": "readme.txt", "type": "Other", "primary": True},
            {"id": 2, "name": "w.safetensors", "type": "Model", "primary": False},
        ])
        self.assertEqual(related_models.primary_file(version, "LORA")["id"], 2)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cat = model_catalog.Catalog(os.path.join(self._tmp.name, "catalog.sqlite3"))

    def test_upsert_search_and_stats(self):
        self.cat.upsert_model(make_model(1, "Ars Goetia - Bael"),
                              source={"kind": "collection", "ref": "17525824", "name": "Ars Goetia"})
        self.cat.upsert_model(make_model(2, "Other", versions=[make_version(21, base="Pony")]),
                              source={"kind": "author", "ref": "Azriaelis", "name": "Azriaelis"})
        self.assertEqual(self.cat.known_model_ids(), {"1", "2"})
        rows = self.cat.search()
        self.assertEqual(len(rows), 2)
        row = next(r for r in rows if r["model_id"] == "1")
        self.assertEqual(row["version"]["base_model"], "Anima")
        self.assertEqual(row["version"]["file_id"], "101")
        self.assertEqual(row["sources"][0]["source_name"], "Ars Goetia")
        self.assertEqual(len(self.cat.search(query="bael")), 1)
        self.assertEqual([r["model_id"] for r in self.cat.search(base_model="Pony")], ["2"])
        self.assertEqual([r["model_id"] for r in self.cat.search(source="collection")], ["1"])
        self.assertEqual(self.cat.stats()["total"], 2)

    def test_record_evaluation_respects_user_decisions(self):
        self.cat.upsert_model(make_model(1))
        self.cat.record_evaluation([{"model_id": "1", "version_id": "11", "status": "eligible", "reason": "ok"}])
        self.assertEqual(self.cat.search()[0]["status"], "eligible")
        self.cat.set_decision("1", "11", "wanted_later")
        self.cat.record_evaluation([{"model_id": "1", "version_id": "11", "status": "skipped_policy",
                                     "reason": "base_not_allowed"}])
        self.assertEqual(self.cat.search()[0]["status"], "wanted_later")
        self.cat.set_decision("1", "11", "ignored")
        self.assertEqual([r["model_id"] for r in self.cat.search(status="ignored")], ["1"])

    def test_reevaluate_updates_policy_status(self):
        self.cat.upsert_model(make_model(1))
        self.cat.record_evaluation([{"model_id": "1", "version_id": "101", "status": "eligible", "reason": "ok"}])
        summary = self.cat.reevaluate({"mode": "deny", "list": ["Anima"]}, {})
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(self.cat.search()[0]["status"], "skipped_policy")
        self.assertEqual(self.cat.search()[0]["decision"]["reason"], "base_not_allowed")

    def test_follows(self):
        self.cat.follow("collection", "17525824", "Ars Goetia")
        self.cat.follow("prefix", "Azriaelis|Ars Goetia", "Ars Goetia")
        self.assertEqual(len(self.cat.follows()), 2)
        self.cat.mark_synced("collection", "17525824", "1")
        self.assertEqual(self.cat.follows()[0]["kind"], "collection")
        self.assertGreater(self.cat.follows()[0]["last_synced_at"], 0)
        self.cat.unfollow("collection", "17525824")
        self.assertEqual([f["kind"] for f in self.cat.follows()], ["prefix"])

    def test_upsert_models_batch_and_recommended_preserved(self):
        self.cat.upsert_model(make_model(1), recommended=[{"model_id": "9", "is_vae": True}])
        self.cat.upsert_models([make_model(1), make_model(2)], source={"kind": "author", "ref": "x"})
        row = next(r for r in self.cat.search() if r["model_id"] == "1")
        self.assertEqual(row["recommended"][0]["model_id"], "9")


class FakeApi:
    def __init__(self):
        self.models = {}
        self.versions = {}
        self.html = ""
        self.collection = {"id": 17525824, "name": "Ars Goetia", "itemCount": 2,
                           "user": {"username": "Azriaelis"}}
        self.author_models = []
        self.trpc_result = {"status": "error", "data": None}
        self.enums = {"BaseModel": ["Anima", "Pony", "Krea 2"]}
        self.list_calls = []
        self.fail_collection = True
        self.fail_author = False

    def get_model(self, model_id):
        model = self.models.get(str(model_id))
        if model is None:
            raise civitai_api.CivitaiError("not found")
        return model

    def get_model_version(self, version_id):
        version = self.versions.get(str(version_id))
        if version is None:
            raise civitai_api.CivitaiError("not found")
        return version

    def list_models(self, params=None):
        self.list_calls.append(dict(params or {}))
        params = params or {}
        if "collectionId" in params:
            if self.fail_collection:
                raise civitai_api.CivitaiError("collectionId invalid")
            return {"items": self.author_models}
        if "username" in params:
            if self.fail_author:
                raise civitai_api.CivitaiError("HTTP 503: busy", status=503)
            return {"items": self.author_models, "metadata": {}}
        if "baseModels" in params:
            return {"items": self.author_models[:1]}
        return {"items": []}

    def get_collection(self, collection_id):
        return self.collection

    def get_enums(self):
        return self.enums

    def get_model_page_html(self, model_id):
        return self.html

    def trpc_query(self, path, payload=None):
        return self.trpc_result

    def workflow_files(self, version):
        return [f for f in version.get("files", []) if f.get("type") == "Archive"]

    def model_files(self, version, explicit_file_id=None):
        return [f for f in version.get("files", []) if f.get("type") == "Model"]

    def resolve_url(self, url):
        return "100", "1001"

    def file_download_url(self, version, file):
        return "https://civitai.com/api/download/models/%s?fileId=%s" % (version["id"], file["id"])

    def pick_file(self, version):
        files = self.model_files(version)
        return files[0], 0


class FakeDownloader:
    def __init__(self):
        self.tasks = []

    def add_task(self, task):
        self.tasks.append(task)


class RpcTests(unittest.TestCase):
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
        self.ui.dl = FakeDownloader()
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

    def test_related_discover_model(self):
        self.api.author_models = [
            make_model(100, "Ars Goetia - Bael"),
            make_model(101, "Ars Goetia - Paimon"),
            make_model(102, "Ars Goetia - Agares"),
            make_model(103, "Other"),
        ]
        out = self.ui.related_discover("https://civitai.com/models/100")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["model"]["model_id"], "100")
        self.assertEqual(out["model"]["status"], "eligible")
        self.assertEqual(out["collections"][0]["id"], "17525824")
        self.assertEqual(len(out["recommended"]), 3)
        vae = next(r for r in out["recommended"] if r["model_id"] == "140686")
        self.assertTrue(vae["default_checked"])
        self.assertEqual(out["author"]["username"], "Azriaelis")
        self.assertEqual(out["author"]["total"], 4)
        kinds = {(g["kind"], g["name"]) for g in out["author"]["groups"]}
        self.assertIn(("prefix", "Ars Goetia"), kinds)
        self.assertIn(("author", ""), kinds)
        rows = self.ui.catalog_search("", {"limit": 50})["items"]
        self.assertEqual({r["model_id"] for r in rows}, {"100", "140686"})

    def test_related_discover_collection_fallback(self):
        self.api.author_models = [
            make_model(100, "Ars Goetia - Bael", tags=["ars goetia"]),
            make_model(101, "Ars Goetia - Paimon", tags=["ars goetia"]),
            make_model(102, "Other", tags=["other"]),
        ]
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["collection_items"]["source"], "author_fallback")
        self.assertEqual(out["collection_items"]["count"], 2)
        self.assertTrue(any("启发式" in n or "匹配" in n for n in out["notes"]))
        self.assertEqual(len(out["plan"]["items"]), 2)

    def test_related_discover_collection_api(self):
        self.api.fail_collection = False
        self.api.author_models = [make_model(100), make_model(101)]
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertEqual(out["collection_items"]["source"], "api")
        self.assertEqual(out["collection_items"]["count"], 2)

    def test_related_discover_trpc(self):
        self.api.trpc_result = {"status": "ok", "data": {"items": [make_model(100), make_model(101)]}}
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertEqual(out["collection_items"]["source"], "trpc")
        self.assertEqual(out["collection_items"]["count"], 2)

    def test_related_discover_trpc_reuses_author_cache(self):
        self.api.author_models = [make_model(100), make_model(101)]
        self.api.trpc_result = {"status": "ok", "data": {"items": [
            {"id": 100, "name": "Ars Goetia - Bael"}, {"id": 101, "name": "Ars Goetia - Paimon"}]}}
        calls = []
        original = self.api.get_model

        def counting_get_model(model_id):
            calls.append(str(model_id))
            return original(model_id)

        self.api.get_model = counting_get_model
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertEqual(out["collection_items"]["source"], "trpc")
        self.assertEqual(out["collection_items"]["count"], 2)
        self.assertEqual(calls, [])
        self.assertTrue(all(item["version_id"] for item in out["plan"]["items"]))

    def test_related_discover_trpc_fetches_unknown_items(self):
        self.api.author_models = [make_model(100)]
        self.api.models["101"] = make_model(101)
        self.api.trpc_result = {"status": "ok", "data": {"items": [
            {"id": 100, "name": "Ars Goetia - Bael"}, {"id": 101, "name": "Other author"}]}}
        calls = []
        original = self.api.get_model

        def counting_get_model(model_id):
            calls.append(str(model_id))
            return original(model_id)

        self.api.get_model = counting_get_model
        out = self.ui.related_discover("https://civitai.com/collections/17525824")
        self.assertEqual(out["collection_items"]["source"], "trpc")
        self.assertEqual(out["collection_items"]["count"], 2)
        self.assertEqual(calls, ["101"])

    def test_related_discover_author(self):
        self.api.author_models = [make_model(100), make_model(101), make_model(102)]
        out = self.ui.related_discover("https://civitai.com/user/Azriaelis")
        self.assertTrue(out["ok"])
        self.assertEqual(out["author"]["total"], 3)
        self.assertTrue(out["author"]["groups"])

    def test_related_discover_author_failure_keeps_seed(self):
        self.api.fail_author = True
        out = self.ui.related_discover("https://civitai.com/models/100")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["model"]["model_id"], "100")
        self.assertEqual(out["author"]["total"], 0)
        self.assertTrue(any("作者作品列表" in n for n in out["notes"]))

    def test_related_group_author_failure_reports_error(self):
        self.api.fail_author = True
        out = self.ui.related_group("prefix", "Azriaelis|Ars Goetia", "100")
        self.assertFalse(out["ok"])
        self.assertIn("作者作品列表", out["msg"])

    def test_related_discover_unknown_and_bad(self):
        out = self.ui.related_discover("https://example.com/foo")
        self.assertFalse(out["ok"])
        out = self.ui.related_discover("https://civitai.com/models/999")
        self.assertFalse(out["ok"])

    def test_related_discover_download_url_resolves_to_model(self):
        out = self.ui.related_discover("https://civitai.com/api/download/models/1001")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["seed"]["kind"], "model")
        self.assertEqual(out["seed"]["id"], "100")
        self.assertEqual(out["model"]["model_id"], "100")

    def test_related_group_prefix_and_collection(self):
        self.api.author_models = [
            make_model(100, "Ars Goetia - Bael"),
            make_model(101, "Ars Goetia - Paimon"),
            make_model(102, "Ars Goetia - Agares"),
            make_model(103, "Other", tags=["other"]),
        ]
        out = self.ui.related_group("prefix", "Azriaelis|Ars Goetia")
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["plan"]["items"]), 3)
        out = self.ui.related_group("collection", "17525824")
        self.assertTrue(out["ok"])
        self.assertEqual(out["confidence"], "heuristic")
        self.assertEqual(len(out["plan"]["items"]), 3)
        out = self.ui.related_group("bogus", "x")
        self.assertFalse(out["ok"])

    def test_related_enqueue_uses_explicit_version_and_file(self):
        out = self.ui.related_enqueue([{
            "model_id": "100", "version_id": "1001", "file_id": "",
            "source_kind": "collection", "source_ref": "17525824", "source_name": "Ars Goetia",
            "reason": "collection",
        }])
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["added"], 1)
        self.assertEqual(len(self.ui.dl.tasks), 1)
        task = self.ui.dl.tasks[0]
        self.assertEqual(task.filename, "bael.safetensors")
        self.assertIn("fileId=10001", task.url)
        self.assertEqual(task.info["model_id"], "100")
        self.assertEqual(str(task.info["version_id"]), "1001")
        rows = self.ui.catalog_search("", {"limit": 10})["items"]
        self.assertEqual(rows[0]["status"], "queued")

    def test_related_enqueue_validation(self):
        out = self.ui.related_enqueue([])
        self.assertFalse(out["ok"])
        out = self.ui.related_enqueue([{"model_id": "100", "version_id": "1001", "file_id": "999"}])
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed"], 1)
        out = self.ui.related_enqueue([{"model_id": "999", "version_id": "1"}])
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed"], 1)

    def test_related_enqueue_workflow_model_goes_to_workflows_dir(self):
        wf_version = make_version(3396041, base="Anima", files=[
            {"id": 11, "name": "flow.zip", "type": "Archive", "sizeKB": 12.0, "primary": True},
            {"id": 12, "name": "preview.png", "type": "Image", "primary": False},
        ])
        wf_model = make_model(339604, "My Workflow", model_type="Workflows", versions=[wf_version])
        self.api.models["339604"] = wf_model
        self.api.versions["3396041"] = wf_version
        out = self.ui.related_enqueue([{"model_id": "339604", "version_id": "3396041"}])
        self.assertTrue(out["ok"], out)
        task = self.ui.dl.tasks[0]
        self.assertEqual(task.filename, "flow.zip")
        self.assertEqual(task.dest_dir, os.path.join(self.download_dir, "Workflows"))
        self.assertTrue(task.info.get("dest_explicit"))

    def test_enqueue_one_workflow_dest_dir(self):
        wf_version = make_version(3396041, base="Anima", files=[
            {"id": 11, "name": "flow.zip", "type": "Archive", "sizeKB": 12.0, "primary": True},
        ])
        wf_model = make_model(339604, "My Workflow", model_type="Workflows", versions=[wf_version])
        self.api.models["339604"] = wf_model
        self.api.versions["3396041"] = wf_version
        item = self.ui._enqueue_one("https://civitai.com/models/339604", _version=wf_version,
                                    _model_id="339604", _model_obj=wf_model)
        self.assertTrue(item["ok"], item)
        task = self.ui.dl.tasks[0]
        self.assertEqual(task.filename, "flow.zip")
        self.assertEqual(task.dest_dir, os.path.join(self.download_dir, "Workflows"))
        self.assertEqual(item["dest_dir"], os.path.join(self.download_dir, "Workflows"))

    def test_enqueue_one_regular_model_keeps_default_dest(self):
        version = make_version(1001)
        model = make_model(100)
        item = self.ui._enqueue_one("https://civitai.com/models/100", _version=version,
                                    _model_id="100", _model_obj=model)
        self.assertTrue(item["ok"], item)
        task = self.ui.dl.tasks[0]
        self.assertEqual(task.dest_dir, "")
        self.assertEqual(task.filename, "model.safetensors")

    def test_parse_urls_workflow_dest_dir(self):
        wf_version = make_version(3396041, base="Anima", files=[
            {"id": 11, "name": "flow.zip", "type": "Archive", "sizeKB": 12.0, "primary": True},
        ])
        wf_model = make_model(339604, "My Workflow", model_type="Workflows", versions=[wf_version])
        self.api.models["339604"] = wf_model
        self.api.versions["3396041"] = wf_version
        self.api.resolve_url = lambda url: ("339604", "3396041")
        res = self.ui.parse_urls(["https://civitai.com/models/339604"])
        self.assertTrue(res["started"])
        deadline = time.time() + 5
        while time.time() < deadline and not self.ui.get_parse_state().get("finished"):
            time.sleep(0.02)
        state = self.ui.get_parse_state()
        self.assertTrue(state["finished"])
        self.assertTrue(state["items"][0]["ok"], state)
        task = self.ui.dl.tasks[0]
        self.assertEqual(task.filename, "flow.zip")
        self.assertEqual(task.dest_dir, os.path.join(self.download_dir, "Workflows"))

    def test_catalog_decide_and_reevaluate(self):
        self.ui.related_discover("https://civitai.com/models/100")
        out = self.ui.catalog_decide("100", "1001", "wanted_later")
        self.assertTrue(out["ok"])
        rows = self.ui.catalog_search("", {"status": "wanted_later"})["items"]
        self.assertEqual([r["model_id"] for r in rows], ["100"])
        out = self.ui.catalog_decide("100", "1001", "bogus")
        self.assertFalse(out["ok"])
        out = self.ui.catalog_decide("", "", "ignored")
        self.assertFalse(out["ok"])
        self.ui.cfg["base_model_policy"] = {"mode": "deny", "list": ["Anima"]}
        out = self.ui.catalog_reevaluate()
        self.assertTrue(out["ok"])
        self.assertEqual(out["skipped"], 1)
        rows = self.ui.catalog_search("", {"limit": 10})["items"]
        row = next(r for r in rows if r["model_id"] == "100")
        self.assertEqual(row["status"], "wanted_later")

    def test_catalog_follow_sync_and_unfollow(self):
        self.api.author_models = [
            make_model(100, "Ars Goetia - Bael"),
            make_model(101, "Ars Goetia - Paimon"),
            make_model(102, "Ars Goetia - Agares"),
        ]
        out = self.ui.catalog_follow("prefix", "Azriaelis|Ars Goetia", "Ars Goetia")
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["follows"]), 1)
        out = self.ui.catalog_follow("bogus", "x")
        self.assertFalse(out["ok"])
        out = self.ui.catalog_sync_follows()
        self.assertTrue(out["ok"])
        self.assertEqual(out["synced"], 1)
        self.assertEqual(out["total_new"], 3)
        out = self.ui.catalog_sync_follows()
        self.assertEqual(out["total_new"], 0)
        out = self.ui.catalog_unfollow("prefix", "Azriaelis|Ars Goetia")
        self.assertEqual(out["follows"], [])

    def test_catalog_alternatives(self):
        self.api.author_models = [make_model(100), make_model(101, "Alt by author")]
        out = self.ui.catalog_alternatives("100")
        self.assertTrue(out["ok"])
        ids = {item["model_id"] for item in out["items"]}
        self.assertIn("101", ids)
        self.assertNotIn("100", ids)
        out = self.ui.catalog_alternatives("999")
        self.assertFalse(out["ok"])

    def test_related_settings_roundtrip(self):
        out = self.ui.related_settings()
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["policy"]["list"]), 10)
        self.assertTrue(out["plan_defaults"]["include_vae"])
        out = self.ui.related_save_settings({"mode": "allow", "list": ["Anima", "Krea 2"]},
                                            {"include_vae": False, "include_required": True,
                                             "include_optional": True})
        self.assertTrue(out["ok"])
        self.assertEqual(out["policy"]["list"], ["Anima", "Krea 2"])
        self.assertFalse(out["plan_defaults"]["include_vae"])
        self.assertTrue(out["plan_defaults"]["include_optional"])
        self.assertTrue(self.saved)
        out = self.ui.related_base_models()
        self.assertTrue(out["ok"])
        self.assertEqual(out["base_models"], ["Anima", "Pony", "Krea 2"])
        self.assertEqual(self.ui.related_base_models()["base_models"], ["Anima", "Pony", "Krea 2"])

    def test_workflow_dest_dir_follows_target(self):
        target = os.path.join(self._tmp.name, "target")
        os.makedirs(target)
        self.ui._download_target_state = lambda: (target, "")
        self.assertEqual(self.ui._workflow_dest_dir(), os.path.join(target, "Workflows"))
        self.ui._download_target_state = lambda: ("", "")
        self.assertEqual(self.ui._workflow_dest_dir(), os.path.join(self.download_dir, "Workflows"))
        self.ui.cfg["download_dir"] = ""
        self.assertEqual(self.ui._workflow_dest_dir(), "")

    def test_requires_api_key_gate(self):
        self.ui.cfg["api_key"] = ""
        out = self.ui.related_discover("https://civitai.com/models/100")
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("requires_api_key"))
        out = self.ui.related_enqueue([{"model_id": "100", "version_id": "1001"}])
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("requires_api_key"))


if __name__ == "__main__":
    unittest.main()
