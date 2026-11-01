# -*- coding: utf-8 -*-
"""内容索引与完整性体检：只读、增量、暂停、跳过在途下载、路径越界拒绝。"""
import hashlib
import json
import os
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui


def safe_header(tensors=None):
    return json.dumps(tensors or {"w": {"dtype": "F32", "shape": [2],
                                        "data_offsets": [0, 8]}}).encode("utf-8")


def write_safetensors(path, data=b"\x00" * 8, header=None, cut=0):
    raw = header if header is not None else safe_header()
    body = struct.pack("<Q", len(raw)) + raw + data
    if cut:
        body = body[:-cut]
    Path(path).write_bytes(body)
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_sidecar(model_path, sha="", model_id=7, version_id=99, name=None):
    info = {"modelId": model_id, "versionId": version_id,
            "files": [{"name": name or os.path.basename(model_path),
                       "hashes": {"SHA256": sha}}] if sha else []}
    base = os.path.splitext(str(model_path))[0]
    Path(base + ".civitai.info").write_text(json.dumps(info), encoding="utf-8")


def wait_done(api, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = api.hash_index_status()
        if not status.get("running"):
            return status
        time.sleep(0.02)
    raise AssertionError("hash index did not finish: %s" % api.hash_index_status())


def make_api(root, tasks=None):
    api = webui.Api.__new__(webui.Api)
    api.cfg = {"models_dirs": [str(root)]}
    api.dl = types.SimpleNamespace(tasks=list(tasks or []))
    api.model_rows = []
    return api


class IntegrityFileTests(unittest.TestCase):
    def test_safetensors_good_truncated_and_bad_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "good.safetensors")
            write_safetensors(good)
            self.assertEqual(model_integrity.safetensors_check(good)["status"], "ok")
            self.assertEqual(model_integrity.safetensors_check(good)["tensor_count"], 1)

            truncated = os.path.join(tmp, "cut.safetensors")
            write_safetensors(truncated, cut=4)
            check = model_integrity.safetensors_check(truncated)
            self.assertEqual(check["status"], "bad")
            self.assertTrue(any("截断" in x or "越界" in x for x in check["issues"]))

            bad = os.path.join(tmp, "bad.safetensors")
            Path(bad).write_bytes(b"\xff" * 8 + b"{}")
            self.assertEqual(model_integrity.safetensors_check(bad)["status"], "bad")

            empty = os.path.join(tmp, "empty.safetensors")
            Path(empty).write_bytes(b"")
            self.assertEqual(model_integrity.safetensors_check(empty)["status"], "bad")

    def test_pickle_normal_and_dangerous_opcode(self):
        with tempfile.TemporaryDirectory() as tmp:
            normal = os.path.join(tmp, "normal.ckpt")
            import pickle
            Path(normal).write_bytes(pickle.dumps({"a": 1}, protocol=4))
            scan = model_integrity.pickle_scan(normal)
            self.assertEqual(scan["status"], "ok")
            self.assertTrue(scan["complete"])
            self.assertEqual(scan["dangerous"], [])

            risky = os.path.join(tmp, "risky.pt")
            Path(risky).write_bytes(b"c__builtin__\neval\n.")
            scan = model_integrity.pickle_scan(risky)
            self.assertEqual(scan["status"], "warn")
            self.assertIn("GLOBAL", scan["dangerous"])

            prefix = os.path.join(tmp, "big.pth")
            Path(prefix).write_bytes(b"(" * (model_integrity.MAX_PICKLE_SCAN + 8))
            scan = model_integrity.pickle_scan(prefix)
            self.assertTrue(scan["partial"])
            self.assertEqual(scan["scanned_bytes"], model_integrity.MAX_PICKLE_SCAN)

    def test_index_write_is_atomic_and_stays_in_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            index_path = os.path.join(tmp, "model_hash_index.json")
            data = model_integrity.empty_index()
            data["roots"] = [model_integrity.norm_path(tmp)]
            data["entries"]["x"] = {"path": "C:/outside/a.safetensors", "size": 1,
                                    "mtime": 1, "sha256": "a" * 64, "at": 1}
            model_integrity.save_index(index_path, data)
            model_integrity.save_index(index_path, data)      # 覆盖一次，仍应可解析
            loaded, warnings = model_integrity.load_index(index_path)
            self.assertEqual(warnings, [])
            self.assertIn("x", loaded["entries"])
            left = [p for p in os.listdir(tmp) if p.startswith(".cft-hash-")]
            self.assertEqual(left, [])
            removed = model_integrity.prune_index(loaded, [tmp])
            self.assertEqual(removed, 1)
            self.assertEqual(loaded["entries"], {})


class HashIndexApiTests(unittest.TestCase):
    def test_incremental_refresh_and_no_model_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "models")
            os.makedirs(root)
            one = os.path.join(root, "one.safetensors")
            two = os.path.join(root, "two.safetensors")
            write_safetensors(one)
            write_safetensors(two, data=b"\x11" * 8)
            before = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns) for p in (one, two)}
            with patch.object(config, "APP_DIR", os.path.join(tmp, "app")):
                os.makedirs(config.APP_DIR)
                api = make_api(root)
                started = api.hash_index_start()
                self.assertTrue(started["ok"] and started["started"], started)
                status = wait_done(api)
                self.assertEqual(status["hashed"], 2)
                self.assertEqual(status["coverage"]["entries"], 2)
                self.assertFalse(status["running"])
                self.assertGreaterEqual(status["at"], 1)
                index_path = os.path.join(config.APP_DIR, "model_hash_index.json")
                self.assertTrue(os.path.isfile(index_path))

                again = api.hash_index_start()
                self.assertTrue(again["started"])
                status = wait_done(api)
                self.assertEqual(status["hashed"], 0)
                self.assertEqual(status["reused"], 2)

                with open(two, "ab") as f:
                    f.write(b"x")
                # refresh 之外的增量：size/mtime 变化后必须重算这一个
                third = api.hash_index_start()
                self.assertTrue(third["started"])
                status = wait_done(api)
                self.assertEqual(status["hashed"], 1)
                self.assertEqual(status["reused"], 1)

                forced = api.hash_index_start(refresh=True)
                self.assertTrue(forced["started"])
                status = wait_done(api)
                self.assertEqual(status["hashed"], 2)
                self.assertEqual(status["reused"], 0)
            after = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns) for p in (one, two)}
            self.assertEqual(before[one], after[one])
            self.assertNotEqual(before[two], after[two])      # 只有测试自己追加的那次变化
            self.assertTrue(after[two][0] > before[two][0])

    def test_pause_then_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "models")
            os.makedirs(root)
            files = []
            for i in range(2):
                p = os.path.join(root, "m%d.safetensors" % i)
                write_safetensors(p, data=bytes([i]) * 8)
                files.append(p)
            started_ev, release_ev = threading.Event(), threading.Event()

            def slow_sha(path, should_cancel=None):
                started_ev.set()
                release_ev.wait(5)
                if should_cancel and should_cancel():
                    return None, 0
                data = Path(path).read_bytes()
                return hashlib.sha256(data).hexdigest(), len(data)

            with patch.object(config, "APP_DIR", os.path.join(tmp, "app")):
                os.makedirs(config.APP_DIR)
                api = make_api(root)
                with patch("webui.model_integrity.file_sha256", slow_sha):
                    self.assertTrue(api.hash_index_start()["started"])
                    self.assertTrue(started_ev.wait(5))
                    paused = api.hash_index_pause()
                    self.assertTrue(paused["ok"], paused)
                    release_ev.set()
                    status = wait_done(api)
                self.assertTrue(status["paused"])
                self.assertEqual(status["running"], False)

                self.assertTrue(api.hash_index_start()["started"])
                status = wait_done(api)
                self.assertFalse(status["paused"])
                self.assertEqual(status["coverage"]["entries"], 2)

    def test_active_download_is_skipped_and_paths_outside_roots_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "models")
            os.makedirs(root)
            active = os.path.join(root, "active.safetensors")
            write_safetensors(active)
            outside = os.path.join(tmp, "outside.safetensors")
            write_safetensors(outside)
            task = types.SimpleNamespace(status="downloading", dest_dir=root,
                                         filename="active.safetensors",
                                         _partial_path=active + ".part")
            with patch.object(config, "APP_DIR", os.path.join(tmp, "app")):
                os.makedirs(config.APP_DIR)
                api = make_api(root, [task])
                status = wait_done(api) if api.hash_index_start()["started"] else None
                self.assertIsNotNone(status)
                self.assertEqual(status["hashed"], 0)
                self.assertEqual(status["skipped"], 1)

                rejected = api.hash_index_start([outside])
                self.assertFalse(rejected["ok"])
                self.assertTrue(rejected["rejected"])
                self.assertEqual(api.model_integrity_report([outside])["items"], [])


class IntegrityReportTests(unittest.TestCase):
    def test_report_verdicts_and_orphan_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "models")
            os.makedirs(root)
            good = os.path.join(root, "good.safetensors")
            sha = write_safetensors(good)
            write_sidecar(good, sha)
            unknown = os.path.join(root, "noindex.safetensors")
            write_sidecar(unknown, write_safetensors(unknown))
            bad = os.path.join(root, "bad.safetensors")
            write_safetensors(bad, cut=4)
            write_sidecar(bad, "b" * 64)
            empty = os.path.join(root, "empty.ckpt")
            Path(empty).write_bytes(b"")
            orphan = os.path.join(root, "old.safetensors.part")
            Path(orphan).write_bytes(b"stale")
            before = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns)
                      for p in (good, unknown, bad, empty, orphan)}
            with patch.object(config, "APP_DIR", os.path.join(tmp, "app")):
                os.makedirs(config.APP_DIR)
                api = make_api(root)
                self.assertTrue(api.hash_index_start([good])["started"])
                status = wait_done(api)
                self.assertEqual(status["hashed"], 1)

                report = api.model_integrity_report()
                by_name = {item["name"]: item for item in report["items"]}
                self.assertEqual(report["summary"]["total"], 4)
                self.assertEqual(by_name["good.safetensors"]["verdict"], "ok")
                self.assertEqual(by_name["good.safetensors"]["hash"]["status"], "match")
                self.assertEqual(by_name["noindex.safetensors"]["verdict"], "unknown")
                self.assertEqual(by_name["noindex.safetensors"]["hash"]["status"], "unknown")
                self.assertEqual(by_name["bad.safetensors"]["verdict"], "bad")
                self.assertEqual(by_name["bad.safetensors"]["header"]["status"], "bad")
                self.assertEqual(by_name["empty.ckpt"]["verdict"], "bad")
                self.assertEqual([p["path"] for p in report["orphan_parts"]], [orphan])
            after = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns)
                     for p in (good, unknown, bad, empty, orphan)}
            self.assertEqual(before, after)

    def test_no_ok_for_unindexed_file_and_legacy_prefix_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "models")
            os.makedirs(root)
            legacy = os.path.join(root, "legacy.ckpt")
            import pickle
            Path(legacy).write_bytes(pickle.dumps({"a": 1}, protocol=4))
            write_sidecar(legacy, hashlib.sha256(Path(legacy).read_bytes()).hexdigest())
            with patch.object(config, "APP_DIR", os.path.join(tmp, "app")):
                os.makedirs(config.APP_DIR)
                api = make_api(root)
                report = api.model_integrity_report([legacy])
                item = report["items"][0]
                self.assertNotEqual(item["verdict"], "ok")
                self.assertEqual(item["verdict"], "unknown")
                self.assertEqual(item["pickle"]["status"], "ok")
                self.assertFalse(item["pickle"]["partial"])
                # 无哈希、无头校验信息时也必须明确标 unknown；不能伪装成通过
                self.assertTrue(any(i["code"] == "hash_unverified" for i in item["issues"]))


class WeightWalkShapeTests(unittest.TestCase):
    """摊平形状下的目录遍历判据：历史 `.images` 照旧剪掉，窝里的帧不算权重、不算残片。"""

    def build(self, root):
        Path(root, "a.safetensors").write_bytes(b"x")
        Path(root, "a.images").mkdir()
        Path(root, "a.images", "hidden.safetensors").write_bytes(b"x")
        Path(root, "a.images", "old.safetensors.part").write_bytes(b"x")
        # 新形状：帧就在权重同目录，靠扩展名判定排除，剪目录管不到它们
        Path(root, "a_image_01.jpg").write_bytes(b"x")
        Path(root, "a_video_01.mp4").write_bytes(b"x")
        Path(root, "a.safetensors.part").write_bytes(b"x")
        # 名字撞了帧格式的真权重必须照样进索引：剔掉它 = 把盘上有的模型报成缺失
        Path(root, "a_image_02.safetensors").write_bytes(b"x")

    def test_collect_files_ignores_frames_and_legacy_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.build(tmp)
            files, rejected, truncated = model_integrity.collect_files([tmp], [tmp])
            names = sorted(os.path.basename(p) for p in files)
            self.assertEqual(names, ["a.safetensors", "a_image_02.safetensors"])
            self.assertEqual(rejected, [])
            self.assertFalse(truncated)

    def test_find_part_files_skips_legacy_images_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.build(tmp)
            parts = model_integrity.find_part_files([tmp])
            self.assertEqual([os.path.basename(p["path"]) for p in parts],
                             ["a.safetensors.part"])


class RmFileSafetyTests(unittest.TestCase):
    def test_part_recycle_does_not_touch_final_model_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = os.path.join(tmp, "model.safetensors.part")
            sidecar = os.path.join(tmp, "model.safetensors.civitai.info")
            Path(part).write_bytes(b"partial")
            Path(sidecar).write_text("{}", encoding="utf-8")
            with patch("posix_compat.IS_WINDOWS", True), \
                    patch("gui._recycle_to_trash", return_value=True) as recycler:
                res = webui.Api.__new__(webui.Api).rm_file(part)
            self.assertTrue(res["ok"], res)
            self.assertEqual(recycler.call_count, 1)
            self.assertEqual(recycler.call_args.args[0], [part])
            self.assertTrue(os.path.isfile(sidecar))

    def test_normal_model_still_recycles_matching_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = os.path.join(tmp, "model.safetensors")
            sidecar = os.path.join(tmp, "model.civitai.info")
            Path(model).write_bytes(b"model")
            Path(sidecar).write_text("{}", encoding="utf-8")
            with patch("posix_compat.IS_WINDOWS", True), \
                    patch("gui._recycle_to_trash", return_value=True) as recycler:
                res = webui.Api.__new__(webui.Api).rm_file(model)
            self.assertTrue(res["ok"], res)
            self.assertEqual(recycler.call_count, 2)
            self.assertEqual(recycler.call_args.args[0], [sidecar])


class ModelSpecHonorTests(unittest.TestCase):
    """注入过 modelspec 的头 = 我们改过字节，校验侧不许把它报成文件损坏（契约 §5）。"""

    def _annotated(self, tmp):
        import modelspec_meta
        p = os.path.join(tmp, "m.safetensors")
        claim = write_safetensors(p)
        write_sidecar(p, sha=claim)
        res = modelspec_meta.annotate(p, {"modelspec.title": "注入一次"})
        self.assertTrue(res["changed"], res)
        local = modelspec_meta.sha256_of(p)
        self.assertNotEqual(local, claim, "改过头必然换哈希，这条前提没了测试就失去意义")
        entries = {model_integrity.norm_path(p): {"size": os.path.getsize(p),
                                                 "mtime": int(os.stat(p).st_mtime_ns),
                                                 "sha256": local, "at": 1}}
        return p, claim, entries

    def _codes(self, out):
        return [i.get("code") for i in out["issues"]]

    def test_annotated_header_anchor_clears_the_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, _claim, entries = self._annotated(tmp)
            out = model_integrity.inspect_file(p, entries)
            self.assertEqual(out["hash"]["status"], "match_modelspec", out)
            self.assertEqual(out["verdict"], "ok", out)
            self.assertIn("sha256_modelspec_annotated", self._codes(out))
            self.assertNotIn("redownload", out["actions"])
            self.assertNotIn("recycle", out["actions"], "把自家改写判成损坏会诱导用户回收真文件")

    def test_forged_anchor_still_reports_mismatch(self):
        """锚必须和侧车声明对得上才算数：文件自己说的话不能单独当证据。"""
        import modelspec_meta
        with tempfile.TemporaryDirectory() as tmp:
            p, _claim, entries = self._annotated(tmp)
            header, _n, _ds = modelspec_meta.read_header(p)
            forged = dict(header["__metadata__"])
            forged["modelspec.original_sha256"] = "0" * 64
            write_safetensors(p, header=json.dumps({"__metadata__": forged}).encode("utf-8"))
            real = model_integrity.norm_path(p)
            entries[real]["size"] = os.path.getsize(p)          # 伪造后重算新鲜度，
            entries[real]["mtime"] = int(os.stat(p).st_mtime_ns)  # 别让测试栽在索引过期上
            out = model_integrity.inspect_file(p, entries)
            self.assertEqual(out["hash"]["status"], "mismatch", out)
            self.assertEqual(out["verdict"], "bad", out)

    def test_unannotated_mismatch_is_still_bad(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "m.safetensors")
            write_safetensors(p)
            write_sidecar(p, sha="f" * 64)
            out = model_integrity.inspect_file(p, {
                model_integrity.norm_path(p): {"size": os.path.getsize(p),
                                               "mtime": int(os.stat(p).st_mtime_ns),
                                               "sha256": "a" * 64, "at": 1}})
            self.assertEqual(out["hash"]["status"], "mismatch", out)
            self.assertEqual(out["verdict"], "bad", out)
            self.assertFalse(out["modelspec"]["annotated"])


if __name__ == "__main__":
    unittest.main()
