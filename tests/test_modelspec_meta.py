"""modelspec 头注入的安全性：改字节可以，但必须留下能对上的身份。

起因（2026-10-29 契约 §5）：用户要「底模是 wan2.1 就写好相应处理」，其中一项是往
safetensors 头写 modelspec。麻烦在于头就是文件字节的一部分——写完本地 SHA256 就不再等于
C 站那一份，而这条哈希被下载校验、扩展端哈希级去重、更新回滚三处当身份用。
所以本文件锁的是四件事：只改该改的、改完仍然加载得动、双哈希登记、默认关。
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import modelspec_meta as ms

TENSORS = {
    "unet.blocks.0.weight": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]},
    "te.text_model.foo": {"dtype": "F32", "shape": [2], "data_offsets": [8, 16]},
}
PAYLOAD = bytes(range(16))


def make_model(path, meta=None, payload=PAYLOAD, tensors=None):
    """按 safetensors 线上格式造一个最小文件：u64 头长 + 头 JSON（补空格到 8 对齐）+ 数据段。"""
    header = dict(tensors or TENSORS)
    if meta is not None:
        header["__metadata__"] = meta
    blob = json.dumps(header, separators=(",", ":")).encode("utf-8")
    blob += b" " * ((-len(blob)) % 8)
    with open(path, "wb") as f:
        f.write(len(blob).to_bytes(8, "little"))   # 前缀是**头 JSON 的长度**，不含这 8 字节
        f.write(blob)
        f.write(payload)
    return path


class HeaderRoundTripTests(unittest.TestCase):
    def test_reads_what_the_writer_produced(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"), {"modelspec.title": "Old"})
            header, n, data_start = ms.read_header(p)
            self.assertIsNotNone(header)
            self.assertEqual(header["__metadata__"]["modelspec.title"], "Old")
            self.assertEqual(data_start, 8 + n)

    def test_rejects_truncated_header_and_garbage(self):
        """头读不出来就一律不动文件。截掉**数据段**不算头坏了（那是另一回事），所以这里截头区。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "cut.safetensors"))
            size = os.path.getsize(p)
            with open(p, "r+b") as f:
                f.truncate(size // 2)         # 头 JSON 被切掉一截
            self.assertEqual(ms.read_header(p), (None, 0, 0))
            self.assertFalse(ms.annotate(p, {"modelspec.title": "X"})["ok"])
            self.assertEqual(os.path.getsize(p), size // 2, "拒绝改写时不许动过文件")
            junk = os.path.join(d, "junk.safetensors")
            with open(junk, "wb") as f:
                f.write(b"\x00" * 64)         # 前缀说头有 0 字节 → 非法
            self.assertEqual(ms.read_header(junk), (None, 0, 0))
            self.assertEqual(ms.read_header(os.path.join(d, "missing.safetensors")), (None, 0, 0))


class AnnotateTests(unittest.TestCase):
    def test_rewrite_keeps_tensor_table_and_payload(self):
        """改头的底线：张量表原样、数据段一个字节都不能错位。

        data_offsets 是相对数据段起点的，所以头变长只是整段往后推——但**必须**保持
        数据段起点 8 字节对齐，且偏移量要按新的头长重新定位才能读到原字节。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"), {"modelspec.title": "Old"})
            res = ms.annotate(p, ms.build_spec({"baseModel": "Wan Video 14B i2v 480p",
                                                "name": "Demo", "trainedWords": ["p1x3lStyl3"]},
                                               author="AndroidXL"))
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["changed"], res)
            header, n, data_start = ms.read_header(p)
            for name in TENSORS:
                self.assertEqual(header[name], TENSORS[name], name)
            self.assertEqual((8 + n) % 8, 0, "数据段起点必须 8 字节对齐")
            with open(p, "rb") as f:
                f.seek(data_start)
                self.assertEqual(f.read(len(PAYLOAD)), PAYLOAD)
            meta = header["__metadata__"]
            self.assertEqual(meta["modelspec.architecture"], "lora-dit-wan")
            self.assertEqual(meta["modelspec.base_model"], "Wan Video 14B i2v 480p")
            self.assertEqual(meta["modelspec.trigger_words"], "p1x3lStyl3")
            self.assertEqual(meta["ss_base_model_version"], "Wan Video 14B i2v 480p")

    def test_records_both_hashes(self):
        """双哈希是这条功能的安全带：original 用来对 C 站档，local 是盘上这份。

        只记一个的话，要么校验把自己判成损坏，要么去重把同一份模型认成两个。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            before = ms.sha256_of(p)
            res = ms.annotate(p, {"modelspec.title": "New"})
            self.assertEqual(res["original_sha256"], before)
            self.assertNotEqual(res["local_sha256"], before)
            self.assertEqual(res["local_sha256"], ms.sha256_of(p))

    def test_idempotent_and_keeps_foreign_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"), {"ss_preprocessor": "keep-me"})
            spec = {"modelspec.title": "New"}
            first = ms.annotate(p, spec)
            self.assertTrue(first["changed"])
            again = ms.annotate(p, spec)
            self.assertTrue(again["ok"])
            self.assertFalse(again["changed"], "同样内容不该再重写一遍文件")
            header, _n, _ds = ms.read_header(p)
            self.assertEqual(header["__metadata__"]["ss_preprocessor"], "keep-me",
                             "合并不是替换：别人写的键必须留下")

    def test_second_rewrite_does_not_move_the_identity_anchor(self):
        """改第二次头时，登记的那枚原始哈希必须还是 C 站那份。

        按"当下文件"重算的话，第二次改写会把第一次的产物冒充成原始档，之后所有按哈希认身份的
        地方（下载校验、去重、更新回滚）都对不上 C 站。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            original = ms.sha256_of(p)
            first = ms.annotate(p, {"modelspec.title": "A"})
            self.assertEqual(first["original_sha256"], original)
            header, _n, _ds = ms.read_header(p)
            self.assertEqual(header["__metadata__"][ms.ORIGINAL_KEY], original,
                             "锚必须写进文件头，不能只留在我们生成的侧车里")
            second = ms.annotate(p, {"modelspec.title": "B"})
            self.assertTrue(second["changed"], "标题变了就是要改字节，这一关不许静默跳过")
            self.assertEqual(second["original_sha256"], original)
            header, _n, _ds = ms.read_header(p)
            self.assertEqual(header["__metadata__"][ms.ORIGINAL_KEY], original)
            self.assertEqual(header["__metadata__"]["modelspec.title"], "B")
            self.assertEqual(ms.sha256_of(p), ms.sha256_of(p))
            self.assertNotEqual(ms.sha256_of(p), original)

    def test_unchanged_header_reports_both_hashes_apart(self):
        """没改写 ≠ 两个哈希相同：盘上这份和 C 站那份本来就差着一次改写。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            original = ms.sha256_of(p)
            ms.annotate(p, {"modelspec.title": "A"})
            again = ms.annotate(p, {"modelspec.title": "A"})
            self.assertFalse(again["changed"])
            self.assertEqual(again["original_sha256"], original)
            self.assertNotEqual(again["local_sha256"], original)

    def test_annotation_of_reads_the_header_anchor(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            self.assertFalse(ms.annotation_of(p)["annotated"], "没写过的文件不能凭空报成已注入")
            original = ms.sha256_of(p)
            ms.annotate(p, {"modelspec.architecture": "lora-dit-wan",
                            "modelspec.base_model_family": "wan2.1"})
            got = ms.annotation_of(p)
            self.assertTrue(got["annotated"])
            self.assertEqual(got["original_sha256"], original)
            self.assertEqual(got["architecture"], "lora-dit-wan")
            self.assertEqual(got["base_model_family"], "wan2.1")
            self.assertEqual(ms.annotation_of(os.path.join(d, "nope.safetensors")),
                             {"annotated": False, "original_sha256": "", "architecture": "",
                              "base_model_family": "", "base_model": ""})

    def test_refuses_non_safetensors(self):
        """GGUF/pickle(.ckpt) 的头不是这段 JSON，按同样写法改会把文件直接弄坏。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.ckpt")
            make_model(p)
            res = ms.annotate(p, {"modelspec.title": "X"})
            self.assertFalse(res["ok"])
            self.assertIn("safetensors", res["reason"])

    def test_dry_run_touches_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            before = ms.sha256_of(p)
            res = ms.annotate(p, {"modelspec.title": "X"}, dry_run=True)
            self.assertTrue(res["ok"] and res["changed"])
            self.assertEqual(ms.sha256_of(p), before)

    def test_no_leftover_tmp_file_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_model(os.path.join(d, "m.safetensors"))
            open(p + ".modelspec.tmp", "wb").write(b"someone else")
            res = ms.annotate(p, {"modelspec.title": "X"})
            self.assertFalse(res["ok"])
            self.assertIn("临时文件", res["reason"])
            self.assertEqual(open(p + ".modelspec.tmp", "rb").read(), b"someone else",
                             "别人的 .tmp 不能被我们覆盖或删除")


class SpecBuildTests(unittest.TestCase):
    def test_unknown_base_model_writes_no_architecture(self):
        """认不出底座就不写 architecture：编一个错的值比不写更坏，下游会照它选加载器。"""
        spec = ms.build_spec({"baseModel": "某小众底座", "name": "N"})
        self.assertNotIn("modelspec.architecture", spec)
        self.assertEqual(spec["modelspec.title"], "N")
        self.assertTrue(spec["modelspec.base_model_family"], "家族键仍要给，否则没法分组")

    def test_known_families_cover_the_real_library(self):
        # 这几个写法是从本机库的 .civitai.info 里采出来的，不是想象出来的
        for raw, arch in (("Wan Video 14B i2v 480p", "lora-dit-wan"),
                          ("SDXL 1.0", "lora-diffusion-sdxl"),
                          ("Pony", "lora-diffusion-pony"),
                          ("Anima", "lora-diffusion-anima"),
                          ("MiniMax H3", "lora-dit-h3"),
                          ("Krea 2", "lora-dit-krea"),
                          ("Qwen 2.1", "lora-dit-qwen")):
            self.assertEqual(ms.build_spec({"baseModel": raw}).get("modelspec.architecture"),
                             arch, raw)


class DefaultOffTests(unittest.TestCase):
    def test_injection_is_off_by_default(self):
        self.assertIs(config.DEFAULTS["modelspec_inject"], False,
                      "开了会重写用户模型文件，默认必须是关")

    def test_stage_is_registered_but_gated(self):
        import webui
        self.assertIn("modelspec", webui._POST_STAGES)
        src = open(webui.__file__, encoding="utf-8").read()
        self.assertIn('self.cfg.get("modelspec_inject") is True', src,
                      "收尾阶段必须只认显式 true（脏值 true/1 一律当关）")


if __name__ == "__main__":
    unittest.main()
