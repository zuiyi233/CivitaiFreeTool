# -*- coding: utf-8 -*-
"""批量试跑模板：按模型家族生成 ComfyUI API 图，并给出默认提示词与参数。

节点名与字段名按本机 ComfyUI 0.50.0 的 /object_info 与官方 blueprints 核对：
  checkpoint   CheckpointLoaderSimple + CftLoraStack + CLIPTextEncode ×2
               + EmptyLatentImage + KSampler + VAEDecode + SaveImage
  qwen21       UNETLoader + CftLoraStack + QwenImage21Cache
               + CLIPLoader(type=qwen_image) + TextEncodeQwenImage21 + VAELoader
               + KSampler + VAEDecode + SaveImage
  moss         UNETLoader + CftLoraStack + ModelSamplingAuraFlow(5)
               + CLIPLoader(type=moss_image) + CLIPTextEncode ×2
               + EmptyFlux2LatentImage + KSampler + VAEDecode + SaveImage
  krea2        UNETLoader + CftLoraStack + CLIPLoader(type=krea2)
               + CLIPTextEncode ×2 + EmptyLatentImage + KSampler + VAEDecode + SaveImage
  zimage_turbo / zimage_base
               UNETLoader + CftLoraStack + ModelSamplingAuraFlow(3)
               + CLIPLoader(type=lumina2) + CLIPTextEncode ×2 + EmptySD3LatentImage
               + KSampler + VAEDecode + SaveImage
  anima        UNETLoader + CftLoraStack + CLIPLoader(type=stable_diffusion)
               + CLIPTextEncode ×2 + EmptyLatentImage + KSampler + VAEDecode + SaveImage
  flux2klein   UNETLoader + CftLoraStack + CLIPLoader(type=flux2) + CLIPTextEncode ×2
               + EmptyFlux2LatentImage + RandomNoise + CFGGuider + KSamplerSelect
               + Flux2Scheduler + SamplerCustomAdvanced + VAEDecode + SaveImage

LoRA 统一走 CftLoraStack（本插件节点）：模型侧与 CLIP 侧同强度；model-only 的 LoRA
（Krea2 / MOSS 等）CLIP 侧没有可打补丁的键，LoraLoader 会原样返回 clip，等价于
LoraLoaderModelOnly。基线（无 LoRA）传空列表，节点原样透传。

缺模型 / 缺节点不在提交前猜：由 ComfyUI 执行时报错并原样透传（Debug-First）。
"""

import json
import re

TEMPLATE_VERSION = 1

PROMPT_KEYS = ("real", "cartoon")

_NL_REAL = ("A realistic photograph of a young woman sitting by a cafe window in soft "
            "afternoon light, 85mm lens, natural skin texture, detailed background.")
_NL_CARTOON = ("An anime illustration of a young woman sitting by a cafe window, cel shading, "
               "clean line art, vibrant colors, detailed background.")
_TAG_REAL = ("masterpiece, best quality, photorealistic, 1girl, solo, sitting, cafe, window, "
             "natural light, detailed skin, 85mm photo, detailed background")
_TAG_CARTOON = ("masterpiece, best quality, anime style, 1girl, solo, sitting, cafe, window, "
                "cel shading, clean line art, vibrant colors, detailed background")
_ANIMA_REAL = ("score_9, newest, year 2025, photorealistic, 1girl, solo, sitting, cafe, window, "
               "natural light, detailed skin, 85mm")
_ANIMA_CARTOON = ("score_9, newest, year 2025, anime style, 1girl, solo, sitting, cafe, window, "
                  "cel shading, clean line art, vibrant colors, detailed background")
_NEG_TAG = ("lowres, bad anatomy, bad hands, text, error, missing fingers, extra digit, "
            "fewer digits, cropped, worst quality, low quality, normal quality, jpeg artifacts, "
            "signature, watermark, username, blurry")
_NEG_ANIMA = "worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, sepia"

TEMPLATES = [
    {
        "id": "checkpoint",
        "label": "Checkpoint（SDXL / Pony / Illustrious）",
        "base_models": ["sdxl", "pony", "illustrious", "other", "stable diffusion", "sd1.5", "sd 1.5"],
        "supported": True,
        "loader": "checkpoint",
        "prompt_style": "tags",
        "model_prefs": [r"(?i)(sdxl|pony|illustrious|noob|animagine|juggernaut|realvis|dreamshaper)"],
        "clip_prefs": [],
        "vae_prefs": [],
        "defaults": {"steps": 25, "cfg": 6.0, "sampler": "dpmpp_2m", "scheduler": "karras",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _TAG_REAL, "cartoon": _TAG_CARTOON},
        "negative": _NEG_TAG,
    },
    {
        "id": "qwen21",
        "label": "Qwen-Image 2.1",
        "base_models": ["qwen 2.1", "qwen2.1", "qwen"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "qwen_image",
        "model_prefs": [r"(?i)qwen_image_2\.1_turbo_int8", r"(?i)qwen_image_2\.1_turbo",
                        r"(?i)qwen_image_2\.1_int8", r"(?i)qwen_image_2\.1"],
        "clip_prefs": [r"(?i)qwen3vl_8b_int8", r"(?i)qwen3vl_8b"],
        "vae_prefs": [r"(?i)qwen_image_2\.1_vae", r"(?i)qwen_image_2\.1.*vae"],
        "defaults": {"steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "moss",
        "label": "MOSS Image（Flux.2 系）",
        "base_models": ["moss image", "moss"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "moss_image",
        "model_prefs": [r"(?i)moss_image_sft_int8_convrot", r"(?i)moss_image_sft_4step",
                        r"(?i)moss_image_sft", r"(?i)moss_image.*int8", r"(?i)moss"],
        "clip_prefs": [r"(?i)qwen3\.5_9b_int8_convrot", r"(?i)qwen3\.5_9b"],
        "vae_prefs": [r"(?i)(^|[\\/])flux2-vae\.safetensors$", r"(?i)flux2-vae"],
        "defaults": {"steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "krea2",
        "label": "Krea 2 / Krea 2 Turbo",
        "base_models": ["krea 2", "krea2", "krea 2 turbo"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "krea2",
        "model_prefs": [r"(?i)krea2_turbo_fp8_scaled", r"(?i)krea2.*turbo", r"(?i)krea2"],
        "clip_prefs": [r"(?i)qwen3vl_4b_fp8_scaled", r"(?i)qwen3vl_4b"],
        "vae_prefs": [r"(?i)krea2RealVae", r"(?i)qwen_image_vae", r"(?i)wan_2\.1_vae"],
        "defaults": {"steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "zimage_turbo",
        "label": "Z-Image Turbo",
        "base_models": ["zimageturbo", "z-image turbo", "zimage turbo"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "lumina2",
        "model_prefs": [r"(?i)z_image_turbo", r"(?i)zimage.*turbo"],
        "clip_prefs": [r"(?i)qwen_3_4b"],
        "vae_prefs": [r"(?i)(^|[\\/])ae\.sft$", r"(?i)(^|[\\/])ae\.safetensors$", r"(?i)(^|[\\/])ae\."],
        "defaults": {"steps": 8, "cfg": 1.0, "sampler": "res_multistep", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "zimage_base",
        "label": "Z-Image Base",
        "base_models": ["zimagebase", "z-image base", "zimage base"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "lumina2",
        "model_prefs": [r"(?i)z_image_bf16", r"(?i)z_image_base", r"(?i)zimage.*base"],
        "clip_prefs": [r"(?i)qwen_3_4b"],
        "vae_prefs": [r"(?i)(^|[\\/])ae\.sft$", r"(?i)(^|[\\/])ae\.safetensors$", r"(?i)(^|[\\/])ae\."],
        "defaults": {"steps": 25, "cfg": 4.0, "sampler": "res_multistep", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "anima",
        "label": "Anima",
        "base_models": ["anima"],
        "supported": True,
        "loader": "unet",
        "clip_type": "stable_diffusion",
        "prompt_style": "tags",
        "model_prefs": [r"(?i)anima_baseV10", r"(?i)anima-base", r"(?i)animaOfficial", r"(?i)anima"],
        "clip_prefs": [r"(?i)qwen_3_06b_base", r"(?i)qwen_3_06b"],
        "vae_prefs": [r"(?i)qwen_image_vae"],
        "defaults": {"steps": 30, "cfg": 4.0, "sampler": "er_sde", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _ANIMA_REAL, "cartoon": _ANIMA_CARTOON},
        "negative": _NEG_ANIMA,
    },
    {
        "id": "flux2klein",
        "label": "Flux.2 Klein",
        "base_models": ["flux.2 klein", "flux2 klein", "klein"],
        "supported": True,
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "flux2",
        "model_prefs": [r"(?i)flux-2-klein", r"(?i)flux2.*klein", r"(?i)klein"],
        "clip_prefs": [r"(?i)qwen_3_4b", r"(?i)qwen_3_8b", r"(?i)Flux\.2-Klein"],
        "vae_prefs": [r"(?i)(^|[\\/])flux2-vae\.safetensors$", r"(?i)flux2-vae"],
        "defaults": {"steps": 20, "cfg": 5.0, "sampler": "euler", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
    {
        "id": "h3",
        "label": "MiniMax H3（视频 / 带音频）",
        "base_models": ["minimax h3", "minimax h3 image", "minimax-h3", "minimax h3"],
        "supported": False,
        "reason": "视频 / 带音频模型，不参与图像批量试跑（可用健康检查确认能否加载）",
        "loader": "unet",
        "prompt_style": "natural",
        "clip_type": "minimax",
        "model_prefs": [r"(?i)minimax"],
        "clip_prefs": [r"(?i)minimax"],
        "vae_prefs": [r"(?i)minimax"],
        "defaults": {"steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
                     "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
        "prompts": {"real": _NL_REAL, "cartoon": _NL_CARTOON},
        "negative": "",
    },
]

_BY_ID = {t["id"]: t for t in TEMPLATES}


def get(template_id):
    return _BY_ID.get(str(template_id or ""))


def supported_ids():
    return [t["id"] for t in TEMPLATES if t.get("supported")]


def prompt_style(template_id):
    """模板的提示词书写规范：tags（标签式）或 natural（自然语言）。"""
    t = get(template_id) or {}
    return str(t.get("prompt_style") or "natural")


def match_family(base_model):
    """侧车 baseModel → 模板 id；未知/空返回 ""（交给用户手选，不猜）。"""
    b = str(base_model or "").strip().casefold()
    if not b:
        return ""
    if "minimax" in b or "h3" in b:
        return "h3"
    if "moss" in b:
        return "moss"
    if "krea" in b:
        return "krea2"
    if "qwen" in b:
        return "qwen21"
    if "anima" in b:
        return "anima"
    if "zimage" in b or "z-image" in b or "z image" in b:
        return "zimage_base" if "base" in b else "zimage_turbo"
    if "klein" in b or "flux.2" in b or "flux2" in b:
        return "flux2klein"
    for token in ("sdxl", "pony", "illustrious", "other", "stable diffusion", "sd1.5", "sd 1.5"):
        if token in b:
            return "checkpoint"
    return ""


def _first_match(prefs, names):
    for pat in prefs or []:
        rx = re.compile(pat)
        for name in names or []:
            if rx.search(str(name)):
                return str(name)
    return ""


def pick_model(template_id, available, override=""):
    """按模板偏好从可用列表里挑底模；override 非空时优先（但必须在列表里）。"""
    t = get(template_id)
    if not t:
        return ""
    names = list((available or {}).get("ckpt" if t["loader"] == "checkpoint" else "unet") or [])
    if override:
        return str(override) if (not names or override in names) else ""
    return _first_match(t.get("model_prefs"), names)


def pick_clip(template_id, available, override=""):
    t = get(template_id)
    if not t or t["loader"] == "checkpoint":
        return ""
    names = list((available or {}).get("clip") or [])
    if override:
        return str(override) if (not names or override in names) else ""
    return _first_match(t.get("clip_prefs"), names)


def pick_vae(template_id, available, override=""):
    t = get(template_id)
    if not t or t["loader"] == "checkpoint":
        return ""
    names = list((available or {}).get("vae") or [])
    if override:
        return str(override) if (not names or override in names) else ""
    return _first_match(t.get("vae_prefs"), names)


def default_prompts(template_id):
    t = get(template_id) or {}
    prompts = t.get("prompts") or {}
    return {k: str(prompts.get(k) or "") for k in PROMPT_KEYS}


def default_negative(template_id):
    t = get(template_id) or {}
    return str(t.get("negative") or "")


def default_params(template_id):
    t = get(template_id) or {}
    return dict(t.get("defaults") or {})


def public_templates(available=None):
    """给前端的模板清单（含按当前可用模型自动挑好的底模/CLIP/VAE）。"""
    out = []
    for t in TEMPLATES:
        item = {
            "id": t["id"],
            "label": t["label"],
            "base_models": list(t.get("base_models") or []),
            "supported": bool(t.get("supported")),
            "reason": t.get("reason", ""),
            "loader": t["loader"],
            "clip_type": t.get("clip_type", ""),
            "defaults": dict(t.get("defaults") or {}),
            "prompt_style": prompt_style(t["id"]),
            "prompts": default_prompts(t["id"]),
            "negative": default_negative(t["id"]),
            "auto_model": pick_model(t["id"], available) if available else "",
            "auto_clip": pick_clip(t["id"], available) if available else "",
            "auto_vae": pick_vae(t["id"], available) if available else "",
        }
        out.append(item)
    return out


def _lora_json(lora_name, strength, strength_clip=None):
    if not lora_name:
        return "[]"
    sc = float(strength if strength_clip is None else strength_clip)
    return json.dumps([{"name": lora_name, "sm": float(strength), "sc": sc}],
                      ensure_ascii=False)


def _num(params, key, default, cast=float):
    try:
        return cast(params.get(key, default))
    except (TypeError, ValueError):
        return cast(default)


def _common(params, job):
    return {
        "seed": int(job.get("seed", params.get("seed", 0))),
        "steps": max(1, min(200, int(_num(params, "steps", 20, int)))),
        "cfg": max(0.0, min(30.0, float(_num(params, "cfg", 1.0)))),
        "sampler": str(params.get("sampler") or "euler"),
        "scheduler": str(params.get("scheduler") or "simple"),
        "width": max(64, min(4096, int(_num(params, "width", 1024, int)))),
        "height": max(64, min(4096, int(_num(params, "height", 1024, int)))),
        "resolution": max(64, min(4096, int(_num(params, "resolution", 1024, int)))),
        "strength": float(job.get("strength", params.get("strength", 0.8))),
        "strength_clip": float(job.get("strength_clip") if job.get("strength_clip") is not None
                               else job.get("strength", params.get("strength", 0.8))),
        "lora_name": str(job.get("lora_name") or ""),
        "prompt": str(job.get("prompt") or ""),
        "negative": str(params.get("negative") or ""),
        "filename_prefix": str(job.get("filename_prefix") or "cft_test/run"),
    }


def build_graph(template_id, params, job):
    """按模板生成 API 格式图。params 是 run.params；job 是单个任务（含 prompt/seed/strength）。"""
    t = get(template_id)
    if not t:
        raise ValueError("未知模板：%s" % template_id)
    if not t.get("supported"):
        raise ValueError("模板 %s 不支持批量出图：%s" % (template_id, t.get("reason") or ""))
    c = _common(params, job)
    lora_json = _lora_json(c["lora_name"], c["strength"], c["strength_clip"])
    model = str(params.get("base_model") or "")
    clip_name = str(params.get("clip_name") or "")
    vae_name = str(params.get("vae_name") or "")
    prefix = c["filename_prefix"]
    if not model:
        raise ValueError("缺少底模：请先在面板里选择 base_model")

    if t["loader"] == "checkpoint":
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
            "2": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["1", 1], "loras_json": lora_json}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["2", 1]}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["2", 1]}},
            "5": {"class_type": "EmptyLatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "6": {"class_type": "KSampler", "inputs": {
                "model": ["2", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
                "denoise": 1.0}},
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
            "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": prefix}},
        }

    if not clip_name:
        raise ValueError("缺少文本编码器：请先在面板里选择 clip_name")
    if not vae_name:
        raise ValueError("缺少 VAE：请先在面板里选择 vae_name")

    if template_id == "qwen21":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "qwen_image"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "QwenImage21Cache", "inputs": {
                "model": ["3", 0], "device": "auto", "dtype": "default"}},
            "5": {"class_type": "TextEncodeQwenImage21", "inputs": {
                "clip": ["3", 1], "prompt": c["prompt"], "negative_prompt": c["negative"],
                "resolution": c["resolution"]}},
            "6": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "7": {"class_type": "KSampler", "inputs": {
                "model": ["4", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["5", 0], "negative": ["5", 1], "latent_image": ["5", 2],
                "denoise": 1.0}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["6", 0]}},
            "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
        }

    if template_id == "moss":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "moss_image"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["3", 0], "shift": 5.0}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["3", 1]}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["3", 1]}},
            "7": {"class_type": "EmptyFlux2LatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {
                "model": ["4", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                "denoise": 1.0}},
            "9": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "10": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["9", 0]}},
            "11": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": prefix}},
        }

    if template_id == "krea2":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "krea2"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["3", 1]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["3", 1]}},
            "6": {"class_type": "EmptyLatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "7": {"class_type": "KSampler", "inputs": {
                "model": ["3", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
                "denoise": 1.0}},
            "8": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["8", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
        }

    if template_id in ("zimage_turbo", "zimage_base"):
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "lumina2"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["3", 0], "shift": 3.0}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["3", 1]}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["3", 1]}},
            "7": {"class_type": "EmptySD3LatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {
                "model": ["4", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                "denoise": 1.0}},
            "9": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "10": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["9", 0]}},
            "11": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": prefix}},
        }

    if template_id == "anima":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "stable_diffusion"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["3", 1]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["3", 1]}},
            "6": {"class_type": "EmptyLatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "7": {"class_type": "KSampler", "inputs": {
                "model": ["3", 0], "seed": c["seed"], "steps": c["steps"], "cfg": c["cfg"],
                "sampler_name": c["sampler"], "scheduler": c["scheduler"],
                "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
                "denoise": 1.0}},
            "8": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["8", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
        }

    if template_id == "flux2klein":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "flux2"}},
            "3": {"class_type": "CftLoraStack", "inputs": {
                "model": ["1", 0], "clip": ["2", 0], "loras_json": lora_json}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": c["prompt"], "clip": ["3", 1]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": c["negative"], "clip": ["3", 1]}},
            "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {
                "width": c["width"], "height": c["height"], "batch_size": 1}},
            "7": {"class_type": "RandomNoise", "inputs": {"noise_seed": c["seed"]}},
            "8": {"class_type": "CFGGuider", "inputs": {
                "model": ["3", 0], "positive": ["4", 0], "negative": ["5", 0], "cfg": c["cfg"]}},
            "9": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": c["sampler"]}},
            "10": {"class_type": "Flux2Scheduler", "inputs": {
                "steps": c["steps"], "width": c["width"], "height": c["height"]}},
            "11": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["7", 0], "guider": ["8", 0], "sampler": ["9", 0],
                "sigmas": ["10", 0], "latent_image": ["6", 0]}},
            "12": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "13": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["12", 0]}},
            "14": {"class_type": "SaveImage", "inputs": {"images": ["13", 0], "filename_prefix": prefix}},
        }

    raise ValueError("模板 %s 没有图构建器" % template_id)
