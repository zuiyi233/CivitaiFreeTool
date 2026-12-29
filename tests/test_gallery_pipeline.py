# -*- coding: utf-8 -*-
"""gallery_pipeline 端到端与合规参数单测（本地 Range 服务器，零外网）。"""
import email.utils
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gallery_archive
import gallery_download
import gallery_pipeline


def item(id_, kind="image", name=None, **kw):
    if name is None:
        name = "img_%d.png" % id_ if kind == "image" else "vid_%d.mp4" % id_
    data = {
        "id": id_, "type": kind, "url": "uuid-%d" % id_, "name": name,
        "width": 1024, "height": 1536, "nsfwLevel": 8, "postId": 900 + id_,
        "createdAt": "2026-10-01T00:00:00.000Z",
        "user": {"id": id_ * 10, "username": "A"},
        "stats": {"likeCountAllTime": 100 + id_, "heartCountAllTime": 5},
        "metadata": {"size": 4096, "duration": 3 if kind == "video" else None},
    }
    data.update(kw)
    return data


class FakeClient:
    def __init__(self, pages=None, by_author=None, status="ok", error=""):
        self.pages = list(pages or [])
        self.by_author = dict(by_author or {})
        self.status = status
        self.error = error

    def trpc_query(self, procedure, payload):
        if self.status != "ok":
            return {"status": self.status, "data": None, "error": self.error}
        if "username" in payload:
            items = self.by_author.get(payload["username"], [])
            return {"status": "ok", "data": {"items": items, "nextCursor": None}, "error": ""}
        page = self.pages.pop(0) if self.pages else {"items": [], "nextCursor": None}
        return {"status": "ok", "data": page, "error": ""}


class RangeServer:
    def __init__(self, payload, status=200, headers=None, slow=False, fail_first=None):
        self.payload = payload
        self.requests = []
        self.slow = slow
        self.fail_first = fail_first
        self.failed_once = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self, with_body):
                rng = self.headers.get("Range")
                outer.requests.append((self.command, rng))
                if (with_body and outer.fail_first and self.command == "GET"
                        and not outer.failed_once):
                    outer.failed_once = True
                    self.send_response(outer.fail_first)
                    self.send_header("Retry-After", "0")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if status != 200:
                    self.send_response(status)
                    for k, v in (headers or {}).items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if rng and rng.startswith("bytes="):
                    start_s, _, end_s = rng[6:].partition("-")
                    start = int(start_s)
                    end = int(end_s) if end_s else len(outer.payload) - 1
                    end = min(end, len(outer.payload) - 1)
                    chunk = outer.payload[start:end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d"
                                     % (start, end, len(outer.payload)))
                else:
                    chunk = outer.payload
                    self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                if with_body:
                    try:
                        if outer.slow:
                            for i in range(0, len(chunk), 4096):
                                self.wfile.write(chunk[i:i + 4096])
                                self.wfile.flush()
                                time.sleep(0.05)
                        else:
                            self.wfile.write(chunk)
                    except OSError:
                        pass

            def do_HEAD(self):
                self._serve(False)

            def do_GET(self):
                self._serve(True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def make_cfg(**kw):
    cfg = {
        "api_key": "", "site_domain": "civitai.red",
        "gallery_top_authors": 20, "gallery_per_author": 10,
        "gallery_include_videos": True, "gallery_nsfw_all": True,
        "gallery_download_workers": 2, "gallery_download_connections": 4,
        "gallery_meta_workers": 1, "image_max_mb": 20, "video_max_mb": 100,
        "gallery_display_width": 1440, "gallery_display_quality": 80,
    }
    cfg.update(kw)
    return cfg


def test_config_defaults_and_clamps():
    assert gallery_archive.CDN_BASE.startswith("https://image.civitai.com/")
    assert gallery_pipeline.download_workers({}) == 24
    assert gallery_pipeline.download_connections({}) == 64
    assert gallery_pipeline.meta_workers({}) == 4
    assert gallery_pipeline.download_workers({"gallery_download_workers": 999}) == 64
    assert gallery_pipeline.download_connections({"gallery_download_connections": 1}) == 4
    assert gallery_pipeline.download_connections({"gallery_download_connections": 999}) == 128
    assert gallery_pipeline.meta_workers({"gallery_meta_workers": 99}) == 8
    assert gallery_pipeline.display_tier({}) == (1440, 80)


def test_run_archive_end_to_end_manifest_index_and_named_files(tmp_path):
    image_payload = b"\x89PNG\r\n\x1a\n" + b"\x00" * (3 * 1024 * 1024 - 8)
    video_payload = b"\x00\x00\x00\x18ftypmp42" + b"v" * 4096
    image_srv = RangeServer(image_payload)
    try:
        client = FakeClient(
            pages=[{"items": [item(1)], "nextCursor": None}],
            by_author={"A": [
                item(10, "image", name="img_10.png",
                     metadata={"size": len(image_payload)}),
                item(11, "video", name="vid_11.mp4",
                     metadata={"size": 2048}),
            ]})
        target = tmp_path / "m100_v200"
        target.mkdir()
        idx_path = tmp_path / "index.json"
        with patch.object(gallery_archive, "CDN_BASE", image_srv.url):
            # 图片走本地 Range 服务器验证分段；视频用钩子写本地字节验证清单编排。
            def fake_video(url, dest, **kw):
                Path(dest).write_bytes(video_payload)
                return True
            stats = gallery_pipeline.run_archive(
                make_cfg(), str(target), "m100_v200", "100", "200",
                index=gallery_archive.new_index(), index_path=str(idx_path),
                client_factory=lambda: client, download_video=fake_video)
        assert stats["total"] == 2 and stats["downloaded"] == 2 and stats["failed"] == 0
        assert stats["authors"] == 1
        assert (target / "m100_v200_gallery_001.png").read_bytes() == image_payload
        assert (target / "m100_v200_gallery_002.mp4").read_bytes() == video_payload
        ranges = [r for cmd, r in image_srv.requests if cmd == "GET" and r]
        assert len(ranges) >= 2
        assert not list(target.glob("*.tmp*"))
        manifest = json.loads((target / "m100_v200_gallery.json").read_text(encoding="utf-8"))
        assert manifest["v"] == 1
        assert manifest["model_id"] == "100" and manifest["version_id"] == "200"
        assert manifest["status"] == "ok"
        assert [x["file"] for x in manifest["items"]] == [
            "m100_v200_gallery_001.png", "m100_v200_gallery_002.mp4"]
        assert [x["status"] for x in manifest["items"]] == ["downloaded", "downloaded"]
        assert all(x["error"] == "" for x in manifest["items"])
        saved = json.loads(idx_path.read_text(encoding="utf-8"))
        assert "id:10" in saved["items"] and "id:11" in saved["items"]
    finally:
        image_srv.close()


def test_run_archive_hardlink_dedup_across_models(tmp_path):
    payload = b"\xff\xd8" + b"jpeg-payload-" * 200
    srv = RangeServer(payload)
    try:
        shared_index = gallery_archive.new_index()
        idx_path = tmp_path / "index.json"
        first = tmp_path / "m100_v200"
        second = tmp_path / "m101_v201"
        first.mkdir()
        second.mkdir()

        def make_client():
            return FakeClient(
                pages=[{"items": [item(1)], "nextCursor": None}],
                by_author={"A": [item(10, "image", name="img_10.jpg",
                                      metadata={"size": 2048})]})

        with patch.object(gallery_archive, "CDN_BASE", srv.url):
            s1 = gallery_pipeline.run_archive(
                make_cfg(), str(first), "m100_v200", "100", "200",
                index=shared_index, index_path=str(idx_path),
                client_factory=make_client)
            s2 = gallery_pipeline.run_archive(
                make_cfg(), str(second), "m101_v201", "101", "201",
                index=shared_index, index_path=str(idx_path),
                client_factory=make_client)
        assert s1["downloaded"] == 1 and s1["duplicate"] == 0
        assert s2["downloaded"] == 0 and s2["duplicate"] == 1
        a = first / "m100_v200_gallery_001.jpg"
        b = second / "m101_v201_gallery_001.jpg"
        assert a.read_bytes() == payload == b.read_bytes()
        assert os.stat(a).st_ino == os.stat(b).st_ino
        assert os.stat(a).st_nlink >= 2
        manifest_b = json.loads((second / "m101_v201_gallery.json").read_text(encoding="utf-8"))
        assert manifest_b["items"][0]["status"] == "duplicate"
        saved = json.loads(idx_path.read_text(encoding="utf-8"))
        assert "id:10" in saved["items"]
    finally:
        srv.close()


def test_run_archive_cancel_cleans_tmp_and_writes_no_manifest(tmp_path):
    target = tmp_path / "m100_v200"
    target.mkdir()
    client = FakeClient(
        pages=[{"items": [item(1)], "nextCursor": None}],
        by_author={"A": [item(10, "image", name="img_10.jpg",
                              metadata={"size": 2048})]})
    cancel = threading.Event()
    started = threading.Event()

    def slow_download(url, dest, **kw):
        Path(dest + ".tmp").write_bytes(b"partial")
        Path(dest + ".tmp.seg0").write_bytes(b"seg")
        started.set()
        while not cancel.is_set():
            time.sleep(0.02)
        return False

    result = {}
    with patch.object(gallery_archive, "CDN_BASE", "http://127.0.0.1:9"):
        def runner():
            result["stats"] = gallery_pipeline.run_archive(
                make_cfg(), str(target), "m100_v200", "100", "200",
                cancel=cancel, client_factory=lambda: client,
                download_image=slow_download)
        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        assert started.wait(3.0)
        cancel.set()
        thread.join(5.0)
    stats = result["stats"]
    assert stats["skipped"] == 1 and stats["downloaded"] == 0
    assert "已取消" in stats["msg"]
    assert not (target / "m100_v200_gallery.json").exists()
    assert not list(target.glob("*.tmp*"))
    assert not list(target.glob("*.seg"))


def test_download_image_404_does_not_retry_and_retry_after_http_date(tmp_path):
    srv = RangeServer(b"", status=404)
    try:
        meta = {}
        ok = gallery_pipeline.download_image_limited(
            srv.url + "/missing.jpg", str(tmp_path / "x.jpg"),
            timeout=5, meta=meta, cancel=threading.Event())
        assert ok is False
        assert len([r for r in srv.requests if r[0] == "GET"]) == 1
        assert meta.get("retryable") is False
    finally:
        srv.close()
    header = {"Retry-After": email.utils.formatdate(time.time() + 20, usegmt=True)}
    wait = gallery_download._retry_after(header)
    assert wait is not None and 0 < wait <= 30.0


def test_run_archive_429_retry_after_honored_in_segments(tmp_path):
    payload = b"\x89PNG\r\n\x1a\n" + b"\x00" * (3 * 1024 * 1024 - 8)
    state = {"get_calls": 0, "ranges": []}
    outer_payload = payload

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _serve(self, with_body):
            rng = self.headers.get("Range")
            if self.command == "GET" and rng and rng != "bytes=0-0":
                state["get_calls"] += 1
                if state["get_calls"] == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "0")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            state["ranges"].append((self.command, rng))
            if rng and rng.startswith("bytes="):
                start_s, _, end_s = rng[6:].partition("-")
                start = int(start_s)
                end = int(end_s) if end_s else len(outer_payload) - 1
                end = min(end, len(outer_payload) - 1)
                chunk = outer_payload[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Range", "bytes %d-%d/%d"
                                 % (start, end, len(outer_payload)))
            else:
                chunk = outer_payload
                self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            if with_body:
                try:
                    self.wfile.write(chunk)
                except OSError:
                    pass

        def do_HEAD(self):
            self._serve(False)

        def do_GET(self):
            self._serve(True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        target = tmp_path / "m100_v200"
        target.mkdir()
        client = FakeClient(
            pages=[{"items": [item(1)], "nextCursor": None}],
            by_author={"A": [item(10, "image", name="img_10.png",
                                  metadata={"size": len(payload)})]})
        with patch.object(gallery_archive, "CDN_BASE", url):
            stats = gallery_pipeline.run_archive(
                make_cfg(), str(target), "m100_v200", "100", "200",
                client_factory=lambda: client)
        assert stats["downloaded"] == 1 and stats["failed"] == 0
        assert state["get_calls"] >= 1
    finally:
        server.shutdown()
        server.server_close()


def test_download_image_429_retry_after_single_stream(tmp_path):
    payload = b"\x89PNG\r\n\x1a\n" + b"x" * 200
    srv = RangeServer(payload, fail_first=429)
    try:
        meta = {}
        dest = tmp_path / "retry.png"
        ok = gallery_pipeline.download_image_limited(
            srv.url + "/img.png", str(dest), timeout=5, meta=meta,
            cancel=threading.Event())
        assert ok is True
        assert dest.read_bytes() == payload
        gets = [r for cmd, r in srv.requests if cmd == "GET"]
        assert len(gets) == 2 and gets[0] is None and gets[1] is None
    finally:
        srv.close()


def test_run_archive_video_single_stream_and_size_cap(tmp_path):
    video_payload = b"\x00\x00\x00\x18ftypmp42" + b"v" * 8192
    ok_srv = RangeServer(video_payload)
    big_payload = b"\x00\x00\x00\x18ftypmp42" + b"v" * (1024 * 1024 + 128)
    big_srv = RangeServer(big_payload)
    try:
        target = tmp_path / "m100_v200"
        target.mkdir()
        client = FakeClient(
            pages=[{"items": [item(1)], "nextCursor": None}],
            by_author={"A": [item(11, "video", name="clip.mp4",
                                  metadata={"size": 2048})]})
        with patch.object(gallery_archive, "CDN_BASE", ok_srv.url):
            stats = gallery_pipeline.run_archive(
                make_cfg(), str(target), "m100_v200", "100", "200",
                client_factory=lambda: client)
        assert stats["total"] == 1 and stats["downloaded"] == 1 and stats["failed"] == 0
        out = target / "m100_v200_gallery_001.mp4"
        assert out.read_bytes() == video_payload
        assert all(rng is None for cmd, rng in ok_srv.requests if cmd == "GET")

        big_target = tmp_path / "m101_v201"
        big_target.mkdir()
        big_client = FakeClient(
            pages=[{"items": [item(2)], "nextCursor": None}],
            by_author={"A": [item(12, "video", name="clip.mp4",
                                  metadata={"size": 2048})]})
        with patch.object(gallery_archive, "CDN_BASE", big_srv.url):
            big_stats = gallery_pipeline.run_archive(
                make_cfg(video_max_mb=1), str(big_target), "m101_v201", "101", "201",
                client_factory=lambda: big_client)
        assert big_stats["total"] == 1 and big_stats["downloaded"] == 0
        assert big_stats["failed"] == 1
        assert not list(big_target.glob("m101_v201_gallery_001.mp4*"))
    finally:
        ok_srv.close()
        big_srv.close()
