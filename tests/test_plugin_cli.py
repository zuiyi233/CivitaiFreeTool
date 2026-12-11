# -*- coding: utf-8 -*-
"""CFT 体检 CLI 回归：输入识别、请求形状、退出码、落盘。不联网（stub urlopen）。"""
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "cft_health_cli.py"


def _load_cli():
    spec = importlib.util.spec_from_file_location("cft_health_cli", CLI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CliTests(unittest.TestCase):
    def setUp(self):
        self.cli = _load_cli()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.calls = []
        self.reply = {"ok": True, "problems": 1, "counts": {"alias": 1, "ok": 2},
                      "markdown": "# 报告\n\n- 缺失\n", "json": {"problems": 1}}
        self.status = 200
        self._orig = urllib.request.urlopen

        def fake(req, timeout=None):
            self.calls.append((req.full_url, json.loads(req.data.decode("utf-8")), timeout))
            if self.status >= 400:
                raise urllib.error.HTTPError(req.full_url, self.status, "boom", {}, io.BytesIO(b'{"msg":"no"}'))
            return _Resp(json.dumps(self.reply).encode("utf-8"))

        urllib.request.urlopen = fake
        self.addCleanup(setattr, urllib.request, "urlopen", self._orig)

    def _write(self, payload, name="wf.json"):
        path = self.root / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_workflow_payload_and_files(self):
        path = self._write({"nodes": [{"id": 1, "type": "LoraLoader"}]})
        out = self.root / "r.md"
        js = self.root / "r.json"
        code = self.cli.main([path, "--out", str(out), "--json", str(js), "--quiet"])
        self.assertEqual(code, 0)
        url, payload, _timeout = self.calls[0]
        self.assertTrue(url.endswith("/cft/report"))
        self.assertIn("workflow", payload)
        self.assertEqual(payload["meta"]["workflow"], "wf.json")
        self.assertIn("# 报告", out.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(js.read_text(encoding="utf-8")), {"problems": 1})

    def test_prompt_payload(self):
        path = self._write({"1": {"class_type": "LoraLoader", "inputs": {}}}, "prompt.json")
        self.cli.main([path, "--quiet"])
        _url, payload, _timeout = self.calls[0]
        self.assertIn("prompt", payload)
        self.assertNotIn("workflow", payload)

    def test_strict_exit_code(self):
        path = self._write({"nodes": []})
        self.assertEqual(self.cli.main([path, "--strict", "--quiet"]), 1)
        self.reply["problems"] = 0
        self.assertEqual(self.cli.main([path, "--strict", "--quiet"]), 0)

    def test_server_error_exit_code(self):
        self.status = 404
        path = self._write({"nodes": []})
        self.assertEqual(self.cli.main([path, "--quiet"]), 2)

    def test_bad_input_exit_code(self):
        path = self._write([1, 2, 3], "bad.json")
        self.assertEqual(self.cli.main([path, "--quiet"]), 2)
        self.assertEqual(self.calls, [])

    def test_missing_file_exit_code(self):
        self.assertEqual(self.cli.main([str(self.root / "nope.json"), "--quiet"]), 2)


if __name__ == "__main__":
    unittest.main()
