# -*- coding: utf-8 -*-
"""下载失败诊断：分类优先级、脱敏、排序/上限与只读 API。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import download_diagnosis
import webui


class ClassifyTests(unittest.TestCase):
    def test_known_categories(self):
        cases = {
            "网络中断（连接被掐断/超时）": "network",
            "connection reset by peer": "network",
            "HTTP 401: Unauthorized": "http_401",
            "HTTP 403: Forbidden": "http_403",
            "HTTP 404: Not Found": "http_404",
            "HTTP 410: Gone": "http_404",
            "HTTP 429: Too Many Requests": "http_429",
            "HTTP 503: Service Unavailable": "http_5xx",
            "HTTP 418: teapot": "http_other",
            "暂不可下载（C 站限制 / Early Access）": "restricted",
            "No space left on device": "disk",
            "文件已下载完但改名失败（目标被占用或只读）": "rename_failed",
            "完全看不懂的错误": "unknown",
        }
        for error, expected in cases.items():
            self.assertEqual(download_diagnosis.classify(error), expected, error)

    def test_priority_and_mismatch(self):
        self.assertEqual(download_diagnosis.classify("HTTP 403: 暂不可下载"), "restricted")
        self.assertEqual(download_diagnosis.classify("SHA256 校验失败（文件已保留）"), "sha_mismatch")
        self.assertEqual(download_diagnosis.classify("", "mismatch"), "sha_mismatch")
        self.assertEqual(download_diagnosis.classify("HTTP 500: SHA256 校验失败"), "sha_mismatch")
        self.assertEqual(download_diagnosis.classify("HTTP 500: No space left on device"), "disk")


class SanitizeTests(unittest.TestCase):
    def test_url_credentials_paths_and_tokens_are_removed(self):
        raw = ("下载失败 https://civitai.com/api/download/models/1?token=SECRET&type=Model "
               "https://user:pass@example.com/x?api_key=K "
               r"D:\Models\a.safetensors "
               "\\\\server\\share\\b.safetensors /home/user/secret.png "
               "token=abc Bearer XYZ")
        out = download_diagnosis.sanitize_error(raw)
        for secret in ("SECRET", "api_key=K", "user:pass", "D:\\Models", "\\\\server",
                       "/home/user", "Bearer XYZ", "token=abc"):
            self.assertNotIn(secret, out)
        self.assertIn("<本地路径>", out)
        self.assertIn("https://civitai.com/api/download/models/1", out)

    def test_truncation_and_empty(self):
        self.assertEqual(len(download_diagnosis.sanitize_error("x" * 900)), 300)
        self.assertEqual(download_diagnosis.sanitize_error(None), "")


class AnalyzeTests(unittest.TestCase):
    def rows(self):
        return [
            {"id": "old", "status": "error", "filename": "a.safetensors",
             "finished_at": 10, "error": "HTTP 403: Forbidden",
             "dest_dir": "D:/secret", "file_path": "D:/secret/a.safetensors",
             "model_url": "https://civitai.com/models/1?token=SECRET"},
            {"id": "new", "status": "error", "filename": "D:\\folder\\b.safetensors",
             "finished_at": 20, "error": "网络中断（连接被掐断）",
             "verification_status": "unverified", "total": 1024,
             "model_id": "7", "version_id": "9", "modelName": "模型 B"},
            {"id": "done", "status": "done", "error": ""},
            {"id": "cancel", "status": "canceled", "error": ""},
            "bad-row",
        ]

    def test_filters_sorts_and_does_not_leak_paths(self):
        out = download_diagnosis.analyze(self.rows(), limit=100)
        self.assertTrue(out["ok"])
        self.assertEqual(out["totals"]["failures"], 2)
        self.assertEqual(out["totals"]["ignored"], 3)
        self.assertEqual([item["id"] for item in out["failures"]], ["new", "old"])
        self.assertEqual(out["summary"]["network"], 1)
        self.assertEqual(out["summary"]["http_403"], 1)
        newest = out["failures"][0]
        self.assertEqual(newest["filename"], "b.safetensors")
        self.assertEqual(newest["model_id"], "7")
        self.assertEqual(newest["size"], 1024)
        self.assertTrue(newest["retryable"])
        old = out["failures"][1]
        self.assertEqual(old["retryable"], False)
        self.assertIn("不要反复重试", old["suggestion"])
        blob = json.dumps(out, ensure_ascii=False)
        for secret in ("SECRET", "D:/secret", "file_path", "dest_dir", "model_url"):
            self.assertNotIn(secret, blob)

    def test_limit_and_truncation(self):
        out = download_diagnosis.analyze(self.rows(), limit=1)
        self.assertEqual(len(out["failures"]), 1)
        self.assertEqual(out["failures"][0]["id"], "new")
        self.assertEqual(out["totals"]["failures"], 2)
        self.assertTrue(out["totals"]["truncated"])
        self.assertTrue(any("只返回最近" in warning for warning in out["warnings"]))

    def test_analyze_cap(self):
        rows = [{"id": str(index), "status": "error", "filename": "f%d" % index,
                 "finished_at": index, "error": "HTTP 500"} for index in range(505)]
        out = download_diagnosis.analyze(rows, limit=1000)
        self.assertEqual(out["totals"]["failures"], 505)
        self.assertEqual(out["totals"]["analyzed"], download_diagnosis.MAX_ANALYZE)
        self.assertEqual(len(out["failures"]), download_diagnosis.MAX_RETURN)
        self.assertTrue(out["truncated"])
        self.assertTrue(any("只分析最近" in warning for warning in out["warnings"]))

    def test_empty(self):
        out = download_diagnosis.analyze([])
        self.assertTrue(out["ok"])
        self.assertEqual(out["failures"], [])
        self.assertEqual(out["totals"]["failures"], 0)


class ApiTests(unittest.TestCase):
    class FakeDl:
        def __init__(self, rows):
            self.rows = rows

        def get_history(self):
            return self.rows

    def api(self, rows):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        api.dl = ApiTests.FakeDl(rows)
        return api

    def test_api_reads_history_without_network_or_writes(self):
        out = self.api(AnalyzeTests().rows()).dl_failure_report(100)
        self.assertTrue(out["ok"])
        self.assertEqual(out["totals"]["failures"], 2)

    def test_api_handles_missing_dl(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        out = api.dl_failure_report()
        self.assertTrue(out["ok"])
        self.assertEqual(out["totals"]["failures"], 0)


if __name__ == "__main__":
    unittest.main()
