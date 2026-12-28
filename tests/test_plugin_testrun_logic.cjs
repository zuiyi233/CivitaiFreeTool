/* CFT 批量试跑纯逻辑回归：网格分组（基线置顶）、进度、家族推断、状态/标记文案、节点摘要。
 * 跑法：node tests/test_plugin_testrun_logic.cjs
 */
const path = require("path");
const assert = require("assert/strict");
const { pathToFileURL } = require("url");

const root = path.resolve(__dirname, "..");
const logic = pathToFileURL(path.join(
  root, "comfyui_plugins/cft-lora-picker/web/js/cft_testrun_logic.js")).href;

let passed = 0;
const ok = (name) => { passed++; console.log("OK " + name); };

(async () => {
  const {
    groupRows, progressOf, inferTemplate, statusLabel, markLabel, nodeSummary, runStatusLabel,
    profileSummary,
  } = await import(logic);

  // 1) 网格分组：同一 LoRA 的 real/cartoon 合成一行，基线永远置顶，标记随行
  const jobs = [
    { lora_key: "k1", lora_name: "a.safetensors", prompt_key: "real", status: "done", mark: "" },
    { lora_key: "k1", lora_name: "a.safetensors", prompt_key: "cartoon", status: "pending", mark: "" },
    { lora_key: "__baseline__", lora_name: "", prompt_key: "real", status: "done", mark: "" },
    { lora_key: "__baseline__", lora_name: "", prompt_key: "cartoon", status: "done", mark: "" },
    { lora_key: "k2", lora_name: "b.safetensors", prompt_key: "real", status: "failed", mark: "keep" },
  ];
  const rows = groupRows(jobs);
  assert.equal(rows.length, 3);
  assert.equal(rows[0].lora_key, "__baseline__");
  assert.equal(rows[1].lora_key, "k1");
  assert.equal(rows[1].cells.real.status, "done");
  assert.equal(rows[1].cells.cartoon.status, "pending");
  assert.equal(rows[2].mark, "keep");
  assert.equal(groupRows([]).length, 0);
  assert.equal(groupRows(null).length, 0);
  ok("groupRows merges prompts per LoRA and pins baseline first");

  // 2) 进度：完成/失败/取消都算已结束，进行中单列
  const p = progressOf({ progress: { total: 10, done: 6, failed: 1, skipped: 1, active: 2 } });
  assert.equal(p.pct, 80);
  assert.equal(p.active, 2);
  assert.equal(progressOf({}).pct, 0);
  assert.equal(progressOf(null).total, 0);
  ok("progressOf computes percent and active count");

  // 3) 家族推断：按 baseModel 多数票，忽略不支持的模板
  const templates = [
    { id: "moss", supported: true, base_models: ["moss image", "moss"] },
    { id: "krea2", supported: true, base_models: ["krea 2", "krea2"] },
    { id: "h3", supported: false, base_models: ["minimax h3"] },
  ];
  const items = [
    { base: "MOSS Image" }, { base: "MOSS Image" }, { base: "Krea 2" },
  ];
  assert.equal(inferTemplate(items, templates), "moss");
  assert.equal(inferTemplate([{ base: "Krea 2" }, { base: "Krea 2" }, { base: "MOSS" }], templates), "krea2");
  assert.equal(inferTemplate([{ base: "MiniMax H3" }], templates), "");
  assert.equal(inferTemplate([{ base: "" }], templates), "");
  assert.equal(inferTemplate([], templates), "");
  ok("inferTemplate picks majority supported family");

  // 4) 文案：状态 / 标记 / 运行状态
  assert.equal(statusLabel("done"), "完成");
  assert.equal(statusLabel("failed"), "失败");
  assert.equal(statusLabel("weird"), "weird");
  assert.equal(markLabel("keep"), "保留");
  assert.equal(markLabel(""), "未标记");
  assert.equal(runStatusLabel("paused"), "已暂停");
  ok("status and mark labels");

  // 5) 在线节点摘要：只列 online 的，带 GPU
  const nodes = [
    { name: "桌面", online: true, gpu: "RTX 3090" },
    { name: "笔记本", online: false, gpu: "RTX 4060" },
    { node_id: "t10", online: true, gpu: "" },
  ];
  assert.deepEqual(nodeSummary(nodes), ["桌面 · RTX 3090", "t10"]);
  assert.deepEqual(nodeSummary(null), []);
  ok("nodeSummary lists online nodes with GPU");

  // 6) 档案摘要：触发词 / 强度 / 提示词模式
  assert.equal(profileSummary({ trigger: "@artist", strength: 0.6 }, {}), "触发词：@artist · 强度 0.6");
  assert.equal(profileSummary({ trigger: "x".repeat(40), strength: 0.8, prompt_mode: "custom" }, {}),
    "触发词：" + "x".repeat(28) + "… · 强度 0.8 · 自定义提示词");
  assert.equal(profileSummary({}, { trigger: "jobtrig", strength: 1 }), "触发词：jobtrig · 强度 1");
  assert.equal(profileSummary({}, {}), "");
  ok("profileSummary shows trigger, strength and prompt mode");

  console.log(`\nPASS cft testrun logic (${passed} checks)`);
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
