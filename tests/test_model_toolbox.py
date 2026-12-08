# -*- coding: utf-8 -*-
"""模型工具箱：风险扫描、冲突计划、谱系/保留、冷热、反查、矩阵、模型包、规则、对比。"""
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_toolbox as toolbox

SHA_A = "a" * 64
SHA_B = "b" * 64


def weight(path, size=64):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(b"x" * size)
    return str(path)


def safetensors(path):
    header = json.dumps({"w": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
                        separators=(",", ":")).encode()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
    return str(path)


def row(path, **extra):
    data = {"path": str(path), "name": os.path.basename(str(path)),
            "size": os.path.getsize(path) if os.path.exists(str(path)) else 0}
    data.update(extra)
    return data


class RiskTests(unittest.TestCase):
    def test_levels(self):
        with tempfile.TemporaryDirectory() as d:
            good = safetensors(os.path.join(d, "good.safetensors"))
            self.assertEqual(toolbox.quick_risk(good)["level"], "good")
            truncated = os.path.join(d, "cut.safetensors")
            Path(truncated).write_bytes(struct.pack("<Q", 9999) + b"{}")
            self.assertEqual(toolbox.quick_risk(truncated)["level"], "bad")
            empty = weight(os.path.join(d, "empty.safetensors"), 0)
            self.assertEqual(toolbox.quick_risk(empty)["level"], "bad")
            pickle_file = os.path.join(d, "old.ckpt")
            Path(pickle_file).write_bytes(b"cos\nsystem\n(S'echo hi'\ntR.")
            self.assertEqual(toolbox.quick_risk(pickle_file)["level"], "warn")
            zipped = os.path.join(d, "zip.bin")
            Path(zipped).write_bytes(b"PK\x03\x04" + b"\0" * 32)
            self.assertEqual(toolbox.quick_risk(zipped)["level"], "unknown")
            text = os.path.join(d, "readme.txt")
            Path(text).write_text("x")
            self.assertEqual(toolbox.quick_risk(text)["level"], "skip")

    def test_scan_counts_and_truncation(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(safetensors(os.path.join(d, "a.safetensors"))),
                    row(weight(os.path.join(d, "b.ckpt")))]
            result = toolbox.risk_scan(rows + [{"path": os.path.join(d, "x.txt")}])
            self.assertEqual(result["counts"]["good"], 1)
            self.assertEqual(result["counts"]["unknown"], 1)
            self.assertEqual(result["total"], 2)
            self.assertFalse(result["truncated"])
            small = toolbox.risk_scan(rows, max_files=1)
            self.assertTrue(small["truncated"])
            self.assertEqual(small["checked"], 1)


class ConflictPlanTests(unittest.TestCase):
    def group(self, paths, hash_state="same"):
        return {"label": "same.safetensors", "kind": "basename",
                "severity": "duplicate" if hash_state == "same" else "conflict",
                "hash_state": hash_state,
                "paths": [{"path": p, "name": os.path.basename(p), "size": s,
                           "exists": e} for p, s, e in paths]}

    def test_keep_shallow_prefers_short_path(self):
        with tempfile.TemporaryDirectory() as d:
            deep = weight(os.path.join(d, "a", "b", "c", "same.safetensors"))
            shallow = weight(os.path.join(d, "same.safetensors"))
            plan = toolbox.conflict_plan([self.group([(deep, 64, True), (shallow, 64, True)])])
            self.assertEqual(plan["keep" if False else "groups"][0]["keep"]["path"], shallow)
            self.assertEqual(plan["totals"]["files"], 1)
            self.assertFalse(plan["groups"][0]["need_review"])

    def test_keep_largest_and_newest(self):
        with tempfile.TemporaryDirectory() as d:
            small = weight(os.path.join(d, "small.safetensors"), 16)
            big = weight(os.path.join(d, "big.safetensors"), 128)
            group = self.group([(small, 16, True), (big, 128, True)])
            self.assertEqual(toolbox.conflict_plan([group], "keep_largest")["groups"][0]["keep"]["path"], big)
            os.utime(small, (100, 100))
            os.utime(big, (200, 200))
            self.assertEqual(toolbox.conflict_plan([group], "keep_newest")["groups"][0]["keep"]["path"], big)

    def test_invalid_members_are_ignored(self):
        plan = toolbox.conflict_plan([self.group([("D:/a/x.safetensors", 1, True),
                                                  ("D:/b/x.safetensors", 1, False)])])
        self.assertEqual(plan["groups"], [])
        self.assertEqual(plan["totals"]["files"], 0)

    def test_conflict_group_needs_review(self):
        plan = toolbox.conflict_plan([self.group([("D:/a/x.safetensors", 1, True),
                                                  ("D:/b/x.safetensors", 2, True)], "different")])
        self.assertTrue(plan["groups"][0]["need_review"])
        self.assertEqual(plan["totals"]["need_review"], 1)


class LineageTests(unittest.TestCase):
    def rows(self):
        return [
            row("D:/m/a.safetensors", modelId="10", verId="100", ver="v1", mtime=100),
            row("D:/m/b.safetensors", modelId="10", verId="200", ver="v2", mtime=200),
            row("D:/m/c.safetensors", modelId="10", verId="300", ver="v3", mtime=300),
            row("D:/m/solo.safetensors", verId="999"),
        ]

    def test_groups_sort_and_skip_missing_model_id(self):
        groups = toolbox.lineage_groups(self.rows())
        self.assertEqual(len(groups), 1)
        self.assertEqual([v["version_id"] for v in groups[0]["versions"]], ["300", "200", "100"])

    def test_retention_keeps_latest_and_lists_candidates(self):
        plan = toolbox.retention_plan(self.rows(), keep=2)
        self.assertEqual(plan["totals"]["files"], 1)
        self.assertEqual(plan["groups"][0]["candidates"][0]["version_id"], "100")
        self.assertEqual([v["keep"] for v in plan["groups"][0]["versions"]], [True, True, False])
        self.assertEqual(toolbox.retention_plan(self.rows(), keep=0)["totals"]["files"], 3)


class ColdPlanTests(unittest.TestCase):
    NOW = 2_000_000_000

    def rows(self):
        return [row("D:/m/old.safetensors", size=2 * 1024 ** 3, mtime=self.NOW - 400 * 86400),
                row("D:/m/new.safetensors", size=2 * 1024 ** 3, mtime=self.NOW - 10 * 86400),
                row("D:/m/small.ckpt", size=1024, mtime=self.NOW - 400 * 86400)]

    def test_thresholds(self):
        plan = toolbox.cold_plan(self.rows(), days=180, min_size_gb=1, now=self.NOW)
        self.assertEqual([item["path"] for item in plan["items"]], ["D:/m/old.safetensors"])
        self.assertEqual(plan["count"], 1)

    def test_referenced_without_time_stays_hot(self):
        plan = toolbox.cold_plan(self.rows(), days=180, min_size_gb=1, now=self.NOW,
                                 referenced={"D:/m/old.safetensors"})
        self.assertEqual(plan["items"], [])

    def test_last_used_overrides_mtime(self):
        plan = toolbox.cold_plan(self.rows(), days=180, min_size_gb=1, now=self.NOW,
                                 last_used={"D:/m/old.safetensors": self.NOW - 5 * 86400})
        self.assertEqual(plan["items"], [])


class CompareTests(unittest.TestCase):
    def test_same_model_versions_and_trigger_notes(self):
        a = {"path": "D:/m/a.safetensors", "name": "a", "size": 100, "modelId": "1", "verId": "10",
             "info": {"baseModel": "SDXL 1.0", "trainedWords": ["left", "right"]}}
        b = {"path": "D:/m/b.safetensors", "name": "b", "size": 300, "modelId": "1", "verId": "11",
             "info": {"baseModel": "SDXL 1.0"}}
        result = toolbox.compare(a, b)
        self.assertTrue(result["ok"])
        notes = " ".join(result["notes"])
        self.assertIn("同一模型的不同版本", notes)
        self.assertIn("没有触发词", notes)
        self.assertGreater(result["diff"], 0)
        same = toolbox.compare(a, a)
        self.assertEqual(same["diff"], 0)

    def test_missing_fields_do_not_raise(self):
        result = toolbox.compare({"path": "D:/a.safetensors"}, {"path": "D:/b.safetensors"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["fields"][0]["key"], "name")


class IdentifyTests(unittest.TestCase):
    def test_sources(self):
        rows = [{"path": "D:/m/a.safetensors", "name": "a.safetensors", "modelId": "5",
                 "verId": "6", "info": {"baseModel": "SDXL 1.0"}}]
        self.assertEqual(toolbox.identify_row(rows[0])["confidence"], "high")
        hash_row = {"path": "D:/m/b.safetensors", "name": "b.safetensors"}
        result = toolbox.identify_row(hash_row, rows=rows, sha=SHA_A, index_fresh=True)
        self.assertEqual(result["source"], "hash")
        self.assertEqual(result["confidence"], "medium")
        fresh_ignored = toolbox.identify_row(hash_row, rows=rows, sha=SHA_A, index_fresh=False)
        self.assertEqual(fresh_ignored["source"], "name")
        self.assertEqual(fresh_ignored["confidence"], "unknown")

    def test_match_refs_prefers_exact(self):
        rows = [{"path": "D:/m/MyLora.safetensors", "name": "MyLora"},
                {"path": "D:/m/MyLora_v2.safetensors", "name": "MyLora_v2"}]
        result = toolbox.match_refs([{"name": "MyLora.safetensors", "kind": "lora"}], rows)
        self.assertEqual(result[0]["matches"][0]["score"], "exact")
        self.assertEqual(result[0]["matches"][0]["path"], "D:/m/MyLora.safetensors")


class CompatTests(unittest.TestCase):
    def test_family_normalization(self):
        self.assertEqual(toolbox.base_family("SDXL 1.0"), "SDXL")
        self.assertEqual(toolbox.base_family("Illustrious"), "Illustrious")
        self.assertEqual(toolbox.base_family("NoobAI-XL"), "Illustrious")
        self.assertEqual(toolbox.base_family("Pony Diffusion V6 XL"), "Pony")
        self.assertEqual(toolbox.base_family("Flux.1 D"), "Flux")
        self.assertEqual(toolbox.base_family("SD 1.5"), "SD1.5")
        self.assertEqual(toolbox.base_family(""), toolbox.UNKNOWN_FAMILY)

    def test_mismatch_only_when_directory_names_another_family(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d))
            good = weight(os.path.join(root, "Lora", "SDXL", "x.safetensors"))
            bad = weight(os.path.join(root, "Lora", "SD15", "y.safetensors"))
            plain = weight(os.path.join(root, "Lora", "z.safetensors"))
            rows = [{"path": good, "name": "x", "base": "SDXL 1.0", "size": 10},
                    {"path": bad, "name": "y", "base": "SDXL 1.0", "size": 10},
                    {"path": plain, "name": "z", "base": "SDXL 1.0", "size": 10}]
            report = toolbox.compat_report(rows, roots=[root])
            self.assertEqual([m["name"] for m in report["mismatches"]], ["y"])
            family = [f for f in report["families"] if f["family"] == "SDXL"][0]
            self.assertEqual(family["count"], 3)

    def test_illustrious_is_sdxl_compatible(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d))
            path = weight(os.path.join(root, "SDXL", "a.safetensors"))
            report = toolbox.compat_report(
                [{"path": path, "name": "a", "base": "Illustrious", "size": 1}], roots=[root])
            self.assertEqual(report["mismatches"], [])


class PackTests(unittest.TestCase):
    def test_round_trip_and_no_absolute_paths(self):
        rows = [{"path": "D:/secret/dir/a.safetensors", "name": "a", "modelId": "1",
                 "verId": "2", "url": "https://civitai.red/models/1", "info": {"baseModel": "SDXL 1.0"}}]
        exported = toolbox.export_pack(rows, sha_by_path={toolbox._norm(rows[0]["path"]): SHA_A})
        pack = exported["pack"]
        self.assertEqual(pack["schema"], toolbox.PACK_SCHEMA)
        self.assertNotIn("D:/secret", json.dumps(pack, ensure_ascii=False))
        self.assertEqual(pack["models"][0]["sha256"], SHA_A)
        local = [{"path": "E:/lib/a.safetensors", "name": "local", "modelId": "1", "verId": "2",
                  "info": {"baseModel": "SDXL 1.0"}}]
        plan = toolbox.import_pack(pack, local)
        self.assertEqual(plan["matched"][0]["match"], "model+version")
        self.assertEqual(plan["matched"][0]["path"], "E:/lib/a.safetensors")

    def test_match_priority_and_missing(self):
        pack = {"schema": toolbox.PACK_SCHEMA, "models": [
            {"name": "a", "file_name": "a.safetensors", "sha256": SHA_A},
            {"name": "b", "file_name": "b.safetensors", "sha256": SHA_B},
        ]}
        rows = [{"path": "D:/m/a.safetensors", "name": "a", "info": {"files": [
            {"hashes": {"SHA256": SHA_A}}]}}]
        plan = toolbox.import_pack(pack, rows)
        self.assertEqual(plan["matched"][0]["match"], "sha256")
        self.assertEqual([m["name"] for m in plan["missing"]], ["b"])

    def test_unknown_schema_rejected(self):
        self.assertFalse(toolbox.import_pack({"schema": "other"}, [])["ok"])


class RuleTests(unittest.TestCase):
    def data(self, when, then, name="r"):
        return {"version": toolbox.RULES_SCHEMA,
                "rules": [{"name": name, "when": when, "then": then}]}

    def test_validation_rejects_unknown_and_ambiguous(self):
        _, errors = toolbox.validate_rules(self.data({"unknown": 1}, {"archive": True}))
        self.assertTrue(any("未知条件" in e for e in errors))
        _, errors = toolbox.validate_rules(self.data({"tag": "x"}, {"archive": True, "move_to": "a"}))
        self.assertTrue(any("二选一" in e for e in errors))
        _, errors = toolbox.validate_rules(self.data({"name_regex": "["}, {"archive": True}))
        self.assertTrue(any("正则无效" in e for e in errors))
        self.assertFalse(toolbox.rules_plan([], self.data({"name_regex": "["}, {"archive": True}))["ok"])

    def test_first_match_wins_and_target_inside_root(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d))
            path = weight(os.path.join(root, "Lora", "StyleX.safetensors"))
            rows = [{"path": path, "name": "StyleX.safetensors", "size": 10,
                     "info": {"tags": ["anime"], "baseModel": "SDXL 1.0"}}]
            data = {"version": 1, "rules": [
                {"name": "first", "when": {"tag": "anime"}, "then": {"archive": True}},
                {"name": "second", "when": {"name_contains": "style"}, "then": {"move_to": "SDXL"}},
            ]}
            plan = toolbox.rules_plan(rows, data, roots=[root])
            self.assertEqual(plan["actions"][0]["rule"], "first")
            self.assertEqual(plan["actions"][0]["action"], "archive")

    def test_move_to_escape_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d))
            path = weight(os.path.join(root, "a.safetensors"))
            rows = [{"path": path, "name": "a.safetensors", "size": 10}]
            plan = toolbox.rules_plan(rows, self.data({"name_contains": "a"},
                                                      {"move_to": "../outside"}), roots=[root])
            self.assertEqual(plan["actions"][0]["action"], "")
            self.assertIn("根内", plan["actions"][0]["reason"])

    def test_unused_days_uses_referenced_as_hot(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d))
            path = weight(os.path.join(root, "a.safetensors"))
            rows = [{"path": path, "name": "a.safetensors", "size": 10, "mtime": 100}]
            now = 10_000_000
            cold = toolbox.rules_plan(rows, self.data({"unused_days": 1}, {"archive": True}),
                                      roots=[root], now=now)
            self.assertEqual(cold["matched"], 1)
            hot = toolbox.rules_plan(rows, self.data({"unused_days": 1}, {"archive": True}),
                                     roots=[root], now=now, referenced={path})
            self.assertEqual(hot["matched"], 0)


if __name__ == "__main__":
    unittest.main()
