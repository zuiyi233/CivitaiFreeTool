# -*- coding: utf-8 -*-
"""封面本机端点/固定尺寸/损坏缓存回源的单测（不发网络）。"""
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import browser_bridge
import config
import cover_cache
import posix_compat
import webui


def _free_port():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _make_api():
    api = webui.Api.__new__(webui.Api)
    api.cfg = {"cache_detail_images": True}
    api._cover_cache = {}
    api._cover_cache_lock = threading.RLock()
    api._cover_tokens = None
    return api


class CoverCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if browser_bridge._server is None:
            browser_bridge.start(version="test", port=_free_port())

    def test_roles_are_fixed_ladder(self):
        self.assertEqual(cover_cache.role_size("thumb"), 256)
        self.assertEqual(cover_cache.role_size("preview"), 512)
        self.assertEqual(cover_cache.normalize_edge(800), 1024)
        self.assertEqual(cover_cache.normalize_edge(480), 512)
        self.assertEqual(cover_cache.normalize_edge(96), 256)

    def test_url_endpoint_cache_control_and_304(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            model = root / "model.safetensors"
            model.write_bytes(b"model")
            cover = root / "cover.png"
            Image.new("RGB", (180, 240), "#335577").save(cover)
            thumbs = root / "thumbs"
            thumbs.mkdir()
            api = _make_api()
            with patch.object(config, "APP_DIR", td), \
                    patch.object(webui, "_cover_for", return_value=str(cover)), \
                    patch.object(posix_compat, "thumb_cache_dir", return_value=str(thumbs)):
                browser_bridge.set_cover_handler(api.cover_http)
                payload = json.loads(api.cover_urls([str(model)], "thumb"))
                self.assertTrue(payload["ok"])
                url = payload["urls"][str(model)]
                self.assertIn("/api/cover?", url)
                self.assertIn("edge=256", url)
                with urllib.request.urlopen(url, timeout=5) as response:
                    body = response.read()
                    etag = response.headers.get("ETag")
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers.get("Cache-Control"),
                                     "private, max-age=31536000, immutable")
                    self.assertTrue(cover_cache.valid_jpeg(body))
                    self.assertTrue(etag)
                request = urllib.request.Request(url, headers={"If-None-Match": etag})
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(caught.exception.code, 304)

                # token 跨进程可恢复：新 Api 实例只读 cover_tokens.json
                second = _make_api()
                with patch.object(config, "APP_DIR", td), \
                        patch.object(posix_compat, "thumb_cache_dir", return_value=str(thumbs)):
                    self.assertTrue(second.cover_http(payload["urls"][str(model)].split("k=")[1].split("&")[0], 256)["ok"])

    def test_broken_disk_thumb_is_deleted_and_regenerated(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            model = root / "model.safetensors"
            model.write_bytes(b"model")
            cover = root / "cover.png"
            Image.new("RGB", (180, 240), "#557799").save(cover)
            thumbs = root / "thumbs"
            thumbs.mkdir()
            api = _make_api()
            with patch.object(config, "APP_DIR", td), \
                    patch.object(webui, "_cover_for", return_value=str(cover)), \
                    patch.object(posix_compat, "thumb_cache_dir", return_value=str(thumbs)):
                first = api._cover_thumb_raw(str(model), str(cover), 256, 0, str(thumbs))
                self.assertTrue(cover_cache.valid_jpeg(first))
                api._cover_cache = {}
                for folder in (thumbs, root / "detail_thumb_cache"):
                    if not folder.is_dir():
                        continue
                    for name in os.listdir(folder):
                        (folder / name).write_bytes(b"truncated")
                second = api._cover_thumb_raw(str(model), str(cover), 256, 0, str(thumbs))
                self.assertTrue(cover_cache.valid_jpeg(second))
                self.assertGreaterEqual(api.cover_cache_stats()["stats"]["corrupt"], 1)

    def test_multi_frame_url_mode(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            model = root / "model.safetensors"
            model.write_bytes(b"model")
            cover = root / "cover.png"
            Image.new("RGB", (180, 240), "#557799").save(cover)
            thumbs = root / "thumbs"
            thumbs.mkdir()
            api = _make_api()
            with patch.object(config, "APP_DIR", td),                     patch.object(webui, "_cover_for", return_value=str(cover)),                     patch.object(webui.Api, "_images_dir_files", return_value=[]),                     patch.object(posix_compat, "thumb_cache_dir", return_value=str(thumbs)):
                browser_bridge.set_cover_handler(api.cover_http)
                data = json.loads(api.get_covers_multi([str(model)], 220, 3, True))
                src = data[str(model)][0][0]
                self.assertTrue(src.startswith("http://"), src)
                with urllib.request.urlopen(src, timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    self.assertTrue(cover_cache.valid_jpeg(response.read()))

    def test_gc_only_touches_own_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            own = root / ("a" * 40 + "_1_256.jpg")
            keep = root / "user-note.jpg"
            own.write_bytes(b"x" * 32)
            keep.write_bytes(b"keep")
            with patch.object(config, "APP_DIR", td), \
                    patch.object(posix_compat, "thumb_cache_dir", return_value=str(root)):
                api = _make_api()
                self.assertTrue(api._cover_cache_file(own.name))
                self.assertFalse(api._cover_cache_file(keep.name))
                report = api.cover_cache_gc(16 * 1024 * 1024., dry_run=True)
                self.assertTrue(report["ok"])
                self.assertTrue(own.exists())
                self.assertTrue(keep.exists())


if __name__ == "__main__":
    unittest.main()
