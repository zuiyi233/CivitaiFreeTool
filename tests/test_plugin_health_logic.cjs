/* CFT 工作流体检纯逻辑回归：节点→模型引用映射、去重、状态归类、签名与候选搜索词。
 * 跑法：node tests/test_plugin_health_logic.cjs
 */
const path = require("path");
const assert = require("assert/strict");
const { pathToFileURL } = require("url");

const root = path.resolve(__dirname, "..");
const logic = pathToFileURL(path.join(
  root, "comfyui_plugins/cft-lora-picker/web/js/cft_health_logic.js")).href;

let passed = 0;
const ok = (name) => { passed++; console.log("OK " + name); };

(async () => {
  const {
    folderFor, collectRefs, classify, problemCount, refSig, queryFor, versionFiles, modelKey,
    candidateImage, thumbSrc, thumbNeedsBlur, downloadTaskView, graphSig, paidNote,
    SEARCH_PAGE, SEARCH_SORTS,
  } = await import(logic);

  // 1) 节点类型 + 控件名 → folder_paths 类型
  assert.equal(folderFor("CheckpointLoaderSimple", "ckpt_name"), "checkpoints");
  assert.equal(folderFor("LoraLoader", "lora_name"), "loras");
  assert.equal(folderFor("LoraLoaderModelOnly", "lora_name"), "loras");
  assert.equal(folderFor("VAELoader", "vae_name"), "vae");
  assert.equal(folderFor("UNETLoader", "unet_name"), "diffusion_models");
  assert.equal(folderFor("DualCLIPLoader", "clip_name1"), "text_encoders");
  assert.equal(folderFor("DualCLIPLoaderGGUF", "clip_name2"), "text_encoders");
  assert.equal(folderFor("UnetLoaderGGUF", "unet_name"), "diffusion_models");
  assert.equal(folderFor("IPAdapterModelLoader", "ipadapter_file"), "ipadapter");
  assert.equal(folderFor("ADE_LoadAnimateDiffModel", "model_name"), "animatediff_models");
  assert.equal(folderFor("ONNXDetectorProvider", "model_name"), "onnx");
  assert.equal(folderFor("SAMModelLoader", "model_name"), "sams");
  assert.equal(folderFor("UltralyticsDetectorProvider", "model_name"), "ultralytics");
  assert.equal(folderFor("WanVideoModelLoader", "model"), "", "unknown widget stays uncovered");
  assert.equal(folderFor("CLIPVisionLoader", "clip_name"), "clip_vision");
  assert.equal(folderFor("ControlNetLoader", "control_net_name"), "controlnet");
  assert.equal(folderFor("UpscaleModelLoader", "model_name"), "upscale_models");
  assert.equal(folderFor("StyleModelLoader", "style_model_name"), "style_models");
  // 已知 loader 的其它控件不算模型引用
  assert.equal(folderFor("CheckpointLoaderSimple", "config_name"), "");
  // 未知节点：名字足够独特的控件才兜底
  assert.equal(folderFor("SomeCustomLoader", "lora_name"), "loras");
  assert.equal(folderFor("SomeCustomLoader", "model_name"), "");
  assert.equal(folderFor("SomeCustomNode", "seed"), "");
  ok("folderFor maps loader widgets and ignores ambiguous ones");

  // 2) 收集引用：去重到 (类型, 名字)，保留所有节点控件句柄
  const widgetA = { name: "lora_name", value: "A.safetensors" };
  const widgetB = { name: "lora_name", value: "A.safetensors" };
  const nodes = [
    { id: 1, type: "LoraLoader", widgets: [widgetA] },
    { id: 2, type: "LoraLoaderModelOnly", widgets: [widgetB] },
    { id: 3, type: "CheckpointLoaderSimple", widgets: [{ name: "ckpt_name", value: "SDXL/base.safetensors" }] },
    { id: 4, type: "VAELoader", widgets: [{ name: "vae_name", value: "  " }] },
    { id: 5, type: "SomeCustomNode", widgets: [{ name: "model_name", value: "ignore.safetensors" }] },
  ];
  const refs = collectRefs(nodes);
  assert.equal(refs.length, 2, "同一引用只出一条");
  const lora = refs.find((r) => r.type === "loras");
  assert.equal(lora.name, "A.safetensors");
  assert.equal(lora.targets.length, 2, "两个节点共用一个引用");
  assert.equal(lora.targets[0].widget, widgetA);
  assert.equal(refs.find((r) => r.type === "checkpoints").name, "SDXL/base.safetensors");
  ok("collectRefs dedupes by type+name and keeps widget handles");

  // 3) 状态归类与问题计数
  const buckets = classify([
    { type: "loras", name: "a", status: "alias", to: "b" },
    { type: "loras", name: "c", status: "missing" },
    { type: "vae", name: "d", status: "ambiguous", hits: ["x", "y"] },
    { type: "checkpoints", name: "e", status: "ok" },
  ]);
  assert.equal(buckets.alias.length, 1);
  assert.equal(buckets.missing.length, 1);
  assert.equal(buckets.ambiguous.length, 1);
  assert.equal(buckets.ok.length, 1);
  assert.equal(problemCount(buckets), 3);
  assert.equal(problemCount(classify([])), 0);
  ok("classify/ problemCount split statuses");

  // 4) 签名：状态或修复目标变化才变
  const one = [{ type: "loras", name: "a", status: "alias", to: "b" }];
  assert.equal(refSig(one), refSig([Object.assign({}, one[0])]));
  assert.notEqual(refSig(one), refSig([{ type: "loras", name: "a", status: "missing" }]));
  assert.notEqual(refSig(one), refSig([{ type: "loras", name: "a", status: "alias", to: "c" }]));
  ok("refSig tracks status and fix targets");

  // 5) 候选搜索词 / 版本文件过滤 / 模型键
  assert.equal(queryFor({ name: "中文/白龙娘.safetensors" }), "白龙娘");
  assert.equal(queryFor({ name: "SDXL\\base.ckpt" }), "base");
  assert.deepEqual(versionFiles({ files: [{ id: 1 }, null, { id: null }, { id: 2 }] }).map((f) => f.id), [1, 2]);
  assert.notEqual(modelKey({ type: "loras", name: "a" }, 0), modelKey({ type: "loras", name: "a" }, 1));
  ok("queryFor / versionFiles / modelKey");

  // 6) 候选样图：跳过空图、优先 thumb、NSFW 等级够高才打码
  const version = { images: [null, {}, {
    url: "https://image.civitai.com/u/original=true/1.jpeg",
    thumb: "https://image.civitai.com/u/width=160,optimized=true/1.jpeg",
    nsfw_level: 4,
  }] };
  const shot = candidateImage(version);
  assert.equal(thumbSrc(shot), "https://image.civitai.com/u/width=160,optimized=true/1.jpeg");
  assert.equal(thumbSrc({ url: "https://x/y.jpeg" }), "https://x/y.jpeg");
  assert.equal(thumbSrc(null), "");
  assert.equal(candidateImage({ images: [] }), null);
  assert.equal(candidateImage(null), null);
  assert.equal(thumbNeedsBlur(shot, false), true);
  assert.equal(thumbNeedsBlur(shot, true), false);
  assert.equal(thumbNeedsBlur({ url: "u", nsfw_level: 2 }, false), false);
  assert.equal(thumbNeedsBlur({ url: "u" }, false), false);
  assert.equal(thumbNeedsBlur(null, false), false);
  ok("candidateImage / thumbSrc / thumbNeedsBlur");

  // 7) 未纳入体检的类型单独成桶；下载进度视图；画布签名；搜索排序表
  const mixed = classify([{ status: "unsupported" }, { status: "missing" }, { status: "ok" }]);
  assert.equal(mixed.unsupported.length, 1, "unsupported gets its own bucket");
  assert.equal(mixed.missing.length, 1);
  assert.equal(problemCount(mixed), 1, "unsupported is not counted as a problem");
  assert.equal(downloadTaskView({ status: "downloading", progress: 42.5 }).pct, 42.5);
  assert.equal(downloadTaskView({ status: "downloading", progress: 42.5 }).text, "下载中");
  assert.equal(downloadTaskView({ status: "done", progress: 10 }).pct, 100);
  assert.equal(downloadTaskView({ status: "error", progress: 10 }).tone, "bad");
  assert.equal(downloadTaskView({ status: "paused", progress: 10 }).text, "已暂停");
  assert.equal(downloadTaskView(null).text, "已提交");
  assert.notEqual(graphSig([{ type: "a", name: "b" }]), graphSig([{ type: "a", name: "c" }]));
  assert.equal(graphSig([{ type: "a", name: "b" }]), graphSig([{ type: "a", name: "b" }]));
  assert.equal(SEARCH_PAGE, 12);
  assert.deepEqual(SEARCH_SORTS.map((s) => s.value), ["", "Most Downloaded", "Newest", "Highest Rated"]);
  ok("unsupported bucket / downloadTaskView / graphSig / search sorts");

  // 8) 付费 / 限时解锁提示：kind + deadline → 给用户看的一句话
  const now = Date.UTC(2026, 11, 28, 0, 0, 0);
  assert.equal(paidNote(null), "");
  assert.equal(paidNote({ ok: false, msg: "x" }), "");
  assert.equal(paidNote({ paid: true, kind: "paid_permanent" }), "付费（永久买断，未解锁）");
  assert.equal(paidNote({ paid: true, kind: "unavailable" }), "模型当前不可下载");
  const future = Math.floor((now + 3 * 86400000) / 1000);
  const note = paidNote({ paid: true, kind: "early_access", deadline: future }, now);
  assert.ok(note.includes("限时解锁") && note.includes("约 3 天后免费"), note);
  assert.equal(paidNote({ paid: true, kind: "early_access", deadline: Math.floor(now / 1000) - 10 }, now),
    "限时解锁已到期（重新搜索后再试）");
  assert.equal(paidNote({ paid: true, msg: "需付费（Early Access，未解锁）" }), "需付费（Early Access，未解锁）");
  ok("paidNote maps paid kind/deadline to a clear note");

  console.log(`PASS ${passed} checks (cft workflow health logic)`);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
