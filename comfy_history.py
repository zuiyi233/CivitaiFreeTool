# -*- coding: utf-8 -*-
"""ComfyUI 运行历史：只读 GET /history，解析状态/耗时/模型/输出并映射资源库。

不提交队列、不执行节点、不修改历史、不写磁盘；输出路径只接受 ComfyUI output 目录内的
文件名与相对子目录，拒绝绝对路径、盘符与 .. 越界。
"""
import json
import os
import re
import urllib.parse
import urllib.request

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ITEMS = 50
DEFAULT_ITEMS = 10
DEFAULT_TIMEOUT = 3.0
MAX_OUTPUTS = 200
MAX_MODELS = 20
MAX_ERROR = 300
MODEL_KEYS = ("ckpt_name", "lora_name", "vae_name", "unet_name", "clip_name",
              "control_net_name", "text_encoder", "style_model_name")
OUTPUT_KEYS = ("images", "gifs", "videos", "audio")

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def base_url(value):
    raw = _text(value, 2000)
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port is not None and not (1 <= port <= 65535):
        return ""
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc,
                                    parsed.path.rstrip("/"), "", ""))


def output_dir_for(cfg):
    try:
        import comfy_runtime
        root = str((comfy_runtime.discover_root(cfg or {}) or {}).get("root") or "")
    except Exception:
        root = ""
    if not root:
        return ""
    candidate = os.path.join(root, "output")
    return os.path.abspath(candidate) if os.path.isdir(candidate) else ""


def fetch(url, max_items=DEFAULT_ITEMS, timeout=DEFAULT_TIMEOUT):
    """GET /history；返回 {ok, url, data, error}，不重试、不写盘。"""
    base = base_url(url)
    if not base:
        return {"ok": False, "url": "", "data": None, "error": "ComfyUI 地址无效"}
    limit = max(1, min(MAX_ITEMS, _int(max_items, DEFAULT_ITEMS)))
    target = base + "/history?max_items=" + str(limit)
    try:
        request = urllib.request.Request(target, headers={
            "Accept": "application/json",
            "User-Agent": "CivitaiFreeTool/2.8 comfy-history",
        })
        with urllib.request.urlopen(request, timeout=float(timeout or DEFAULT_TIMEOUT)) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return {"ok": False, "url": base, "data": None, "error": "history 响应过大"}
        data = json.loads(raw.decode("utf-8", "replace"))
        if not isinstance(data, dict):
            return {"ok": False, "url": base, "data": None, "error": "history 不是对象"}
        return {"ok": True, "url": base, "data": data, "error": ""}
    except Exception as e:
        return {"ok": False, "url": base, "data": None, "error": str(e)[:160]}


def safe_output_path(output_dir, subfolder, filename):
    if not output_dir:
        return ""
    sub = str(subfolder or "").replace("\\", "/").strip()
    if sub.startswith("/") or _DRIVE_RE.match(sub):
        return ""
    parts = [part for part in sub.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        return ""
    name = str(filename or "").replace("\\", "/").strip()
    if not name or "/" in name or _DRIVE_RE.match(name):
        return ""
    base = os.path.abspath(output_dir)
    path = os.path.abspath(os.path.join(base, *parts, name))
    try:
        if os.path.commonpath([base, path]) != base:
            return ""
    except ValueError:
        return ""
    return path


def _prompt_dict(record):
    prompt = record.get("prompt")
    if isinstance(prompt, list) and len(prompt) >= 3 and isinstance(prompt[2], dict):
        return prompt[2]
    if isinstance(prompt, dict):
        return prompt
    inner = record.get("prompt")
    if isinstance(inner, list) and len(inner) >= 1 and isinstance(inner[0], dict):
        return inner[0]
    return {}


def _timestamps(record):
    started = ended = 0
    error = ""
    for message in (record.get("status") or {}).get("messages") or []:
        if not isinstance(message, (list, tuple)) or len(message) < 2:
            continue
        kind = str(message[0] or "")
        payload = message[1] if isinstance(message[1], dict) else {}
        stamp = _int(payload.get("timestamp"))
        if kind == "execution_start" and stamp:
            started = stamp if not started else min(started, stamp)
        elif kind in ("execution_success", "execution_error", "execution_interrupted") and stamp:
            ended = stamp if not ended else max(ended, stamp)
        if kind == "execution_error":
            error = _text(payload.get("exception_message") or payload.get("exception_type")
                          or payload.get("node_type") or "执行失败", MAX_ERROR)
    return started, ended, error


def _status(record):
    status = record.get("status") if isinstance(record.get("status"), dict) else {}
    text = str(status.get("status_str") or "").lower()
    if "error" in text:
        return "error"
    if "interrupt" in text or "cancel" in text:
        return "interrupted"
    if status.get("completed") is True or text in ("success", "completed"):
        return "success"
    for message in status.get("messages") or []:
        if isinstance(message, (list, tuple)) and message:
            kind = str(message[0] or "")
            if kind == "execution_error":
                return "error"
            if kind == "execution_interrupted":
                return "interrupted"
    return "unknown"


def _models(prompt):
    found = []
    seen = set()
    if isinstance(prompt, dict):
        for node in prompt.values():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for key in MODEL_KEYS:
                value = inputs.get(key)
                if isinstance(value, str) and value.strip() and value not in seen:
                    seen.add(value)
                    found.append(value.strip())
            if len(found) >= MAX_MODELS:
                return found[:MAX_MODELS]
    return found


def _outputs(record, output_dir, media_index):
    out = []
    seen = set()
    missing = 0
    for node in (record.get("outputs") or {}).values():
        if not isinstance(node, dict):
            continue
        for key in OUTPUT_KEYS:
            for entry in node.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                kind = str(entry.get("type") or "output").lower()
                if kind and kind != "output":
                    continue
                name = _text(entry.get("filename"), 500)
                sub = _text(entry.get("subfolder"), 1000)
                path = safe_output_path(output_dir, sub, name)
                marker = path or ("%s/%s" % (sub, name))
                if marker in seen:
                    continue
                seen.add(marker)
                exists = bool(path and os.path.isfile(path))
                if path and not exists:
                    missing += 1
                media_id = None
                if path:
                    media_id = media_index.get(os.path.normcase(os.path.realpath(path)))
                out.append({"filename": name, "subfolder": sub, "path": path,
                            "exists": exists, "media_id": media_id, "kind": key})
                if len(out) >= MAX_OUTPUTS:
                    return out, missing, True
    return out, missing, False


def parse(payload, output_dir="", media_rows=None, max_items=DEFAULT_ITEMS):
    """只读解析 /history；media_rows 为 [{id,path}]，按真实路径匹配资源库条目。"""
    if not isinstance(payload, dict):
        return {"ok": False, "msg": "history 不是对象", "runs": [], "totals": {}, "warnings": []}
    limit = max(1, min(MAX_ITEMS, _int(max_items, DEFAULT_ITEMS)))
    media_index = {}
    for row in media_rows or []:
        if not isinstance(row, dict):
            continue
        path = _text(row.get("path"))
        if path:
            media_index[os.path.normcase(os.path.realpath(path))] = _int(row.get("id")) or None
    runs = []
    truncated_outputs = False
    for prompt_id, record in payload.items():
        if not isinstance(record, dict):
            continue
        started, ended, error = _timestamps(record)
        status = _status(record)
        outputs, missing, truncated = _outputs(record, output_dir, media_index)
        truncated_outputs = truncated_outputs or truncated
        prompt = _prompt_dict(record)
        runs.append({
            "id": _text(prompt_id, 120),
            "status": status,
            "started_at": (started // 1000) if started else 0,
            "duration_ms": max(0, ended - started) if started and ended else None,
            "error": error,
            "models": _models(prompt),
            "outputs": outputs,
            "output_count": len(outputs),
            "missing_outputs": missing,
        })
    runs.sort(key=lambda run: (-_int(run.get("started_at")), run.get("id") or ""))
    kept = runs[:limit]
    totals = {"runs": len(runs), "success": 0, "error": 0, "interrupted": 0, "unknown": 0,
              "outputs": 0, "missing_outputs": 0, "unmatched_outputs": 0}
    for run in runs:
        totals[run["status"]] = totals.get(run["status"], 0) + 1
        totals["outputs"] += len(run["outputs"])
        totals["missing_outputs"] += run["missing_outputs"]
        totals["unmatched_outputs"] += sum(1 for item in run["outputs"] if not item["media_id"])
    warnings = []
    if len(runs) > limit:
        warnings.append("共有 %d 次运行，本次只显示最近 %d 次" % (len(runs), limit))
    if output_dir == "":
        warnings.append("未找到 ComfyUI output 目录：输出文件只显示文件名，不做路径映射")
    if truncated_outputs:
        warnings.append("单次输出超过 %d 个，已截断" % MAX_OUTPUTS)
    if totals["missing_outputs"]:
        warnings.append("有 %d 个输出文件已不在磁盘上" % totals["missing_outputs"])
    return {"ok": True, "runs": kept, "totals": totals,
            "truncated": {"runs": len(runs) > limit, "outputs": truncated_outputs},
            "warnings": warnings}
