# -*- coding: utf-8 -*-
"""ComfyUI 队列与设备状态：只读 GET /queue 与 /system_stats。

不提交、不取消、不清队列、不执行节点、不写磁盘；两个端点各自容错，一个失败不影响另一个。
"""
import json
import urllib.request

from comfy_history import MODEL_KEYS, base_url

MAX_QUEUE_BYTES = 4 * 1024 * 1024
MAX_STATS_BYTES = 1 * 1024 * 1024
MAX_QUEUE_EACH = 50
MAX_MODELS = 10
MAX_DEVICES = 8
DEFAULT_TIMEOUT = 3.0
MAX_ERROR = 200
MAX_TEXT = 300


def _text(value, limit=MAX_TEXT):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _num_or_none(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return int(value) if float(value).is_integer() else float(value)


def _models(prompt):
    found = []
    seen = set()
    if not isinstance(prompt, dict):
        return found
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
            break
    return found[:MAX_MODELS]


def _queue_entry(entry):
    """array 条目 → dict；畸形返回 None。"""
    if not isinstance(entry, (list, tuple)) or len(entry) < 3:
        return None
    prompt_id = _text(entry[1], 120)
    if not prompt_id:
        return None
    prompt = entry[2] if isinstance(entry[2], dict) else {}
    outputs = entry[4] if len(entry) >= 5 else None
    return {
        "id": prompt_id,
        "number": _int_or_none(entry[0]),
        "nodes": len(prompt),
        "models": _models(prompt),
        "outputs": len(outputs) if isinstance(outputs, (list, tuple)) else None,
    }


def parse_queue(payload):
    """只读解析 /queue；畸形条目只计数，不中断。"""
    if not isinstance(payload, dict):
        return {"ok": False, "msg": "queue 不是对象", "running": [], "pending": [],
                "counts": {"running": 0, "pending": 0}, "invalid": 0,
                "truncated": {"running": False, "pending": False}, "warnings": []}
    out = {}
    counts = {}
    truncated = {}
    invalid = 0
    for key, name in (("queue_running", "running"), ("queue_pending", "pending")):
        raw = payload.get(key)
        if not isinstance(raw, list):
            raw = []
        counts[name] = len(raw)
        items = []
        for entry in raw:
            parsed = _queue_entry(entry)
            if parsed is None:
                invalid += 1
                continue
            items.append(parsed)
        truncated[name] = len(items) > MAX_QUEUE_EACH
        out[name] = items[:MAX_QUEUE_EACH]
    warnings = []
    if invalid:
        warnings.append("有 %d 个队列条目无法解析，已跳过" % invalid)
    for name in ("running", "pending"):
        if truncated[name]:
            warnings.append("队列 %s 超过 %d 条，本次只显示前 %d 条"
                            % ({"running": "运行中", "pending": "排队中"}[name],
                               MAX_QUEUE_EACH, MAX_QUEUE_EACH))
    return {"ok": True, **out, "counts": counts, "invalid": invalid,
            "truncated": truncated, "warnings": warnings}


def parse_stats(payload):
    """只读解析 /system_stats；只保留白名单字段，缺失一律 None。"""
    if not isinstance(payload, dict):
        return {"ok": False, "msg": "system_stats 不是对象", "system": {},
                "devices": [], "truncated": False, "warnings": []}
    system = payload.get("system") if isinstance(payload.get("system"), dict) else {}
    devices = []
    invalid = 0
    raw_devices = payload.get("devices")
    if not isinstance(raw_devices, list):
        raw_devices = []
    for device in raw_devices[:MAX_DEVICES]:
        if not isinstance(device, dict):
            invalid += 1
            continue
        devices.append({
            "name": _text(device.get("name"), 200),
            "type": _text(device.get("type"), 50),
            "index": _int_or_none(device.get("index")),
            "vram_total": _num_or_none(device.get("vram_total")),
            "vram_free": _num_or_none(device.get("vram_free")),
        })
    warnings = []
    if invalid:
        warnings.append("有 %d 个设备条目无法解析，已跳过" % invalid)
    if len(raw_devices) > MAX_DEVICES:
        warnings.append("设备超过 %d 个，本次只显示前 %d 个" % (MAX_DEVICES, MAX_DEVICES))
    if not devices:
        warnings.append("未读到设备信息（可能为 CPU 后端或旧版 ComfyUI）")
    return {
        "ok": True,
        "system": {
            "comfyui_version": _text(system.get("comfyui_version"), 100),
            "python_version": _text(system.get("python_version"), 100),
            "ram_total": _num_or_none(system.get("ram_total")),
            "ram_free": _num_or_none(system.get("ram_free")),
        },
        "devices": devices,
        "truncated": len(raw_devices) > MAX_DEVICES,
        "warnings": warnings,
    }


def _get_json(base, path, cap, timeout):
    request = urllib.request.Request(base + path, headers={
        "Accept": "application/json",
        "User-Agent": "CivitaiFreeTool/2.8 comfy-status",
    })
    with urllib.request.urlopen(request, timeout=float(timeout or DEFAULT_TIMEOUT)) as resp:
        raw = resp.read(cap + 1)
    if len(raw) > cap:
        raise ValueError("%s 响应超过 %dMB" % (path, cap // (1024 * 1024)))
    return json.loads(raw.decode("utf-8", "replace"))


def fetch(url, timeout=DEFAULT_TIMEOUT):
    """只读读取队列与设备状态；不重试、不写盘。"""
    base = base_url(url)
    if not base:
        return {"ok": False, "reachable": False, "url": "", "queue": parse_queue(None),
                "stats": parse_stats(None), "errors": {"url": "ComfyUI 地址无效"}, "warnings": []}
    errors = {}
    queue = None
    stats = None
    try:
        parsed = parse_queue(_get_json(base, "/queue", MAX_QUEUE_BYTES, timeout))
        if parsed.get("ok"):
            queue = parsed
        else:
            errors["queue"] = parsed.get("msg") or "queue 解析失败"
    except Exception as e:
        errors["queue"] = str(e)[:MAX_ERROR]
    try:
        parsed = parse_stats(_get_json(base, "/system_stats", MAX_STATS_BYTES, timeout))
        if parsed.get("ok"):
            stats = parsed
        else:
            errors["stats"] = parsed.get("msg") or "system_stats 解析失败"
    except Exception as e:
        errors["stats"] = str(e)[:MAX_ERROR]
    warnings = []
    if queue:
        warnings.extend(queue.get("warnings") or [])
    if stats:
        warnings.extend(stats.get("warnings") or [])
    return {
        "ok": bool(queue or stats),
        "reachable": bool(queue or stats),
        "url": base,
        "queue": queue or parse_queue(None),
        "stats": stats or parse_stats(None),
        "errors": errors,
        "warnings": warnings,
    }
