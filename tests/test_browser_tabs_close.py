# -*- coding: utf-8 -*-
"""关闭标签页指令通道（POST/GET /api/ext/tabs/close）的纯函数回归。

只测桥侧判定与指令生命周期，不起 HTTP 服务：handler 只是把解析结果交给这些函数。
真执行在扩展里（chrome.tabs.remove），见 tests/test_tab_index.cjs 与 tests/test_firefox_parity.cjs。
"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_bridge as bb


def row(tab_id, url="https://civitai.red/models/123/foo?modelVersionId=9", **extra):
    base = {"tabId": tab_id, "windowId": 7, "title": "t%d" % tab_id,
            "url": url, "modelId": "123", "versionId": "9", "fileId": ""}
    base.update(extra)
    return base


class PlanCloseTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(11), row(12), row(13), row(14, url="https://image.civitai.com/x/y.png")]

    def test_plain_ids_are_planned(self):
        plan = bb.plan_tab_close([11, 12], self.rows)
        self.assertEqual([r["tabId"] for r in plan["will_close"]], [11, 12])
        self.assertEqual(plan["refused"], [])
        self.assertEqual(plan["count"], 2)
        self.assertFalse(plan["confirm"])

    def test_unknown_and_bad_ids_are_refused(self):
        plan = bb.plan_tab_close([11, 99, "abc", 0, True], self.rows)
        self.assertEqual([r["tabId"] for r in plan["will_close"]], [11])
        reasons = {str(r["tabId"]): r["reason"] for r in plan["refused"]}
        self.assertEqual(reasons["99"], "not_in_index")
        self.assertEqual(reasons["abc"], "bad_tab_id")
        self.assertEqual(reasons["0"], "bad_tab_id")
        # bool 是 int 子类，绝不能当成 tabId=1
        self.assertEqual(reasons["True"], "bad_tab_id")

    def test_cdn_host_is_never_closed(self):
        plan = bb.plan_tab_close([14], self.rows)
        self.assertEqual(plan["will_close"], [])
        self.assertEqual(plan["refused"][0]["reason"], "not_civitai")

    def test_host_matrix(self):
        good = ["https://civitai.com/models/1", "https://www.civitai.red/models/1",
                "http://civitai.red/models/1"]
        bad = ["https://image.civitai.com/a.png", "https://evil.com/models/1",
               "https://civitai.red:8443/models/1", "https://user:pw@civitai.red/models/1",
               "javascript:alert(1)", ""]
        for url in good:
            self.assertTrue(bb._tab_close_url_ok(url), url)
        for url in bad:
            self.assertFalse(bb._tab_close_url_ok(url), url)

    def test_media_rows_are_closable(self):
        media = {"tabId": 21, "windowId": 7, "kind": "image", "imageId": "123",
                 "title": "Image posted by A", "url": "https://civitai.red/images/123"}
        plan = bb.plan_tab_close([21], self.rows + [media])
        self.assertEqual(plan["count"], 1)
        self.assertEqual(plan["will_close"][0]["kind"], "image")
        self.assertEqual(plan["will_close"][0]["imageId"], "123")

    def test_duplicates_collapse(self):
        plan = bb.plan_tab_close([11, 11, "11"], self.rows)
        self.assertEqual([r["tabId"] for r in plan["will_close"]], [11])

    def test_shape_guards(self):
        for bad in ([], None, "11", {"tabId": 11}):
            with self.assertRaises(ValueError):
                bb.plan_tab_close(bad, self.rows)
        with self.assertRaises(ValueError):
            bb.plan_tab_close(list(range(1, bb.TAB_CLOSE_MAX_IDS + 2)), self.rows)

    def test_confirm_must_be_exactly_true(self):
        for value in (None, False, "true", 1, "1"):
            self.assertFalse(bb.plan_tab_close([11], self.rows, confirm=value)["confirm"], value)
        self.assertTrue(bb.plan_tab_close([11], self.rows, confirm=True)["confirm"])


class CommandLifecycleTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="cft-tab-close-")
        self.path = str(Path(self.tmp) / "tab_cleanup.json")
        bb.set_tab_cleanup_path(self.path)

    def tearDown(self):
        bb.set_tab_cleanup_path("")
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_take_once_then_record(self):
        cmd_id, _ = bb.queue_tab_close([{"tabId": 11, "modelId": "123", "title": "t"}])
        first = bb.take_tab_close_command()
        self.assertEqual(first["id"], cmd_id)
        self.assertEqual(first["tab_ids"], [11])
        self.assertIsNone(bb.take_tab_close_command(), "同一指令只发一次")
        self.assertEqual(bb.tab_close_state(cmd_id)["command"]["state"], "sent")
        self.assertTrue(bb.record_tab_close_result(
            {"id": cmd_id, "closed": [11], "skipped": [{"tabId": 12, "reason": "gone"}],
             "failed": [], "opened": [7]}))
        state = bb.tab_close_state(cmd_id)["command"]
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["result"]["closed"], [11])
        self.assertEqual(state["result"]["skipped"], [{"tabId": 12, "reason": "gone"}])
        self.assertEqual(state["result"]["opened"], [7])

    def test_stale_result_is_ignored(self):
        cmd_id, _ = bb.queue_tab_close([{"tabId": 11}])
        self.assertFalse(bb.record_tab_close_result({"id": cmd_id + 99, "closed": [11]}))
        self.assertFalse(bb.record_tab_close_result({"closed": [11]}))
        self.assertFalse(bb.record_tab_close_result("nope"))
        self.assertIsNone(bb.tab_close_state(cmd_id)["command"]["result"])

    def test_commands_are_persisted_in_order(self):
        old_id, _ = bb.queue_tab_close([{"tabId": 11}])
        new_id, _ = bb.queue_tab_close([{"tabId": 12}])
        self.assertNotEqual(old_id, new_id)
        self.assertEqual(bb.take_tab_close_command()["tab_ids"], [11])
        self.assertEqual(bb.take_tab_close_command()["tab_ids"], [12])
        self.assertEqual(bb.tab_close_state(old_id)["command"]["state"], "sent")
        self.assertEqual(bb.tab_close_state(new_id)["command"]["state"], "sent")

    def test_expired_command_is_dropped(self):
        cmd_id, _ = bb.queue_tab_close([{"tabId": 11}])
        import tab_cleanup
        data = tab_cleanup.load(self.path)
        data["queue"][0]["created_at"] = time.time() - tab_cleanup.QUEUE_TTL_S - 1
        data["queue"][0]["not_before"] = data["queue"][0]["created_at"]
        tab_cleanup.save(self.path, data)
        self.assertIsNone(bb.take_tab_close_command(), "过期指令不能再被取走")
        self.assertEqual(bb.tab_close_state(cmd_id)["command"]["state"], "expired")

    def test_state_reports_unknown_without_command(self):
        self.assertIsNone(bb.tab_close_state()["command"])
        cmd_id, _ = bb.queue_tab_close([{"tabId": 11}])
        self.assertEqual(bb.tab_close_state(cmd_id)["command"]["state"], "pending")
        self.assertIsNone(bb.tab_close_state(cmd_id + 5)["command"])

    def test_idempotency_key_returns_same_command(self):
        import tab_cleanup
        row = [{"tabId": 11, "modelId": "123"}]
        first, created = tab_cleanup.enqueue(self.path, row, idempotency_key="same")
        second, created2 = tab_cleanup.enqueue(self.path, row, idempotency_key="same")
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(first["id"], second["id"])


if __name__ == "__main__":
    unittest.main()
