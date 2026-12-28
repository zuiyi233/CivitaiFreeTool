# -*- coding: utf-8 -*-
"""按作者批量导入参考图单测：作者链接解析 / NSFW 位值 / 生成参数判定 / 分页导入编排。

全部离线：库与文件都在临时目录，config.APP_DIR patch 掉；Civitai API 与下载都用替身。
"""
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import civitai_api
import config
import reference_import as ri
import reference_library as rl


def make_item(image_id, nsfw="None", meta=True, **extra):
    row = {
        "id": image_id,
        "url": "https://image.civitai.com/x/%d.png" % image_id,
        "type": "image",
        "nsfwLevel": nsfw,
        "baseModel": "Pony XL",
        "username": "6vidit9",
        "width": 1024, "height": 1024,
        "postId": 900 + image_id,
        "createdAt": "2026-01-02T03:04:05.000Z",
        "meta": ({"prompt": "masterpiece, cat %d" % image_id, "seed": image_id,
                  "steps": 30, "cfgScale": 7.0, "sampler": "Euler",
                  "Model": "Pony", "resources": []} if meta else None),
    }
    row.update(extra)
    return row


class FakeClient(object):
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get_user_images(self, username, cursor="", limit=200, **kw):
        self.calls.append({"username": username, "cursor": cursor, "limit": limit, **kw})
        if isinstance(self.pages, Exception):
            raise self.pages
        return self.pages[cursor]


def make_download(fail_ids=()):
    calls = []

    def download(url, dest):
        calls.append((url, dest))
        image_id = int(os.path.basename(dest).split("_", 1)[0])
        if image_id in fail_ids:
            return False, {"reason": "not_image"}
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(b"fake-image-%d" % image_id)
        return True, {"reason": ""}

    return download, calls


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.app_dir = self.base / "app"
        self.app_dir.mkdir()
        self.root = self.base / "refs"
        patcher = patch.object(config, "APP_DIR", str(self.app_dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lib = rl.ReferenceLibrary(root=str(self.root))

    def register_existing(self, image_id):
        ens = self.lib.ensure_collection(rl.UNFILED_COLLECTION)
        dest = os.path.join(str(self.root), rl.rel_path_for(
            rl.UNFILED_COLLECTION, "Pony XL", __import__("time").localtime(),
            image_id, "old", ".png"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(b"old")
        out = self.lib.register({"image_id": image_id, "path": dest,
                                 "collection_id": ens["id"], "base_model": "Pony XL"})
        self.assertTrue(out.get("ok"), out)
        return dest


class ParseAuthorRefTests(unittest.TestCase):
    def test_valid_forms(self):
        cases = {
            "6vidit9": "6vidit9",
            "@6vidit9": "6vidit9",
            "  @6vidit9  ": "6vidit9",
            "https://civitai.com/user/6vidit9": "6vidit9",
            "https://civitai.red/user/6vidit9/images": "6vidit9",
            "https://www.civitai.com/user/6vidit9?tab=images": "6vidit9",
            "civitai.com/user/6vidit9": "6vidit9",
            "civitai.red/user/Some_User-1.2": "Some_User-1.2",
            "https://civitai.com/user/6vidit9/": "6vidit9",
        }
        for raw, want in cases.items():
            self.assertEqual(ri.parse_author_ref(raw), want, raw)

    def test_invalid_forms(self):
        for raw in ("", "   ", None, "@", "https://example.com/user/6vidit9",
                    "https://civitai.com/models/123", "https://civitai.com/user/",
                    "https://civitai.com/user/account", "https://civitai.com/user/6vidit9/../x",
                    "bad name", "a/b", "https://civitai.com/user/%2e%2e", "x" * 65):
            self.assertIsNone(ri.parse_author_ref(raw), repr(raw))


class NsfwAndMetaTests(unittest.TestCase):
    def test_nsfw_bits_prefers_browsing_level(self):
        self.assertEqual(ri.nsfw_bits({"browsingLevel": 31, "nsfwLevel": "None"}), 31)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": 4}), 4)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": "None"}), 1)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": "Soft"}), 2)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": "Mature"}), 4)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": "X"}), 8)
        self.assertEqual(ri.nsfw_bits({"nsfwLevel": "XXX"}), 16)
        self.assertEqual(ri.nsfw_bits({}), 0)
        self.assertEqual(ri.nsfw_bits(None), 0)

    def test_is_safe_threshold(self):
        self.assertTrue(ri.is_safe({"nsfwLevel": "None"}))
        self.assertTrue(ri.is_safe({"nsfwLevel": "Soft"}))
        self.assertFalse(ri.is_safe({"nsfwLevel": "Mature"}))
        self.assertFalse(ri.is_safe({"nsfwLevel": "X"}))
        self.assertFalse(ri.is_safe({"browsingLevel": 31}))

    def test_item_matches(self):
        self.assertTrue(ri.item_matches(make_item(1, "None"), "all"))
        self.assertTrue(ri.item_matches(make_item(1, "X"), "all"))
        self.assertFalse(ri.item_matches(make_item(1, "X"), "safe"))
        self.assertTrue(ri.item_matches(make_item(1, "Soft"), "safe"))
        self.assertFalse(ri.item_matches(make_item(1, "None", type="video"), "all"))
        self.assertFalse(ri.item_matches(None, "all"))

    def test_has_generation_meta(self):
        self.assertTrue(ri.has_generation_meta(make_item(1)))
        self.assertFalse(ri.has_generation_meta(make_item(1, meta=False)))
        self.assertFalse(ri.has_generation_meta({"meta": {}}))
        self.assertFalse(ri.has_generation_meta({"meta": {"prompt": "", "seed": None}}))
        self.assertTrue(ri.has_generation_meta({"meta": {"workflow": {"nodes": []}}}))


class ImportAuthorTests(Base):
    def pages(self):
        return {
            "": {"items": [make_item(101, "None"), make_item(102, "Mature"),
                           make_item(103, "None", type="video"), make_item(104, "None", meta=False)],
                 "metadata": {"nextCursor": "p2"}},
            "p2": {"items": [make_item(105, "X"), make_item(102, "Mature")],
                   "metadata": {"nextCursor": ""}},
        }

    def test_import_all_pages_skips_existing_and_videos(self):
        self.register_existing(101)
        download, calls = make_download()
        client = FakeClient(self.pages())
        state = {}
        out = ri.import_author(client, self.lib, str(self.root), "6vidit9",
                               collection="风景", nsfw_mode="all", download=download,
                               state=state, page_delay=0)
        self.assertIs(out, state)
        self.assertEqual(out["saved"], 3)
        self.assertEqual(out["skipped"], 1)
        self.assertEqual(out["failed"], 0)
        self.assertEqual(out["no_meta"], 1)
        self.assertEqual(out["scanned"], 6)
        self.assertEqual(out["pages"], 2)
        self.assertEqual(out["processed"], 4)
        self.assertFalse(out["running"])
        self.assertEqual(out["result"]["saved"], 3)
        self.assertEqual(out["result"]["pages"], 2)
        self.assertEqual([c["cursor"] for c in client.calls], ["", "p2"])
        self.assertEqual(client.calls[0]["username"], "6vidit9")
        self.assertEqual(client.calls[0]["limit"], ri.PAGE_LIMIT)
        self.assertEqual(len(calls), 3)
        for image_id in (102, 104, 105):
            row = self.lib.get(image_id)
            self.assertIsNotNone(row, image_id)
            self.assertEqual(row["collection_name"], "风景")
            self.assertTrue(os.path.isfile(row["path"]), row["path"])
            self.assertTrue(os.path.isfile(row["path"] + ".json"), row["path"])
        self.assertIsNone(self.lib.get(103))
        self.assertEqual(self.lib.get(102)["nsfw"], 4)
        self.assertEqual(self.lib.get(105)["nsfw"], 8)
        self.assertEqual(self.lib.get(104)["nsfw"], 1)
        self.assertEqual(self.lib.get(104)["has_meta"], 0)
        self.assertEqual(self.lib.get(102)["has_meta"], 1)

    def test_safe_mode_filters_r_and_x(self):
        self.register_existing(101)
        download, _calls = make_download()
        out = ri.import_author(FakeClient(self.pages()), self.lib, str(self.root), "6vidit9",
                               nsfw_mode="safe", download=download, page_delay=0)
        self.assertEqual(out["saved"], 1)
        self.assertEqual(out["skipped"], 1)
        self.assertEqual(out["no_meta"], 1)
        self.assertEqual(out["scanned"], 6)
        self.assertIsNotNone(self.lib.get(104))
        self.assertIsNone(self.lib.get(102))
        self.assertIsNone(self.lib.get(105))

    def test_max_count_limits_new_saves(self):
        items = [make_item(200 + i) for i in range(5)]
        pages = {"": {"items": items, "metadata": {"nextCursor": "p2"}},
                 "p2": {"items": [make_item(300)], "metadata": {"nextCursor": ""}}}
        download, calls = make_download()
        out = ri.import_author(FakeClient(pages), self.lib, str(self.root), "6vidit9",
                               max_count=2, download=download, page_delay=0)
        self.assertEqual(out["saved"], 2)
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["done"], 2)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(out["result"]["saved"], 2)

    def test_max_count_does_not_count_existing(self):
        self.register_existing(200)
        self.register_existing(201)
        items = [make_item(200 + i) for i in range(5)]
        pages = {"": {"items": items, "metadata": {"nextCursor": ""}}}
        download, calls = make_download()
        out = ri.import_author(FakeClient(pages), self.lib, str(self.root), "6vidit9",
                               max_count=2, download=download, page_delay=0)
        self.assertEqual(out["skipped"], 2)
        self.assertEqual(out["saved"], 2)
        self.assertEqual(len(calls), 2)
        self.assertIsNotNone(self.lib.get(202))
        self.assertIsNotNone(self.lib.get(203))
        self.assertIsNone(self.lib.get(204))

    def test_download_failure_recorded_without_leftover(self):
        pages = {"": {"items": [make_item(401), make_item(402)], "metadata": {"nextCursor": ""}}}
        download, _calls = make_download(fail_ids={402})
        out = ri.import_author(FakeClient(pages), self.lib, str(self.root), "6vidit9",
                               download=download, page_delay=0)
        self.assertEqual(out["saved"], 1)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(len(out["failures"]), 1)
        self.assertEqual(out["failures"][0]["id"], 402)
        self.assertEqual(out["failures"][0]["reason"], "返回内容不是图片")
        self.assertEqual(out["last_error"], "返回内容不是图片")
        self.assertIsNone(self.lib.get(402))
        self.assertIsNotNone(self.lib.get(401))

    def test_register_failure_cleans_files(self):
        pages = {"": {"items": [make_item(501)], "metadata": {"nextCursor": ""}}}
        download, calls = make_download()
        prev = self.lib.register
        self.lib.register = lambda payload: {"ok": False, "msg": "db down"}
        try:
            out = ri.import_author(FakeClient(pages), self.lib, str(self.root), "6vidit9",
                                   download=download, page_delay=0)
        finally:
            self.lib.register = prev
        self.assertEqual(out["saved"], 0)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["failures"][0]["reason"], "db down")
        self.assertEqual(len(calls), 1)
        self.assertFalse(os.path.exists(calls[0][1]))
        self.assertFalse(os.path.exists(calls[0][1] + ".json"))

    def test_cancel_stops_after_current_page(self):
        pages = {"": {"items": [make_item(601)], "metadata": {"nextCursor": "p2"}},
                 "p2": {"items": [make_item(602)], "metadata": {"nextCursor": ""}}}
        download, _calls = make_download()
        cancel = threading.Event()
        client = FakeClient(pages)

        def on_progress(snap):
            if snap.get("pages", 0) >= 1:
                cancel.set()

        out = ri.import_author(client, self.lib, str(self.root), "6vidit9",
                               download=download, cancel=cancel, page_delay=0,
                               on_progress=on_progress)
        self.assertTrue(out["cancelled"])
        self.assertEqual(out["pages"], 1)
        self.assertEqual(out["saved"], 1)
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(out["result"]["cancelled"])

    def test_api_forbidden_sets_error_code(self):
        client = FakeClient(civitai_api.CivitaiError("HTTP 403: Forbidden", status=403))
        download, calls = make_download()
        out = ri.import_author(client, self.lib, str(self.root), "6vidit9",
                               download=download, page_delay=0)
        self.assertEqual(out["error_code"], "api_forbidden")
        self.assertIn("403", out["error"])
        self.assertEqual(out["saved"], 0)
        self.assertEqual(calls, [])
        self.assertFalse(out["running"])
        self.assertEqual(out["result"]["error"], out["error"])

    def test_api_rate_limit_sets_error_code(self):
        client = FakeClient(civitai_api.CivitaiError("HTTP 429: Too Many Requests", status=429))
        download, _calls = make_download()
        out = ri.import_author(client, self.lib, str(self.root), "6vidit9",
                               download=download, page_delay=0)
        self.assertEqual(out["error_code"], "api_rate_limit")

    def test_default_collection_and_register_fields(self):
        pages = {"": {"items": [make_item(701, "Soft")], "metadata": {"nextCursor": ""}}}
        download, _calls = make_download()
        out = ri.import_author(FakeClient(pages), self.lib, str(self.root), "6vidit9",
                               download=download, page_delay=0)
        self.assertEqual(out["saved"], 1)
        row = self.lib.get(701)
        self.assertEqual(row["collection_name"], rl.UNFILED_COLLECTION)
        self.assertEqual(row["username"], "6vidit9")
        self.assertEqual(row["prompt"], "masterpiece, cat 701")
        self.assertEqual(row["seed"], "701")
        self.assertEqual(row["steps"], 30)
        self.assertEqual(row["cfg"], 7.0)
        self.assertEqual(row["sampler"], "Euler")
        self.assertEqual(row["post_id"], 1601)
        self.assertEqual(row["source_url"], "https://image.civitai.com/x/701.png")
        self.assertEqual(row["nsfw"], 2)
        self.assertEqual(row["has_meta"], 1)
        extra = json.loads(row["extra_json"])
        self.assertEqual(extra["import"], "author")
        self.assertEqual(extra["pageUrl"], "https://civitai.com/images/701")
        with open(row["path"] + ".json", encoding="utf-8") as fh:
            sidecar = json.load(fh)
        self.assertEqual(sidecar["imageId"], 701)
        self.assertEqual(sidecar["collection"], rl.UNFILED_COLLECTION)
        self.assertEqual(sidecar["nsfwLevel"], "Soft")
        self.assertEqual(sidecar["meta"]["meta"]["seed"], 701)

    def test_snapshot_copies_mutable_fields(self):
        state = {"saved": 1, "failures": [{"id": 1, "reason": "x"}], "result": {"saved": 1}}
        snap = ri.snapshot(state)
        snap["failures"].append({"id": 2, "reason": "y"})
        snap["result"]["saved"] = 99
        self.assertEqual(len(state["failures"]), 1)
        self.assertEqual(state["result"]["saved"], 1)


if __name__ == "__main__":
    unittest.main()
