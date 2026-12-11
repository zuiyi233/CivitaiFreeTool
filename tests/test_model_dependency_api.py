# -*- coding: utf-8 -*-
"""依赖解析/候选/下载 API 单测：全部 mock，不发网络请求、不写真实模型目录。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


def make_api(root=""):
    a = webui.Api.__new__(webui.Api)
    a.cfg = {"api_key": "fixture-key", "models_dirs": [root] if root else [],
             "site_domain": "civitai.red"}
    a.model_rows = []
    a.api = Mock()
    return a


class ResolveTests(unittest.TestCase):
    def test_resolve_uses_rows_and_reports_exact_ids(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.safetensors")
            Path(path).write_bytes(b"x")
            a = make_api(d)
            a.model_rows = [{
                "path": path, "name": "a.safetensors", "type": "LORA", "base": "SDXL",
                "modelId": "1", "verId": "2",
                "info": {"files": [{"name": "a.safetensors", "hashes": {"SHA256": "AB" * 32}}]},
            }]
            out = json.loads(a.resolve_model_dependencies([
                "a.safetensors",
                {"name": "renamed.safetensors", "modelVersionId": 2},
                {"name": "gone.safetensors", "modelVersionId": 9},
            ]))
            self.assertTrue(out["ok"])
            self.assertTrue(out["library_ready"])
            self.assertEqual([i["match"] for i in out["items"]], ["local", "local", "exact"])
            self.assertEqual(out["items"][0]["sha256"], "AB" * 8)
            self.assertFalse(out["items"][2]["local"])

    def test_resolve_does_not_touch_network(self):
        a = make_api()
        a.api._get.side_effect = AssertionError("resolve must stay local")
        self.assertEqual(json.loads(a.resolve_model_dependencies([]))["count"], 0)
        a.api._get.assert_not_called()

    def test_resolve_accepts_json_string(self):
        a = make_api()
        out = json.loads(a.resolve_model_dependencies('["x.safetensors"]'))
        self.assertEqual(out["items"][0]["match"], "candidate")


class SearchTests(unittest.TestCase):
    def sample(self):
        return {"items": [{
            "id": 1, "name": "Watercolor Style", "type": "LORA", "nsfw": False,
            "creator": {"username": "fixture"}, "baseModels": ["SDXL"],
            "stats": {"downloadCount": 12, "thumbsUpCount": 3},
            "modelVersions": [{
                "id": 2, "name": "v1.0", "baseModel": "SDXL", "publishedAt": "2026-01-01T00:00:00Z",
                "files": [
                    {"id": 3, "name": "watercolor.safetensors", "sizeKB": 10.5,
                     "type": "Model", "primary": True, "hashes": {"SHA256": "CD" * 32}},
                    {"id": 4, "name": "training.zip", "sizeKB": 99, "type": "Training Data"},
                ],
                "images": [
                    {"type": "image", "nsfwLevel": 1, "width": 2698, "height": 1158,
                     "url": "https://image.civitai.com/u1/original=true/1917130.jpeg"},
                    {"type": "video", "nsfwLevel": 1,
                     "url": "https://image.civitai.com/u1/original=true/1917131.mp4"},
                    {"type": "image", "nsfwLevel": 4, "width": 800, "height": 1200,
                     "url": "https://image.civitai.com/u1/width=450/1917132.jpeg"},
                    {"type": "image", "url": "https://image.civitai.com/u1/original=true/1917133.jpeg"},
                    {"type": "image", "url": "https://image.civitai.com/u1/original=true/1917134.jpeg"},
                ],
            }],
        }], "metadata": {"totalItems": 1}}

    def test_query_is_normalized_and_attachment_files_are_filtered(self):
        a = make_api()
        a.api._get.return_value = self.sample()
        out = json.loads(a.search_model_candidates("watercolor_fp16.safetensors", limit=99, nsfw=True))
        self.assertTrue(out["ok"])
        self.assertEqual(out["query"], "watercolor")
        params = a.api._get.call_args.args[1]
        self.assertEqual(params["query"], "watercolor")
        self.assertEqual(params["limit"], 20)          # 硬上限
        self.assertEqual(params["nsfw"], "true")
        version = out["items"][0]["versions"][0]
        self.assertEqual([f["name"] for f in version["files"]], ["watercolor.safetensors"])
        self.assertEqual(version["file_count"], 1)
        self.assertEqual(out["items"][0]["stats"], {"downloads": 12, "thumbs_up": 3})

    def test_candidate_images_are_thumbnailed_and_capped(self):
        a = make_api()
        a.api._get.return_value = self.sample()
        out = json.loads(a.search_model_candidates("watercolor"))
        images = out["items"][0]["versions"][0]["images"]
        self.assertEqual(len(images), 3)                     # 视频跳过 + 上限 3 张
        self.assertEqual(images[0]["thumb"],
                         "https://image.civitai.com/u1/width=160,optimized=true/1917130.jpeg")
        self.assertEqual(images[1]["thumb"],
                         "https://image.civitai.com/u1/width=160,optimized=true/1917132.jpeg")
        self.assertEqual(images[0]["nsfw_level"], 1)
        self.assertEqual(images[0]["url"], "https://image.civitai.com/u1/original=true/1917130.jpeg")

    def test_thumb_url_refuses_unrewritable_urls(self):
        self.assertEqual(webui.Api._candidate_thumb("https://example.com/a/b.jpeg"), "")
        self.assertEqual(webui.Api._candidate_thumb("https://image.civitai.com/u1/1917130.jpeg"), "")
        self.assertEqual(webui.Api._candidate_thumb(""), "")
        self.assertEqual(webui.Api._candidate_thumb(
            "https://image.civitai.com/u1/original=true/1.jpeg?x=1", 96),
            "https://image.civitai.com/u1/width=96,optimized=true/1.jpeg")

    def test_cursor_is_passed_through_and_next_cursor_returned(self):
        a = make_api()
        data = self.sample()
        data["metadata"] = {"nextCursor": "20"}
        a.api._get.return_value = data
        out = json.loads(a.search_model_candidates("watercolor", cursor="20"))
        self.assertEqual(a.api._get.call_args.args[1]["cursor"], "20")
        self.assertEqual(out["next_cursor"], "20")

    def test_no_cursor_param_and_empty_next_cursor(self):
        a = make_api()
        a.api._get.return_value = self.sample()
        out = json.loads(a.search_model_candidates("watercolor"))
        self.assertNotIn("cursor", a.api._get.call_args.args[1])
        self.assertEqual(out["next_cursor"], "")

    def test_empty_query_is_rejected_without_network(self):
        a = make_api()
        out = json.loads(a.search_model_candidates("   "))
        self.assertFalse(out["ok"])
        a.api._get.assert_not_called()

    def test_search_error_is_reported(self):
        a = make_api()
        a.api._get.side_effect = RuntimeError("fixture down")
        out = json.loads(a.search_model_candidates("x"))
        self.assertFalse(out["ok"])
        self.assertIn("fixture down", out["msg"])


class DownloadTests(unittest.TestCase):
    def version(self):
        return {
            "id": 2, "modelId": 1, "name": "v1",
            "files": [
                {"id": 3, "name": "a.safetensors", "type": "Model", "primary": True},
                {"id": 4, "name": "b.pt", "type": "VAE"},
            ],
        }

    def test_explicit_file_ids_are_passed_to_existing_download_chain(self):
        a = make_api()
        a.api.get_model_version.return_value = self.version()
        a._enqueue_one = Mock(return_value={"url": "u", "ok": True, "msg": "queued",
                                            "task_id": "t1", "dest_dir": "D:/models/loras/a"})
        out = json.loads(a.download_model_dependencies([
            {"model_id": 1, "version_id": 2, "file_ids": [3]},
            {"model_id": 1, "version_id": 2, "file_ids": [3]},       # 重复项只下一次
        ]))
        self.assertTrue(out["ok"])
        self.assertEqual(out["task_ids"], ["t1"])
        self.assertEqual(len(out["items"]), 1)
        call = a._enqueue_one.call_args
        self.assertEqual(call.kwargs["_version"], self.version())
        self.assertEqual(call.kwargs["_file"]["id"], 3)
        self.assertEqual(call.kwargs["_model_id"], "1")
        self.assertTrue(call.kwargs["skip_if_exists"])

    def test_foreign_file_id_is_rejected_without_fallback(self):
        a = make_api()
        a.api.get_model_version.return_value = self.version()
        a._enqueue_one = Mock()
        out = json.loads(a.download_model_dependencies([
            {"model_id": 1, "version_id": 2, "file_ids": [999]},
        ]))
        self.assertFalse(out["ok"])
        self.assertIn("不属于这个版本", out["items"][0]["msg"])
        a._enqueue_one.assert_not_called()

    def test_missing_version_is_rejected_instead_of_guessing_latest(self):
        a = make_api()
        a.api.get_model_version = Mock()
        out = json.loads(a.download_model_dependencies([{"model_id": 1}]))
        self.assertFalse(out["ok"])
        self.assertIn("version_id", out["items"][0]["msg"])
        a.api.get_model_version.assert_not_called()

    def test_one_bad_item_does_not_block_the_rest(self):
        a = make_api()
        a.api.get_model_version.return_value = self.version()
        a._enqueue_one = Mock(return_value={"url": "u", "ok": True, "msg": "queued",
                                            "task_id": "t1"})
        out = json.loads(a.download_model_dependencies([
            {"model_id": 1},
            {"model_id": 1, "version_id": 2, "file_ids": [3]},
        ]))
        self.assertFalse(out["ok"])
        self.assertEqual(len(out["items"]), 2)
        self.assertEqual(out["items"][0]["version_id"], "")
        self.assertTrue(out["items"][1]["ok"])
        self.assertEqual(out["task_ids"], ["t1"])
        a._enqueue_one.assert_called_once()

    def test_empty_items_and_missing_key(self):
        a = make_api()
        self.assertFalse(json.loads(a.download_model_dependencies([]))["ok"])
        a.cfg["api_key"] = ""
        out = json.loads(a.download_model_dependencies([{"model_id": 1, "version_id": 2}]))
        self.assertTrue(out["requires_api_key"])
        self.assertFalse(out["ok"])


class ReportTests(unittest.TestCase):
    def test_report_groups_missing_first_and_keeps_local_last(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "local.safetensors")
            Path(path).write_bytes(b"x")
            a = make_api(d)
            a.model_rows = [{"path": path, "name": "local.safetensors"}]
            a._media_lib = Mock()
            a._media_lib.return_value.dependency_rows.return_value = {
                "items": [
                    {"id": 1, "filename": "one.png", "path": "D:/out/one.png",
                     "checkpoint": "local.safetensors",
                     "loras_json": json.dumps(["missing.safetensors"]),
                     "models_json": "[]", "extra_json": "{}"},
                    {"id": 2, "filename": "two.png", "path": "D:/out/two.png",
                     "checkpoint": "local.safetensors",
                     "loras_json": json.dumps(["missing.safetensors"]),
                     "models_json": "[]", "extra_json": "{}"},
                ],
                "total": 2, "truncated": False,
            }
            out = json.loads(a.library_dependency_report())
            self.assertTrue(out["ok"])
            self.assertEqual(out["scanned_items"], 2)
            self.assertEqual([r["ref"] for r in out["refs"]],
                             ["missing.safetensors", "local.safetensors"])
            missing = out["refs"][0]
            self.assertEqual(missing["count"], 2)
            self.assertEqual(len(missing["items"]), 2)
            self.assertFalse(missing["local"])
            self.assertTrue(out["refs"][1]["local"])


if __name__ == "__main__":
    unittest.main()
