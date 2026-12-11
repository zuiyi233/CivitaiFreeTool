# -*- coding: utf-8 -*-
"""工作流 / prompt → 模型引用（Python 侧口径）。

前端 `web/js/cft_health_logic.js#NODE_RULES` 是同一张表的真源；这里是为「服务端报告、
提交前拦截、命令行 CLI」准备的服务端镜像。两边由 `tests/test_plugin_workflow_refs.py`
对表校验，改一边必须改另一边（漂移不报错，只会静默漏检）。

两种输入：
  · API prompt：`{node_id: {class_type, inputs: {name: value|link}}}` —— 提交前拦截走这个；
  · 保存的工作流：`{nodes: [{type, widgets_values: [...]}]}` —— 报告 / CLI 走这个。
保存的工作流没有控件名，只能按节点定义（INPUT_TYPES 顺序）把 widgets_values 对回控件名；
对不回来的（未知节点）宁可不报，也不误报缺失。
"""

import re

# 与 `web/js/cft_health_logic.js#TYPE_LABELS` 同表；报告里的中文标签由此而来。
TYPE_LABELS = {
    "checkpoints": "Checkpoint", "loras": "LoRA", "vae": "VAE",
    "diffusion_models": "UNet", "text_encoders": "CLIP", "clip_vision": "CLIP Vision",
    "controlnet": "ControlNet", "upscale_models": "放大模型", "style_models": "Style",
    "gligen": "GLIGEN", "hypernetworks": "超网络", "photomaker": "PhotoMaker",
    "ipadapter": "IPAdapter", "animatediff_models": "AnimateDiff", "onnx": "ONNX 检测",
    "sams": "SAM", "ultralytics": "YOLO",
}
LABELS = TYPE_LABELS

NODE_RULES = [
    (re.compile(r"^(CheckpointLoaderSimple|CheckpointLoader|ImageOnlyCheckpointLoader|unCLIPCheckpointLoader)$"),
     re.compile(r"^ckpt_name$"), "checkpoints"),
    (re.compile(r"^(LoraLoader|LoraLoaderModelOnly)$"), re.compile(r"^lora_name$"), "loras"),
    (re.compile(r"^VAELoader$"), re.compile(r"^vae_name$"), "vae"),
    (re.compile(r"^UNETLoader$"), re.compile(r"^unet_name$"), "diffusion_models"),
    (re.compile(r"^(CLIPLoader|DualCLIPLoader|TripleCLIPLoader|QuadrupleCLIPLoader)$"),
     re.compile(r"^clip_name\d*$"), "text_encoders"),
    (re.compile(r"^(CLIPLoaderGGUF|DualCLIPLoaderGGUF|TripleCLIPLoaderGGUF|QuadrupleCLIPLoaderGGUF)$"),
     re.compile(r"^clip_name\d*$"), "text_encoders"),
    (re.compile(r"^CLIPVisionLoader$"), re.compile(r"^clip_name$"), "clip_vision"),
    (re.compile(r"^ControlNetLoader$"), re.compile(r"^control_net_name$"), "controlnet"),
    (re.compile(r"^UpscaleModelLoader$"), re.compile(r"^model_name$"), "upscale_models"),
    (re.compile(r"^StyleModelLoader$"), re.compile(r"^style_model_name$"), "style_models"),
    (re.compile(r"^GLIGENLoader$"), re.compile(r"^gligen_name$"), "gligen"),
    (re.compile(r"^HypernetworkLoader$"), re.compile(r"^hypernetwork_name$"), "hypernetworks"),
    (re.compile(r"^PhotoMakerLoader$"), re.compile(r"^photomaker_model_name$"), "photomaker"),
    (re.compile(r"^IPAdapterModelLoader$"), re.compile(r"^ipadapter_file$"), "ipadapter"),
    (re.compile(r"^ADE_LoadAnimateDiffModel(_Advanced)?$"), re.compile(r"^model_name$"), "animatediff_models"),
    (re.compile(r"^ONNXDetectorProvider$"), re.compile(r"^model_name$"), "onnx"),
    (re.compile(r"^SAMModelLoader$"), re.compile(r"^model_name$"), "sams"),
    (re.compile(r"^UltralyticsDetectorProvider$"), re.compile(r"^model_name$"), "ultralytics"),
]

WIDGET_FALLBACK = {
    "lora_name": "loras", "ckpt_name": "checkpoints", "vae_name": "vae",
    "unet_name": "diffusion_models", "control_net_name": "controlnet",
    "style_model_name": "style_models", "gligen_name": "gligen",
    "hypernetwork_name": "hypernetworks", "photomaker_model_name": "photomaker",
}

WEIGHT_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")

_BASIC_TYPES = {"INT", "FLOAT", "STRING", "BOOLEAN", "COMBO"}
_LINK_TYPES = {
    "MODEL", "CLIP", "VAE", "CONDITIONING", "LATENT", "IMAGE", "MASK", "CONTROL_NET",
    "CLIP_VISION", "CLIP_VISION_OUTPUT", "STYLE_MODEL", "GLIGEN", "UPSCALE_MODEL",
    "SAMPLER", "SIGMAS", "NOISE", "GUIDER", "AUDIO", "VIDEO", "WANVIDEOMODEL",
}


def folder_for(node_type, widget_name):
    """节点类型 + 控件名 → folder_paths 类型；认不出回空串（与前端同口径）。"""
    node_type = str(node_type or "")
    widget_name = str(widget_name or "")
    for node_re, widget_re, folder in NODE_RULES:
        if node_re.search(node_type) and widget_re.search(widget_name):
            return folder
    if any(node_re.search(node_type) for node_re, _w, _f in NODE_RULES):
        return ""
    return WIDGET_FALLBACK.get(widget_name, "")


def _looks_like_weight(value):
    return str(value or "").lower().endswith(WEIGHT_EXTS)


def _merge(out, folder, name, node_id, widget, extra_type=""):
    name = str(name or "").strip()
    folder = str(folder or "").strip()
    if not name or not folder:
        return
    key = (folder, name)
    ref = out.get(key)
    if ref is None:
        ref = {"type": folder, "name": name, "targets": []}
        if extra_type:
            ref["node_type"] = extra_type
        out[key] = ref
    ref["targets"].append({"node_id": str(node_id), "widget": widget})
    if extra_type and not ref.get("node_type"):
        ref["node_type"] = extra_type


def refs_from_prompt(prompt):
    """API prompt → 引用列表。跳过连线（值不是字符串）与空值。"""
    out = {}
    for node_id, node in (prompt or {}).items():
        if not isinstance(node, dict):
            continue
        class_type = str(node.get("class_type") or "")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name, value in inputs.items():
            if not isinstance(value, str) or not value.strip():
                continue
            folder = folder_for(class_type, name)
            if not folder:
                continue
            if not (_looks_like_weight(value) or folder == "loras"):
                continue
            _merge(out, folder, value, node_id, name, class_type)
        if class_type == "CftLoraStack":
            for name in _lora_stack_names(inputs.get("loras_json")):
                _merge(out, "loras", name, node_id, "loras_json", class_type)
    return list(out.values())


def _lora_stack_names(raw):
    import json
    try:
        entries = json.loads(raw if isinstance(raw, str) else "[]")
    except (TypeError, ValueError):
        return []
    names = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("on") is not False:
            name = str(entry.get("name") or "").strip()
            if name:
                names.append(name)
    return names


def _widget_names(class_type):
    """节点类 → 按控件顺序排列的控件名（取不到定义回空列表）。"""
    try:
        import nodes as comfy_nodes
        cls = comfy_nodes.NODE_CLASS_MAPPINGS.get(class_type)
        if cls is None or not hasattr(cls, "INPUT_TYPES"):
            return []
        spec = cls.INPUT_TYPES() or {}
    except Exception:
        return []
    names = []
    for section in ("required", "optional"):
        block = spec.get(section)
        if not isinstance(block, dict):
            continue
        for name, entry in block.items():
            if not isinstance(entry, (list, tuple)) or not entry:
                continue
            kind = entry[0]
            opts = entry[1] if len(entry) > 1 and isinstance(entry[1], dict) else {}
            if opts.get("forceInput"):
                continue
            if isinstance(kind, (list, tuple)):
                names.append(name)
            elif str(kind).upper() in _BASIC_TYPES and str(kind).upper() not in _LINK_TYPES:
                names.append(name)
    return names


def refs_from_workflow(workflow):
    """保存的工作流（litegraph 序列化）→ 引用列表。

    控件名来自节点定义；未知节点回退「首个字符串值」只在规则能唯一确定控件名时使用，
    对不齐就跳过——报告里会单列 skipped 节点数，不假装覆盖全量。
    """
    out = {}
    skipped = []
    nodes = workflow.get("nodes") if isinstance(workflow, dict) else None
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        class_type = str(node.get("type") or node.get("comfyClass") or "")
        values = node.get("widgets_values")
        if not isinstance(values, list):
            continue
        names = _widget_names(class_type)
        node_id = node.get("id")
        if names and len(names) <= len(values):
            for idx, name in enumerate(names):
                folder = folder_for(class_type, name)
                if not folder:
                    continue
                value = values[idx]
                if isinstance(value, str) and value.strip():
                    _merge(out, folder, value, node_id, name, class_type)
            continue
        # 定义不可用：只认该节点类型规则里的第一个控件名（loader 的模型名通常排第一）。
        rule_names = [widget_re.pattern for node_re, widget_re, _f in NODE_RULES
                      if node_re.search(class_type)]
        if len(rule_names) == 1 and values:
            name = _pattern_to_name(rule_names[0], values)
            folder = folder_for(class_type, name) if name else ""
            if folder and isinstance(values[0], str) and values[0].strip():
                _merge(out, folder, values[0], node_id, name, class_type)
                continue
        skipped.append({"node_id": str(node_id), "type": class_type[:80]})
    refs = list(out.values())
    return refs, skipped


def _pattern_to_name(pattern, values):
    """`^ckpt_name$` → `ckpt_name`；`^clip_name\\d*$` → 优先 `clip_name` 再看 `clip_name1`。"""
    base = pattern.strip("^$")
    if "\\d" in base:
        base = base.split("\\d")[0]
        if base in WIDGET_FALLBACK:
            return base
        return base + "1"
    return base


def summarize(results):
    """体检结果 → 计数与问题清单（报告与前端徽标共用口径）。"""
    buckets = {"alias": [], "ambiguous": [], "missing": [], "unsupported": [], "ok": []}
    for item in results or []:
        status = str(item.get("status") or "missing")
        buckets.setdefault(status, []).append(item)
    problems = len(buckets["alias"]) + len(buckets["ambiguous"]) + len(buckets["missing"])
    return {"counts": {k: len(v) for k, v in buckets.items()},
            "problems": problems, "buckets": buckets}
