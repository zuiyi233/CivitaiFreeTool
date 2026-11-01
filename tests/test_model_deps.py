# -*- coding: utf-8 -*-
"""model_deps 单测：纯标准库夹具，不联网、不读真实模型目录。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_deps


class ResourceIdTests(unittest.TestCase):
    def test_explicit_ids_win(self):
        self.assertEqual(model_deps.resource_ids({"modelId": 12, "modelVersionId": 34}), (12, 34))
        self.assertEqual(model_deps.resource_ids({"model_id": "12", "version_id": "34"}), (12, 34))

    def test_air_and_civitai_urls(self):
        self.assertEqual(
            model_deps.resource_ids({"air": "urn:air:sdxl:lora:civitai:56@78"}), (56, 78))
        self.assertEqual(
            model_deps.resource_ids({"url": "https://civitai.com/models/9?modelVersionId=10"}), (9, 10))
        self.assertEqual(
            model_deps.resource_ids({"url": "https://civitai.red/model-versions/11"}), (None, 11))

    def test_plain_numeric_name_is_not_an_id(self):
        self.assertEqual(model_deps.resource_ids({"name": "123"}), (None, None))
        self.assertEqual(model_deps.resource_ids({"name": "a.safetensors"}), (None, None))

    def test_short_and_numeric_model_fields_are_accepted(self):
        self.assertEqual(model_deps.resource_ids({"model": 12, "modelVersion": 34}), (12, 34))
        self.assertEqual(model_deps.resource_ids({"model": "12", "modelVersion": "34"}), (12, 34))
        self.assertEqual(model_deps.resource_ids({"model": {"id": 12}, "modelVersion": {"id": 34}}), (12, 34))

    def test_non_dict_is_safe(self):
        self.assertEqual(model_deps.resource_ids(None), (None, None))
        self.assertEqual(model_deps.resource_ids("x"), (None, None))


class MatchTests(unittest.TestCase):
    def rows(self):
        return [
            {"path": "D:/models/a.safetensors", "name": "a.safetensors",
             "type": "LORA", "base": "SDXL", "modelId": "1", "verId": "2",
             "info": {"files": [{"name": "a.safetensors",
                                 "hashes": {"SHA256": "AB" * 32}}]}},
            {"path": "D:/other/demo.2.safetensors", "name": "demo.2.safetensors",
             "type": "Checkpoint", "base": "SD 1.5", "modelId": "3", "verId": "4"},
            {"path": "D:/one/same.safetensors", "name": "same.safetensors"},
            {"path": "D:/two/same.safetensors", "name": "same.safetensors"},
        ]

    def test_exact_name_stem_and_sidecar_hash(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, "a.safetensors")
        self.assertTrue(hit["local"])
        self.assertEqual(hit["match"], "local")
        self.assertEqual(hit["path"], "D:/models/a.safetensors")
        self.assertEqual(hit["sha256"], "AB" * 8)
        self.assertEqual(hit["model_id"], "1")
        self.assertEqual(hit["version_id"], "2")
        dotted = model_deps.match_ref(index, "demo.2")
        self.assertTrue(dotted["local"])
        self.assertEqual(dotted["path"], "D:/other/demo.2.safetensors")

    def test_exact_id_can_match_a_renamed_local_file(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, {"name": "renamed.safetensors", "modelVersionId": 2})
        self.assertTrue(hit["local"])
        self.assertEqual(hit["path"], "D:/models/a.safetensors")
        self.assertEqual(hit["version_id"], 2)

    def test_missing_exact_id_is_not_a_candidate(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, {"name": "gone.safetensors", "modelVersionId": 999})
        self.assertFalse(hit["local"])
        self.assertEqual(hit["match"], "exact")
        self.assertEqual(hit["search_query"], "gone")

    def test_string_url_and_air_resolve_to_exact_ids(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, "https://civitai.com/models/9?modelVersionId=999")
        self.assertFalse(hit["local"])
        self.assertEqual(hit["match"], "exact")
        self.assertEqual((hit["model_id"], hit["version_id"]), (9, 999))
        air = model_deps.match_ref(index, "urn:air:sdxl:lora:civitai:8@999")
        self.assertEqual(air["match"], "exact")
        self.assertEqual((air["model_id"], air["version_id"]), (8, 999))

    def test_explicit_version_does_not_match_another_local_version(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, {"name": "other.safetensors", "modelId": 3,
                                           "modelVersionId": 999})
        self.assertFalse(hit["local"])
        self.assertFalse(hit["ambiguous"])
        self.assertEqual(hit["match"], "exact")

    def test_explicit_version_still_matches_a_same_named_local_file(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, {"name": "demo.2.safetensors", "modelId": 3,
                                           "modelVersionId": 999})
        self.assertTrue(hit["local"])
        self.assertEqual(hit["path"], "D:/other/demo.2.safetensors")

    def test_model_id_without_version_is_a_candidate(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, {"name": "gone.safetensors", "modelId": 999})
        self.assertFalse(hit["local"])
        self.assertEqual(hit["match"], "candidate")
        self.assertIn("版本", hit["hint"])

    def test_ambiguous_name_returns_every_path(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, "same.safetensors")
        self.assertFalse(hit["local"])
        self.assertTrue(hit["ambiguous"])
        self.assertEqual(hit["match"], "ambiguous")
        self.assertEqual(sorted(hit["paths"]), ["D:/one/same.safetensors", "D:/two/same.safetensors"])

    def test_filename_only_missing_is_candidate(self):
        index = model_deps.build_index(self.rows())
        hit = model_deps.match_ref(index, "unknown_model.safetensors")
        self.assertFalse(hit["local"])
        self.assertEqual(hit["match"], "candidate")
        self.assertEqual(hit["search_query"], "unknown model")


class HelperTests(unittest.TestCase):
    def test_search_query_strips_quantization_noise(self):
        self.assertEqual(model_deps.search_query("watercolor_style_fp16.safetensors"), "watercolor style")
        self.assertEqual(model_deps.search_query("my-lora-pruned.safetensors"), "my lora")

    def test_media_refs_collects_all_sources_without_duplicates(self):
        row = {
            "checkpoint": "ck.safetensors",
            "loras_json": json.dumps(["lora_a.safetensors", "ck.safetensors"]),
            "models_json": json.dumps(["lora_b.safetensors"]),
            "extra_json": json.dumps({"extra": {"generation": {"resources": [
                {"name": "vae.safetensors", "type": "VAE"},
                {"name": "lora_a.safetensors", "type": "LORA"},
            ]}}}),
        }
        self.assertEqual(model_deps.media_refs(row),
                         ["ck.safetensors", "lora_a.safetensors", "lora_b.safetensors", "vae.safetensors"])

    def test_media_refs_survives_broken_json(self):
        self.assertEqual(model_deps.media_refs({"loras_json": "{bad", "models_json": "[]"}), [])

    def test_walk_index_skips_images_and_dot_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.safetensors").write_bytes(b"x")
            (root / "x.images").mkdir()
            (root / "x.images" / "hidden.safetensors").write_bytes(b"x")
            (root / ".cache").mkdir()
            (root / ".cache" / "dot.safetensors").write_bytes(b"x")
            # 摊平形状：示例帧就躺在模型目录里，靠权重扩展名白名单排除（剪目录管不到它们）
            (root / "a_image_01.jpg").write_bytes(b"x")
            (root / "a_video_01.mp4").write_bytes(b"x")
            # 名字撞了帧格式的真权重必须照样进索引：剔掉它就是「盘上有、却说缺」，还会劝用户重下
            (root / "a_image_02.safetensors").write_bytes(b"x")
            index = model_deps.build_walk_index([d])
            names = sorted(e["name"] for e in index["entries"])
            self.assertEqual(names, ["a.safetensors", "a_image_02.safetensors"])
            hit = model_deps.match_ref(index, "a_image_01.jpg")
            self.assertFalse(hit["local"])                     # 帧不是模型，永远命中不了

    def test_example_frame_and_weight_lookalike(self):
        self.assertTrue(model_deps.is_example_frame("demo_image_01.jpg"))
        self.assertTrue(model_deps.is_example_frame("demo_video_01.mp4"))
        self.assertFalse(model_deps.is_example_frame("demo_image_01.safetensors"))  # 真权重
        self.assertFalse(model_deps.is_example_frame("image_01.jpg"))               # 裸名归不上属
        self.assertFalse(model_deps.is_example_frame("demo.jpg"))
        self.assertFalse(model_deps.is_model_ref("demo_image_01.jpg"))   # 帧不当依赖引用
        self.assertTrue(model_deps.is_model_ref("demo_image_01.safetensors"))
        self.assertTrue(model_deps.is_model_ref("demo.safetensors"))

    def test_media_refs_drops_flat_frames_keeps_weights(self):
        """库行的引用清单里混进示例帧（摊平后帧与媒体同目录，前端有可能把它当资源名传上来）：
        过滤掉，否则依赖面板会把它报成「缺失的模型」并给出一键重下。"""
        row = {
            "checkpoint": "ck.safetensors",
            "loras_json": json.dumps(["lora_a.safetensors", "lora_a_image_01.jpg"]),
            "models_json": json.dumps(["clip_video_01.mp4", "vae.safetensors"]),
        }
        self.assertEqual(model_deps.media_refs(row),
                         ["ck.safetensors", "lora_a.safetensors", "vae.safetensors"])

    def test_match_refs_keeps_input_order_and_length(self):
        got = model_deps.match_refs(model_deps.empty_index(), ["", "a.safetensors", "  "])
        self.assertEqual(len(got), 3)
        self.assertEqual(got[0]["ref"], "")
        self.assertEqual(got[1]["search_query"], "a")
        self.assertEqual(got[2]["ref"], "")

    def test_empty_index_is_safe(self):
        hit = model_deps.match_ref(model_deps.empty_index(), {"modelId": 1})
        self.assertFalse(hit["local"])
        self.assertEqual(hit["match"], "candidate")
        self.assertIn("版本", hit["hint"])


if __name__ == "__main__":
    unittest.main()
