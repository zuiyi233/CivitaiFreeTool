# -*- coding: utf-8 -*-
"""ComfyUI-Manager 合同：真实 HTTP 字段、队列状态读取与提交不等于完成。"""
import http.server
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_install


class ManagerHandler(http.server.BaseHTTPRequestHandler):
    seen = []
    status_payload = {"total_count": 1, "done_count": 0, "in_progress_count": 1,
                      "is_processing": True}

    def log_message(self, *args):
        pass

    def _json(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).seen.append((self.path, payload))
        self._json({"ok": True})

    def do_GET(self):
        self._json(type(self).status_payload)


class ManagerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ManagerHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        ManagerHandler.seen = []

    def test_install_uses_manager_fields(self):
        out = comfy_install._manager_post(self.base, "https://github.com/u/pack.git")
        self.assertTrue(out["ok"], out)
        path, payload = ManagerHandler.seen[0]
        self.assertIn(path, ("/api/manager/queue/install", "/manager/queue/install"))
        self.assertEqual(payload["id"], "pack")
        self.assertIn(payload["selected_version"], ("latest", "unknown"))
        if payload["selected_version"] == "unknown":
            self.assertEqual(payload["files"], ["https://github.com/u/pack.git"])
        self.assertNotIn("repository", payload)
        self.assertEqual(ManagerHandler.seen[1][0], "/manager/queue/start",
                         "安装入队后必须启动队列，否则 Manager 不会执行")
        self.assertEqual(ManagerHandler.seen[1][1], {})

    def test_status_reads_real_queue_fields(self):
        out = comfy_install.manager_status(self.base)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["processing"])
        self.assertEqual(out["total"], 1)
        self.assertEqual(out["in_progress"], 1)


if __name__ == "__main__":
    unittest.main()
