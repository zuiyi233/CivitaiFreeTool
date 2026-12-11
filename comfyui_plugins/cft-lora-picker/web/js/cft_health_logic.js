// CFT 工作流体检纯逻辑（v0.8.0）：不碰 DOM、不 import app —— 供 cft_workflow_health.js 引用，
// 也被 node tests/test_plugin_health_logic.cjs 直接 import 断言。
// 这里只做「画布节点 → 模型引用」和状态归类；判定本身在插件服务端 /cft/check。

export const TYPE_LABELS = {
  checkpoints: "Checkpoint", loras: "LoRA", vae: "VAE", diffusion_models: "UNet",
  text_encoders: "CLIP", clip_vision: "CLIP Vision", controlnet: "ControlNet",
  upscale_models: "放大模型", style_models: "Style", gligen: "GLIGEN",
  hypernetworks: "超网络", photomaker: "PhotoMaker",
};

// C 站搜索的类型过滤（空 = 不限）。只映射有明确对应关系的类型。
export const CIVITAI_TYPES = {
  checkpoints: "Checkpoint", loras: "LORA", vae: "VAE", controlnet: "Controlnet",
  upscale_models: "Upscaler",
};

// 节点类型 → 控件名 → folder_paths 类型。
export const NODE_RULES = [
  [/^(CheckpointLoaderSimple|CheckpointLoader|ImageOnlyCheckpointLoader|unCLIPCheckpointLoader)$/, /^ckpt_name$/, "checkpoints"],
  [/^(LoraLoader|LoraLoaderModelOnly)$/, /^lora_name$/, "loras"],
  [/^VAELoader$/, /^vae_name$/, "vae"],
  [/^UNETLoader$/, /^unet_name$/, "diffusion_models"],
  [/^(CLIPLoader|DualCLIPLoader|TripleCLIPLoader|QuadrupleCLIPLoader)$/, /^clip_name\d*$/, "text_encoders"],
  // ComfyUI-GGUF 的两/三/四 CLIP 加载器同构，值同样来自 text_encoders
  [/^(CLIPLoaderGGUF|DualCLIPLoaderGGUF|TripleCLIPLoaderGGUF|QuadrupleCLIPLoaderGGUF)$/, /^clip_name\d*$/, "text_encoders"],
  [/^CLIPVisionLoader$/, /^clip_name$/, "clip_vision"],
  [/^ControlNetLoader$/, /^control_net_name$/, "controlnet"],
  [/^UpscaleModelLoader$/, /^model_name$/, "upscale_models"],
  [/^StyleModelLoader$/, /^style_model_name$/, "style_models"],
  [/^GLIGENLoader$/, /^gligen_name$/, "gligen"],
  [/^HypernetworkLoader$/, /^hypernetwork_name$/, "hypernetworks"],
  [/^PhotoMakerLoader$/, /^photomaker_model_name$/, "photomaker"],
];

// 未知节点的兜底：控件名足够独特才认，避免把任意 model_name 当成模型文件。
export const WIDGET_FALLBACK = {
  lora_name: "loras", ckpt_name: "checkpoints", vae_name: "vae", unet_name: "diffusion_models",
  control_net_name: "controlnet", style_model_name: "style_models", gligen_name: "gligen",
  hypernetwork_name: "hypernetworks", photomaker_model_name: "photomaker",
};

// 候选样图：Civitai nsfwLevel 1=PG / 2=PG13 / 4=R / 8=X / 16=XXX。
// 打码只看这一级，不替用户决定浏览偏好；NSFW 勾上就原样显示。
export const THUMB_BLUR_LEVEL = 4;

export function candidateImage(version) {
  for (const img of (version && version.images) || []) {
    if (img && (img.thumb || img.url)) return img;
  }
  return null;
}

export function thumbSrc(image) {
  return image ? String(image.thumb || image.url || "") : "";
}

export function thumbNeedsBlur(image, nsfw) {
  if (nsfw || !image) return false;
  const level = Number(image.nsfw_level);
  return Number.isFinite(level) && level >= THUMB_BLUR_LEVEL;
}

export function folderFor(nodeType, widgetName) {
  const type = String(nodeType || "");
  const name = String(widgetName || "");
  for (const [nodeRe, widgetRe, folder] of NODE_RULES) {
    if (nodeRe.test(type) && widgetRe.test(name)) return folder;
  }
  if (NODE_RULES.some(([nodeRe]) => nodeRe.test(type))) return "";
  return WIDGET_FALLBACK[name] || "";
}

export function keyOf(ref) {
  return String(ref.type) + "\u0000" + String(ref.name);
}

export function modelKey(ref, index) {
  return keyOf(ref) + "#" + index;
}

// 画布节点 → [{type, name, targets:[{node, widget}]}]，按 (类型, 名字) 去重。
export function collectRefs(nodes) {
  const out = new Map();
  for (const node of nodes || []) {
    const nodeType = node?.type || node?.comfyClass || "";
    for (const widget of node?.widgets || []) {
      const folder = folderFor(nodeType, widget?.name);
      if (!folder) continue;
      const value = String(widget?.value ?? "").trim();
      if (!value) continue;
      const key = folder + "\u0000" + value;
      if (!out.has(key)) out.set(key, { type: folder, name: value, targets: [] });
      out.get(key).targets.push({ node, widget });
    }
  }
  return Array.from(out.values());
}

export function classify(refs) {
  const buckets = { alias: [], ambiguous: [], missing: [], ok: [] };
  for (const ref of refs || []) (buckets[ref.status] || buckets.missing).push(ref);
  return buckets;
}

export function problemCount(buckets) {
  return (buckets?.alias.length || 0) + (buckets?.ambiguous.length || 0) + (buckets?.missing.length || 0);
}

export function refSig(refs) {
  return (refs || []).map((r) => keyOf(r) + "=" + r.status + (r.to || "")).sort().join("|");
}

export function typeLabel(type) {
  return TYPE_LABELS[type] || type;
}

export function versionFiles(version) {
  return (version?.files || []).filter((f) => f && f.id != null);
}

// 候选搜索词：文件名去目录、去扩展名。
export function queryFor(ref) {
  return String(ref?.name || "").replace(/\\/g, "/").split("/").pop().replace(/\.[^.]+$/, "");
}
