# -*- coding: utf-8 -*-
"""图片归档页（扩展 SAVE 单图）后端清单/打开目录与静态接线回归。"""
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
import tab_cleanup
import webui


class ArchiveImagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cft-images-")
        self.root = os.path.join(self.tmp, "archive")
        self.images = os.path.join(self.root, "Images")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {
            "download_dir": self.root,
            "archive_root": "",
            "site_domain": "civitai.red",
        }
        self.patch = mock.patch.object(config, "APP_DIR", self.tmp)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.opened = []

    def _write(self, name, data=b"img"):
        os.makedirs(self.images, exist_ok=True)
        path = os.path.join(self.images, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def _sidecar(self, media_path, payload):
        with open(os.path.splitext(media_path)[0] + ".json", "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)

    def test_not_configured_returns_empty_shape(self):
        self.api.cfg = {"download_dir": "", "archive_root": ""}
        out = self.api.archive_images_list("")
        self.assertTrue(out["ok"])
        self.assertFalse(out["configured"])
        self.assertEqual(out["items"], [])
        self.assertEqual(out["dir"], "")

    def test_missing_dir_does_not_create_on_list(self):
        out = self.api.archive_images_list("")
        self.assertTrue(out["ok"])
        self.assertTrue(out["configured"])
        self.assertFalse(out["exists"])
        self.assertFalse(os.path.exists(self.images))
        self.assertEqual(out["dir"], os.path.abspath(self.images))

    def test_lists_media_with_sidecar_and_ledger_and_skips_noise(self):
        img = self._write("civitai_image_123.jpg")
        self._sidecar(img, {
            "type": "image", "modelId": 777, "versionId": 888,
            "meta": {"prompt": "a silver cat, masterpiece", "baseModel": "Pony"},
        })
        video = self._write("civitai_image_456.mp4")
        self._sidecar(video, {"meta": {"id": 456, "meta": {"prompt": "legacy prompt"}}})
        self._write("notes.txt", b"ignore me")
        self._write("civitai_image_123.jpg.tmp", b"ignore")
        os.makedirs(os.path.join(self.images, "nested"))
        tab_cleanup.record_media(
            os.path.join(self.tmp, "tab_cleanup.json"),
            {"kind": "image", "imageId": "123", "title": "My Pic",
             "url": "https://civitai.red/images/123", "path": img, "bytes": 3},
        )
        os.utime(img, (1000, 1000))
        os.utime(video, (2000, 2000))

        out = self.api.archive_images_list("")
        self.assertTrue(out["ok"])
        self.assertTrue(out["exists"])
        self.assertEqual(out["total"], 2)
        self.assertEqual([it["id"] for it in out["items"]], ["456", "123"])
        first, second = out["items"]
        self.assertEqual(first["kind"], "video")
        self.assertEqual(first["prompt"], "legacy prompt")
        self.assertEqual(first["page_url"], "https://civitai.red/images/456")
        self.assertEqual(second["kind"], "image")
        self.assertEqual(second["title"], "My Pic")
        self.assertEqual(second["prompt"], "a silver cat, masterpiece")
        self.assertEqual(second["model_id"], "777")
        self.assertEqual(second["version_id"], "888")
        self.assertTrue(second["has_meta"])
        self.assertTrue(second["url_local"].startswith("file://"))
        self.assertIn("/api/media?p=", second["url_http"])

    def test_search_and_limit(self):
        paths = []
        for idx in range(3):
            path = self._write("civitai_image_%d.png" % (500 + idx))
            self._sidecar(path, {"meta": {"prompt": "prompt-%d" % idx}})
            os.utime(path, (1000 + idx, 1000 + idx))
            paths.append(path)
        self.assertEqual(self.api.archive_images_list("prompt-1")["total"], 1)
        self.assertEqual(self.api.archive_images_list("500")["total"], 1)
        limited = self.api.archive_images_list("", limit=2)
        self.assertEqual(len(limited["items"]), 2)
        self.assertEqual(limited["total"], 3)
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["items"][0]["id"], "502")

    def test_open_dir_creates_folder_and_calls_bridge(self):
        calls = []

        def fake_open(child):
            calls.append(child)
            return {"ok": True}

        self.api.open_in_folder = fake_open
        out = self.api.archive_images_open_dir()
        self.assertTrue(out["ok"])
        self.assertEqual(out["path"], os.path.abspath(self.images))
        self.assertTrue(os.path.isdir(self.images))
        self.assertEqual(calls, [os.path.abspath(self.images)])

    def test_open_dir_not_configured(self):
        self.api.cfg = {"download_dir": "", "archive_root": ""}
        out = self.api.archive_images_open_dir()
        self.assertFalse(out["ok"])
        self.assertEqual(out.get("code"), "not_configured")

    def test_media_roots_include_archive_root(self):
        self.api._media_roots = lambda: []
        self.api._models_roots = lambda: []
        roots = self.api._media_roots_for_bridge()
        self.assertIn(os.path.abspath(self.images), [os.path.abspath(r) for r in roots])
        self.assertEqual(len(roots), len({os.path.normcase(os.path.abspath(r)) for r in roots}))

    def test_page_assets_and_i18n_catalog_wired(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="page-images"', html)
        self.assertIn('data-page="images"', html)
        self.assertIn('src="image-archive.js"', html)
        self.assertIn('href="image-archive.css"', html)
        catalog = (root / "web" / "i18n-catalog.js").read_text(encoding="utf-8")
        for locale in ("zh-CN", "zh-TW", "en", "ja", "ko", "de", "fr", "es", "pt-BR", "ru"):
            start = catalog.find('  "%s": {' % locale)
            self.assertGreaterEqual(start, 0, locale)
            end = catalog.find('\n  },', start)
            block = catalog[start:end]
            self.assertIn('"nav.images":', block, locale)
            for key in ("images.title", "images.path", "images.openDir", "images.empty",
                        "images.searchPlaceholder", "images.reveal", "images.openFailed"):
                self.assertIn('"%s":' % key, block, "%s/%s" % (locale, key))


if __name__ == "__main__":
    unittest.main()