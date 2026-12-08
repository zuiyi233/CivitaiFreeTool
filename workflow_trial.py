# -*- coding: utf-8 -*-
"""工作流试跑对照台：标准 txt2img A/B 图，提交本机 ComfyUI 并取回输出。

只读 ComfyUI 的 /system_stats、/prompt、/history、/view；不安装节点、不改工作流。
网络层通过 opener 注入，单元测试用假 HTTP；轮询支持取消与超时。
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

MAX_TEXT = 4000
MAX_IMAGES = 8
MAX_IMAGE_BYTES = 64 * 1024 * 1024
POLL_INTERVAL = 1.0
POLL_TIMEOUT = 900
_SAMPLER_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
_BASE_RE = re.compile(r"^https?://[^\s/]+", re.I)

LABELS = ("a", "b")
VARIANT_LABELS = ("a", "b", "c", "d", "e", "f")
MIN_VARIANTS = 2
MAX_VARIANTS = 6
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"


class TrialError(Exception):
    """可展示给用户的试跑错误。"""


class TrialCancelled(TrialError):
    pass


def _text(value, limit=MAX_TEXT):
    return str(value if value is not None else "").strip()[:limit]


def _number(value, default, low, high, name):
    try:
        number = float(default if value is None or value == "" else value)
    except (TypeError, ValueError, OverflowError):
        raise TrialError("%s 不是数字" % name)
    if not (low <= number <= high):
        raise TrialError("%s 超出范围（%s–%s）" % (name, low, high))
    return number


def _whole(value, default, low, high, name):
    number = _number(value, default, low, high, name)
    if int(number) != number:
        raise TrialError("%s 必须是整数" % name)
    return int(number)


def _sampler(value, default, name):
    text = _text(value or default, 40)
    if not _SAMPLER_RE.match(text):
        raise TrialError("%s 只能包含字母、数字、下划线与短横线" % name)
    return text


def _params(raw, base):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "seed": _whole(raw.get("seed", base["seed"]), base["seed"], 0, 2 ** 63 - 1, "seed"),
        "steps": _whole(raw.get("steps", base["steps"]), base["steps"], 1, 150, "steps"),
        "cfg": round(_number(raw.get("cfg", base["cfg"]), base["cfg"], 0, 30, "cfg"), 3),
        "lora_strength": round(_number(raw.get("lora_strength", base["lora_strength"]),
                                       base["lora_strength"], -4, 4, "LoRA 权重"), 3),
    }


def normalize(payload):
    """校验 RPC 入参并补齐默认值；失败抛 TrialError（调用方转成 ok:false）。"""
    payload = payload if isinstance(payload, dict) else {}
    base_url = _text(payload.get("base_url"), 300).rstrip("/")
    if not base_url:
        base_url = "http://127.0.0.1:8188"
    if not _BASE_RE.match(base_url):
        raise TrialError("ComfyUI 地址必须是 http(s):// 开头")
    checkpoint = _text(payload.get("checkpoint"), 300)
    if not checkpoint:
        raise TrialError("请填写 ComfyUI 里的 checkpoint 名称")
    lora_name = _text(payload.get("lora_name"), 300)
    width = _whole(payload.get("width", 512), 512, 64, 2048, "宽度")
    height = _whole(payload.get("height", 512), 512, 64, 2048, "高度")
    if width % 8 or height % 8:
        raise TrialError("宽高必须是 8 的倍数")
    common = {"seed": 1, "steps": 20, "cfg": 7.0, "lora_strength": 1.0}
    raw_variants = payload.get("variants")
    if raw_variants is not None:
        if not isinstance(raw_variants, list) or not (MIN_VARIANTS <= len(raw_variants) <= MAX_VARIANTS):
            raise TrialError("试跑组数必须是 %d–%d 组" % (MIN_VARIANTS, MAX_VARIANTS))
        variants, seen = [], set()
        for index, raw in enumerate(raw_variants):
            if not isinstance(raw, dict):
                raise TrialError("第 %d 组参数必须是对象" % (index + 1))
            label = _text(raw.get("label"), 20) or VARIANT_LABELS[index]
            if label not in VARIANT_LABELS or label in seen:
                raise TrialError("第 %d 组标签无效或重复" % (index + 1))
            seen.add(label)
            variants.append({"label": label,
                             **_params(raw, dict(common, seed=index + 1))})
    else:
        a = _params(payload.get("a"), common)
        b = _params(payload.get("b"), dict(common, seed=2, lora_strength=0.6 if lora_name else 1.0))
        variants = [{"label": "a", **a}, {"label": "b", **b}]
    params_by_label = {item["label"]: {key: item[key] for key in
                                       ("seed", "steps", "cfg", "lora_strength")}
                       for item in variants}
    return {
        "base_url": base_url,
        "checkpoint": checkpoint,
        "lora_name": lora_name,
        "positive": _text(payload.get("positive")),
        "negative": _text(payload.get("negative")),
        "width": width, "height": height,
        "sampler": _sampler(payload.get("sampler"), "euler", "sampler"),
        "scheduler": _sampler(payload.get("scheduler"), "normal", "scheduler"),
        "labels": [item["label"] for item in variants],
        "variants": variants,
        "a": params_by_label.get("a") or params_by_label[list(params_by_label)[0]],
        "b": params_by_label.get("b") or params_by_label[list(params_by_label)[1]],
    }


def build_graph(params):
    """标准 checkpoint txt2img 图；有 LoRA 时把模型/CLIP 接到 LoraLoader。"""
    params = params if isinstance(params, dict) else {}
    checkpoint = _text(params.get("checkpoint"), 300)
    if not checkpoint:
        raise TrialError("checkpoint 不能为空")
    lora_name = _text(params.get("lora_name"), 300)
    positive = _text(params.get("positive"))
    negative = _text(params.get("negative"))
    width = _whole(params.get("width", 512), 512, 64, 2048, "宽度")
    height = _whole(params.get("height", 512), 512, 64, 2048, "高度")
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "5": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode",
              "inputs": {"text": positive, "clip": ["2", 1]}},
        "7": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative, "clip": ["2", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0],
                         "filename_prefix": _text(params.get("filename_prefix"), 120) or "cft_trial"}},
    }
    model_src = ["1", 0]
    clip_src = ["2", 1]
    if lora_name:
        strength = round(_number(params.get("lora_strength", 1.0), 1.0, -4, 4, "LoRA 权重"), 3)
        graph["10"] = {"class_type": "LoraLoader",
                       "inputs": {"model": ["1", 0], "clip": ["2", 1],
                                  "lora_name": lora_name,
                                  "strength_model": strength, "strength_clip": strength}}
        model_src = ["10", 0]
        clip_src = ["10", 1]
    graph["6"]["inputs"]["clip"] = clip_src
    graph["7"]["inputs"]["clip"] = clip_src
    graph["3"] = {"class_type": "KSampler", "inputs": {
        "model": model_src,
        "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
        "seed": _whole(params.get("seed", 1), 1, 0, 2 ** 63 - 1, "seed"),
        "steps": _whole(params.get("steps", 20), 20, 1, 150, "steps"),
        "cfg": round(_number(params.get("cfg", 7.0), 7.0, 0, 30, "cfg"), 3),
        "sampler_name": _sampler(params.get("sampler"), "euler", "sampler"),
        "scheduler": _sampler(params.get("scheduler"), "normal", "scheduler"),
        "denoise": 1.0,
    }}
    graph["8"]["inputs"]["samples"] = ["3", 0]
    return graph


def pair_graphs(params):
    """一次返回 A/B 两张图的图结构；错误在提交前就暴露。"""
    params = params if isinstance(params, dict) else {}
    out = {}
    for label in LABELS:
        item = dict(params)
        item.update(params.get(label) or {})
        item["filename_prefix"] = "cft_trial_%s" % label
        out[label] = build_graph(item)
    return out


def new_record(trial_id, model_path, params):
    now = int(time.time())
    variants = [dict(item) for item in (params.get("variants") or [])
                if isinstance(item, dict) and item.get("label")]
    labels = [item["label"] for item in variants] or list(LABELS)
    params_by_label = {item["label"]: {key: item.get(key) for key in
                                       ("seed", "steps", "cfg", "lora_strength")}
                       for item in variants}
    if not params_by_label:
        params_by_label = {label: dict(params.get(label) or {}) for label in LABELS}
    return {
        "id": str(trial_id), "created_at": now, "started_at": now, "finished_at": 0,
        "status": STATUS_RUNNING, "stage": "starting", "error": "",
        "model": _text(model_path, 1000), "base_url": params.get("base_url", ""),
        "params": params_by_label,
        "variants": variants or [{"label": label, **params_by_label[label]} for label in labels],
        "shared": {key: params.get(key) for key in
                   ("checkpoint", "lora_name", "positive", "negative",
                    "width", "height", "sampler", "scheduler")},
        "prompts": {}, "images": {label: [] for label in labels},
    }


def save_record(out_dir, record):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "trial.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def list_runs(root, limit=20):
    rows = []
    try:
        names = os.listdir(root)
    except OSError:
        return rows
    for name in names:
        path = os.path.join(root, name, "trial.json")
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            rows.append(data)
    rows.sort(key=lambda row: int(row.get("created_at") or 0), reverse=True)
    return rows[:max(1, int(limit or 20))]


class ComfyClient:
    """ComfyUI HTTP 客户端；opener 可注入（测试用假 HTTP）。"""

    def __init__(self, base_url, opener=None, timeout=15):
        base = _text(base_url, 300).rstrip("/")
        if not _BASE_RE.match(base):
            raise TrialError("ComfyUI 地址必须是 http(s):// 开头")
        self.base = base
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout
        self.client_id = uuid.uuid4().hex

    def _open(self, path, payload=None):
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            return self.opener(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(400).decode("utf-8", "replace")
            except (OSError, AttributeError):
                pass
            raise TrialError("ComfyUI 返回 HTTP %s：%s" % (exc.code, detail[:200] or path))
        except (urllib.error.URLError, OSError) as exc:
            raise TrialError("ComfyUI 不可用：%s" % str(getattr(exc, "reason", exc))[:200])

    @staticmethod
    def _json(response):
        try:
            raw = response.read()
        except (OSError, AttributeError) as exc:
            raise TrialError("ComfyUI 响应读取失败：%s" % str(exc)[:160])
        finally:
            try:
                response.close()
            except (OSError, AttributeError):
                pass
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, AttributeError):
            raise TrialError("ComfyUI 返回了非 JSON 响应")

    def available(self):
        data = self._json(self._open("/system_stats"))
        if not isinstance(data, dict):
            raise TrialError("ComfyUI 未返回状态")
        devices = data.get("devices") if isinstance(data.get("devices"), list) else []
        return {"ok": True, "devices": [str((d or {}).get("name") or "")
                                        for d in devices if isinstance(d, dict)][:8]}

    def submit(self, graph):
        data = self._json(self._open("/prompt", {"prompt": graph, "client_id": self.client_id}))
        if not isinstance(data, dict):
            raise TrialError("ComfyUI 未返回 prompt_id")
        if data.get("error"):
            raise TrialError("ComfyUI 拒绝提交：%s" % str(data.get("error"))[:200])
        prompt_id = str(data.get("prompt_id") or "")
        if not prompt_id:
            raise TrialError("ComfyUI 未返回 prompt_id")
        return prompt_id

    def history(self, prompt_id):
        data = self._json(self._open("/history/" + urllib.parse.quote(str(prompt_id), safe="")))
        if not isinstance(data, dict):
            return None
        entry = data.get(str(prompt_id))
        return entry if isinstance(entry, dict) else None

    def queue_ids(self):
        """返回 /queue 里正在运行与排队中的 prompt_id；读不到就返回空集合。"""
        data = self._json(self._open("/queue"))
        if not isinstance(data, dict):
            return set()
        ids = set()
        for key in ("queue_running", "queue_pending"):
            rows = data.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, (list, tuple)) and len(row) > 1:
                    ids.add(str(row[1]))
        return ids

    def view(self, image):
        image = image if isinstance(image, dict) else {}
        name = _text(image.get("filename"), 400)
        if not name:
            raise TrialError("输出图片缺少文件名")
        query = urllib.parse.urlencode({
            "filename": name, "subfolder": _text(image.get("subfolder"), 400),
            "type": _text(image.get("type"), 40) or "output"})
        response = self._open("/view?" + query)
        try:
            data = response.read(MAX_IMAGE_BYTES + 1)
        except (OSError, AttributeError) as exc:
            raise TrialError("输出图片读取失败：%s" % str(exc)[:160])
        finally:
            try:
                response.close()
            except (OSError, AttributeError):
                pass
        if len(data) > MAX_IMAGE_BYTES:
            raise TrialError("输出图片超过 %d MB" % (MAX_IMAGE_BYTES // 1024 // 1024))
        return data


def output_images(entry):
    outputs = entry.get("outputs") if isinstance(entry, dict) else None
    if not isinstance(outputs, dict):
        return []
    images = []
    for node in outputs.values():
        if not isinstance(node, dict):
            continue
        for image in node.get("images") or []:
            if isinstance(image, dict) and image.get("filename"):
                images.append(image)
                if len(images) >= MAX_IMAGES:
                    return images
    return images


def _error_text(entry):
    status = entry.get("status") if isinstance(entry, dict) else None
    if isinstance(status, dict):
        messages = status.get("messages")
        if isinstance(messages, list):
            texts = [str(item[1])[:160] for item in messages
                     if isinstance(item, (list, tuple)) and len(item) > 1]
            if texts:
                return "；".join(texts)[:400]
        if status.get("status_str"):
            return str(status["status_str"])[:200]
    return "ComfyUI 执行失败"


def variant_graphs(record):
    """按记录里的 variants 生成图；旧记录没有 variants 时退回 A/B。"""
    shared = dict(record.get("shared") or {})
    variants = [item for item in (record.get("variants") or []) if isinstance(item, dict)]
    if not variants:
        params = record.get("params") or {}
        variants = [{"label": label, **(params.get(label) or {})} for label in LABELS]
    graphs = {}
    for item in variants:
        label = str(item.get("label") or "")
        if not label:
            continue
        merged = dict(shared)
        for key in ("seed", "steps", "cfg", "lora_strength"):
            if key in item:
                merged[key] = item[key]
        merged["filename_prefix"] = "cft_trial_%s" % label
        graphs[label] = build_graph(merged)
    return graphs


def _entry_error(entry):
    status = entry.get("status") if isinstance(entry, dict) else None
    if isinstance(status, dict) and status.get("status_str") == "error":
        raise TrialError(_error_text(entry))


def _poll_entry(client, prompt_id, cancel=None, poll_interval=POLL_INTERVAL,
                timeout=POLL_TIMEOUT):
    """轮询一个已提交 prompt 直到有输出；超时返回 None，错误直接抛出。"""
    deadline = time.time() + max(1, timeout)
    while time.time() < deadline:
        if cancel is not None and cancel.is_set():
            raise TrialCancelled("已取消")
        entry = client.history(prompt_id)
        if entry and entry.get("outputs"):
            return entry
        _entry_error(entry or {})
        if poll_interval:
            time.sleep(poll_interval)
    return None


def _resume_entry(client, prompt_id, cancel=None, poll_interval=POLL_INTERVAL,
                  timeout=POLL_TIMEOUT):
    """接续已提交 prompt：还在队列就等；ComfyUI 已丢失就返回 None 让调用方重提。"""
    queued = None
    queue_fn = getattr(client, "queue_ids", None)
    if callable(queue_fn):
        try:
            queued = queue_fn()
        except TrialError:
            queued = None
    if queued is not None and prompt_id not in queued:
        entry = client.history(prompt_id)
        if entry and entry.get("outputs"):
            return entry
        if entry:
            _entry_error(entry)
            raise TrialError("ComfyUI 已结束该任务但没有输出图")
        return None
    return _poll_entry(client, prompt_id, cancel=cancel,
                       poll_interval=poll_interval, timeout=timeout)


def _store_images(record, label, out_dir, images, client):
    """把输出图写入 trial 目录；已有同名文件不重复写，也不重复记入记录。"""
    saved = record["images"].setdefault(label, [])
    present = set()
    for name in saved:
        base = os.path.basename(str(name))
        if base and os.path.isfile(os.path.join(out_dir, base)):
            present.add(base)
    kept = [name for name in saved if name in present]
    for index, image in enumerate(images):
        ext = os.path.splitext(_text(image.get("filename"), 200))[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp"):
            ext = ".png"
        name = "%s_%02d%s" % (label, index + 1, ext)
        if name in present:
            continue
        data = client.view(image)
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(data)
        present.add(name)
        kept.append(name)
    record["images"][label] = kept


def run_pair(record, client, out_dir, cancel=None, on_progress=None,
             poll_interval=POLL_INTERVAL, timeout=POLL_TIMEOUT, resume=False):
    """顺序跑各变体：提交 → 轮询 → 取图；record 原地更新并落盘。

    resume=True 时接续同一份记录：已有输出图跳过，已提交 prompt 先查
    /queue 与 /history；ComfyUI 已丢失该 prompt 才重新提交。
    """
    record.setdefault("prompts", {})
    record.setdefault("images", {})
    if resume:
        record["status"] = STATUS_RUNNING
        record["stage"] = "resuming"
        record["error"] = ""
        record["finished_at"] = 0
        record["resume_count"] = int(record.get("resume_count") or 0) + 1
        record["last_resumed_at"] = int(time.time())
        save_record(out_dir, record)
    graphs = variant_graphs(record)
    labels = [label for label in graphs]
    for label in labels:
        if cancel is not None and cancel.is_set():
            raise TrialCancelled("已取消")
        saved = [name for name in (record["images"].get(label) or [])
                 if os.path.isfile(os.path.join(out_dir, os.path.basename(str(name))))]
        record["images"][label] = saved
        if saved:
            record["stage"] = "done_" + label
            save_record(out_dir, record)
            if on_progress:
                on_progress(record)
            continue
        prompt_id = str(record["prompts"].get(label) or "")
        entry = None
        if resume and prompt_id:
            record["stage"] = "resume_wait_" + label
            save_record(out_dir, record)
            entry = _resume_entry(client, prompt_id, cancel=cancel,
                                  poll_interval=poll_interval, timeout=timeout)
            if entry is None:
                record["prompts"].pop(label, None)
                prompt_id = ""
        if not prompt_id:
            record["stage"] = "submit_" + label
            save_record(out_dir, record)
            prompt_id = client.submit(graphs[label])
            record["prompts"][label] = prompt_id
        record["stage"] = "wait_" + label
        save_record(out_dir, record)
        if on_progress:
            on_progress(record)
        if entry is None:
            entry = _poll_entry(client, prompt_id, cancel=cancel,
                                poll_interval=poll_interval, timeout=timeout)
        if entry is None:
            raise TrialError("等待 ComfyUI 输出超时（%d 秒）" % int(timeout))
        images = output_images(entry)
        if not images:
            raise TrialError("ComfyUI 没有返回输出图")
        _store_images(record, label, out_dir, images, client)
        record["stage"] = "done_" + label
        save_record(out_dir, record)
        if on_progress:
            on_progress(record)
    record["status"] = STATUS_DONE
    record["stage"] = "done"
    record["finished_at"] = int(time.time())
    save_record(out_dir, record)
    if on_progress:
        on_progress(record)
    return record
