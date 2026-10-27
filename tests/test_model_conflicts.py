# -*- coding: utf-8 -*-
"""模型同名冲突检测：三种分组、哈希判定、invalid 与只读 API。"""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_conflicts
import model_integrity
import webui

SHA_A = "a" * 64
SHA_B = "b" * 64


class AnalyzeTests(unittest.TestCase):
    def row(self, path, sha="", size=100, model_id="", version_id="", rel=None, root="", exists=True):
        return {"path": path, "name": os.path.basename(path), "size": size,
                "root": root, "rel": rel or os.path.basename(path), "exists": exists,
                "sha256": sha, "model_id": model_id, "version_id": version_id}

    def groups(self, rows, kind):
        return [g for g in model_conflicts.analyze(rows)["groups"] if g["kind"] == kind]

    def test_basename_same_hash_is_duplicate_and_different_hash_is_conflict(self):
        rows = [
            self.row("D:/a/same.safetensors", SHA_A, rel="a/same.safetensors", root="D:/a"),
            self.row("E:/b/same.safetensors", SHA_A, rel="b/same.safetensors", root="E:/b"),
            self.row("D:/c/other.safetensors", SHA_A, rel="c/other.safetensors", root="D:/c"),
            self.row("E:/d/other.safetensors", SHA_B, rel="d/other.safetensors", root="E:/d"),
            self.row("D:/e/unknown.safetensors", "", rel="e/unknown.safetensors", root="D:/e"),
            self.row("E:/f/unknown.safetensors", "", rel="f/unknown.safetensors", root="E:/f"),
        ]
        dup = [g for g in self.groups(rows, "basename") if g["label"] == "same.safetensors"][0]
        self.assertEqual(dup["severity"], "duplicate")
        self.assertEqual(dup["hash_state"], "same")
        self.assertEqual(dup["count"], 2)
        conflict = [g for g in self.groups(rows, "basename") if g["label"] == "other.safetensors"][0]
        self.assertEqual((conflict["severity"], conflict["hash_state"]), ("conflict", "different"))
        unknown = [g for g in self.groups(rows, "basename") if g["label"] == "unknown.safetensors"][0]
        self.assertEqual((unknown["severity"], unknown["hash_state"]), ("conflict", "unknown"))

    def test_relpath_across_roots_and_same_path_invalid(self):
        rows = [
            self.row("D:/models/loras/x.safetensors", SHA_A, rel="loras/x.safetensors", root="D:/models"),
            self.row("E:/models/loras/x.safetensors", SHA_A, rel="loras/x.safetensors", root="E:/models"),
            self.row("D:/dup/x.safetensors", SHA_A, size=100, rel="x.safetensors", root="D:/dup"),
            self.row("D:/dup/x.safetensors", SHA_A, size=100, rel="x.safetensors", root="D:/dup"),
        ]
        rel = [g for g in self.groups(rows, "relpath") if g["label"] == "loras/x.safetensors"][0]
        self.assertEqual(rel["severity"], "duplicate")
        self.assertEqual(rel["count"], 2)
        dup_path = [g for g in self.groups(rows, "relpath") if g["label"] == "x.safetensors"][0]
        self.assertEqual(dup_path["severity"], "invalid")
        self.assertEqual(dup_path["count"], 2)

    def test_model_version_group_lists_multiple_files(self):
        rows = [
            self.row("D:/a/v1.safetensors", SHA_A, model_id="100", version_id="200"),
            self.row("D:/b/v1-copy.safetensors", SHA_A, model_id="100", version_id="200"),
            self.row("D:/c/v2.safetensors", SHA_A, model_id="100", version_id="201"),
        ]
        groups = self.groups(rows, "model-version")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["label"], "model 100 / version 200")
        self.assertEqual(groups[0]["severity"], "duplicate")
        self.assertEqual(groups[0]["count"], 2)

    def test_single_file_and_missing_ids_produce_no_group(self):
        rows = [self.row("D:/a/only.safetensors", SHA_A),
                self.row("D:/a/x.safetensors", SHA_A, rel="x", model_id="1"),
                self.row("D:/a/y.safetensors", SHA_A, rel="y", version_id="2")]
        result = model_conflicts.analyze(rows)
        self.assertEqual(result["groups"], [])
        self.assertEqual(result["totals"]["groups"], 0)

    def test_paths_and_groups_are_capped_and_warnings_preserved(self):
        rows = [self.row("D:/r%d/same.safetensors" % i, SHA_A, rel="same.safetensors")
                for i in range(60)]
        result = model_conflicts.analyze(rows, ["索引文件读取失败"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["truncated"]["paths"])
        group = [g for g in result["groups"] if g["kind"] == "relpath"][0]
        self.assertEqual(len(group["paths"]), model_conflicts.MAX_PATHS)
        self.assertTrue(any("索引文件读取失败" in w for w in result["warnings"]))
        self.assertTrue(any("没有新鲜 SHA256" in w for w in
                            model_conflicts.analyze([self.row("D:/a/x", "")])["warnings"]))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app = base / "app"
        self.app.mkdir()
        self.root1 = base / "models1"
        self.root2 = base / "models2"
        for root in (self.root1, self.root2):
            (root / "loras").mkdir(parents=True)
        self.addCleanup(self._tmp.cleanup)

    def make(self, root, rel, content=b"x" * 32):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)

    def api(self, rows, hashes=None, stale=None):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": [str(self.root1), str(self.root2)], "models_dir": "",
                 "route_by_type": False}
        a.model_rows = rows
        data = model_integrity.empty_index()
        for path, sha in (hashes or {}).items():
            st = os.stat(path)
            data["entries"][model_integrity.norm_path(path)] = {
                "path": path, "size": int(st.st_size),
                "mtime": int(st.st_mtime_ns) - (1 if stale == path else 0),
                "sha256": sha, "at": 0,
            }
        model_integrity.save_index(str(self.app / "model_hash_index.json"), data)
        return a

    def test_api_uses_rows_and_fresh_index_without_writing(self):
        p1 = self.make(self.root1, "loras/same.safetensors", b"a" * 32)
        p2 = self.make(self.root2, "loras/same.safetensors", b"a" * 32)
        rows = [{"path": p1, "name": "same.safetensors"}, {"path": p2, "name": "same.safetensors"}]
        a = self.api(rows, {p1: SHA_A, p2: SHA_A})
        before = sorted(os.listdir(str(self.app)))
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.model_conflicts()
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["library_ready"])
        kinds = {g["kind"] for g in result["groups"]}
        self.assertEqual(kinds, {"basename", "relpath"})
        self.assertTrue(all(g["severity"] == "duplicate" for g in result["groups"]))
        self.assertEqual(before, sorted(os.listdir(str(self.app))))      # 只读

    def test_stale_index_hash_is_unknown_and_conflict(self):
        p1 = self.make(self.root1, "loras/same.safetensors", b"a" * 32)
        p2 = self.make(self.root2, "loras/same.safetensors", b"a" * 32)
        rows = [{"path": p1, "name": "same.safetensors"}, {"path": p2, "name": "same.safetensors"}]
        a = self.api(rows, {p1: SHA_A, p2: SHA_A}, stale=p1)
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.model_conflicts()
        self.assertTrue(result["ok"], result)
        self.assertTrue(all(g["severity"] == "conflict" for g in result["groups"]))
        self.assertTrue(any("SHA256" in w for w in result["warnings"]))

    def test_missing_files_are_conflict_not_duplicate(self):
        p1 = self.make(self.root1, "loras/gone.safetensors")
        p2 = str(self.root2 / "loras" / "gone.safetensors")
        rows = [{"path": p1, "name": "gone.safetensors"},
                {"path": p2, "name": "gone.safetensors", "size": 32}]
        a = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.model_conflicts()
        self.assertTrue(result["ok"], result)
        self.assertTrue(all(g["severity"] == "conflict" for g in result["groups"]))
        self.assertTrue(all(any(p["exists"] is False for p in g["paths"])
                            for g in result["groups"]))

    def test_empty_model_rows_are_reported(self):
        a = self.api([])
        with patch.object(config, "APP_DIR", str(self.app)):
            result = a.model_conflicts()
        self.assertTrue(result["ok"])
        self.assertFalse(result["library_ready"])
        self.assertTrue(any("尚未扫描" in w for w in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
