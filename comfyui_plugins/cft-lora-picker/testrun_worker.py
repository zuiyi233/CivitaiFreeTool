# -*- coding: utf-8 -*-
"""批量试跑：执行端 Worker（拉取任务 → 提交本地 ComfyUI → 等结果 → 落盘/上传 → 回报）。"""

import hashlib
import json
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import testrun_templates
    from .testrun_store import (HEARTBEAT_EVERY, JOB_TIMEOUT, POLL_INTERVAL, _json_bytes, _now,
                                _safe_name, _safe_stem, lora_key)
except ImportError:
    import testrun_templates
    from testrun_store import (HEARTBEAT_EVERY, JOB_TIMEOUT, POLL_INTERVAL, _json_bytes, _now,
                               _safe_name, _safe_stem, lora_key)


# ---------------------------------------------------------------- Worker

def _error_text(entry):
    status = entry.get("status") if isinstance(entry, dict) else {}
    messages = status.get("messages") if isinstance(status, dict) else None
    lines = []
    for msg in messages if isinstance(messages, list) else []:
        if isinstance(msg, (list, tuple)) and len(msg) >= 2 and msg[0] == "execution_error":
            data = msg[1] if isinstance(msg[1], dict) else {}
            lines.append("节点 %s(%s): %s %s" % (
                data.get("node_id"), data.get("node_type"), data.get("exception_type") or "",
                data.get("exception_message") or ""))
    if not lines:
        lines.append(json.dumps(status, ensure_ascii=False, default=str)[:600])
    return "；".join(lines)[:600]


class Worker:
    """执行端：拉取任务 → 提交本地 ComfyUI → 等结果 → 落盘/上传 → 回报。"""

    def __init__(self, store, comfy_base, node_id, node_name="", output_dir="", results_dir="",
                 lora_cache_dir="", yield_to_manual=True, poll_interval=POLL_INTERVAL,
                 timeout=JOB_TIMEOUT, log=None, lora_lookup=None, capabilities_fn=None,
                 sleep=time.sleep, lora_cache_gb=0):
        self.store = store
        self.comfy_base = str(comfy_base or "http://127.0.0.1:8188").rstrip("/")
        self.node_id = str(node_id or "")
        self.node_name = str(node_name or "")
        self.output_dir = output_dir
        self.results_dir = results_dir
        self.lora_cache_dir = lora_cache_dir
        self.yield_to_manual = bool(yield_to_manual)
        self.poll_interval = float(poll_interval or POLL_INTERVAL)
        self.timeout = float(timeout or JOB_TIMEOUT)
        self.log = log or (lambda *a: None)
        self.lora_lookup = lora_lookup
        self.capabilities_fn = capabilities_fn
        self.sleep = sleep
        self.lora_cache_gb = float(lora_cache_gb or 0)

    # ---- HTTP ----

    def _get_json(self, path, timeout=10.0):
        with urllib.request.urlopen(self.comfy_base + path, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def _get_bytes(self, path, timeout=60.0):
        with urllib.request.urlopen(self.comfy_base + path, timeout=timeout) as resp:
            return resp.read()

    def _post_json(self, path, payload, timeout=30.0):
        req = urllib.request.Request(
            self.comfy_base + path, data=_json_bytes(payload),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4000).decode("utf-8", "replace")
            except Exception:
                pass
            raise RuntimeError("ComfyUI %s -> HTTP %s %s" % (path, exc.code, detail[:500]))

    # ---- 主流程 ----

    def _comfy_busy(self):
        try:
            data = self._get_json("/queue", timeout=5.0)
        except Exception:
            return True
        return bool(data.get("queue_running") or data.get("queue_pending"))

    def tick(self):
        if self.yield_to_manual and self._comfy_busy():
            return False
        caps = self.capabilities_fn() if self.capabilities_fn else {"families": [], "models": {}}
        jobs = self.store.claim_jobs(self.node_id, 1, caps.get("families") or [],
                                     caps.get("models") or {})
        if not jobs:
            return False
        self.execute(jobs[0])
        return True

    def execute(self, job):
        started = _now()
        try:
            run_id = str(job.get("run_id") or "")
            params = job.get("params") if isinstance(job.get("params"), dict) else {}
            template_id = str(job.get("template_id") or "")
            lora_name = str(job.get("lora_name") or "")
            if lora_name:
                lora_name = self._ensure_lora(job)
            prompt = str(job.get("prompt") or (params.get("prompts") or {}).get(
                job.get("prompt_key"), ""))
            job_params = dict(params)
            job_params["negative"] = job.get("negative") or params.get("negative") or ""
            stem = os.path.splitext(str(job.get("filename") or "out.png"))[0]
            graph = testrun_templates.build_graph(template_id, job_params, {
                "lora_name": lora_name, "prompt": prompt, "seed": job.get("seed"),
                "strength": job.get("strength"), "strength_clip": job.get("strength_clip"),
                "filename_prefix": "cft_test/%s/%s" % (run_id, stem)})
            prompt_id = self._submit(graph)
            entry = self._wait(prompt_id, job)
            image = self._extract_image(entry)
            saved = self._store_image(run_id, str(job.get("filename") or "out.png"), image)
            self.store.complete_job(job["id"], self.node_id, {
                "filename": saved["filename"], "image_sha256": saved["image_sha256"],
                "width": saved["width"], "height": saved["height"],
                "duration_ms": int((_now() - started) * 1000), "prompt_id": prompt_id})
        except Exception as exc:
            self.log("job %s failed: %s" % (job.get("id"), exc))
            try:
                self.store.fail_job(job["id"], self.node_id, str(exc)[:500])
            except Exception as exc2:
                self.log("fail_job %s: %s" % (job.get("id"), exc2))

    def _ensure_lora(self, job):
        name = str(job.get("lora_name") or "")
        full = self.lora_lookup(name) if self.lora_lookup else None
        if full:
            return name
        key = str(job.get("lora_key") or lora_key(name))
        if not self.lora_cache_dir:
            raise RuntimeError("LoRA 不在本机且未配置缓存目录：%s" % name)
        os.makedirs(self.lora_cache_dir, exist_ok=True)
        cache_name = "cfttest_%s_%s.safetensors" % (key[:12], _safe_stem(name)[:50])
        cache_path = os.path.join(self.lora_cache_dir, cache_name)
        if not os.path.isfile(cache_path):
            data = self.store.fetch_lora(key, name, self.node_id)
            tmp = cache_path + ".%d.part" % os.getpid()
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, cache_path)
            self._prune_lora_cache()
        return cache_name

    def _prune_lora_cache(self):
        """按 testrun_lora_cache_gb 上限淘汰最旧的按需拉取缓存（只动 cfttest_* 文件）。"""
        if self.lora_cache_gb <= 0 or not self.lora_cache_dir:
            return
        try:
            entries = []
            total = 0
            for name in os.listdir(self.lora_cache_dir):
                if not name.startswith("cfttest_"):
                    continue
                path = os.path.join(self.lora_cache_dir, name)
                if not os.path.isfile(path):
                    continue
                st = os.stat(path)
                entries.append((st.st_mtime, st.st_size, path))
                total += st.st_size
            limit = int(self.lora_cache_gb * (1 << 30))
            if total <= limit:
                return
            entries.sort()
            for _mtime, size, path in entries:
                if total <= limit:
                    break
                try:
                    os.remove(path)
                    total -= size
                except OSError:
                    pass
        except OSError:
            pass

    def _submit(self, graph):
        ack = self._post_json("/prompt", {"prompt": graph,
                                          "client_id": "cft-testrun-" + self.node_id})
        node_errors = ack.get("node_errors") if isinstance(ack, dict) else None
        prompt_id = str((ack or {}).get("prompt_id") or "")
        if node_errors or not prompt_id:
            raise RuntimeError("ComfyUI 拒绝工作流：%s" % json.dumps(
                node_errors or ack, ensure_ascii=False, default=str)[:500])
        return prompt_id

    def _wait(self, prompt_id, job):
        deadline = _now() + self.timeout
        last_hb = 0.0
        while _now() < deadline:
            try:
                data = self._get_json("/history/" + urllib.parse.quote(prompt_id), timeout=10.0)
            except Exception:
                data = {}
            entry = data.get(prompt_id) if isinstance(data, dict) else None
            if isinstance(entry, dict):
                status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
                if status.get("status_str") == "error":
                    raise RuntimeError(_error_text(entry))
                if entry.get("outputs") or status.get("completed"):
                    return entry
            if _now() - last_hb >= HEARTBEAT_EVERY:
                last_hb = _now()
                try:
                    hb = self.store.heartbeat(job["id"], self.node_id)
                except Exception:
                    hb = {}
                if isinstance(hb, dict) and hb.get("run_status") == "cancelled":
                    self._interrupt(prompt_id)
                    raise RuntimeError("已取消")
            self.sleep(self.poll_interval)
        self._interrupt(prompt_id)
        raise RuntimeError("生成超时（%ds）" % int(self.timeout))

    def _interrupt(self, prompt_id):
        try:
            self._post_json("/interrupt", {"prompt_id": prompt_id}, timeout=10.0)
        except Exception:
            pass

    @staticmethod
    def _extract_image(entry):
        outputs = entry.get("outputs") if isinstance(entry, dict) else None
        for node_out in (outputs or {}).values():
            if not isinstance(node_out, dict):
                continue
            images = node_out.get("images")
            if isinstance(images, list):
                for img in images:
                    if isinstance(img, dict) and img.get("filename"):
                        return img
        raise RuntimeError("ComfyUI 没有返回图片输出")

    def _store_image(self, run_id, filename, image):
        sub = str(image.get("subfolder") or "")
        fn = str(image.get("filename") or "")
        src = os.path.join(self.output_dir, sub, fn) if self.output_dir else ""
        target = os.path.join(self.results_dir, _safe_name(run_id), _safe_name(filename))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if src and os.path.isfile(src):
            if os.path.abspath(src) != os.path.abspath(target):
                try:
                    os.replace(src, target)
                except OSError:
                    shutil.copyfile(src, target)
                    try:
                        os.remove(src)
                    except OSError:
                        pass
        elif not os.path.isfile(target):
            query = urllib.parse.urlencode({"filename": fn, "subfolder": sub,
                                            "type": image.get("type") or "output"})
            data = self._get_bytes("/view?" + query)
            with open(target, "wb") as fh:
                fh.write(data)
        with open(target, "rb") as fh:
            data = fh.read()
        sha = hashlib.sha256(data).hexdigest()
        width = height = 0
        try:
            from PIL import Image
            with Image.open(target) as im:
                width, height = im.size
        except Exception:
            pass
        if hasattr(self.store, "upload_result"):
            self.store.upload_result(run_id, filename, data)
        return {"filename": filename, "image_sha256": sha, "width": width, "height": height}
