# -*- coding: utf-8 -*-
"""工作流静态体检：两种格式、结构问题、绝对路径、空提示词、孤立节点与只读 API。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui
import workflow_lint


def api_graph():
    return {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": "base.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "3": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["2", 0], "seed": 42}},
        "4": {"class_type": "SaveImage",
              "inputs": {"images": ["3", 0], "filename_prefix": "D:/temp/out"}},
    }


def ui_graph():
    return {
        "nodes": [
            {"id": 1, "type": "CheckpointLoaderSimple",
             "widgets_values": ["base.safetensors"]},
            {"id": 2, "type": "CLIPTextEncode", "widgets_values": [""]},
            {"id": 3, "type": "KSampler", "widgets_values": [42, "euler"]},
            {"id": 2, "type": "KSampler", "widgets_values": [7]},
            {"id": 5, "type": "Note", "widgets_values": ["D:/note"]},
        ],
        "links": [
            [1, 1, 0, 2, 0, "MODEL"],
            [2, 2, 0, 3, 0, "CONDITIONING"],
            [3, 3, 0, 99, 0, "LATENT"],
            [4, 1, -1, 3, 0, "MODEL"],
            [5, 5, 0, 3, 1, "NOTE"],
        ],
    }


class LintDataTests(unittest.TestCase):
    def codes(self, out, severity=None):
        return [issue["code"] for issue in out["issues"]
                if severity is None or issue["severity"] == severity]

    def test_api_graph_edges_empty_prompt_and_absolute_path(self):
        out = workflow_lint.lint_data(api_graph())
        self.assertTrue(out["ok"])
        self.assertEqual(out["node_count"], 4)
        self.assertEqual(out["edge_count"], 4)
        self.assertIn("empty_prompt", self.codes(out, "info"))
        self.assertIn("absolute_path", self.codes(out, "warning"))
        self.assertEqual(out["counts"]["error"], 0)
        self.assertFalse(any(issue["code"] == "dangling_link" for issue in out["issues"]))

    def test_api_dangling_and_invalid_slot(self):
        data = {
            "1": {"class_type": "KSampler",
                  "inputs": {"model": ["9", -1], "positive": ["2", 0]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "hello"}},
            "3": {"class_type": "SomeNode", "inputs": {"items": ["a", "b"]}},
        }
        out = workflow_lint.lint_data(data)
        self.assertIn("dangling_link", self.codes(out, "error"))
        self.assertIn("invalid_link_slot", self.codes(out, "warning"))
        # 字符串列表不是节点引用，不能报成悬空
        self.assertEqual(sum(1 for issue in out["issues"] if issue["code"] == "dangling_link"), 1)

    def test_ui_graph_duplicate_dangling_slot_note_and_prompt(self):
        out = workflow_lint.lint_data(ui_graph())
        self.assertTrue(out["ok"])
        self.assertIn("duplicate_node_id", self.codes(out, "error"))
        self.assertIn("dangling_link", self.codes(out, "error"))
        self.assertIn("invalid_link_slot", self.codes(out, "warning"))
        self.assertIn("note_linked", self.codes(out, "info"))
        self.assertIn("empty_prompt", self.codes(out, "info"))

    def test_ui_absolute_path_and_isolated(self):
        out = workflow_lint.lint_data({
            "nodes": [{"id": 1, "type": "X", "widgets_values": ["C:\\foo\\bar"]}],
            "links": [],
        })
        self.assertIn("absolute_path", self.codes(out, "warning"))
        self.assertIn("isolated_node", self.codes(out, "info"))

    def test_empty_and_malformed(self):
        self.assertFalse(workflow_lint.lint_data(None)["ok"])
        self.assertFalse(workflow_lint.lint_data({"nodes": []})["ok"])

    def test_issue_cap(self):
        nodes = [{"id": index, "type": "X", "widgets_values": []} for index in range(150)]
        out = workflow_lint.lint_data({"nodes": nodes, "links": []})
        self.assertEqual(len(out["issues"]), workflow_lint.MAX_ISSUES)
        self.assertTrue(out["truncated"])


class AnalyzeTests(unittest.TestCase):
    def write(self, base, name, data):
        path = base / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def clean_graph(self):
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "a"}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }

    def rows(self, base):
        clean = self.write(base, "clean.json", self.clean_graph())
        issue = self.write(base, "issue.json", {
            "nodes": [{"id": 1, "type": "X", "widgets_values": ["D:/x"]}], "links": []})
        bad = base / "bad.json"
        bad.write_text("not json", encoding="utf-8")
        return [
            {"path": str(clean), "title": "clean.json", "mtime": 1, "source": "directory"},
            {"path": str(issue), "title": "issue.json", "mtime": 2, "source": "directory"},
            {"path": str(bad), "title": "bad.json", "mtime": 3, "source": "directory"},
            {"path": str(base / "missing.json"), "title": "missing.json", "mtime": 4,
             "source": "directory"},
        ]

    def test_analyze_counts_errors_and_cache(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            rows = self.rows(base)
            out = workflow_lint.analyze(rows)
            self.assertTrue(out["ok"])
            self.assertEqual(out["totals"]["files"], 3)
            self.assertEqual(out["totals"]["clean"], 1)
            self.assertEqual(out["totals"]["with_issues"], 1)
            self.assertEqual(out["totals"]["parse_errors"], 2)
            self.assertEqual([item["title"] for item in out["files"]], ["issue.json"])
            self.assertTrue(out["cache"])
            with patch.object(workflow_lint, "lint_file",
                              side_effect=AssertionError("不应重读")):
                again = workflow_lint.analyze(rows, out["cache"])
            self.assertEqual(again["totals"], out["totals"])
            self.assertEqual(again["files"][0]["title"], "issue.json")

    def test_analyze_does_not_modify_files(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            path = self.write(base, "w.json", self.clean_graph())
            before = (path.read_bytes(), os.stat(str(path)).st_mtime_ns)
            workflow_lint.analyze([{"path": str(path), "title": "w.json"}])
            after = (path.read_bytes(), os.stat(str(path)).st_mtime_ns)
            self.assertEqual(before, after)


class ApiTests(unittest.TestCase):
    def test_api_reads_scan_and_caches(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            path = base / "w.json"
            path.write_text(json.dumps(ui_graph()), encoding="utf-8")
            api = webui.Api.__new__(webui.Api)
            api.cfg = {}
            scan = {"items": [{"path": str(path), "title": "w.json", "mtime": 1,
                               "source": "directory"}], "warnings": [], "truncated": False}
            with patch.object(webui.Api, "_workflow_usage_scan", return_value=scan):
                out = api.workflow_lint(False)
            self.assertTrue(out["ok"])
            self.assertEqual(out["totals"]["files"], 1)
            self.assertTrue(out["totals"]["error"])
            self.assertTrue(isinstance(api._wf_lint_cache, dict))
            self.assertTrue(api._wf_lint_cache)

    def test_api_failure_is_reported(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        with patch.object(webui.Api, "_workflow_usage_scan", side_effect=RuntimeError("boom")):
            out = api.workflow_lint(False)
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["msg"])


if __name__ == "__main__":
    unittest.main()
