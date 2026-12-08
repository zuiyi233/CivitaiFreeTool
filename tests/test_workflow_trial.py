# -*- coding: utf-8 -*-
"""工作流试跑：图构造、参数校验、HTTP 分支、A/B 取图与取消。"""
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import workflow_trial


class FakeResponse:
    def __init__(self, payload=b"{}"):
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.closed = False

    def read(self, size=None):
        return self.payload if size is None else self.payload[:size]

    def close(self):
        self.closed = True


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.calls.append((url, request.data))
        if url.endswith("/system_stats"):
            return FakeResponse({"devices": [{"name": "RTX"}]})
        if url.endswith("/prompt"):
            return FakeResponse({"prompt_id": "p1"})
        if "/history/p1" in url:
            return FakeResponse({"p1": {"outputs": {"9": {"images": [
                {"filename": "out.png", "subfolder": "", "type": "output"}]}}}})
        if url.endswith("/queue"):
            return FakeResponse({"queue_running": [[0, "p1"]], "queue_pending": []})
        if "/view?" in url:
            return FakeResponse(b"png-bytes")
        return FakeResponse({})


class TrialTests(unittest.TestCase):
    def params(self, **extra):
        base = {"checkpoint": "sdxl.safetensors", "positive": "cat", "negative": "bad",
                "lora_name": "cat.safetensors", "width": 512, "height": 512,
                "a": {"seed": 1, "steps": 20, "cfg": 7, "lora_strength": 1.0},
                "b": {"seed": 2, "steps": 28, "cfg": 6, "lora_strength": 0.5}}
        base.update(extra)
        return base

    def test_normalize_defaults_and_rejects(self):
        params = workflow_trial.normalize(self.params())
        self.assertEqual(params["base_url"], "http://127.0.0.1:8188")
        self.assertEqual(params["a"]["steps"], 20)
        self.assertEqual(params["b"]["steps"], 28)
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize({"checkpoint": ""})
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(base_url="ftp://x"))
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(a={"steps": 0}))
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(width=500))

    def test_normalize_variants_matrix(self):
        params = workflow_trial.normalize(self.params(variants=[
            {"label": "a", "seed": 1, "steps": 20, "cfg": 7, "lora_strength": 1},
            {"label": "b", "seed": 2, "steps": 24, "cfg": 6.5, "lora_strength": 0.75},
            {"label": "c", "seed": 3, "steps": 28, "cfg": 6, "lora_strength": 0.5},
        ]))
        self.assertEqual(params["labels"], ["a", "b", "c"])
        self.assertEqual([item["seed"] for item in params["variants"]], [1, 2, 3])
        self.assertEqual(params["b"]["steps"], 24)
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(variants=[{"seed": 1}]))
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(variants=[{"label": "a"}] * 7))
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.normalize(self.params(variants=[{"label": "a"}, {"label": "a"}]))

    def test_run_variants_writes_each_column(self):
        params = workflow_trial.normalize(self.params(variants=[
            {"seed": 1}, {"seed": 2}, {"seed": 3}, {"seed": 4},
        ]))
        with TemporaryDirectory() as folder:
            record = workflow_trial.new_record("t1", "m.safetensors", params)
            self.assertEqual([item["label"] for item in record["variants"]], ["a", "b", "c", "d"])
            workflow_trial.run_pair(record, workflow_trial.ComfyClient(
                params["base_url"], opener=FakeHTTP()), folder, poll_interval=0)
            for label in ("a", "b", "c", "d"):
                self.assertEqual(len(record["images"][label]), 1, label)
                self.assertTrue(os.path.isfile(os.path.join(folder, record["images"][label][0])))
            saved = json.loads((Path(folder) / "trial.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved["variants"]), 4)
            self.assertEqual(len(saved["images"]), 4)
            self.assertEqual(saved["status"], workflow_trial.STATUS_DONE)

    def test_build_graph_with_and_without_lora(self):
        graph = workflow_trial.build_graph(self.params(**{"seed": 3, "steps": 20,
                                                          "cfg": 7, "lora_strength": 0.8}))
        self.assertEqual(graph["1"]["class_type"], "CheckpointLoaderSimple")
        self.assertEqual(graph["10"]["class_type"], "LoraLoader")
        self.assertEqual(graph["3"]["inputs"]["model"], ["10", 0])
        self.assertEqual(graph["6"]["inputs"]["clip"], ["10", 1])
        self.assertEqual(graph["3"]["inputs"]["seed"], 3)
        self.assertEqual(graph["3"]["inputs"]["steps"], 20)
        self.assertEqual(graph["3"]["inputs"]["sampler_name"], "euler")
        plain = workflow_trial.build_graph({"checkpoint": "a.safetensors", "seed": 1})
        self.assertNotIn("10", plain)
        self.assertEqual(plain["3"]["inputs"]["model"], ["1", 0])
        self.assertEqual(plain["8"]["inputs"]["samples"], ["3", 0])

    def test_pair_graphs_use_ab_params(self):
        params = workflow_trial.normalize(self.params())
        graphs = workflow_trial.pair_graphs(dict(params))
        self.assertEqual(graphs["a"]["3"]["inputs"]["seed"], 1)
        self.assertEqual(graphs["b"]["3"]["inputs"]["seed"], 2)
        self.assertEqual(graphs["a"]["9"]["inputs"]["filename_prefix"], "cft_trial_a")
        self.assertEqual(graphs["b"]["9"]["inputs"]["filename_prefix"], "cft_trial_b")

    def test_comfy_client_http_paths(self):
        http = FakeHTTP()
        client = workflow_trial.ComfyClient("http://127.0.0.1:8188", opener=http)
        self.assertEqual(client.available()["devices"], ["RTX"])
        graph = workflow_trial.build_graph({"checkpoint": "a.safetensors"})
        self.assertEqual(client.submit(graph), "p1")
        prompt_call = [call for call in http.calls if call[0].endswith("/prompt")][0]
        self.assertEqual(json.loads(prompt_call[1].decode())["prompt"], graph)
        self.assertTrue(client.history("p1")["outputs"])
        self.assertEqual(client.queue_ids(), {"p1"})
        self.assertEqual(client.view({"filename": "out.png"}), b"png-bytes")
        self.assertIn("/view?", http.calls[-1][0])

    def test_unavailable_is_clear(self):
        def boom(request, timeout=None):
            raise workflow_trial.urllib.error.URLError("refused")
        client = workflow_trial.ComfyClient("http://127.0.0.1:8188", opener=boom)
        with self.assertRaises(workflow_trial.TrialError) as ctx:
            client.available()
        self.assertIn("不可用", str(ctx.exception))
        with self.assertRaises(workflow_trial.TrialError):
            workflow_trial.ComfyClient("127.0.0.1:8188")

    def test_run_pair_writes_images_and_record(self):
        class FakeClient:
            def __init__(self):
                self.prompts = []

            def submit(self, graph):
                self.prompts.append(graph)
                return "p%d" % len(self.prompts)

            def history(self, prompt_id):
                return {"outputs": {"9": {"images": [{"filename": "out.png"}]}}}

            def view(self, image):
                return b"img-" + str(image["filename"]).encode()

        with TemporaryDirectory() as tmp:
            params = workflow_trial.normalize(self.params())
            record = workflow_trial.new_record("t1", "D:/m/a.safetensors", params)
            client = FakeClient()
            workflow_trial.run_pair(record, client, tmp, poll_interval=0)
            self.assertEqual(record["status"], workflow_trial.STATUS_DONE)
            self.assertEqual(len(client.prompts), 2)
            self.assertEqual(client.prompts[0]["3"]["inputs"]["seed"], 1)
            self.assertEqual(client.prompts[1]["3"]["inputs"]["seed"], 2)
            self.assertEqual(record["images"]["a"], ["a_01.png"])
            self.assertEqual(record["images"]["b"], ["b_01.png"])
            with open(os.path.join(tmp, "a_01.png"), "rb") as fh:
                self.assertEqual(fh.read(), b"img-out.png")
            saved = json.loads(Path(tmp, "trial.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["params"]["b"]["steps"], 28)

    def test_resume_skips_saved_image_and_reuses_prompt(self):
        class ResumeClient:
            def __init__(self):
                self.submitted = []
                self.viewed = []

            def submit(self, graph):
                self.submitted.append(graph)
                return "new"

            def queue_ids(self):
                return {"p9"}

            def history(self, prompt_id):
                assert prompt_id == "p9"
                return {"outputs": {"9": {"images": [{"filename": "out.png"}]}}}

            def view(self, image):
                self.viewed.append(image["filename"])
                return b"resumed"

        with TemporaryDirectory() as tmp:
            params = workflow_trial.normalize(self.params())
            record = workflow_trial.new_record("t9", "", params)
            Path(tmp, "a_01.png").write_bytes(b"already")
            record["images"]["a"] = ["a_01.png"]
            record["prompts"]["b"] = "p9"
            record["stage"] = "wait_b"
            record["status"] = workflow_trial.STATUS_RUNNING
            client = ResumeClient()
            workflow_trial.run_pair(record, client, tmp, poll_interval=0, resume=True)
            self.assertEqual(client.submitted, [])
            self.assertEqual(client.viewed, ["out.png"])
            self.assertEqual(record["images"]["a"], ["a_01.png"])
            self.assertEqual(record["images"]["b"], ["b_01.png"])
            self.assertEqual(record["resume_count"], 1)
            self.assertEqual(record["status"], workflow_trial.STATUS_DONE)
            with open(os.path.join(tmp, "a_01.png"), "rb") as fh:
                self.assertEqual(fh.read(), b"already")
            with open(os.path.join(tmp, "b_01.png"), "rb") as fh:
                self.assertEqual(fh.read(), b"resumed")

    def test_resume_resubmits_prompt_lost_by_comfy(self):
        class LostClient:
            def __init__(self):
                self.submitted = []
                self.histories = []

            def submit(self, graph):
                self.submitted.append(graph)
                return "new-p%d" % len(self.submitted)

            def queue_ids(self):
                return set()

            def history(self, prompt_id):
                self.histories.append(prompt_id)
                if prompt_id == "lost":
                    return None
                return {"outputs": {"9": {"images": [{"filename": "out.png"}]}}}

            def view(self, image):
                return b"fresh"

        with TemporaryDirectory() as tmp:
            params = workflow_trial.normalize(self.params())
            record = workflow_trial.new_record("t10", "", params)
            record["prompts"]["a"] = "lost"
            client = LostClient()
            workflow_trial.run_pair(record, client, tmp, poll_interval=0, resume=True)
            self.assertEqual(len(client.submitted), 2)
            self.assertEqual(record["prompts"]["a"], "new-p1")
            self.assertEqual(record["prompts"]["b"], "new-p2")
            self.assertEqual(record["status"], workflow_trial.STATUS_DONE)

    def test_run_pair_cancel_and_timeout(self):
        class NullClient:
            def submit(self, graph):
                return "p1"

            def history(self, prompt_id):
                return None

            def view(self, image):
                return b""

        with TemporaryDirectory() as tmp:
            params = workflow_trial.normalize(self.params())
            record = workflow_trial.new_record("t2", "", params)
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(workflow_trial.TrialCancelled):
                workflow_trial.run_pair(record, NullClient(), tmp, cancel=cancel, poll_interval=0)

        with TemporaryDirectory() as tmp:
            record = workflow_trial.new_record("t3", "", workflow_trial.normalize(self.params()))
            with self.assertRaises(workflow_trial.TrialError) as ctx:
                workflow_trial.run_pair(record, NullClient(), tmp, poll_interval=0, timeout=0.01)
            self.assertIn("超时", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
