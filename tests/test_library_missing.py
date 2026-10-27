# -*- coding: utf-8 -*-
"""资源库缺失条目修复：只读计划、1:1 重连、行清理与 RPC 确认门。

全部用临时 APP_DIR + 临时根目录直连 sqlite 造行，不扫描磁盘、无网络。
"""
import contextlib
import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import media_library
import webui


class MissingCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app_dir = base / "app"
        self.app_dir.mkdir()
        self.roots = {}
        for name in ("r1", "r2", "r3"):
            p = base / name
            p.mkdir()
            self.roots[name] = p
        self.patches = [
            patch.object(config, "APP_DIR", str(self.app_dir)),
            patch.object(media_library, "_extract",
                         side_effect=lambda path, ext=None: {
                             "has_meta": False, "source": "", "prompt": "", "negative": "",
                             "note": "", "checkpoint": "", "loras": [], "models": [],
                             "sampler": "", "scheduler": "", "seed": None, "steps": None,
                             "cfg": None, "width": None, "height": None, "duration": None,
                             "fps": None, "extra": {}}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()                       # 先建 schema

    def add(self, root, rel, missing=False, starred=False, content=b"payload", mtime=100.0):
        path = Path(self.roots[root], rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not missing:
            path.write_bytes(content)
        item = {
            "path": str(path), "root_id": root, "relpath": rel,
            "dir_path": os.path.dirname(rel), "filename": os.path.basename(rel),
            "ext": os.path.splitext(rel)[1].lower(), "kind": "image",
            "size": len(content), "mtime": mtime, "meta_mtime": mtime, "added_at": mtime,
            "missing_since": 1000.0 if missing else None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": None, "height": None, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 1 if starred else 0, "has_poster": 0, "extra_json": "{}",
        }
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            cur = conn.execute(media_library._INSERT_ITEM_SQL, item)
            conn.commit()
            return int(cur.lastrowid)

    def tag(self, name):
        return self.lib.save_tag(0, name, "", -1)

    def db_rows(self):
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.row_factory = sqlite3.Row
            items = [dict(r) for r in conn.execute(
                "SELECT id, path, missing_since, starred FROM items ORDER BY id")]
            links = [tuple(r) for r in conn.execute(
                "SELECT item_id, tag_id FROM item_tags ORDER BY item_id, tag_id")]
        return items, links

    def row(self, item_id):
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            return dict(r) if r is not None else None


class PlanTests(MissingCase):
    def test_plan_classifies_and_is_read_only(self):
        one_old = self.add("r1", "same.png", missing=True)
        one_new = self.add("r2", "same.png")
        amb_old = self.add("r1", "dup.png", missing=True)
        self.add("r2", "dup.png")
        self.add("r3", "dup.png")
        self.add("r1", "gone.png", missing=True)
        before = self.db_rows()
        plan = self.lib.missing_plan()
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["total"], 3)
        self.assertEqual(plan["shown"], 3)
        self.assertFalse(plan["truncated"])
        self.assertEqual(plan["stats"], {"relinkable": 1, "ambiguous": 1, "none": 1})
        by_id = {item["id"]: item for item in plan["items"]}
        self.assertEqual(by_id[one_old]["status"], "relinkable")
        self.assertEqual(by_id[one_old]["candidate"]["id"], one_new)
        self.assertEqual(by_id[one_old]["candidate"]["path"], str(Path(self.roots["r2"], "same.png")))
        self.assertEqual(by_id[amb_old]["status"], "ambiguous")
        self.assertEqual(len(by_id[amb_old]["candidates"]), 2)
        self.assertIsNone(by_id[amb_old]["candidate"])
        self.assertEqual(before, self.db_rows())

    def test_plan_includes_tags_star_and_marks_competition_beyond_limit(self):
        old1 = self.add("r1", "race.png", missing=True, starred=True)
        old2 = self.add("r2", "race.png", missing=True)
        tid = self.tag("夜景")
        self.lib.set_tags(old1, [tid])
        self.add("r3", "race.png")
        plan = self.lib.missing_plan(limit=1)
        self.assertEqual(plan["total"], 2)
        self.assertEqual(plan["shown"], 1)
        self.assertTrue(plan["truncated"])
        self.assertEqual(plan["stats"], {"relinkable": 0, "ambiguous": 1, "none": 0})
        shown = plan["items"][0]
        self.assertEqual(shown["id"], old2)                 # 同 missing_since 时按 id 倒序
        self.assertEqual(shown["status"], "ambiguous")      # 被 limit 截断的 old1 仍参与竞争
        full = self.lib.missing_plan()
        self.assertTrue(all(item["status"] == "ambiguous" for item in full["items"]))
        detail = {item["id"]: item for item in full["items"]}
        self.assertTrue(detail[old1]["starred"])
        self.assertEqual(detail[old1]["tags"][0]["name"], "夜景")

    def test_plan_honours_limit_bounds(self):
        for i in range(3):
            self.add("r1", "m%d.png" % i, missing=True)
        self.assertEqual(self.lib.missing_plan(limit=0)["shown"], 3)
        self.assertEqual(self.lib.missing_plan(limit=-5)["shown"], 3)
        self.assertEqual(self.lib.missing_plan(limit="bad")["shown"], 3)
        self.assertEqual(self.lib.missing_plan(limit=99999)["limit"], media_library.MISSING_PLAN_MAX)


class RelinkTests(MissingCase):
    def test_relink_copies_star_and_tags_then_deletes_old_row(self):
        old = self.add("r1", "same.png", missing=True, starred=True)
        new = self.add("r2", "same.png", starred=False)
        t1, t2, t3 = self.tag("old-a"), self.tag("old-b"), self.tag("new")
        self.lib.set_tags(old, [t1, t2])
        self.lib.set_tags(new, [t3])
        self.assertFalse(os.path.exists(str(Path(self.roots["r1"], "same.png"))))
        result = self.lib.missing_relink([old])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["relinked"], 1)
        self.assertEqual(result["items"][0]["new_id"], new)
        self.assertEqual(result["items"][0]["tags"], 2)
        self.assertIsNone(self.row(old))
        new_row = self.row(new)
        self.assertEqual(new_row["starred"], 1)
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.row_factory = sqlite3.Row
            new_tags = sorted(t["name"] for t in self.lib._tags_for(conn, [new]).get(new, []))
        self.assertEqual(new_tags, ["new", "old-a", "old-b"])
        _items, links = self.db_rows()
        self.assertFalse([pair for pair in links if pair[0] == old])
        self.assertFalse(os.path.exists(str(Path(self.roots["r1"], "same.png"))))

    def test_relink_dry_run_writes_nothing(self):
        old = self.add("r1", "same.png", missing=True, starred=True)
        new = self.add("r2", "same.png")
        tid = self.tag("x")
        self.lib.set_tags(old, [tid])
        before = self.db_rows()
        result = self.lib.missing_relink([old], dry_run=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["relinked"], 1)
        self.assertTrue(result["dry_run"])
        self.assertEqual(before, self.db_rows())
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.row_factory = sqlite3.Row
            self.assertEqual(self.lib._tags_for(conn, [new]).get(new, []), [])

    def test_relink_rejects_present_ambiguous_or_missing_ids_whole_batch(self):
        old = self.add("r1", "same.png", missing=True)
        self.add("r2", "same.png")
        present = self.add("r2", "other.png")
        amb = self.add("r1", "dup.png", missing=True)
        self.add("r2", "dup.png")
        self.add("r3", "dup.png")
        for batch in ([old, present], [old, amb], [old, 999999]):
            result = self.lib.missing_relink(batch)
            self.assertFalse(result["ok"], batch)
            self.assertGreaterEqual(len(result["rejected"]), 1)
            self.assertIsNotNone(self.row(old), batch)
        self.assertIsNotNone(self.row(amb))
        self.assertEqual(result["relinked"], 0)

    def test_relink_rejects_two_old_rows_claiming_one_new_row(self):
        old1 = self.add("r1", "race.png", missing=True)
        old2 = self.add("r2", "race.png", missing=True)
        self.add("r3", "race.png")
        result = self.lib.missing_relink([old1, old2])
        self.assertFalse(result["ok"])
        self.assertEqual({row["id"] for row in result["rejected"]}, {old1, old2})
        self.assertIsNotNone(self.row(old1))
        self.assertIsNotNone(self.row(old2))


class PurgeTests(MissingCase):
    def test_purge_deletes_only_missing_rows_and_links(self):
        gone = Path(self.roots["r1"], "gone.png")
        gone.write_bytes(b"payload")
        old = self.add("r1", "gone.png", missing=True)
        tid = self.tag("keep")
        self.lib.set_tags(old, [tid])
        present = self.add("r2", "here.png")
        self.lib.set_tags(present, [tid])
        result = self.lib.missing_purge([old])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["purged"], 1)
        self.assertIsNone(self.row(old))
        self.assertIsNotNone(self.row(present))
        self.assertTrue(gone.exists())                     # 只删索引行，不碰文件
        _items, links = self.db_rows()
        self.assertFalse([pair for pair in links if pair[0] == old])
        self.assertTrue([pair for pair in links if pair[0] == present])

    def test_purge_rejects_present_or_unknown_ids_whole_batch(self):
        old = self.add("r1", "gone.png", missing=True)
        present = self.add("r2", "here.png")
        for batch in ([old, present], [old, 999999]):
            result = self.lib.missing_purge(batch)
            self.assertFalse(result["ok"], batch)
            self.assertIsNotNone(self.row(old))
        self.assertIsNotNone(self.row(present))

    def test_purge_dry_run_writes_nothing(self):
        old = self.add("r1", "gone.png", missing=True)
        before = self.db_rows()
        result = self.lib.missing_purge([old], dry_run=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["purged"], 1)
        self.assertTrue(result["dry_run"])
        self.assertEqual(before, self.db_rows())


class ApiGateTests(MissingCase):
    def api(self):
        a = webui.Api.__new__(webui.Api)
        a.media_lib = None
        p = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        p.start()
        self.addCleanup(p.stop)
        return a

    def test_plan_and_preview_and_confirm(self):
        old = self.add("r1", "same.png", missing=True, starred=True)
        new = self.add("r2", "same.png")
        purged = self.add("r1", "gone.png", missing=True)
        api = self.api()
        plan = api.lib_missing_plan()
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["stats"]["relinkable"], 1)

        preview = api.lib_missing_relink(json.dumps([old]), False)
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(preview["need_confirm"])
        self.assertIsNotNone(self.row(old))                 # 未确认不写
        self.assertEqual(self.row(new)["starred"], 0)

        done = api.lib_missing_relink(json.dumps([old]), True)
        self.assertTrue(done["ok"], done)
        self.assertFalse(done.get("need_confirm"))
        self.assertEqual(done["relinked"], 1)
        self.assertIsNone(self.row(old))
        self.assertEqual(self.row(new)["starred"], 1)

        preview = api.lib_missing_purge(json.dumps([purged]), False)
        self.assertTrue(preview["need_confirm"])
        self.assertIsNotNone(self.row(purged))
        done = api.lib_missing_purge(json.dumps([purged]), True)
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["purged"], 1)
        self.assertIsNone(self.row(purged))

    def test_bad_ids_json_is_rejected(self):
        api = self.api()
        for payload in ("not-json", "{}", "[]", "[0]", '["x"]'):
            self.assertFalse(api.lib_missing_relink(payload, True)["ok"], payload)
            self.assertFalse(api.lib_missing_purge(payload, True)["ok"], payload)


if __name__ == "__main__":
    unittest.main()
