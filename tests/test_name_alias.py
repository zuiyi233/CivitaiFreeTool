# -*- coding: utf-8 -*-
"""name_alias + model_deps 对照匹配单测：临时目录夹具，不联网、不读真实模型目录。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_deps
import name_alias


def make_model(folder, filename, payload=b"x"):
    path = os.path.join(folder, filename)
    with open(path, "wb") as f:
        f.write(payload)
    return path


def write_info(path, data):
    with open(os.path.splitext(path)[0] + ".civitai.info", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


class NormKeyTests(unittest.TestCase):
    def test_case_separators_and_extension(self):
        self.assertEqual(name_alias.norm_key("White_Dragon-Girl Chat.safetensors"),
                         name_alias.norm_key("white dragon girl chat"))

    def test_quantization_noise_is_not_identity(self):
        self.assertEqual(name_alias.norm_key("Krea2_moody_v20_fp8.safetensors"),
                         name_alias.norm_key("Krea2_moody_v20"))

    def test_path_and_url_are_reduced_to_basename(self):
        self.assertEqual(name_alias.norm_key("D:/models/lora/style.safetensors"),
                         name_alias.norm_key("style"))
        self.assertEqual(name_alias.norm_key("https://host/a/b/style.safetensors"),
                         name_alias.norm_key("style"))

    def test_cjk_names_are_preserved(self):
        self.assertEqual(name_alias.norm_key("Qwen2.1-白龙娘.safetensors"), "qwen2.1 白龙娘")


class SidecarTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.model = make_model(self.dir, "white_dragon_girl.safetensors")

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def test_record_rename_keeps_old_english_name(self):
        new = os.path.join(self.dir, "Qwen2.1-白龙娘.safetensors")
        os.rename(self.model, new)
        data = name_alias.record_rename(self.model, new)
        self.assertEqual(data["name_zh"], "Qwen2.1-白龙娘")
        self.assertEqual(data["source_name"], "white_dragon_girl")
        self.assertIn("white_dragon_girl.safetensors", data["aliases"])
        side = name_alias.read_sidecar(new)
        self.assertEqual(side["name_zh"], "Qwen2.1-白龙娘")

    def test_record_translation_does_not_touch_civitai_info(self):
        write_info(self.model, {"name": "White Dragon Girl", "modelId": 7})
        before = open(os.path.splitext(self.model)[0] + ".civitai.info", "rb").read()
        name_alias.record_translation(self.model, "White Dragon Girl", "白龙娘")
        after = open(os.path.splitext(self.model)[0] + ".civitai.info", "rb").read()
        self.assertEqual(before, after)
        self.assertEqual(name_alias.read_sidecar(self.model)["name_zh"], "白龙娘")

    def test_sidecar_read_cache_invalidates_after_write(self):
        path = os.path.join(self.dir, "风格.safetensors")
        make_model(self.dir, "风格.safetensors")
        self.assertEqual(name_alias.read_sidecar(path), {})
        name_alias.record_translation(path, "Style", "风格")
        self.assertEqual(name_alias.read_sidecar(path)["name_zh"], "风格")

    def test_sidecar_stats_maps_stems_without_per_file_stat(self):
        name_alias.record_translation(self.model, "White Dragon Girl", "白龍娘")
        stats = name_alias.sidecar_stats(self.dir)
        mtime, size = name_alias.sidecar_stat_in(stats, self.model)
        self.assertGreater(mtime, 0)
        self.assertGreater(size, 0)
        missing = os.path.join(self.dir, "missing.safetensors")
        self.assertEqual(name_alias.sidecar_stat_in(stats, missing), (0, 0))
        self.assertEqual(name_alias.sidecar_stats(os.path.join(self.dir, "nope")), {})

    def test_lookup_finds_every_name_form(self):
        new = os.path.join(self.dir, "Qwen2.1-白龙娘.safetensors")
        os.rename(self.model, new)
        name_alias.record_rename(self.model, new)
        write_info(new, {"name": "White Dragon Girl", "files": [
            {"name": "white_dragon_girl_v2.safetensors"}]})
        alias_map = name_alias.build_alias_map([{"path": new, "info": {
            "name": "White Dragon Girl", "files": [{"name": "white_dragon_girl_v2.safetensors"}]}}])
        for probe in ("Qwen2.1-白龙娘.safetensors", "white_dragon_girl.safetensors",
                      "White Dragon Girl", "white_dragon_girl_v2.safetensors"):
            hits = name_alias.lookup(alias_map, probe)
            self.assertEqual([entry["path"] for entry, _via in hits], [new], probe)


class ModelDepsAliasTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_english_reference_hits_renamed_chinese_file(self):
        old = make_model(self.dir, "white_dragon_girl.safetensors")
        new = os.path.join(self.dir, "Qwen2.1-白龙娘.safetensors")
        os.rename(old, new)
        name_alias.record_rename(old, new)
        index = model_deps.build_index([{"path": new, "info": {}}])
        hit = model_deps.match_ref(index, "white_dragon_girl.safetensors")
        self.assertTrue(hit["local"])
        self.assertEqual(hit["match"], "alias")
        self.assertEqual(hit["path"], new)
        self.assertEqual(hit["name_zh"], "Qwen2.1-白龙娘")
        self.assertEqual(hit["local_name"], "Qwen2.1-白龙娘.safetensors")

    def test_civitai_name_matches_original_download_name(self):
        path = make_model(self.dir, "moss015_蓝梦4K.safetensors")
        info = {"name": "Blue Dream Plus MOSS", "files": [
            {"name": "blue_dream_plus_v3.safetensors", "hashes": {"SHA256": "A" * 64}}]}
        write_info(path, info)
        index = model_deps.build_index([{"path": path, "info": info}])
        hit = model_deps.match_ref(index, "blue_dream_plus_v3.safetensors")
        self.assertTrue(hit["local"])
        self.assertEqual(hit["match"], "alias")
        self.assertEqual(hit["via"], "original")
        self.assertEqual(hit["sha256"], "A" * 16)

    def test_exact_filename_still_wins_over_alias(self):
        path = make_model(self.dir, "style.safetensors")
        other = make_model(self.dir, "other.safetensors")
        name_alias.record_translation(other, "style", "样式")
        index = model_deps.build_index([
            {"path": path, "info": {}}, {"path": other, "info": {}}])
        hit = model_deps.match_ref(index, "style.safetensors")
        self.assertEqual(hit["path"], path)
        self.assertNotEqual(hit["match"], "alias")

    def test_alias_hitting_two_files_is_ambiguous_not_missing(self):
        a = make_model(self.dir, "a.safetensors")
        b = make_model(self.dir, "b.safetensors")
        name_alias.record_translation(a, "Shared", "共享")
        name_alias.record_translation(b, "Shared", "共享")
        index = model_deps.build_index([{"path": a, "info": {}}, {"path": b, "info": {}}])
        hit = model_deps.match_ref(index, "Shared")
        self.assertTrue(hit["ambiguous"])
        self.assertEqual(hit["match"], "ambiguous")
        self.assertEqual(sorted(hit["paths"]), sorted([a, b]))

    def test_walk_index_still_matches_current_filenames(self):
        path = make_model(self.dir, "风格.safetensors")
        index = model_deps.build_walk_index([self.dir])
        hit = model_deps.match_ref(index, "风格.safetensors")
        self.assertTrue(hit["local"])
        self.assertEqual(hit["path"], path)


if __name__ == "__main__":
    unittest.main()
