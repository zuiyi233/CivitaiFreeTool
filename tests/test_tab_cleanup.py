# -*- coding: utf-8 -*-
"""tab_cleanup 持久化账本/队列/会话的纯模块回归。"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import tab_cleanup as tc


class CleanupModuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cft-cleanup-")
        self.path = os.path.join(self.tmp, "tab_cleanup.json")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _row(self, tab_id=11, kind="image", page_id="123"):
        row = {"tabId": tab_id, "kind": kind, "title": "t%d" % tab_id,
               "url": "https://civitai.red/images/%s" % page_id}
        if kind == "image":
            row["imageId"] = page_id
        elif kind == "post":
            row["postId"] = page_id
        else:
            row["modelId"] = page_id
        return row

    def test_corrupt_file_is_empty(self):
        Path(self.path).write_text("{not json", encoding="utf-8")
        data = tc.load(self.path)
        self.assertEqual(data["ledger"], {})
        self.assertEqual(data["queue"], [])

    def test_ledger_merges_and_keeps_archive(self):
        tc.record_media(self.path, {"kind": "image", "imageId": "123",
                                    "url": "https://civitai.red/images/123",
                                    "path": "C:/x.jpg", "bytes": 10, "status": "downloaded"})
        tc.record_media(self.path, {"kind": "image", "id": "123", "status": "archived",
                                    "path": "C:/x2.jpg", "bytes": 12})
        state = tc.media_state(self.path, "image", "123")
        self.assertTrue(state["downloaded"])
        self.assertTrue(state["archived"])
        self.assertEqual(state["status"], "archived")
        self.assertEqual(state["bytes"], 12)
        self.assertEqual(len(tc.load(self.path)["ledger"]), 1)

    def test_queue_persists_and_is_idempotent(self):
        cmd, created = tc.enqueue(self.path, [self._row()], idempotency_key="k")
        self.assertTrue(created)
        again, created2 = tc.enqueue(self.path, [self._row()], idempotency_key="k")
        self.assertFalse(created2)
        self.assertEqual(cmd["id"], again["id"])
        taken = tc.take(self.path)
        self.assertEqual(taken["tab_ids"], [11])
        self.assertIsNone(tc.take(self.path))
        self.assertEqual(tc.state(self.path, cmd["id"])["command"]["state"], "sent")
        self.assertTrue(tc.record_result(self.path, {"id": cmd["id"], "closed": [11]}))
        state = tc.state(self.path, cmd["id"])["command"]
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["result"]["closed"], [11])
        self.assertEqual(tc.recent_closed(self.path)[0]["url"], "https://civitai.red/images/123")

    def test_commands_are_not_single_slot(self):
        first, _ = tc.enqueue(self.path, [self._row(11)])
        second, _ = tc.enqueue(self.path, [self._row(12)])
        self.assertEqual(tc.take(self.path)["id"], first["id"])
        self.assertEqual(tc.take(self.path)["id"], second["id"])
        self.assertIsNone(tc.take(self.path))

    def test_pending_expires_and_goes_to_history(self):
        cmd, _ = tc.enqueue(self.path, [self._row()])
        data = tc.load(self.path)
        data["queue"][0]["created_at"] = time.time() - tc.QUEUE_TTL_S - 1
        data["queue"][0]["not_before"] = data["queue"][0]["created_at"]
        tc.save(self.path, data)
        self.assertIsNone(tc.take(self.path))
        self.assertEqual(tc.state(self.path, cmd["id"])["command"]["state"], "expired")
        self.assertEqual(tc.history(self.path)["items"][0]["id"], cmd["id"])

    def test_reopen_uses_recent_closed(self):
        cmd, _ = tc.enqueue(self.path, [self._row()])
        tc.take(self.path)
        tc.record_result(self.path, {"id": cmd["id"], "closed": [11]})
        reopen, created = tc.enqueue_reopen(self.path, latest=True)
        self.assertTrue(created)
        self.assertEqual(reopen["kind"], "reopen")
        taken = tc.take(self.path)
        self.assertEqual(taken["kind"], "reopen")
        self.assertEqual(taken["rows"][0]["url"], "https://civitai.red/images/123")

    def test_session_chunks_and_reports(self):
        rows = [self._row(tab_id=i, page_id=str(i)) for i in range(1, 4)]
        session, commands = tc.create_session(self.path, rows, label="batch", chunk=2)
        self.assertEqual(session["id"], "s1")
        self.assertEqual(len(commands), 2)
        state = tc.session_state(self.path, "s1")
        self.assertEqual(state["total"], 3)
        self.assertEqual(len(state["command_ids"]), 2)
        for command in commands:
            taken = tc.take(self.path)
            self.assertIsNotNone(taken)
            tc.record_result(self.path, {"id": taken["id"], "closed": taken["tab_ids"]})
        state = tc.session_state(self.path, "s1")
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["done"], 3)

    def test_safety_is_persisted(self):
        cmd, _ = tc.enqueue(self.path, [self._row()], force=False,
                            safety={"skipPinned": False, "keepLastTab": True})
        self.assertEqual(cmd["safety"]["keepLastTab"], True)
        self.assertEqual(tc.take(self.path)["safety"]["skipPinned"], False)


if __name__ == "__main__":
    unittest.main()
