/* CFT LoRA 选择器/堆栈纯逻辑回归：别名键、画布引用体检、列表重排、网格键盘导航、最近使用排序。
 * 跑法：node tests/test_plugin_picker_logic.cjs
 */
const fs = require("fs");
const path = require("path");
const assert = require("assert/strict");
const { pathToFileURL } = require("url");

const root = path.resolve(__dirname, "..");
const logic = pathToFileURL(path.join(
  root, "comfyui_plugins/cft-lora-picker/web/js/cft_picker_logic.js")).href;
const stackSrc = fs.readFileSync(path.join(
  root, "comfyui_plugins/cft-lora-picker/web/js/cft_lora_stack.js"), "utf8");
const pickerSrc = fs.readFileSync(path.join(
  root, "comfyui_plugins/cft-lora-picker/web/js/cft_lora_picker.js"), "utf8");

let passed = 0;
const ok = (name) => { passed++; console.log("OK " + name); };

(async () => {
  const { aliasKey, analyzeLoraRefs, moveEntry, stepGridIndex, sortByRecent } = await import(logic);

  // 1) 引用名归一化：分隔符/大小写/量化后缀都不影响身份
  assert.equal(aliasKey("White_Dragon-Girl Chat.safetensors"), "white dragon girl chat");
  assert.equal(aliasKey("D:/models/lora/Krea2_moody_v20_fp8.safetensors"), "krea2 moody v20");
  assert.equal(aliasKey(""), "");
  ok("aliasKey normalizes separators, paths and quant suffixes");

  // 2) 画布引用体检：本地同名不动、唯一别名可修、多命中报歧义、没有就缺失
  const items = [
    { name: "中文/白龙娘.safetensors", aliases: ["white_dragon_girl.safetensors"] },
    { name: "A/x.safetensors", aliases: ["shared_name.safetensors"] },
    { name: "B/y.safetensors", aliases: ["shared_name.safetensors"] },
    { name: "C/keep.safetensors" },
  ];
  const nodes = [{
    id: 3,
    widgets: [
      { name: "lora_name", value: "中文/白龙娘.safetensors" },
      { name: "lora_name", value: "White_Dragon_Girl" },
      { name: "lora_name", value: "shared-name" },
      { name: "lora_name", value: "gone.safetensors" },
      { name: "lora_name", value: "" },
      { name: "ckpt_name", value: "should_be_ignored.safetensors" },
    ],
  }];
  const res = analyzeLoraRefs(nodes, items);
  assert.deepEqual(res.fixable, [{ ref: "White_Dragon_Girl", to: "中文/白龙娘.safetensors" }]);
  assert.equal(res.ambiguous.length, 1);
  assert.equal(res.ambiguous[0].ref, "shared-name");
  assert.equal(res.ambiguous[0].hits.length, 2);
  assert.deepEqual(res.missing, ["gone.safetensors"]);
  // 按引用名去重：同一引用出现在两个节点只报一次
  const dup = analyzeLoraRefs([nodes[0], { id: 9, widgets: [{ name: "lora_name", value: "gone.safetensors" }] }], items);
  assert.deepEqual(dup.missing, ["gone.safetensors"]);
  // 库为空时全部算缺失，不误报可修复
  assert.deepEqual(analyzeLoraRefs([{ widgets: [{ name: "lora_name", value: "whatever" }] }], []).missing, ["whatever"]);
  ok("analyzeLoraRefs splits fixable / ambiguous / missing and dedupes");

  // 3) 重排：to 是移除后的最终下标，越界夹到两端
  assert.deepEqual(moveEntry(["a", "b", "c"], 0, 1), ["b", "a", "c"]);
  assert.deepEqual(moveEntry(["a", "b", "c"], 0, 2), ["b", "c", "a"]);
  assert.deepEqual(moveEntry(["a", "b", "c"], 2, 0), ["c", "a", "b"]);
  assert.deepEqual(moveEntry(["a", "b", "c"], 1, 99), ["a", "c", "b"]);
  assert.deepEqual(moveEntry(["a"], 0, 1), ["a"]);
  assert.deepEqual(moveEntry([], 0, 1), []);
  ok("moveEntry clamps and keeps the list shape");

  // 4) 网格键盘导航：按列跳、Home/End、越界夹住、未知键不动
  assert.equal(stepGridIndex(2, 4, 10, "ArrowDown"), 6);
  assert.equal(stepGridIndex(6, 4, 10, "ArrowUp"), 2);
  assert.equal(stepGridIndex(1, 4, 10, "ArrowUp"), 0);
  assert.equal(stepGridIndex(8, 4, 10, "ArrowDown"), 9);
  assert.equal(stepGridIndex(3, 4, 10, "ArrowRight"), 4);
  assert.equal(stepGridIndex(0, 4, 10, "End"), 9);
  assert.equal(stepGridIndex(9, 4, 10, "Home"), 0);
  assert.equal(stepGridIndex(5, 4, 10, "Escape"), 5);
  assert.equal(stepGridIndex(0, 4, 0, "ArrowDown"), -1);
  ok("stepGridIndex walks the grid and clamps at both ends");

  // 5) 最近使用排序：用过的按顺序在前，没用过的按名字在后
  const list = [{ name: "c" }, { name: "a" }, { name: "b" }];
  assert.deepEqual(sortByRecent(list, ["b"]).map(x => x.name), ["b", "a", "c"]);
  assert.deepEqual(sortByRecent(list, []).map(x => x.name), ["a", "b", "c"]);
  assert.deepEqual(sortByRecent(list, ["c", "a"]).map(x => x.name), ["c", "a", "b"]);
  ok("sortByRecent keeps used entries first and falls back to name order");

  // 6) 两个前端都复用同一份纯逻辑（防止再次复制出第二套别名归一化）
  assert.ok(stackSrc.includes('from "./cft_picker_logic.js"'), "stack 应复用 cft_picker_logic");
  assert.ok(!/function aliasKey\(/.test(stackSrc), "stack 不应再自带 aliasKey");
  assert.ok(stackSrc.includes("analyzeLoraRefs"), "stack 的体检/修复应走共享分析");
  assert.ok(stackSrc.includes("cft-wf-banner"), "stack 应提供工作流体检横幅");
  assert.ok(pickerSrc.includes('value="recent"'), "picker 应有最近使用排序");
  assert.ok(pickerSrc.includes("stepGridIndex"), "picker 键盘导航应复用纯逻辑");
  ok("stack and picker reuse the shared pure logic");

  console.log(`PASS ${passed} checks (cft picker logic)`);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
