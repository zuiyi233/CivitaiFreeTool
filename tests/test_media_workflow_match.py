# -*- coding: utf-8 -*-
"""产出关联工作流：节点覆盖评分、并列不确定、只读单条匹配。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_meta
import media_library
import webui
import workflow_match


def wf(path, nodes, models=None, title=""):
    return {"path": path, "title": title or os.path.basename(path),
            "node_types": list(nodes), "models": list(models or []),
            "source": "directory", "mtime": 100}


class MatchScoreTests(unittest.TestCase):
    def test_exact_match_scores_one(self):
        raw = workflow_match.match(["KSampler", "CLIPTextEncode", "VAEDecode"],
                                   ["foo.safetensors"],
                                   [wf("D:/wf/a.json", ["KSampler", "CLIPTextEncode", "VAEDecode"],
                                       ["D:/models/foo.safetensors"])])
        self.assertEqual(raw["reason"], "")
        self.assertEqual(len(raw["matches"]), 1)
        item = raw["matches"][0]
        self.assertEqual(item["score"], 1.0)
        self.assertEqual(item["shared"], ["CLIPTextEncode", "KSampler", "VAEDecode"])
        self.assertEqual(item["missing"], [])
        self.assertEqual(item["shared_models"], ["foo.safetensors"])
        self.assertFalse(item["uncertain"])
        self.assertEqual(raw["considered"], 1)
        self.assertFalse(raw["uncertain"])

    def test_partial_match_uses_workflow_node_denominator(self):
        media = ["KSampler", "CLIPTextEncode", "VAEDecode"]
        works = [wf("D:/wf/three.json", media),
                 wf("D:/wf/five.json", media + ["LoraLoader", "SaveImage"])]
        raw = workflow_match.match(media, [], works)
        scores = {m["title"]: m["score"] for m in raw["matches"]}
        self.assertEqual(scores["three.json"], 1.0)
        self.assertEqual(scores["five.json"], 0.6)
        self.assertEqual(raw["matches"][0]["title"], "three.json")
        self.assertEqual(raw["matches"][1]["media_coverage"], 1.0)

    def test_below_threshold_is_not_guessed(self):
        raw = workflow_match.match(["KSampler", "CLIPTextEncode"],
                                   [], [wf("D:/wf/a.json",
                                          ["KSampler", "CLIPTextEncode", "A", "B", "C"])])
        self.assertEqual(raw["reason"], "below_threshold")
        self.assertEqual(raw["matches"], [])
        self.assertEqual(raw["considered"], 1)

    def test_ties_are_all_listed_and_marked_uncertain(self):
        works = [wf("D:/wf/a.json", ["KSampler", "CLIPTextEncode"]),
                 wf("D:/wf/b.json", ["CLIPTextEncode", "KSampler"]),
                 wf("D:/wf/c.json", ["KSampler", "CLIPTextEncode"])]
        raw = workflow_match.match(["KSampler", "CLIPTextEncode"], [], works, limit=1)
        self.assertTrue(raw["uncertain"])
        self.assertEqual(raw["tied_total"], 3)
        self.assertEqual(len(raw["matches"]), 3)
        self.assertTrue(all(item["uncertain"] for item in raw["matches"]))
        self.assertEqual(raw["best_score"], 1.0)

    def test_model_overlap_breaks_display_order_without_hiding_ties(self):
        works = [wf("D:/wf/a.json", ["KSampler"], ["other.safetensors"]),
                 wf("D:/wf/b.json", ["KSampler"], ["D:/models/foo.safetensors"])]
        raw = workflow_match.match(["KSampler"], ["foo.safetensors"], works)
        self.assertEqual(raw["matches"][0]["title"], "b.json")
        self.assertTrue(raw["uncertain"])

    def test_empty_media_or_workflows_reports_reason(self):
        empty = workflow_match.match([], ["x"], [wf("D:/wf/a.json", ["KSampler"])])
        self.assertEqual(empty["reason"], "no_metadata")
        none = workflow_match.match(["KSampler"], [], [])
        self.assertEqual(none["reason"], "no_workflows")
        none = workflow_match.match(["KSampler"], [], [{"path": "D:/wf/x.json",
                                                       "node_types": []}])
        self.assertEqual(none["reason"], "no_workflows")

    def test_non_dict_rows_and_model_paths_are_normalized(self):
        works = ["junk", {"path": "D:/wf/a.json", "node_types": ["KSampler"],
                          "models": ["sub\\foo.safetensors"]}]
        raw = workflow_match.match(["KSampler"], ["D:/models/FOO.safetensors"], works)
        self.assertEqual(raw["considered"], 1)
        self.assertEqual(raw["matches"][0]["shared_models"], ["foo.safetensors"])

    def test_media_meta_records_node_types(self):
        out = media_meta.blank_result()
        extra = {}
        media_meta._apply_graph(out, {
            "1": {"class_type": "KSampler", "inputs": {}},
            "2": {"class_type": "CheckpointLoaderSimple", "inputs": {}},
            "3": {"class_type": "KSampler", "inputs": {}},
        }, None, [], extra)
        self.assertEqual(extra["node_types"], ["KSampler", "CheckpointLoaderSimple"])
        self.assertEqual(extra["graph_nodes"], 3)
        self.assertEqual(extra["graph"], "api")


class MediaWorkflowMatchApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media_path = os.path.join(self.tmp.name, "out.png")
        with open(self.media_path, "wb") as f:
            f.write(b"fixture")
        self.db = os.path.join(self.tmp.name, "media.db")
        with open(self.db, "wb") as f:
            f.write(b"fixture")
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {}
        self.row = {"id": 7, "path": self.media_path, "filename": "out.png",
                    "ext": ".png", "has_meta": True}
        self.extract = {"has_meta": True, "models": ["foo.safetensors"],
                        "extra": {"node_types": ["KSampler", "CLIPTextEncode"],
                                  "graph_nodes": 3},
                        "note": "", "meta_source": "png_text"}
        self.scan = {"items": [
            wf("D:/wf/a.json", ["KSampler", "CLIPTextEncode"],
               ["D:/models/foo.safetensors"]),
        ], "warnings": [], "truncated": False}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, item_id=7, limit=5):
        lib = type("Lib", (), {"detail": lambda _self, _id: self.row})()
        self.api._media_lib = lambda: lib
        self.api._workflow_usage_scan = lambda refresh=False: self.scan
        with patch.object(media_library, "db_path", return_value=self.db), \
                patch.object(media_meta, "extract", return_value=self.extract):
            return json.loads(self.api.media_workflow_match(item_id, limit))

    def test_single_item_match_is_read_only(self):
        before = sorted(os.listdir(self.tmp.name))
        before_mtime = os.path.getmtime(self.media_path)
        raw = self.call()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["reason"], "")
        self.assertEqual(raw["media"]["id"], 7)
        self.assertEqual(raw["media"]["node_count"], 2)
        self.assertEqual(raw["media"]["models"], ["foo.safetensors"])
        self.assertEqual(raw["matches"][0]["title"], "a.json")
        self.assertEqual(raw["workflows_scanned"], 1)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), before)
        self.assertEqual(os.path.getmtime(self.media_path), before_mtime)

    def test_missing_file_and_missing_library_are_explicit(self):
        self.row = dict(self.row, path=os.path.join(self.tmp.name, "gone.png"))
        raw = self.call()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["reason"], "missing_file")
        with patch.object(media_library, "db_path",
                          return_value=os.path.join(self.tmp.name, "none.db")):
            raw = json.loads(self.api.media_workflow_match(7))
        self.assertFalse(raw["ok"])
        self.assertIn("尚未建立", raw["msg"])

    def test_unknown_item_returns_error(self):
        lib = type("Lib", (), {"detail": lambda _self, _id: None})()
        self.api._media_lib = lambda: lib
        with patch.object(media_library, "db_path", return_value=self.db):
            raw = json.loads(self.api.media_workflow_match(999))
        self.assertFalse(raw["ok"])
        self.assertIn("不存在", raw["msg"])

    def test_scan_warnings_are_surfaced(self):
        self.scan = dict(self.scan, warnings=["工作流目录不存在"], truncated=True)
        raw = self.call()
        self.assertIn("工作流目录不存在", " ".join(raw["warnings"]))
        self.assertIn("扫描已达上限", " ".join(raw["warnings"]))


if __name__ == "__main__":
    unittest.main()
