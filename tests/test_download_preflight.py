# -*- coding: utf-8 -*-
"""下载批次预检：体积/落点/跳过/磁盘预算与零副作用。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


class FakeApi:
    def __init__(self, versions, models):
        self.versions = {str(k): v for k, v in versions.items()}
        self.models = {str(k): v for k, v in models.items()}

    def get_model_version(self, vid):
        return self.versions[str(vid)]

    def get_model(self, mid):
        return self.models[str(mid)]

    def model_files(self, version):
        return list(version.get("files") or [])

    def pick_file(self, version):
        return version["files"][0], 0


class FakeDownloader:
    def __init__(self):
        self.tasks = []


def version_fixture():
    return {
        "id": 2, "modelId": 1, "name": "v1", "baseModel": "SDXL",
        "files": [
            {"id": 3, "name": "a.safetensors", "size": 1024 * 1024,
             "hashes": {"SHA256": "A" * 64}},
            {"id": 5, "name": "b.safetensors", "sizeKB": 2048,
             "hashes": {"SHA256": "B" * 64}},
            {"id": 7, "name": "c.safetensors"},
        ],
    }


def make_api(download_dir, route=False, models_root=""):
    a = webui.Api.__new__(webui.Api)
    a.cfg = {
        "download_dir": download_dir, "download_target_dir": "",
        "archive_root": download_dir, "download_name_mode": "original",
        "filename_include_version": False, "rename_clean_rules": "comma,paren",
        "route_by_type": route, "comfyui_models_root": models_root,
    }
    a.api = FakeApi({2: version_fixture()}, {1: {"id": 1, "name": "Test", "type": "LORA"}})
    a.dl = FakeDownloader()
    return a


class DownloadPreflightTests(unittest.TestCase):
    def test_sizes_skip_totals_and_zero_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "a.safetensors")
            with open(target, "wb") as f:
                f.write(b"x")
            before = sorted(os.listdir(tmp))
            a = make_api(tmp)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2", "file_ids": ["3", "5", "7"]}]))
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(len(raw["items"]), 3)
            self.assertEqual(raw["items"][0]["skip"], True)
            self.assertEqual(raw["items"][1]["size"], 2 * 1024 * 1024)
            self.assertTrue(raw["items"][1]["size_known"])
            self.assertFalse(raw["items"][2]["size_known"])
            self.assertEqual(raw["totals"]["skip"], 1)
            self.assertEqual(raw["totals"]["known_size"], 2 * 1024 * 1024)
            self.assertEqual(raw["totals"]["unknown_size"], 1)
            self.assertEqual(raw["totals"]["need_bytes"], 2 * 1024 * 1024)
            self.assertEqual(sorted(os.listdir(tmp)), before)
            self.assertEqual(a.dl.tasks, [])
            self.assertTrue(any("体积未知" in w for w in raw["warnings"]))

    def test_routed_destination_is_planned_but_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            models_root = os.path.join(tmp, "models")
            os.makedirs(os.path.join(models_root, "loras"))
            a = make_api(tmp, route=True, models_root=models_root)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2", "file_ids": ["3"]}]))
            item = raw["items"][0]
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(item["dest_kind"], "routed")
            # 分组形状：落点就是 <loras>\<模型窝> 这一层，权重与附属文件直接躺在窝里（不写死替身的模型名，形状才是重点）
            rel = os.path.relpath(item["dest_dir"], os.path.join(models_root, "loras"))
            self.assertEqual(len(rel.split(os.sep)), 1, rel)
            self.assertFalse(os.path.exists(item["dest_dir"]))
            self.assertEqual(sorted(os.listdir(os.path.join(models_root, "loras"))), [])
            self.assertFalse(item["skip"])

    def test_disk_space_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = make_api(tmp)
            with patch.object(webui.shutil, "disk_usage",
                              return_value=type("U", (), {"free": 1000})()):
                raw = json.loads(a.download_preflight([
                    {"model_id": "1", "version_id": "2", "file_ids": ["3"]}]))
            self.assertEqual(raw["items"][0]["enough"], False)
            self.assertEqual(raw["blockers"][0]["code"], "disk_space")

    def test_unknown_free_space_is_unknown_not_enough(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = make_api(tmp)
            with patch.object(webui.shutil, "disk_usage", side_effect=OSError("denied")):
                raw = json.loads(a.download_preflight([
                    {"model_id": "1", "version_id": "2", "file_ids": ["3"]}]))
            self.assertIsNone(raw["items"][0]["enough"])
            self.assertIsNone(raw["totals"]["volumes"][0]["enough"])
            self.assertEqual(raw["blockers"], [])
            self.assertTrue(any("无法读取剩余空间" in w for w in raw["warnings"]))

    def test_destination_file_or_unwritable_is_per_item_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            not_dir = os.path.join(tmp, "not-a-dir")
            with open(not_dir, "wb") as f:
                f.write(b"x")
            a = make_api(not_dir)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2", "file_ids": ["3"]}]))
            item = raw["items"][0]
            self.assertFalse(item["ok"])
            self.assertIn("不是目录", item["msg"])
            self.assertFalse(os.path.isdir(not_dir))
            self.assertFalse(os.path.exists(os.path.join(not_dir, "a.safetensors")))

            a = make_api(tmp)
            with patch.object(webui.os, "access", return_value=False):
                raw = json.loads(a.download_preflight([
                    {"model_id": "1", "version_id": "2", "file_ids": ["3"]}]))
            item = raw["items"][0]
            self.assertFalse(item["ok"])
            self.assertIn("不可写", item["msg"])

    def test_invalid_items_and_unknown_version_are_per_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = make_api(tmp)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": ""},
                {"model_id": "1", "version_id": "2", "file_ids": ["999"]},
                {"model_id": "1", "version_id": "404"},
            ]))
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(len(raw["items"]), 3)
            self.assertTrue(all(not item["ok"] for item in raw["items"]))
            self.assertIn("版本", raw["items"][0]["msg"])
            self.assertIn("不属于这个版本", raw["items"][1]["msg"])
            self.assertTrue(raw["items"][2]["msg"])
            too_many = json.loads(a.download_preflight([
                {"version_id": "2"} for _ in range(51)]))
            self.assertFalse(too_many["ok"])
            self.assertIn("50", too_many["msg"])

    def test_archive_subdir_and_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = make_api(tmp)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2", "file_ids": ["3"]}], "pack/sub"))
            item = raw["items"][0]
            self.assertEqual(item["dest_kind"], "subdir")
            self.assertEqual(item["dest_dir"], os.path.join(tmp, "pack", "sub"))
            self.assertFalse(os.path.exists(os.path.join(tmp, "pack")))
            bad = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2", "file_ids": ["3"]}], "../escape"))
            self.assertFalse(bad["items"][0]["ok"])
            self.assertIn("非法", bad["items"][0]["msg"])

    def test_default_file_without_file_ids_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = make_api(tmp)
            raw = json.loads(a.download_preflight([
                {"model_id": "1", "version_id": "2"}]))
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(raw["items"][0]["name"], "a.safetensors")
            self.assertTrue(any("未指定 file_ids" in w for w in raw["warnings"]))


if __name__ == "__main__":
    unittest.main()
