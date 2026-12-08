# -*- coding: utf-8 -*-
"""HTTP 分类与退避：认证不重试、429 尊重 Retry-After、5xx 有上限。"""
import email.message
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import http_retry


class ClassifyTests(unittest.TestCase):
    def test_auth_and_missing_are_permanent(self):
        self.assertEqual(http_retry.classify(401)[0], "auth")
        self.assertFalse(http_retry.retryable(403))
        self.assertFalse(http_retry.retryable(404))
        self.assertEqual(http_retry.classify(404)[0], "missing")

    def test_rate_limit_and_server_are_retryable(self):
        self.assertTrue(http_retry.retryable(429))
        self.assertTrue(http_retry.retryable(503))
        self.assertEqual(http_retry.classify(503)[0], "server")
        self.assertEqual(http_retry.classify(0, "timed out")[0], "network")
        self.assertFalse(http_retry.retryable(0, "certificate verify failed"))

    def test_retry_after_seconds_and_date(self):
        headers = email.message.Message()
        headers["Retry-After"] = "7"
        self.assertEqual(http_retry.retry_after(headers), 7.0)
        invalid = email.message.Message()
        invalid["Retry-After"] = "not-a-number"
        self.assertIsNone(http_retry.retry_after(invalid))
        later = datetime.now(timezone.utc) + timedelta(seconds=20)
        headers = email.message.Message()
        headers["Retry-After"] = later.strftime("%a, %d %b %Y %H:%M:%S GMT")
        value = http_retry.retry_after(headers)
        self.assertIsNotNone(value)
        self.assertTrue(15 <= value <= 21, value)

    def test_delay_uses_retry_after_and_caps(self):
        self.assertEqual(http_retry.delay(0, wait_after=9), 9.0)
        self.assertLessEqual(http_retry.delay(20, base=1, cap=30, random_fn=lambda: 0), 30)
        self.assertGreaterEqual(http_retry.delay(0, base=2, jitter=0, random_fn=lambda: 0), 2)

    def test_request_with_retry_retries_429_then_succeeds(self):
        class Response:
            headers = {}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b"ok"

        calls = []
        sleeps = []
        def opener(request, timeout=0):
            calls.append(1)
            if len(calls) == 1:
                headers = email.message.Message()
                headers["Retry-After"] = "3"
                raise urllib.error.HTTPError("http://x", 429, "slow down", headers, None)
            return Response()

        body, _headers = http_retry.request_with_retry(
            object(), opener=opener, attempts=2, sleep=lambda seconds: sleeps.append(seconds))
        self.assertEqual(body, b"ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [3.0])

    def test_request_with_retry_does_not_retry_401(self):
        calls = []
        def opener(request, timeout=0):
            calls.append(1)
            raise urllib.error.HTTPError("http://x", 401, "no", {}, None)

        with self.assertRaises(urllib.error.HTTPError):
            http_retry.request_with_retry(object(), opener=opener, attempts=3, sleep=lambda s: None)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
