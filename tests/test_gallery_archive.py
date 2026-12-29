# -*- coding: utf-8 -*-
"""社区 Gallery 精选归档（tRPC image.getInfinite）回归网。

零真实网络：tRPC 客户端用假 trpc_query；下载助手 patch 成写合成字节；
落点全部在 tmp_path 下，不碰用户配置、不写仓库 error.log / download_tasks.json。
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import gallery_archive
import webui

KEY = "synthetic-test-key"


def item(id_, author, kind="image", name=None, **kw):
    name = name or ("img_%d.jpg" % id_ if kind == "image" else "vid_%d.mp4" % id_)
    data = {
        "id": id_, "type": kind, "url": "uuid-%d" % id_, "name": name,
        "width": 1024, "height": 1536, "nsfwLevel": 8, "postId": 900 + id_,
        "createdAt": "2026-10-01T00:00:00.000Z",
        "user": {"id": id_ * 10, "username": author},
        "stats": {"likeCountAllTime": 100 + id_, "heartCountAllTime": 5,
                  "commentCountAllTime": 1, "viewCountAllTime": 50},
        "metadata": {"size": 12345, "duration": 3 if kind == "video" else None},
    }
    data.update(kw)
    return data


class FakeClient:
    """按 payload 形状回预设数据；记录每次调用的 payload。"""

    def __init__(self, pages=None, by_author=None, status="ok", error=""):
        self.pages = list(pages or [])
        self.by_author = dict(by_author or {})
        self.status = status
        self.error = error
        self.calls = []

    def trpc_query(self, procedure, payload):
        self.calls.append((procedure, dict(payload)))
        if self.status != "ok":
            return {"status": self.status, "data": None, "error": self.error}
        if "username" in payload:
            items = self.by_author.get(payload["username"], [])
            return {"status": "ok", "data": {"items": items, "nextCursor": None}, "error": ""}
        page = self.pages.pop(0) if self.pages else {"items": [], "nextCursor": None}
        return {"status": "ok", "data": page, "error": ""}


# ---------------------------------------------------------------- 纯逻辑

def test_collect_top_authors_paginates_until_top_authors():
    client = FakeClient(pages=[
        {"items": [item(1, "A"), item(2, "B"), item(3, "A")], "nextCursor": "feed:1:2"},
        {"items": [item(4, "C"), item(5, "D")], "nextCursor": "feed:2:3"},
        {"items": [item(6, "E")], "nextCursor": None},
    ])
    out = gallery_archive.collect_top_authors(client, 140686, 155933, top_authors=4)
    assert out["status"] == "ok"
    assert out["authors"] == ["A", "B", "C", "D"]
    assert out["pages"] == 2 and out["scanned"] == 5
    first = client.calls[0][1]
    assert client.calls[0][0] == "image.getInfinite"
    assert first["modelId"] == 140686 and first["modelVersionId"] == 155933
    assert first["sort"] == "Most Reactions" and first["period"] == "AllTime"
    assert first["limit"] == 100 and first["browsingLevel"] == 31
    assert "cursor" not in first
    assert client.calls[1][1]["cursor"] == "feed:1:2"


def test_collect_top_authors_stops_without_cursor_and_caps_pages():
    client = FakeClient(pages=[{"items": [item(1, "A")], "nextCursor": None}])
    out = gallery_archive.collect_top_authors(client, 1, top_authors=20)
    assert out["authors"] == ["A"] and out["pages"] == 1
    pages = [{"items": [item(i, "U%d" % i)], "nextCursor": "c%d" % i} for i in range(1, 8)]
    client = FakeClient(pages=pages)
    out = gallery_archive.collect_top_authors(client, 1, top_authors=20, max_pages=3)
    assert out["pages"] == 3 and len(out["authors"]) == 3


def test_collect_top_authors_bad_id_and_failed_status_do_not_raise():
    client = FakeClient()
    out = gallery_archive.collect_top_authors(client, "not-an-id")
    assert out["status"] == "bad_id" and out["authors"] == [] and client.calls == []
    client = FakeClient(status="unauthorized", error="HTTP 401")
    out = gallery_archive.collect_top_authors(client, 5)
    assert out["status"] == "unauthorized" and out["error"] == "HTTP 401"


def test_fetch_author_items_passes_username_and_filters_other_authors():
    client = FakeClient(by_author={"ElvishDreams": [
        item(1, "ElvishDreams"), item(2, "SomeoneElse"), item(3, "ElvishDreams")]})
    out = gallery_archive.fetch_author_items(client, 140686, 155933, "ElvishDreams", limit=10)
    assert out["status"] == "ok"
    assert [x["id"] for x in out["items"]] == [1, 3]
    payload = client.calls[0][1]
    assert payload["username"] == "ElvishDreams" and payload["limit"] == 10
    assert payload["modelId"] == 140686 and payload["modelVersionId"] == 155933
    assert payload["browsingLevel"] == 31


def test_fetch_gallery_takes_per_author_and_keeps_images_and_videos():
    client = FakeClient(
        pages=[{"items": [item(1, "A"), item(2, "B")], "nextCursor": None}],
        by_author={
            "A": [item(10, "A"), item(11, "A", "video"), item(12, "A"), item(13, "A")],
            "B": [item(20, "B", "video"), item(21, "B")],
        })
    out = gallery_archive.fetch_gallery(client, 140686, 155933, top_authors=2, per_author=2)
    assert out["status"] == "ok" and out["authors"] == ["A", "B"]
    assert [(x["author"], x["id"], x["type"]) for x in out["items"]] == [
        ("A", 10, "image"), ("A", 11, "video"), ("B", 20, "video"), ("B", 21, "image")]
    assert [x["index"] for x in out["items"]] == [1, 2, 3, 4]
    assert out["author_status"] == {"A": "ok", "B": "ok"}


def test_fetch_gallery_parallel_author_queries_keep_order():
    class SlowClient(FakeClient):
        def __init__(self, pages=None, by_author=None, status="ok", error=""):
            super().__init__(pages=pages, by_author=by_author, status=status, error=error)

        def trpc_query(self, procedure, payload):
            time.sleep(0.05)
            return super().trpc_query(procedure, payload)

    by_author = {"A": [item(10, "A"), item(11, "A", "video")], "B": [item(20, "B")]}
    first = SlowClient(pages=[{"items": [item(1, "A"), item(2, "B")], "nextCursor": None}],
                       by_author=by_author)
    out = gallery_archive.fetch_gallery(
        first, 140686, 155933, top_authors=2, per_author=2,
        client_factory=lambda: SlowClient(by_author=by_author), author_workers=2)
    assert out["status"] == "ok" and out["authors"] == ["A", "B"]
    assert [(x["author"], x["id"], x["type"]) for x in out["items"]] == [
        ("A", 10, "image"), ("A", 11, "video"), ("B", 20, "image")]
    assert out["author_status"] == {"A": "ok", "B": "ok"}


def test_fetch_gallery_can_exclude_videos():
    client = FakeClient(
        pages=[{"items": [item(1, "A")], "nextCursor": None}],
        by_author={"A": [item(10, "A", "video"), item(11, "A"), item(12, "A")]})
    out = gallery_archive.fetch_gallery(client, 1, include_videos=False, top_authors=1, per_author=2)
    assert [x["id"] for x in out["items"]] == [11, 12]


def test_fetch_gallery_failed_first_pass_returns_empty():
    client = FakeClient(status="rate_limited", error="HTTP 429")
    out = gallery_archive.fetch_gallery(client, 1)
    assert out["status"] == "rate_limited" and out["items"] == []
    assert len(client.calls) == 1


def test_normalize_item_builds_cdn_url_and_encodes_name():
    raw = item(7, "A", "video", name="my video (1).mp4")
    norm = gallery_archive.normalize_item(raw, site_base="https://civitai.red")
    assert norm["type"] == "video" and norm["ext"] == "mp4"
    assert norm["url"] == ("https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/uuid-7/"
                           "original=true/my%20video%20%281%29.mp4")
    assert norm["page_url"] == "https://civitai.red/images/7"
    assert norm["likes"] == 107 and norm["nsfw_level"] == 8
    assert norm["size"] == 12345 and norm["duration"] == 3
    assert norm["author"] == "A"


def test_normalize_item_bad_or_missing_ext_falls_back():
    assert gallery_archive.normalize_item(item(1, "A", name="noext"))["ext"] == "jpg"
    assert gallery_archive.normalize_item(item(2, "A", "video", name="noext"))["ext"] == "mp4"
    assert gallery_archive.normalize_item(item(3, "A", name="x.exe"))["ext"] == "jpg"
    assert gallery_archive.normalize_item(item(4, "A", name="x.JPEG"))["ext"] == "jpg"
    assert gallery_archive.normalize_item({})["url"] == ""


def test_gallery_filename_and_manifest_shape():
    assert gallery_archive.gallery_filename("demo", 1, "jpg") == "demo_gallery_001.jpg"
    assert gallery_archive.gallery_filename("demo", 123, "mp4") == "demo_gallery_123.mp4"
    manifest = gallery_archive.build_manifest(
        140686, 155933, authors=["A"], items=[{"index": 1}], fetched_at=123.0,
        top_authors=20, per_author=10)
    assert manifest["v"] == 1 and manifest["model_id"] == "140686"
    assert manifest["version_id"] == "155933" and manifest["fetched_at"] == 123.0
    assert manifest["procedure"] == "image.getInfinite"
    assert manifest["browsing_level"] == 31 and manifest["authors"] == ["A"]
    assert manifest["items"] == [{"index": 1}]


# ---------------------------------------------------------------- webui 接入

@pytest.fixture(autouse=True)
def _isolated_app_dir(monkeypatch):
    """去重索引落盘在 config.APP_DIR：每个用例用独立目录，不写仓库根也不串用例。"""
    app = tempfile.mkdtemp(prefix="cft-gallery-app-")
    monkeypatch.setattr(config, "APP_DIR", app)
    yield app
    shutil.rmtree(app, ignore_errors=True)


def make_api(cfg=None, client=None):
    a = webui.Api.__new__(webui.Api)
    a.cfg = {"api_key": KEY, "archive_gallery": True, "gallery_top_authors": 20,
             "gallery_per_author": 10, "gallery_include_videos": True,
             "gallery_nsfw_all": True, "proxy_enabled": False, "ssl_verify": True}
    a.cfg.update(cfg or {})
    a.log_error = Mock()
    a._new_api = Mock(return_value=client or FakeClient())
    a._site_base = Mock(return_value="https://civitai.red")
    return a


def make_task(model_id="140686", version_id="155933"):
    t = Mock()
    t.info = {"model_id": model_id, "version_id": version_id,
              "meta": {"info": {"modelId": model_id, "versionId": version_id}}}
    t.filename = "demo.safetensors"
    return t


def fake_download_image(url, dest, **kw):
    Path(dest).write_bytes(b"img:" + url.encode("utf-8"))
    return True


def fake_download_video(url, dest, **kw):
    Path(dest).write_bytes(b"vid:" + url.encode("utf-8"))
    return True


def gallery_client():
    return FakeClient(
        pages=[{"items": [item(1, "A"), item(2, "B")], "nextCursor": None}],
        by_author={
            "A": [item(10, "A"), item(11, "A", "video")],
            "B": [item(20, "B")],
        })


def test_sidecar_without_key_skips_without_network(tmp_path):
    a = make_api({"api_key": ""})
    status = a._archive_gallery_sidecar(make_task(), str(tmp_path / "demo"))
    assert status["skipped"] == "no_api_key"
    a._new_api.assert_not_called()
    assert list(tmp_path.iterdir()) == []
    assert "API Key" in a.log_error.call_args_list[0][0][1]


def test_sidecar_without_model_id_skips(tmp_path):
    a = make_api()
    status = a._archive_gallery_sidecar(make_task(model_id=""), str(tmp_path / "demo"))
    assert status["skipped"] == "no_model_id"
    a._new_api.assert_not_called()


def test_run_downloads_images_and_videos_and_writes_manifest(tmp_path):
    a = make_api(client=gallery_client())
    with patch.object(webui, "_download_image_limited", side_effect=fake_download_image) as di, \
            patch.object(webui, "_download_video", side_effect=fake_download_video) as dv:
        stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
    assert stats["authors"] == 2 and stats["total"] == 3
    assert stats["downloaded"] == 3 and stats["failed"] == 0
    assert (tmp_path / "demo_gallery_001.jpg").exists()
    assert (tmp_path / "demo_gallery_002.mp4").exists()
    assert (tmp_path / "demo_gallery_003.jpg").exists()
    assert di.call_count == 2 and dv.call_count == 1
    assert di.call_args.kwargs["max_bytes"] == webui._image_cap_bytes(a.cfg)
    assert dv.call_args.kwargs["max_bytes"] == webui._video_cap_bytes(a.cfg)
    manifest = json.loads((tmp_path / "demo_gallery.json").read_text(encoding="utf-8"))
    assert manifest["model_id"] == "140686" and manifest["version_id"] == "155933"
    assert manifest["authors"] == ["A", "B"] and manifest["browsing_level"] == 31
    assert [x["file"] for x in manifest["items"]] == [
        "demo_gallery_001.jpg", "demo_gallery_002.mp4", "demo_gallery_003.jpg"]
    assert all(x["status"] == "downloaded" for x in manifest["items"])
    assert manifest["items"][0]["author"] == "A" and manifest["items"][0]["likes"] == 110
    assert manifest["items"][0]["page_url"] == "https://civitai.red/images/10"


def test_run_is_idempotent_and_skips_existing_files(tmp_path):
    (tmp_path / "demo_gallery_001.jpg").write_bytes(b"already-here")
    a = make_api(client=gallery_client())
    with patch.object(webui, "_download_image_limited", side_effect=fake_download_image) as di, \
            patch.object(webui, "_download_video", side_effect=fake_download_video):
        stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
    assert stats["exists"] == 1 and stats["downloaded"] == 2
    assert (tmp_path / "demo_gallery_001.jpg").read_bytes() == b"already-here"
    assert di.call_count == 1
    manifest = json.loads((tmp_path / "demo_gallery.json").read_text(encoding="utf-8"))
    assert manifest["items"][0]["status"] == "exists"


def test_run_too_large_image_falls_back_to_display_tier(tmp_path):
    a = make_api(client=FakeClient(
        pages=[{"items": [item(1, "A")], "nextCursor": None}],
        by_author={"A": [item(10, "A")]}))
    calls = []

    def fake_img(url, dest, **kw):
        calls.append(url)
        if len(calls) == 1:
            kw["meta"].update({"reason": "too_large"})
            return False
        Path(dest).write_bytes(b"tier")
        return True

    with patch.object(webui, "_download_image_limited", side_effect=fake_img):
        stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
    assert stats["downscaled"] == 1 and stats["failed"] == 0
    assert len(calls) == 2 and "width=" in calls[1] and "original=true" not in calls[1]
    manifest = json.loads((tmp_path / "demo_gallery.json").read_text(encoding="utf-8"))
    assert manifest["items"][0]["status"] == "downscaled"


def test_run_download_failure_is_recorded_not_raised(tmp_path):
    a = make_api(client=FakeClient(
        pages=[{"items": [item(1, "A")], "nextCursor": None}],
        by_author={"A": [item(10, "A"), item(11, "A", "video")]}))

    def fail_img(url, dest, **kw):
        kw["meta"].update({"reason": "error"})
        return False

    with patch.object(webui, "_download_image_limited", side_effect=fail_img), \
            patch.object(webui, "_download_video", return_value=False):
        stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
    assert stats["failed"] == 2 and stats["downloaded"] == 0
    manifest = json.loads((tmp_path / "demo_gallery.json").read_text(encoding="utf-8"))
    assert [x["status"] for x in manifest["items"]] == ["failed", "failed"]
    assert all(x["error"] for x in manifest["items"])
    assert a.log_error.called


class _RangeServer:
    """本地 Range 服务器：给 _gallery_archive_run 的分段图片路径做端到端验证（零外网）。"""

    def __init__(self, payload):
        self.payload = payload
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self, with_body):
                rng = self.headers.get("Range")
                outer.requests.append((self.command, rng))
                if rng and rng.startswith("bytes="):
                    start_s, _, end_s = rng[6:].partition("-")
                    start = int(start_s)
                    end = int(end_s) if end_s else len(outer.payload) - 1
                    end = min(end, len(outer.payload) - 1)
                    chunk = outer.payload[start:end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(outer.payload)))
                else:
                    chunk = outer.payload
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

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_run_segments_large_image_with_range_requests(tmp_path):
    payload = b"\x89PNG\r\n\x1a\n" + b"\x00" * (3 * 1024 * 1024 - 8)
    srv = _RangeServer(payload)
    try:
        a = make_api(client=FakeClient(
            pages=[{"items": [item(1, "A")], "nextCursor": None}],
            by_author={"A": [item(10, "A", "image", name="img_10.png",
                                  metadata={"size": len(payload)})]}))
        with patch.object(gallery_archive, "CDN_BASE", srv.url):
            stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
        assert stats["downloaded"] == 1 and stats["failed"] == 0
        assert (tmp_path / "demo_gallery_001.png").read_bytes() == payload
        ranges = [r for cmd, r in srv.requests if cmd == "GET" and r]
        assert len(ranges) >= 2
        assert not list(tmp_path.glob("*.tmp*"))
    finally:
        srv.close()


def test_run_segmented_image_rejects_non_image_payload(tmp_path):
    payload = b"<html>" + b"x" * (3 * 1024 * 1024 - 6)
    srv = _RangeServer(payload)
    try:
        a = make_api(client=FakeClient(
            pages=[{"items": [item(1, "A")], "nextCursor": None}],
            by_author={"A": [item(10, "A", "image", name="img_10.png",
                                  metadata={"size": len(payload)})]}))
        with patch.object(gallery_archive, "CDN_BASE", srv.url):
            stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
        assert stats["downloaded"] == 0 and stats["failed"] == 1
        assert not (tmp_path / "demo_gallery_001.png").exists()
        manifest = json.loads((tmp_path / "demo_gallery.json").read_text(encoding="utf-8"))
        assert "不是图片" in manifest["items"][0]["error"]
    finally:
        srv.close()


def test_run_api_failure_logs_and_writes_nothing(tmp_path):
    a = make_api(client=FakeClient(status="unauthorized", error="HTTP 401"))
    stats = a._gallery_archive_run(make_task(), str(tmp_path / "demo"), "140686", "155933")
    assert stats["total"] == 0 and stats["downloaded"] == 0
    assert not (tmp_path / "demo_gallery.json").exists()
    assert "unauthorized" in a.log_error.call_args_list[0][0][1]


def test_sidecar_repair_runs_synchronously_and_records_stats(tmp_path):
    a = make_api()
    a._gallery_archive_run = Mock(return_value={"total": 1, "downloaded": 1})
    a._note_media_stats = Mock()
    task = make_task()
    out = a._archive_gallery_sidecar(task, str(tmp_path / "demo"), repair=True)
    assert out["ok"] and out.get("sync") is True
    a._gallery_archive_run.assert_called_once()
    a._note_media_stats.assert_called_once_with(task, "gallery", {"total": 1, "downloaded": 1})


def test_sidecar_background_thread_runs_and_records_stats(tmp_path):
    a = make_api()
    done = threading.Event()

    def run(*args, **kw):
        done.set()
        return {"total": 0}

    a._gallery_archive_run = Mock(side_effect=run)
    a._note_media_stats = Mock()
    task = make_task()
    out = a._archive_gallery_sidecar(task, str(tmp_path / "demo"))
    assert out["ok"] and out.get("started") is True
    assert done.wait(5), "后台线程没有执行 Gallery 归档"
    time.sleep(0.05)
    a._note_media_stats.assert_called_once()


def test_handle_dl_done_calls_gallery_stage_and_respects_switch(tmp_path):
    assert "gallery" in webui._POST_STAGES
    for enabled, want in ((True, True), (False, False)):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"gen_metadata": False, "download_cover": False, "archive_comments": False,
                 "archive_gallery": enabled, "api_key": KEY}
        a.log_error = Mock()
        a._cache_history_task = Mock()
        a._archive_gallery_sidecar = Mock(return_value={"ok": True})
        a._note_media_stats = Mock()
        a._note_postprocess_error = Mock()
        (tmp_path / "demo.safetensors").write_bytes(b"synthetic")
        t = make_task()
        t.info["meta"] = {}
        t.dest_dir, t.filename = str(tmp_path), "demo.safetensors"
        t.status = webui.downloader.ST_DONE
        t._metadata_started = False
        t.verification_status = "verified"
        a._handle_dl_done(t)
        assert a._archive_gallery_sidecar.called is want, enabled
        if want:
            assert a._archive_gallery_sidecar.call_args.kwargs.get("repair") is False


def test_config_defaults_and_normalization_for_gallery():
    assert config.DEFAULTS["archive_gallery"] is True
    assert config.DEFAULTS["gallery_top_authors"] == 20
    assert config.DEFAULTS["gallery_per_author"] == 10
    assert config.DEFAULTS["gallery_include_videos"] is True
    assert config.DEFAULTS["gallery_nsfw_all"] is True
    cfg = {"gallery_top_authors": 999, "gallery_per_author": 0,
           "archive_gallery": "false", "gallery_include_videos": False}
    config.normalize_ui_preferences(cfg)
    assert cfg["gallery_top_authors"] == 100 and cfg["gallery_per_author"] == 1
    assert cfg["archive_gallery"] is True          # 脏字符串不当关（默认开）
    assert cfg["gallery_include_videos"] is False


# ---------------------------------------------------------------- 侧车随模型移动/归档

def test_collect_sidecars_lists_manifest_and_media(tmp_path):
    (tmp_path / "demo.safetensors").write_bytes(b"w")
    (tmp_path / "demo_gallery.json").write_text("{}", encoding="utf-8")
    (tmp_path / "demo_gallery_001.jpg").write_bytes(b"i")
    (tmp_path / "demo_gallery_002.mp4").write_bytes(b"v")
    (tmp_path / "demo_gallery_abc.jpg").write_bytes(b"x")      # 非序号不算
    (tmp_path / "demo_gallery_003.exe").write_bytes(b"x")      # 非媒体扩展名不算
    (tmp_path / "other_gallery_001.jpg").write_bytes(b"x")     # 别的模型不算
    got = gallery_archive.collect_sidecars(str(tmp_path / "demo.safetensors"))
    names = sorted(os.path.basename(p) for p, _s in got)
    assert names == ["demo_gallery.json", "demo_gallery_001.jpg", "demo_gallery_002.mp4"]
    suffixes = {os.path.basename(p): s for p, s in got}
    assert suffixes["demo_gallery_001.jpg"] == "_gallery_001.jpg"
    assert suffixes["demo_gallery.json"] == "_gallery.json"
    assert gallery_archive.is_gallery_suffix("_gallery.json")
    assert gallery_archive.is_gallery_suffix("_gallery_010.mp4")
    assert not gallery_archive.is_gallery_suffix("_gallery_abc.jpg")
    assert not gallery_archive.is_gallery_suffix("_image_01.jpg")


def test_rename_bundle_moves_gallery_sidecars(tmp_path):
    import model_manager
    src = tmp_path / "demo.safetensors"
    src.write_bytes(b"w")
    (tmp_path / "demo_gallery.json").write_text("{}", encoding="utf-8")
    (tmp_path / "demo_gallery_001.jpg").write_bytes(b"i")
    dst = tmp_path / "renamed.safetensors"
    ok, msgs = model_manager.rename_model_bundle(str(src), str(dst))
    assert ok, msgs
    assert (tmp_path / "renamed.safetensors").exists()
    assert (tmp_path / "renamed_gallery.json").exists()
    assert (tmp_path / "renamed_gallery_001.jpg").exists()
    assert not (tmp_path / "demo_gallery_001.jpg").exists()


def test_archive_sidecar_sources_include_gallery(tmp_path):
    import model_archive
    src = tmp_path / "demo.safetensors"
    src.write_bytes(b"w")
    (tmp_path / "demo_gallery.json").write_text("{}", encoding="utf-8")
    (tmp_path / "demo_gallery_001.jpg").write_bytes(b"i")
    rows = model_archive.sidecar_sources(str(src))
    suffixes = {r["suffix"] for r in rows}
    assert "_gallery.json" in suffixes and "_gallery_001.jpg" in suffixes
    assert model_archive.manifest_suffix_ok("_gallery.json")
    assert model_archive.manifest_suffix_ok("_gallery_001.jpg")
    assert not model_archive.manifest_suffix_ok("_gallery_abc.jpg")
