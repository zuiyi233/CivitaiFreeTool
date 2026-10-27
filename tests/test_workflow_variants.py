# -*- coding: utf-8 -*-
"""工作流同结构变体：两种格式等价、注释忽略、分组/模型差异、缓存与只读 API。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui
import workflow_variants


def ui_workflow(ckpt="a.safetensors", seed=1, extra_note=False, swap=False):
    nodes = [
        {"id": 1, "type": "CheckpointLoaderSimple", "pos": [10, 10],
         "widgets_values": [ckpt]},
        {"id": 2, "type": "KSampler", "pos": [200, 10], "widgets_values": [seed, 20, 7]},
        {"id": 3, "type": "SaveImage", "pos": [400, 10], "widgets_values": ["out"]},
    ]
    links = [[1, 1, 0, 2, 0, "MODEL"], [2, 2, 0, 3, 0, "IMAGE"]]
    if swap:
        links = [[1, 1, 1, 3, 0, "IMAGE"], [2, 2, 0, 3, 1, "LATENT"]]
    if extra_note:
        nodes.append({"id": 4, "type": "Note", "pos": [0, 0], "widgets_values": ["备注"]})
        links.append([3, 4, 0, 3, 2, "NOTE"])
    return {"nodes": nodes, "links": links, "last_node_id": 4}


def api_workflow(ckpt="a.safetensors", seed=1):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "seed": seed}},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0]}},
    }


class StructureTests(unittest.TestCase):
    def test_ui_and_api_formats_have_same_signature(self):
        ui = workflow_variants.structure(ui_workflow())
        api = workflow_variants.structure(api_workflow())
        self.assertTrue(ui["ok"] and api["ok"])
        self.assertEqual(ui["signature"], api["signature"])
        self.assertEqual(ui["node_count"], 3)
        self.assertEqual(ui["edge_count"], 2)

    def test_widget_values_and_positions_ignored_but_edges_matter(self):
        a = workflow_variants.structure(ui_workflow(ckpt="a", seed=1))
        b = workflow_variants.structure(ui_workflow(ckpt="b", seed=99))
        self.assertEqual(a["signature"], b["signature"])
        c = workflow_variants.structure(ui_workflow(swap=True))
        self.assertNotEqual(a["signature"], c["signature"])

    def test_note_nodes_and_their_links_ignored(self):
        plain = workflow_variants.structure(ui_workflow(extra_note=False))
        note = workflow_variants.structure(ui_workflow(extra_note=True))
        self.assertEqual(plain["signature"], note["signature"])
        self.assertEqual(note["node_count"], 3)
        self.assertEqual(note["edge_count"], 2)

    def test_invalid_shapes(self):
        for data in ({}, [], {"nodes": []}, {"x": 1}):
            self.assertFalse(workflow_variants.structure(data)["ok"])


class AnalyzeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, data, mtime=None):
        path = self.base / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if mtime is not None:
            os.utime(str(path), (mtime, mtime))
        return str(path)

    def row(self, path, title, models=None, mtime=1):
        return {"path": path, "title": title, "source": "directory",
                "mtime": mtime, "models": models or []}

    def test_groups_same_structure_with_model_diff(self):
        one = self.write("one.json", ui_workflow(ckpt="a"))
        two = self.write("two.json", ui_workflow(ckpt="b"))
        other = self.write("other.json", api_workflow(ckpt="a"))
        different = self.write("different.json", ui_workflow(swap=True))
        rows = [self.row(one, "one", ["a.safetensors"]),
                self.row(two, "two", ["b.safetensors"]),
                self.row(other, "other", ["a.safetensors"]),
                self.row(different, "different", ["a.safetensors"])]
        result = workflow_variants.analyze(rows)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["groups"]), 1)
        group = result["groups"][0]
        self.assertEqual(group["count"], 3)
        self.assertFalse(group["same_models"])
        self.assertEqual(group["model_diff"], ["a.safetensors", "b.safetensors"])
        self.assertEqual(group["node_count"], 3)
        self.assertEqual(result["totals"]["scanned"], 4)

    def test_same_models_flag(self):
        one = self.write("one.json", ui_workflow())
        two = self.write("two.json", api_workflow())
        result = workflow_variants.analyze(
            [self.row(one, "one", ["a"]), self.row(two, "two", ["a"])])
        self.assertTrue(result["groups"][0]["same_models"])
        self.assertEqual(result["groups"][0]["model_diff"], [])

    def test_cache_reuse_and_mtime_invalidation(self):
        one = self.write("one.json", ui_workflow())
        two = self.write("two.json", ui_workflow())
        rows = [self.row(one, "one"), self.row(two, "two")]
        real = workflow_variants.signature_file
        with patch.object(workflow_variants, "signature_file", side_effect=real) as mocked:
            first = workflow_variants.analyze(rows)
            self.assertEqual(mocked.call_count, 2)
            second = workflow_variants.analyze(rows, first["cache"])
            self.assertEqual(mocked.call_count, 2)
            os.utime(one, (9999, 9999))
            rows[0]["mtime"] = 9999
            workflow_variants.analyze(rows, second["cache"])
            self.assertEqual(mocked.call_count, 3)

    def test_errors_and_caps(self):
        one = self.write("one.json", ui_workflow())
        bad = self.write("bad.json", {"hello": "world"})
        rows = [self.row(one, "one"), self.row(bad, "bad")]
        result = workflow_variants.analyze(rows)
        self.assertEqual(result["totals"]["errors"], 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertTrue(any("无法解析" in w or "未参与" in w for w in result["warnings"]))

        many = [self.write("a%02d.json" % i, ui_workflow()) for i in range(3)]
        rows = [self.row(path, "a%02d" % i) for i, path in enumerate(many)]
        with patch.object(workflow_variants, "MAX_FILES", 2):
            capped = workflow_variants.analyze(rows)
        self.assertTrue(capped["truncated"]["files"])
        self.assertEqual(capped["totals"]["scanned"], 2)

    def test_member_cap(self):
        paths = [self.write("m%02d.json" % i, ui_workflow()) for i in range(
            workflow_variants.MAX_MEMBERS + 2)]
        rows = [self.row(path, "m%02d" % i) for i, path in enumerate(paths)]
        result = workflow_variants.analyze(rows)
        group = result["groups"][0]
        self.assertEqual(group["count"], workflow_variants.MAX_MEMBERS + 2)
        self.assertEqual(len(group["members"]), workflow_variants.MAX_MEMBERS)
        self.assertTrue(group["truncated"])

    def test_read_only(self):
        one = self.write("one.json", ui_workflow())
        before = open(one, "rb").read()
        workflow_variants.analyze([self.row(one, "one")])
        self.assertEqual(before, open(one, "rb").read())


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.one = self.base / "one.json"
        self.two = self.base / "two.json"
        self.one.write_text(json.dumps(ui_workflow(ckpt="a")), encoding="utf-8")
        self.two.write_text(json.dumps(ui_workflow(ckpt="b")), encoding="utf-8")
        self.rows = [
            {"path": str(self.one), "title": "one", "source": "directory", "mtime": 1,
             "models": ["a.safetensors"]},
            {"path": str(self.two), "title": "two", "source": "directory", "mtime": 2,
             "models": ["b.safetensors"]},
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def api(self):
        api = webui.Api.__new__(webui.Api)
        patcher = patch.object(webui.Api, "_workflow_usage_scan",
                               return_value={"items": self.rows, "warnings": [],
                                             "truncated": False})
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_api_groups_and_cache(self):
        api = self.api()
        real = workflow_variants.signature_file
        with patch.object(workflow_variants, "signature_file", side_effect=real) as mocked:
            first = api.workflow_variants()
            self.assertTrue(first["ok"])
            self.assertEqual(first["groups"][0]["count"], 2)
            self.assertEqual(mocked.call_count, 2)
            second = api.workflow_variants()
            self.assertEqual(second["groups"][0]["count"], 2)
            self.assertEqual(mocked.call_count, 2)
            api.workflow_variants(True)
            self.assertEqual(mocked.call_count, 4)

    def test_api_unreadable_file_is_reported(self):
        self.rows.append({"path": str(self.base / "gone.json"), "title": "gone",
                          "source": "directory", "mtime": 3, "models": []})
        result = self.api().workflow_variants()
        self.assertTrue(result["ok"])
        self.assertEqual(result["totals"]["errors"], 1)


if __name__ == "__main__":
    unittest.main()
