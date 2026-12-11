"""断点续传身份校验：不把未知/过期 .part 拼进新文件，也不把坏文件当完成。"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config, downloader


class Resp:
    def __init__(self, status, data=b"", headers=None, on_read=None):
        self.status = status
        self.headers = dict(headers or {})
        self._data = io.BytesIO(data)
        self._on_read = on_read

    def read(self, n=-1):
        if self._on_read:
            self._on_read()
        return self._data.read(n)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ResumeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.d = downloader.Downloader({"download_dir": str(self.root),
                                        "max_concurrent_downloads": 1,
                                        "download_retry": 0})
        self.d.save_tasks = Mock(return_value=True)

    def task(self, expected="", total=0, url="https://example.invalid/model.bin"):
        t = downloader.DownloadTask(url, str(self.root), "model.bin",
                                    expected_sha256=expected)
        t.total = total
        return t

    def paths(self, t):
        dest = self.root / t.filename
        return dest, self.root / (t.filename + ".part"), self.root / (t.filename + ".part.meta")

    def write_meta(self, t, payload):
        meta = self.paths(t)[2]
        meta.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def meta_for(self, t, size, expected, etag=""):
        return {"v": 1, "url_sha": downloader.Downloader._url_fingerprint(t.url),
                "expected_sha256": expected, "total": size,
                "etag": etag, "last_modified": "", "updated_at": 1}

    def run_once(self, t, response):
        opener = Mock()
        opener.open.return_value = response
        with patch("civitai_api.build_opener", return_value=opener):
            self.d._download_once(t)
        return opener

    def test_url_fingerprint_change_retires_partial(self):
        t = self.task(expected="a" * 64, total=8)
        dest, part, _meta = self.paths(t)
        part.write_bytes(b"old-part")
        self.write_meta(t, {"v": 1, "url_sha": "b" * 32, "expected_sha256": "a" * 64,
                            "total": 8, "etag": "", "last_modified": ""})
        opener = self.run_once(t, Resp(200, b"new-data"))
        opener.open.assert_not_called()
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertFalse(part.exists())
        self.assertFalse(dest.exists())
        self.assertTrue(list(self.root.glob("model.bin.part.stale-*")))

    def test_missing_meta_without_hash_is_not_resumed(self):
        t = self.task(expected="", total=8)
        _dest, part, _meta = self.paths(t)
        part.write_bytes(b"unknown!")
        self.run_once(t, Resp(200, b"new-data"))
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertIn("缺少校验信息", t.error)
        self.assertFalse(part.exists())

    def test_oversized_partial_restarts(self):
        t = self.task(expected="a" * 64, total=4)
        _dest, part, _meta = self.paths(t)
        part.write_bytes(b"too-large")
        self.write_meta(t, self.meta_for(t, 4, "a" * 64))
        self.run_once(t, Resp(200, b"new!"))
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertIn("更大", t.error)
        self.assertFalse(part.exists())

    def test_http_416_restarts_once(self):
        t = self.task(expected="a" * 64, total=8)
        _dest, part, _meta = self.paths(t)
        part.write_bytes(b"half")
        self.write_meta(t, self.meta_for(t, 8, "a" * 64))
        err = urllib.error.HTTPError(t.url, 416, "Range Not Satisfiable", {}, None)
        opener = Mock()
        opener.open.side_effect = err
        with patch("civitai_api.build_opener", return_value=opener):
            self.d._download_once(t)
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertIn("416", t.error)
        self.assertFalse(part.exists())

    def test_etag_change_aborts_before_appending(self):
        t = self.task(expected="a" * 64, total=10)
        _dest, part, _meta = self.paths(t)
        part.write_bytes(b"half")
        self.write_meta(t, self.meta_for(t, 10, "a" * 64, etag='"old"'))
        reads = []
        resp = Resp(206, b"new", {"Content-Length": "6", "ETag": '"new"',
                                  "Content-Range": "bytes 4-9/10"}, on_read=lambda: reads.append(1))
        self.run_once(t, resp)
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertIn("ETag", t.error)
        self.assertEqual(reads, [])

    def test_complete_partial_with_matching_hash_finishes(self):
        payload = b"final-bytes"
        expected = hashlib.sha256(payload).hexdigest()
        t = self.task(expected=expected, total=len(payload))
        dest, part, meta = self.paths(t)
        part.write_bytes(payload)
        self.write_meta(t, self.meta_for(t, len(payload), expected))
        self.run_once(t, Resp(200, b""))
        self.assertEqual(t.status, downloader.ST_DONE)
        self.assertEqual(dest.read_bytes(), payload)
        self.assertFalse(part.exists())
        self.assertFalse(meta.exists())

    def test_complete_partial_with_wrong_hash_restarts_once(self):
        t = self.task(expected="a" * 64, total=4)
        dest, part, _meta = self.paths(t)
        part.write_bytes(b"bad!")
        self.write_meta(t, self.meta_for(t, 4, "a" * 64))
        self.run_once(t, Resp(200, b""))
        self.assertTrue(t.error.startswith("RESUME_RESTART:"))
        self.assertFalse(dest.exists())
        self.assertFalse(part.exists())

    def test_server_ignoring_range_rewrites_from_zero(self):
        t = self.task(expected="", total=99)
        dest, part, _meta = self.paths(t)
        part.write_bytes(b"old-part")
        self.write_meta(t, self.meta_for(t, 99, ""))
        self.run_once(t, Resp(200, b"new-data", {"Content-Length": "8"}))
        self.assertEqual(t.status, downloader.ST_DONE)
        self.assertEqual(dest.read_bytes(), b"new-data")
        self.assertFalse(part.exists())

    def test_download_impl_retries_retryable_http_and_honours_zero_delay(self):
        t = self.task()
        self.d.cfg["download_retry"] = 2
        seen = []

        def once(task):
            seen.append(task.status)
            if len(seen) == 1:
                task.status = downloader.ST_ERROR
                task.error = "HTTP 503: Service Unavailable"
                task._retry_after = 0
            else:
                task.status = downloader.ST_DONE

        self.d._download_once = once
        self.d._download_impl(t)
        self.assertEqual(len(seen), 2)
        self.assertEqual(t.status, downloader.ST_DONE)

    def test_download_impl_retry_zero_means_single_attempt(self):
        t = self.task()
        self.d.cfg["download_retry"] = 0
        calls = []

        def once(task):
            calls.append(1)
            task.status = downloader.ST_ERROR
            task.error = "HTTP 503: Service Unavailable"

        self.d._download_once = once
        self.d._download_impl(t)
        self.assertEqual(len(calls), 1)
        self.assertEqual(t.status, downloader.ST_ERROR)

    def test_download_impl_does_not_retry_http_404(self):
        t = self.task()
        self.d.cfg["download_retry"] = 3
        calls = []

        def once(task):
            calls.append(1)
            task.status = downloader.ST_ERROR
            task.error = "HTTP 404: Not Found"

        self.d._download_once = once
        self.d._download_impl(t)
        self.assertEqual(len(calls), 1)
        self.assertEqual(t.status, downloader.ST_ERROR)

    def test_download_impl_restarts_once_after_resume_mismatch(self):
        t = self.task(expected="a" * 64, total=4)
        seen = []

        def once(task):
            seen.append(task.status)
            if len(seen) == 1:
                task.status = downloader.ST_ERROR
                task.error = "RESUME_RESTART: 断点变了"
            else:
                task.status = downloader.ST_DONE

        self.d._download_once = once
        self.d._download_impl(t)
        self.assertEqual(len(seen), 2)
        self.assertEqual(t.status, downloader.ST_DONE)
        self.assertTrue(getattr(t, "_resume_restarted", False))


if __name__ == "__main__":
    unittest.main()
