# -*- coding: utf-8 -*-
"""参考图库数据层单测：sanitize / 三级目录 / ratio / parse_ref / sidecar / 幂等 /
items 筛选与分页 / 集合改名搬移 / 缩略图缓存 / config.reference_dir。

全部离线：库与文件都在临时目录，config.APP_DIR patch 掉（test_collections.py 同款隔离）。"""
import json
import os
import sys
import threading
import time
import unittest
import contextlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import reference_library as rl

# C 站 /api/v1/images item 的实测形状（withMeta=true）：外层是图片信息，meta 键才是生成参数
META = {
    "id": 123, "url": "https://civitai.com/images/2026-03-07/123.original.png", "postId": 77,
    "modelVersionIds": [456, 789], "baseModel": "Pony XL", "username": "alice",
    "nsfwLevel": 4, "width": 1920, "height": 1080, "hash": "SHA256:abc",
    "stats": {"thumbsUp": 3, "heartCount": 1}, "tags": ["tag1", "tag2"],
    "createdAt": "2026-01-02T03:04:05.000Z",
    "meta": {"prompt": "masterpiece, a cat in garden", "negativePrompt": "bad hands",
             "Model": "Pony Diffusion V6 XL",
             "resources": [{"type": "LORA", "model": "Detail Tweaker",
                            "modelVersion": {"hash": "deadbeef"}, "weight": 0.8},
                           {"type": "checkpoint", "model": "Pony", "weight": 1.0}],
             "seed": 12345, "steps": 30, "cfgScale": 7.0, "sampler": "DPM++ 2M"},
}


def make_png(path, w=64, h=48):
    from PIL import Image
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (w, h), (200, 30, 40)).save(path, "PNG")
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.app_dir = self.base / "app"
        self.app_dir.mkdir()
        self.root = self.base / "refs"
        patcher = patch.object(config, "APP_DIR", str(self.app_dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lib = rl.ReferenceLibrary(root=str(self.root))

    def register(self, image_id=123, meta=META, collection="风景", width=None, height=None):
        """按真实 save 流程的字段来源登记（extract_params + rel_path_for），文件真实落盘。"""
        p = rl.extract_params(meta)
        m = meta if isinstance(meta, dict) else {}
        width = (meta or {}).get("width", 1920) if width is None else width
        height = (meta or {}).get("height", 1080) if height is None else height
        base_family = rl.sanitize_name(m.get("baseModel"), rl.UNTAGGED_BASE) or rl.UNTAGGED_BASE
        dest = os.path.join(str(self.root), rl.rel_path_for(
            collection, base_family, time.localtime(time.time()), image_id,
            rl.short_title(p["prompt"]), ".png"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(b"fake-image")
        ens = self.lib.ensure_collection(collection)
        return self.lib.register({
            "image_id": image_id, "path": dest, "collection_id": ens["id"],
            "base_model": base_family, "checkpoint": p["checkpoint"], "loras": p["loras"],
            "prompt": p["prompt"], "negative": p["negative"], "width": width, "height": height,
            "seed": p["seed"], "steps": p["steps"], "cfg": p["cfg"], "sampler": p["sampler"],
            "username": m.get("username"), "post_id": m.get("postId"),
            "source_url": m.get("url"), "nsfw": m.get("nsfwLevel"),
            "created_at": m.get("createdAt"), "saved_at": rl.now_stamp(),
            "has_meta": 1 if meta else 0, "extra_json": "{}",
        }), dest

    def raw(self, image_id=1, collection="风景", base="Pony XL", nsfw=0, starred=0,
            width=1920, height=1080, prompt="", saved_at=None, created_at=None,
            username="alice"):
        """直填 payload：筛选/分页用例需要自由控制每一列。"""
        cid = self.lib.ensure_collection(collection)["id"]
        dest = os.path.join(str(self.root), "%d.png" % image_id)
        os.makedirs(str(self.root), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(b"x")
        out = self.lib.register({
            "image_id": image_id, "path": dest, "collection_id": cid, "base_model": base,
            "nsfw": nsfw, "starred": starred, "width": width, "height": height,
            "prompt": prompt, "saved_at": saved_at or rl.now_stamp(),
            "created_at": created_at, "has_meta": 1, "username": username,
        })
        if starred:
            self.lib.set_star(image_id, 1)
        return out


class SanitizeTests(unittest.TestCase):
    def test_illegal_chars_replaced(self):
        self.assertEqual(rl.sanitize_name('a\\b/c:d*e?f"g<h>i|j'), "a_b_c_d_e_f_g_h_i_j")

    def test_control_chars_and_strip(self):
        self.assertEqual(rl.sanitize_name("a\x01b"), "a_b")
        self.assertEqual(rl.sanitize_name("  name. "), "name")     # 结尾的点与空格
        self.assertEqual(rl.sanitize_name("名字"), "名字")

    def test_trailing_dots_spaces_and_length_cap(self):
        self.assertEqual(rl.sanitize_name("x" * 100), "x" * rl.NAME_MAX)
        # 截断正好停在点上：截完再剥一次，不能把点留给 Windows 裁
        self.assertEqual(rl.sanitize_name("a" * 79 + ".b"), "a" * 79)
        self.assertEqual(rl.sanitize_name("y" * 78 + ".. "), "y" * 78)

    def test_reserved_device_names(self):
        self.assertEqual(rl.sanitize_name("CON"), "_CON")
        self.assertEqual(rl.sanitize_name("com1"), "_com1")
        self.assertEqual(rl.sanitize_name("nul.txt"), "nul.txt")   # 带点的不按裸保留名处理

    def test_empty_falls_back(self):
        self.assertEqual(rl.sanitize_name("", "未分类"), "未分类")
        self.assertEqual(rl.sanitize_name("..", "image"), "image")  # 纯点段剥完为空
        self.assertEqual(rl.sanitize_name(None, "未分类"), "未分类")

    def test_short_title(self):
        self.assertEqual(rl.short_title(""), "image")
        self.assertEqual(rl.short_title(None), "image")
        # 英文在词边界截断（40 字符内的最后一个空格）
        self.assertEqual(rl.short_title("a beautiful sunset over the calm ocean waves painting"),
                         "a beautiful sunset over the calm ocean")
        self.assertEqual(len(rl.short_title("云" * 60)), 40)        # 中文无分隔符：硬截 40
        self.assertEqual(rl.short_title("a/b\\c:d"), "a_b_c_d")     # 标题同样过 sanitize
        self.assertEqual(rl.short_title("///"), "image")


class ParseRefTests(unittest.TestCase):
    def test_pure_digits(self):
        self.assertEqual(rl.parse_image_ref("123"), 123)
        self.assertEqual(rl.parse_image_ref(" 456 "), 456)
        self.assertIsNone(rl.parse_image_ref("0"))
        self.assertIsNone(rl.parse_image_ref("12a"))

    def test_image_page_urls(self):
        self.assertEqual(rl.parse_image_ref("https://civitai.com/images/789"), 789)
        self.assertEqual(rl.parse_image_ref("https://civitai.red/images/789?x=1"), 789)
        self.assertEqual(rl.parse_image_ref("http://civitai.com:8080/images/99"), 99)
        self.assertEqual(rl.parse_image_ref("civitai.com/images/5"), 5)   # 用户粘丢 scheme
        self.assertIsNone(rl.parse_image_ref("https://evil.com/images/789"))
        self.assertIsNone(rl.parse_image_ref("https://civitai.com/images/abc"))
        self.assertIsNone(rl.parse_image_ref("https://civitai.com/models/789"))

    def test_image_id_query_param_any_host(self):
        self.assertEqual(rl.parse_image_ref("https://foo.bar/page?imageId=42"), 42)
        self.assertEqual(rl.parse_image_ref("https://civitai.com/x?imageId=77"), 77)
        self.assertIsNone(rl.parse_image_ref("https://foo.bar/page?imageId=abc"))

    def test_garbage(self):
        self.assertIsNone(rl.parse_image_ref(""))
        self.assertIsNone(rl.parse_image_ref(None))
        self.assertIsNone(rl.parse_image_ref("not-a-ref"))


class RatioTests(unittest.TestCase):
    def test_exact_common_ratios(self):
        self.assertEqual(rl.ratio_of(1920, 1080), "16:9")
        self.assertEqual(rl.ratio_of(1080, 1920), "9:16")
        self.assertEqual(rl.ratio_of(1024, 1024), "1:1")
        self.assertEqual(rl.ratio_of(600, 900), "2:3")
        self.assertEqual(rl.ratio_of(900, 600), "3:2")
        self.assertEqual(rl.ratio_of(768, 1024), "3:4")
        self.assertEqual(rl.ratio_of(1024, 1280), "4:5")
        self.assertEqual(rl.ratio_of(1280, 1024), "5:4")

    def test_snap_within_tolerance(self):
        # 21:9 的 gcd 约分永远到不了精确 (21,9)（gcd(21,9)=3），只能靠 ≤3% 偏差贴近：
        self.assertEqual(rl.ratio_of(2560, 1080), "21:9")  # 64:27，差 1.6%
        self.assertEqual(rl.ratio_of(1344, 768), "16:9")   # 7:4 = 1.75，差 1.6%
        self.assertEqual(rl.ratio_of(832, 1216), "2:3")    # 13:19，差 2.6%

    def test_fallback_wxh(self):
        self.assertEqual(rl.ratio_of(1000, 1600), "1000x1600")  # 0.625 离全部常见比例都远
        self.assertEqual(rl.ratio_of(3, 7), "3x7")
        self.assertEqual(rl.ratio_of(512, 2176), "512x2176")    # 4:17，离全部常见比例都远

    def test_invalid(self):
        self.assertEqual(rl.ratio_of(0, 100), "")
        self.assertEqual(rl.ratio_of(None, 100), "")
        self.assertEqual(rl.ratio_of("abc", 100), "")
        self.assertEqual(rl.ratio_of(100, 0), "")


class RelPathTests(unittest.TestCase):
    def test_three_level_shape(self):
        saved = time.struct_time((2026, 11, 12, 8, 0, 0, 3, 316, 0))
        rel = rl.rel_path_for("风景", "Pony XL", saved, 123, "sunset", ".png")
        self.assertEqual(rel, os.path.join("风景", "Pony XL", "2026-11", "123_sunset.png"))

    def test_fallback_segments(self):
        saved = time.struct_time((2027, 1, 2, 8, 0, 0, 3, 2, 0))
        rel = rl.rel_path_for("", "", saved, 9, "", ".webp")
        self.assertEqual(rel, os.path.join("未分类", "未标注", "2027-01", "9_image.webp"))

    def test_collection_name_sanitized_in_path(self):
        saved = time.struct_time((2026, 11, 12, 8, 0, 0, 3, 316, 0))
        rel = rl.rel_path_for('a/b:c', "Pony XL", saved, 1, "x", ".jpg")
        self.assertEqual(rel.split(os.sep)[0], "a_b_c")


class SidecarTests(unittest.TestCase):
    def test_all_fields_present(self):
        sidecar = rl.build_sidecar(META, 123, META["url"], "风景", "2026-11-12 10:00:00")
        self.assertEqual(sidecar["version"], 1)
        self.assertEqual(sidecar["imageId"], 123)
        self.assertEqual(sidecar["url"], META["url"])
        self.assertEqual(sidecar["postId"], 77)
        self.assertEqual(sidecar["modelVersionIds"], [456, 789])
        self.assertEqual(sidecar["baseModel"], "Pony XL")
        self.assertEqual(sidecar["username"], "alice")
        self.assertEqual(sidecar["nsfwLevel"], 4)
        self.assertEqual(sidecar["width"], 1920)
        self.assertEqual(sidecar["height"], 1080)
        self.assertEqual(sidecar["hash"], "SHA256:abc")
        self.assertEqual(sidecar["stats"], {"thumbsUp": 3, "heartCount": 1})
        self.assertEqual(sidecar["tags"], ["tag1", "tag2"])
        self.assertEqual(sidecar["meta"], META)
        self.assertEqual(sidecar["collection"], "风景")
        self.assertEqual(sidecar["savedAt"], "2026-11-12 10:00:00")

    def test_missing_fields_are_null(self):
        sidecar = rl.build_sidecar({}, 5, "https://x/1.jpg", "未分类", "t")
        for key in ("postId", "modelVersionIds", "baseModel", "username", "nsfwLevel",
                    "width", "height", "hash", "stats", "tags", "meta"):
            self.assertIsNone(sidecar[key], key)
        self.assertEqual(sidecar["imageId"], 5)

    def test_write_is_utf8_two_space_indent(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "1_x.json")
            rl.write_sidecar(path, rl.build_sidecar(META, 123, "u", "风景", "t"))
            raw = open(path, "rb").read()
            self.assertIn("风景".encode("utf-8"), raw)          # ensure_ascii=False
            self.assertTrue(raw.startswith(b'{\n  "version": 1'))  # 2 空格缩进
            self.assertEqual(json.loads(raw.decode("utf-8"))["imageId"], 123)

    def test_update_sidecar_collection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "1_x.json")
            rl.write_sidecar(path, {"collection": "旧"})
            rl.update_sidecar_collection(path, "新")
            self.assertEqual(json.load(open(path, encoding="utf-8"))["collection"], "新")
            rl.update_sidecar_collection(os.path.join(d, "missing.json"), "新")  # 不抛


class ExtractParamsTests(unittest.TestCase):
    def test_recovers_contract_fields(self):
        p = rl.extract_params(META)
        self.assertEqual(p["checkpoint"], "Pony Diffusion V6 XL")
        self.assertEqual(p["loras"], [{"name": "Detail Tweaker", "hash": "deadbeef", "weight": 0.8}])
        self.assertEqual(p["prompt"], "masterpiece, a cat in garden")
        self.assertEqual(p["negative"], "bad hands")
        self.assertEqual(p["seed"], "12345")
        self.assertEqual(p["steps"], 30)
        self.assertEqual(p["cfg"], 7.0)
        self.assertEqual(p["sampler"], "DPM++ 2M")

    def test_missing_and_object_model(self):
        self.assertEqual(rl.extract_params({})["checkpoint"], "")
        p = rl.extract_params({"meta": {"Model": {"name": "XL"}}})
        self.assertEqual(p["checkpoint"], "XL")
        self.assertEqual(rl.extract_params({"meta": {"resources": "坏值"}})["loras"], [])

    def test_search_text(self):
        text = rl.build_search_text("A Cat", "BAD", "Pony", ["Detail"], "alice", "风景")
        self.assertEqual(text, "a cat bad pony detail alice 风景")


class RootAndConfigTests(Base):
    def test_reference_dir_key_defaults_and_normalize(self):
        self.assertEqual(config.DEFAULTS["reference_dir"], "")
        cfg = {"reference_dir": "  D:/refs  "}
        config.normalize_ui_preferences(cfg)
        self.assertEqual(cfg["reference_dir"], "D:/refs")
        cfg = {"reference_dir": 123}
        config.normalize_ui_preferences(cfg)
        self.assertEqual(cfg["reference_dir"], "123")

    def test_root_fallback_to_app_dir(self):
        self.assertEqual(rl.reference_root({"reference_dir": "D:/x"}), "D:/x")
        self.assertEqual(rl.reference_root({}), os.path.join(str(self.app_dir), "references"))

    def test_whitelist_includes_reference_dir(self):
        import browser_bridge
        self.assertIn("reference_dir", browser_bridge.AUTOMATION_CONFIG_KEYS)


class RegisterTests(Base):
    def test_register_derives_ratio_loras_search_text(self):
        out, dest = self.register()
        self.assertTrue(out["ok"])
        self.assertFalse(out.get("already"))
        row = self.lib.get(123)
        self.assertEqual(row["ratio"], "16:9")
        self.assertEqual(json.loads(row["loras_json"]),
                         [{"name": "Detail Tweaker", "hash": "deadbeef", "weight": 0.8}])
        self.assertIn("masterpiece", row["search_text"])
        self.assertIn("alice", row["search_text"])
        self.assertIn("风景", row["search_text"])
        self.assertEqual(row["checkpoint"], "Pony Diffusion V6 XL")
        self.assertEqual(row["seed"], "12345")
        self.assertEqual(row["nsfw"], 4)
        self.assertEqual(row["filename"], os.path.basename(dest))
        self.assertEqual(row["collection_name"], "风景")

    def test_idempotent_already_true(self):
        first, dest = self.register()
        self.assertFalse(first.get("already"))
        second = self.lib.register({"image_id": 123, "path": dest, "has_meta": 1})
        self.assertTrue(second["ok"])
        self.assertTrue(second["already"])
        self.assertEqual(second["path"], dest)     # 不覆盖原登记

    def test_no_meta_row(self):
        out, _dest = self.register(image_id=9, meta=None, width=832, height=1216)
        self.assertTrue(out["ok"])
        row = self.lib.get(9)
        self.assertEqual(row["has_meta"], 0)
        self.assertEqual(row["prompt"], "")
        self.assertEqual(row["checkpoint"], "")                 # 缺 meta 存空串，不编造
        self.assertIsNone(row["seed"])
        self.assertEqual(row["loras_json"], "[]")
        self.assertEqual(row["ratio"], "2:3")      # 宽高仍来自请求体时是可用的

    def test_items_row_shape_and_prompt_truncation(self):
        self.raw(image_id=1, prompt="字" * 300)
        page = self.lib.items()
        row = page["items"][0]
        for key in ("image_id", "filename", "collection", "base_model", "ratio", "width",
                    "height", "starred", "has_meta", "prompt", "saved_at"):
            self.assertIn(key, row)
        self.assertEqual(len(row["prompt"]), rl.PROMPT_SNIPPET_MAX)


class ItemsFilterTests(Base):
    def setUp(self):
        super().setUp()
        # saved_at / created_at 全部显式给值，排序断言不依赖「现在」是几点
        self.raw(image_id=1, collection="风景", base="Pony XL", nsfw=0, prompt="a cat in garden",
                 saved_at="2026-03-01 00:00:00", created_at="2026-10-01T00:00:00")
        self.raw(image_id=2, collection="风景", base="Pony XL", nsfw=4,
                 saved_at="2026-02-01 00:00:00")
        self.raw(image_id=3, collection="人物", base="SDXL", nsfw=1, starred=1,
                 prompt="robot girl", saved_at="2026-01-03 00:00:00")
        self.raw(image_id=4, collection="人物", base="SDXL", nsfw=8,
                 saved_at="2026-01-01 00:00:00", created_at="2025-12-31T00:00:00")
        self.raw(image_id=5, collection="未分类", base="Pony XL", nsfw=0,
                 saved_at="2026-06-01 00:00:00")

    def test_total_and_collection_filter(self):
        self.assertEqual(self.lib.items()["total"], 5)
        cid = self.lib.ensure_collection("风景")["id"]
        self.assertEqual(self.lib.items(collection=str(cid))["total"], 2)
        self.assertEqual(self.lib.items(collection="all")["total"], 5)
        self.assertFalse(self.lib.items(collection="abc")["ok"])

    def test_q_terms_are_and_contains(self):
        self.assertEqual(self.lib.items(q="cat")["total"], 1)
        self.assertEqual(self.lib.items(q="girl robot")["total"], 1)   # 两词 AND 命中同一行
        self.assertEqual(self.lib.items(q="alice")["total"], 5)        # username 进了索引
        self.assertEqual(self.lib.items(q="风景")["total"], 2)          # 集合名也进索引
        # base_model 不在 search_text 契约里（prompt+负面+底模checkpoint+LoRA名+作者+集合名），
        # 筛底模家族走 base= 参数
        self.assertEqual(self.lib.items(q="sdxl")["total"], 0)
        self.assertEqual(self.lib.items(base="SDXL")["total"], 2)

    def test_base_ratio_starred_nsfw_filters(self):
        self.assertEqual(self.lib.items(base="SDXL")["total"], 2)
        self.assertEqual(self.lib.items(ratio="16:9")["total"], 5)
        self.assertEqual(self.lib.items(starred="1")["total"], 1)
        self.assertEqual(self.lib.items(starred="0")["total"], 5)     # "0"＝不过滤（页面默认视图），非「只看非星标」
        self.assertEqual(self.lib.items(starred="")["total"], 5)      # 缺省与 "0" 同义
        self.assertEqual(self.lib.items(nsfw="hide")["total"], 3)      # nsfw 4/8 被挡
        self.assertEqual(self.lib.items(nsfw="show")["total"], 5)

    def test_sort_saved_and_created(self):
        self.assertEqual([r["image_id"] for r in self.lib.items(sort="saved")["items"][:2]],
                         [5, 1])                                       # saved_at 降序
        self.assertEqual([r["image_id"] for r in self.lib.items(sort="created")["items"][:2]],
                         [1, 4])       # created_at 非空在前降序，NULL 行垫底
        self.assertEqual(self.lib.items(sort="")["total"], 5)          # 未知排序回落 saved

    def test_paging(self):
        page2 = self.lib.items(page=2, page_size=2)
        self.assertEqual(page2["total"], 5)
        self.assertEqual(page2["page"], 2)
        self.assertEqual(page2["page_size"], 2)
        self.assertEqual(len(page2["items"]), 2)
        self.assertEqual(self.lib.items(page=9, page_size=2)["items"], [])
        self.assertEqual(self.lib.items(page=0, page_size=0)["page_size"], rl.PAGE_SIZE_DEFAULT)
        self.assertEqual(self.lib.items(page_size=9999)["page_size"], rl.PAGE_SIZE_MAX)


class CollectionTests(Base):
    def test_create_unique_and_delete_empty_only(self):
        out = self.lib.collection_create("夜景")
        self.assertTrue(out["ok"])
        self.assertEqual(self.lib.collection_create("夜景")["msg"], "同名集合已存在")
        self.assertFalse(self.lib.collection_create("///")["ok"])
        self.assertEqual(self.lib.collection_delete(out["id"])["ok"], True)
        self.assertEqual(self.lib.collection_delete(out["id"])["msg"], "集合不存在")
        cid = self.lib.ensure_collection("占位")["id"]
        self.raw(image_id=7, collection="占位")
        self.assertIn("先清空", self.lib.collection_delete(cid)["msg"])

    def test_rename_moves_files_and_syncs_index(self):
        out, dest = self.register(collection="风景")
        cid = self.lib.ensure_collection("风景")["id"]
        sidecar = dest + ".json"
        rl.write_sidecar(sidecar, {"collection": "风景"})
        renamed = self.lib.collection_rename(cid, "城市")
        self.assertTrue(renamed["ok"])
        self.assertEqual(renamed["moved"], 1)
        self.assertEqual(renamed["id"], cid)
        new_dest = os.path.join(str(self.root), "城市", "Pony XL",
                                os.path.split(os.path.dirname(dest))[1],
                                os.path.basename(dest))
        self.assertTrue(os.path.isfile(new_dest))
        self.assertFalse(os.path.exists(dest))                        # 原位已搬空
        row = self.lib.get(123)
        self.assertEqual(row["path"], new_dest)                       # 索引 path 同步
        self.assertEqual(row["collection_name"], "城市")
        self.assertEqual(json.load(open(new_dest + ".json", encoding="utf-8"))["collection"], "城市")
        self.assertEqual([c["name"] for c in self.lib.collections()], ["城市"])
        # 目录清干净：旧集合整棵空树被向上回收
        self.assertFalse(os.path.exists(os.path.join(str(self.root), "风景")))

    def test_rename_rejects_duplicate_and_missing(self):
        self.lib.ensure_collection("A")
        cid = self.lib.ensure_collection("B")["id"]
        self.assertIn("同名", self.lib.collection_rename(cid, "A")["msg"])
        self.assertIn("不存在", self.lib.collection_rename(999, "C")["msg"])
        self.assertEqual(self.lib.collection_rename(cid, "B")["unchanged"], True)

    def test_move_to_collection_moves_file_and_sidecar(self):
        _out, dest = self.register(collection="风景")
        target = self.lib.ensure_collection("人物")["id"]
        rl.write_sidecar(dest + ".json", {"collection": "风景"})
        moved = self.lib.move_to_collection(123, target)
        self.assertTrue(moved["ok"])
        self.assertTrue(moved["moved"])
        self.assertTrue(os.path.isfile(moved["path"]))
        self.assertFalse(os.path.exists(dest))
        row = self.lib.get(123)
        self.assertEqual(row["collection_id"], target)
        self.assertEqual(row["collection_name"], "人物")
        self.assertEqual(json.load(open(moved["path"] + ".json", encoding="utf-8"))["collection"], "人物")
        same = self.lib.move_to_collection(123, target)
        self.assertTrue(same["ok"])
        self.assertFalse(same["moved"])
        self.assertIn("不存在", self.lib.move_to_collection(999, target)["msg"])

    def test_star_and_delete(self):
        _out, dest = self.register()
        self.assertEqual(self.lib.set_star(123, 1)["starred"], 1)
        self.assertEqual(self.lib.get(123)["starred"], 1)
        self.assertEqual(self.lib.set_star(123, "")["starred"], 0)
        self.assertEqual(self.lib.delete(123)["ok"], True)
        self.assertIsNone(self.lib.get(123))
        self.assertFalse(os.path.exists(dest))
        self.assertFalse(os.path.exists(dest + ".json"))
        self.assertEqual(self.lib.delete(123).get("gone"), True)

    def test_db_and_meta_table(self):
        import sqlite3
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], rl.SCHEMA_VERSION)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertLessEqual({"items", "collections", "meta"}, tables)
            self.assertEqual(dict(conn.execute(
                "SELECT key, value FROM meta").fetchall())["schema_version"], "1")


class ItemsRowFieldsTests(Base):
    """v1.1：items 行新增可选字段——有值才出现，无 meta 行不带这些键。"""

    def test_new_fields_on_meta_row(self):
        _out, dest = self.register()                       # META 带完整生成参数
        row = self.lib.items()["items"][0]
        self.assertEqual(row["negative"], "bad hands")
        self.assertEqual(row["sampler"], "DPM++ 2M")
        self.assertEqual(row["steps"], 30)
        self.assertEqual(row["cfg"], 7.0)
        self.assertEqual(row["seed"], "12345")
        self.assertEqual(row["loras"],
                         [{"name": "Detail Tweaker", "hash": "deadbeef", "weight": 0.8}])
        self.assertEqual(row["username"], "alice")
        self.assertEqual(row["path"], dest)

    def test_optional_keys_absent_when_no_value(self):
        self.raw(image_id=6, prompt="", username="")       # 直填行：参数列全空
        row = self.lib.items()["items"][0]
        for key in ("negative", "sampler", "steps", "cfg", "seed", "loras", "username"):
            self.assertNotIn(key, row)
        self.assertEqual(row["path"], os.path.join(str(self.root), "6.png"))  # path 恒有

    def test_loras_json_corruption_does_not_break_listing(self):
        self.raw(image_id=7)
        import sqlite3
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute("UPDATE items SET loras_json='{坏数据' WHERE image_id=7")
            conn.commit()
        page = self.lib.items()                            # 不抛、该行只是没有 loras 键
        self.assertTrue(page["ok"])
        self.assertNotIn("loras", [r for r in page["items"] if r["image_id"] == 7][0])


class FacetTests(Base):
    """v1.1：facets.base 只随 collection 收窄，其余参数不影响；缺失家族计进「未标注」。"""

    def setUp(self):
        super().setUp()
        self.raw(image_id=1, collection="甲", base="Pony XL")
        self.raw(image_id=2, collection="甲", base="Pony XL")
        self.raw(image_id=3, collection="甲", base="SDXL")
        self.raw(image_id=4, collection="乙", base="Pony XL")
        self.raw(image_id=5, collection="甲", base="")     # 缺失 → 未标注

    def test_all_collection_counts_every_family(self):
        facets = self.lib.items(collection="all")["facets"]
        self.assertEqual(facets, {"base": {"Pony XL": 3, "SDXL": 1, "未标注": 1}})

    def test_facets_follow_collection_filter(self):
        jia = str(self.lib.ensure_collection("甲")["id"])
        yi = str(self.lib.ensure_collection("乙")["id"])
        self.assertEqual(self.lib.items(collection=jia)["facets"],
                         {"base": {"Pony XL": 2, "SDXL": 1, "未标注": 1}})
        self.assertEqual(self.lib.items(collection=yi)["facets"],
                         {"base": {"Pony XL": 1}})

    def test_facets_ignore_q_ratio_starred_nsfw_sort_page(self):
        base = self.lib.items(collection="all")["facets"]
        for kw in ({"q": "zzz-no-hit"}, {"ratio": "1:1"}, {"starred": "1"},
                   {"nsfw": "hide"}, {"sort": "created"}, {"page": 9, "page_size": 1}):
            self.assertEqual(self.lib.items(collection="all", **kw)["facets"], base, kw)

    def test_facets_empty_library(self):
        page = self.lib.items(collection=str(self.lib.ensure_collection("空集")["id"]))
        self.assertEqual(page["facets"], {"base": {}})

    def test_concurrent_ensure_collection_same_name(self):
        """并发 save 进同一个新集合：INSERT 撞 UNIQUE 后重查，两线程拿到同一 id，不炸。"""
        barrier = threading.Barrier(4)
        results = []

        def hit():
            barrier.wait()
            results.append(self.lib.ensure_collection("撞名集"))

        threads = [threading.Thread(target=hit) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r["ok"] for r in results), results)
        self.assertEqual({r["id"] for r in results}, {results[0]["id"]})
        self.assertEqual([c for c in self.lib.collections()
                          if c["name"] == "撞名集"][0]["count"], 0)   # 只建了一个集合行


class ThumbCacheLimitTests(Base):
    """v1.1：.thumbs 300MB 上限按 mtime 清最旧；删除单图顺手清它的缓存。"""

    def _make_cache(self, name, size, age_s):
        d = os.path.join(str(self.root), rl.THUMB_DIR_NAME)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(b"x" * size)
        now = time.time()
        os.utime(p, (now - age_s, now - age_s))
        return p

    def test_prune_deletes_oldest_beyond_limit(self):
        a = self._make_cache("1_64.jpg", 10, 3000)
        b = self._make_cache("2_64.jpg", 10, 2000)
        c = self._make_cache("3_64.jpg", 10, 1000)
        with patch.object(rl, "THUMB_CACHE_MAX_BYTES", 25):
            self.lib._prune_thumb_cache()
        self.assertFalse(os.path.exists(a))                # 最旧的先走
        self.assertTrue(os.path.exists(b))
        self.assertTrue(os.path.exists(c))

    def test_prune_never_touches_kept_file(self):
        a = self._make_cache("1_64.jpg", 10, 3000)
        b = self._make_cache("2_64.jpg", 10, 1000)
        with patch.object(rl, "THUMB_CACHE_MAX_BYTES", 5):
            self.lib._prune_thumb_cache(keep={"2_64.jpg"})  # 刚写入的那张受保护
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.exists(b))

    def test_thumbnail_write_enforces_limit(self):
        stale = self._make_cache("8_64.jpg", 40, 9999)
        dest = make_png(os.path.join(str(self.root), "9.png"), 128, 96)
        self.lib.register({"image_id": 9, "path": dest, "has_meta": 0})
        with patch.object(rl, "THUMB_CACHE_MAX_BYTES", 32):
            data = self.lib.thumbnail(9, 64)
        self.assertIsNotNone(data)                          # 新缩略图正常返回
        self.assertFalse(os.path.exists(stale))             # 顺手清掉超限最旧缓存
        self.assertTrue(os.path.isfile(os.path.join(
            str(self.root), rl.THUMB_DIR_NAME, "9_64.jpg")))

    def test_delete_cleans_thumb_cache_of_that_image_only(self):
        dest = make_png(os.path.join(str(self.root), "7.png"), 128, 96)
        self.lib.register({"image_id": 7, "path": dest, "has_meta": 0})
        self.lib.thumbnail(7, 64)
        other = make_png(os.path.join(str(self.root), "8.png"), 128, 96)
        self.lib.register({"image_id": 8, "path": other, "has_meta": 0})
        self.lib.thumbnail(8, 64)
        similar = self._make_cache("77_64.jpg", 4, 500)     # 前缀不误伤：7_ ≠ 77_
        self.lib.delete(7)
        d = os.path.join(str(self.root), rl.THUMB_DIR_NAME)
        self.assertFalse(os.path.exists(os.path.join(d, "7_64.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(d, "8_64.jpg")))
        self.assertTrue(os.path.isfile(similar))
        self.lib.delete(8)
        self.assertFalse(os.path.exists(os.path.join(d, "8_64.jpg")))


class ThumbnailTests(Base):
    def test_creates_and_reuses_cache(self):
        dest = make_png(os.path.join(str(self.root), "1.png"), 256, 192)
        self.lib.register({"image_id": 1, "path": dest, "has_meta": 0})
        data = self.lib.thumbnail(1, 64)                              # w 钳在下限 64
        self.assertIsNotNone(data)
        from PIL import Image
        with Image.open(BytesIO(data)) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.size, (64, 48))                       # 等比缩略
        cache = os.path.join(str(self.root), rl.THUMB_DIR_NAME, "1_64.jpg")
        self.assertTrue(os.path.isfile(cache))
        again = self.lib.thumbnail(1, 64)
        self.assertEqual(again, data)                                 # 二次命中缓存

    def test_width_clamped_and_missing_source(self):
        dest = make_png(os.path.join(str(self.root), "2.png"), 20, 10)
        self.lib.register({"image_id": 2, "path": dest, "has_meta": 0})
        self.lib.thumbnail(2, 99999)                                  # 钳到 THUMB_SIZE_MAX
        self.assertTrue(os.path.isfile(os.path.join(
            str(self.root), rl.THUMB_DIR_NAME, "2_%d.jpg" % rl.THUMB_SIZE_MAX)))
        self.assertIsNone(self.lib.thumbnail(3))                      # 没这条记录
        self.lib.register({"image_id": 4, "path": os.path.join(str(self.root), "gone.png"),
                           "has_meta": 0})
        self.assertIsNone(self.lib.thumbnail(4))                      # 文件不在盘上


if __name__ == "__main__":
    unittest.main()
