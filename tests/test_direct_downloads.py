# -*- coding: utf-8 -*-
"""通用直链下载回归：文件名解析、探测、直链任务、限速、完成后动作、剪贴板与页面抓取。"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import downloader
import webui

PAYLOAD = b"direct-download-payload-" * 120


class _DirectHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _respond(self, code, body=b"", headers=None, length=None, head=False):
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        if not head and body:
            self.wfile.write(body)

    def _range_body(self, payload, headers):
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start_s, end_s = rng[6:].split("-", 1)
            start = int(start_s or 0)
            end = min(int(end_s) if end_s else len(payload) - 1, len(payload) - 1)
            body = payload[start:end + 1]
            self._respond(206, body, {**headers,
                                      "Content-Range": "bytes %d-%d/%d" % (start, end, len(payload)),
                                      "Accept-Ranges": "bytes"})
            return
        self._respond(200, payload, {**headers, "Accept-Ranges": "bytes"})

    def do_HEAD(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/no-head":
            self._respond(405, head=True)
            return
        if path == "/file.bin":
            self._respond(200, headers={
                "Content-Type": "application/octet-stream",
                "Content-Disposition": "attachment; filename*=UTF-8''%E6%8A%A5%E5%91%8A.pdf",
                "Accept-Ranges": "bytes",
            }, length=len(PAYLOAD), head=True)
            return
        if path == "/redirect":
            self._respond(302, headers={"Location": "/file.bin"}, length=0, head=True)
            return
        self._respond(404, head=True)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/redirect":
            self._respond(302, headers={"Location": "/file.bin"}, length=0)
            return
        if path == "/file.bin":
            self._range_body(PAYLOAD, {
                "Content-Type": "application/octet-stream",
                "Content-Disposition": "attachment; filename*=UTF-8''%E6%8A%A5%E5%91%8A.pdf",
            })
            return
        if path == "/no-head":
            self._range_body(PAYLOAD, {"Content-Type": "application/octet-stream"})
            return
        if path == "/html-as-file":
            self._respond(200, b"<html><body>hello</body></html>",
                          {"Content-Type": "text/html; charset=utf-8"})
            return
        if path == "/page.html":
            body = (
                b"<html><head><title>Demo Page</title></head><body>"
                b'<a href="/files/a.zip">A</a>'
                b'<a href="https://cdn.example.com/v.mp4">V</a>'
                b'<a href="javascript:void(0)">x</a>'
                b'<a href="/files/doc.pdf">D</a>'
                b"</body></html>"
            )
            self._respond(200, body, {"Content-Type": "text/html; charset=utf-8"})
            return
        self._respond(404, b"not found", {"Content-Type": "text/plain"})


class _DirectServer:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _DirectHandler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class _FakeDL:
    def __init__(self):
        self.tasks = []
        self.added = []

    def add_task(self, task):
        self.tasks.append(task)
        self.added.append(task)

    def save_tasks(self):
        return True


class DirectHelperTests(unittest.TestCase):
    def test_content_disposition_variants(self):
        self.assertEqual(
            downloader.filename_from_content_disposition(
                "attachment; filename*=UTF-8''%E6%8A%A5%E5%91%8A.pdf"),
            "报告.pdf")
        self.assertEqual(
            downloader.filename_from_content_disposition('attachment; filename="a b.zip"'),
            "a b.zip")
        self.assertEqual(
            downloader.filename_from_content_disposition("attachment; filename=plain.bin"),
            "plain.bin")
        self.assertEqual(downloader.filename_from_content_disposition(""), "")

    def test_sanitize_and_category(self):
        self.assertEqual(downloader.sanitize_direct_filename("../../evil.zip"), "evil.zip")
        self.assertEqual(downloader.sanitize_direct_filename("CON.txt"), "_CON.txt")
        self.assertEqual(downloader.sanitize_direct_filename(".."), "download.bin")
        self.assertEqual(downloader.direct_category_for("movie.MP4"), "Video")
        self.assertEqual(downloader.direct_category_for("model.safetensors"), "Models")
        self.assertEqual(downloader.direct_category_for("unknown.xyz"), "Other")

    def test_probe_head_and_range_fallback(self):
        server = _DirectServer()
        self.addCleanup(server.close)
        info = downloader.probe_direct_url(server.base + "/file.bin", {})
        self.assertTrue(info["ok"])
        self.assertEqual(info["filename"], "报告.pdf")
        self.assertEqual(info["size"], len(PAYLOAD))
        self.assertTrue(info["accept_ranges"])
        fallback = downloader.probe_direct_url(server.base + "/no-head", {})
        self.assertTrue(fallback["ok"])
        self.assertEqual(fallback["filename"], "no-head")
        self.assertEqual(fallback["size"], len(PAYLOAD))
        redirected = downloader.probe_direct_url(server.base + "/redirect", {})
        self.assertTrue(redirected["ok"])
        self.assertTrue(redirected["final_url"].endswith("/file.bin"))
        self.assertEqual(redirected["filename"], "报告.pdf")


class DirectDownloaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        self.server = _DirectServer()
        self.addCleanup(self.server.close)
        patches = [patch.object(config, "TASKS_PATH", os.path.join(self.root, "tasks.json")),
                   patch.object(config, "HISTORY_PATH", os.path.join(self.root, "history.json")),
                   patch.object(config, "load_history", return_value=[]),
                   patch.object(downloader.Downloader, "_persist_loop", lambda self: None)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def manager(self, connections=4):
        return downloader.Downloader({"download_dir": self.root, "max_concurrent_downloads": 1,
                                      "download_connections_per_file": connections,
                                      "download_auto_tune": False, "download_retry": 0,
                                      "api_key": "synthetic-test-key"})

    def direct_task(self, manager, path, filename, **info):
        task = downloader.DownloadTask(
            self.server.base + path, self.root, filename, "",
            info={"source": "direct", "direct": True, "url": self.server.base + path,
                  "dest_explicit": True, **info})
        task._claimed_dest = self.root
        return task

    def test_direct_download_accepts_html_and_renames_conflict(self):
        manager = self.manager()
        task = self.direct_task(manager, "/html-as-file", "page.html")
        manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE)
        self.assertIn(b"hello", (Path(self.root) / "page.html").read_bytes())
        (Path(self.root) / "report.pdf").write_bytes(b"existing")
        task2 = self.direct_task(manager, "/file.bin", "report.pdf")
        manager._download_once(task2)
        self.assertEqual(task2.status, downloader.ST_DONE)
        self.assertEqual(task2.filename, "report (1).pdf")
        self.assertEqual((Path(self.root) / "report (1).pdf").read_bytes(), PAYLOAD)
        self.assertEqual((Path(self.root) / "report.pdf").read_bytes(), b"existing")

    def test_direct_download_segmented(self):
        manager = self.manager(connections=4)
        with patch.object(downloader, "SEGMENT_MIN_BYTES", 1024):
            task = self.direct_task(manager, "/file.bin", "seg.bin")
            manager._download_once(task)
        self.assertEqual(task.status, downloader.ST_DONE)
        self.assertEqual((Path(self.root) / "seg.bin").read_bytes(), PAYLOAD)

    def test_headers_never_leak_civitai_key_to_direct_or_hf(self):
        manager = self.manager()
        direct = self.direct_task(manager, "/file.bin", "a.bin",
                                  referer="https://ref.example/page",
                                  cookie="session=abc", user_agent="CustomUA/1.0")
        headers = manager._headers_for(direct)
        self.assertEqual(headers["User-Agent"], "CustomUA/1.0")
        self.assertEqual(headers["Referer"], "https://ref.example/page")
        self.assertEqual(headers["Cookie"], "session=abc")
        self.assertNotIn("Authorization", headers)
        civitai = downloader.DownloadTask("https://civitai.com/api/download/models/1", self.root, "m.safetensors")
        self.assertIn("Authorization", manager._headers_for(civitai))
        hf = downloader.DownloadTask("https://huggingface.co/a/b/resolve/main/x.bin", self.root, "x.bin",
                                     info={"source": "hf"})
        self.assertNotIn("Authorization", manager._headers_for(hf))

    def test_per_task_speed_limit_uses_task_limiter(self):
        manager = self.manager()
        task = self.direct_task(manager, "/file.bin", "limited.bin", speed_limit_kb=64)
        calls = []

        class _Limiter:
            def __init__(self, kbps):
                calls.append(kbps)

            def consume(self, nbytes, should_stop=None):
                return True

        with patch.object(downloader.download_schedule, "RateLimiter", _Limiter):
            manager._throttle(1024, task)
            manager._throttle(1024, task)
        self.assertEqual(calls, [64])
        self.assertEqual(task._rate_kbps, 64)


class DirectApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        self.server = _DirectServer()
        self.addCleanup(self.server.close)

    def make_api(self, cfg=None, dl=None):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {**config.DEFAULTS, "download_dir": self.root, **(cfg or {})}
        api.dl = dl or _FakeDL()
        api._download_placement_check = lambda *a, **k: ([], [])
        return api

    def test_add_direct_downloads_resolves_name_category_and_options(self):
        api = self.make_api()
        result = api.add_direct_downloads([self.server.base + "/file.bin"], {
            "referer": "https://ref.example/page", "cookie": "a=b",
            "speed_limit_kb": 128, "filename": "custom.pdf",
        })
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 1)
        task = api.dl.tasks[0]
        self.assertEqual(task.filename, "custom.pdf")
        self.assertEqual(task.total, len(PAYLOAD))
        self.assertEqual(task.dest_dir, os.path.join(self.root, "Documents"))
        self.assertEqual(task.info["source"], "direct")
        self.assertEqual(task.info["speed_limit_kb"], 128)
        self.assertEqual(task.info["referer"], "https://ref.example/page")
        self.assertEqual(task.info["cookie"], "a=b")
        again = api.add_direct_downloads([self.server.base + "/file.bin"])
        self.assertFalse(again["ok"])
        self.assertTrue(again["items"][0].get("skipped"))
        bad = api.add_direct_downloads(["ftp://example.com/a.zip"])
        self.assertFalse(bad["ok"])
        self.assertIn("http/https", bad["items"][0]["msg"])

    def test_add_direct_downloads_explicit_dest_skips_category(self):
        api = self.make_api()
        dest = os.path.join(self.root, "manual")
        result = api.add_direct_downloads([self.server.base + "/file.bin"], {"dest_dir": dest})
        self.assertTrue(result["ok"])
        self.assertEqual(api.dl.tasks[0].dest_dir, dest)
        self.assertTrue(os.path.isdir(dest))

    def test_dl_action_allows_direct_without_api_key_but_blocks_civitai(self):
        direct = downloader.DownloadTask("https://example.com/a.zip", self.root, "a.zip",
                                         info={"source": "direct", "direct": True})
        direct.status = downloader.ST_PAUSED
        civitai = downloader.DownloadTask("https://civitai.com/api/download/models/1", self.root, "m.safetensors")
        civitai.status = downloader.ST_PAUSED
        dl = Mock()
        dl.tasks = [direct, civitai]
        api = self.make_api({"api_key": ""}, dl)
        self.assertIs(api.dl_action("start", None, [civitai.id]), False)
        self.assertIs(api.dl_action("start_all"), False)
        api.dl_action("start", None, [direct.id])
        api.dl.resume_task.assert_called_once_with(direct)
        api.dl.resume_task.reset_mock()
        dl.tasks = [direct]
        api.dl_action("start", None, [direct.id])
        api.dl.resume_task.assert_called_once_with(direct)

    def test_set_task_speed_limit(self):
        task = downloader.DownloadTask("https://example.com/a.zip", self.root, "a.zip",
                                       info={"source": "direct", "direct": True})
        dl = _FakeDL()
        dl.tasks = [task]
        api = self.make_api({}, dl)
        out = api.set_task_speed_limit(task.id, 256)
        self.assertTrue(out["ok"])
        self.assertEqual(task.info["speed_limit_kb"], 256)
        out = api.set_task_speed_limit(task.id, 0)
        self.assertTrue(out["ok"])
        self.assertNotIn("speed_limit_kb", task.info)

    def test_power_action_countdown_and_cancel(self):
        task = downloader.DownloadTask("https://example.com/a.zip", self.root, "a.zip",
                                       info={"source": "direct", "direct": True})
        task.status = downloader.ST_DOWNLOADING
        dl = _FakeDL()
        dl.tasks = [task]
        api = self.make_api({}, dl)
        calls = []
        api._run_power_command = lambda action: calls.append(action)
        with patch.object(webui, "POWER_COUNTDOWN_S", 0.05):
            self.assertTrue(api.set_power_action("shutdown")["ok"])
            self.assertEqual(api.get_power_state()["action"], "shutdown")
            task.status = downloader.ST_DONE
            deadline = time.time() + 2.0
            while time.time() < deadline and not api.get_power_state()["fired"]:
                time.sleep(0.02)
        self.assertTrue(api.get_power_state()["fired"])
        self.assertEqual(calls, ["shutdown"])
        task.status = downloader.ST_DOWNLOADING
        api.set_power_action("sleep")
        api.cancel_power_action()
        task.status = downloader.ST_DONE
        time.sleep(0.15)
        self.assertEqual(calls, ["shutdown"])
        self.assertEqual(api.get_power_state()["action"], "none")

    def test_clipboard_candidate_only_returns_new_urls(self):
        api = self.make_api({"clipboard_monitor_enabled": True})
        clipboard = {"text": "old https://example.com/old.zip"}
        api.get_clipboard = lambda: clipboard["text"]
        self.assertEqual(api.get_clipboard_candidate()["urls"], [])
        clipboard["text"] = "see https://example.com/a.zip."
        self.assertEqual(api.get_clipboard_candidate()["urls"], ["https://example.com/a.zip"])
        self.assertEqual(api.get_clipboard_candidate()["urls"], [])
        clipboard["text"] = "https://example.com/a.zip and https://example.com/b.mp4"
        self.assertEqual(api.get_clipboard_candidate()["urls"], ["https://example.com/b.mp4"])
        api.cfg["clipboard_monitor_enabled"] = False
        self.assertFalse(api.get_clipboard_candidate()["enabled"])

    def test_grab_page_links_and_filter(self):
        api = self.make_api()
        out = api.grab_page_links(self.server.base + "/page.html")
        self.assertTrue(out["ok"])
        urls = [item["url"] for item in out["links"]]
        self.assertIn(self.server.base + "/files/a.zip", urls)
        self.assertIn("https://cdn.example.com/v.mp4", urls)
        self.assertIn(self.server.base + "/files/doc.pdf", urls)
        self.assertNotIn("javascript:void(0)", urls)
        archives = api.grab_page_links(self.server.base + "/page.html", "archives")
        self.assertEqual([item["url"] for item in archives["links"]], [self.server.base + "/files/a.zip"])
        videos = api.grab_page_links(self.server.base + "/page.html", "video")
        self.assertEqual([item["url"] for item in videos["links"]], ["https://cdn.example.com/v.mp4"])


if __name__ == "__main__":
    unittest.main()
