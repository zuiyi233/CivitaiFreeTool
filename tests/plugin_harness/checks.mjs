// CFT 插件无头验收：工作流体检 / 图片选择器 / LoRA 栈芯片。由 run.cjs 起 mock 桥后调用。
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
import assert from "node:assert/strict";

const HEALTH_NODES = [
  { id: 1, type: "LoraLoader", widgets: [{ name: "lora_name", value: "White_Dragon_Girl.safetensors" }] },
  { id: 2, type: "CheckpointLoaderSimple", widgets: [{ name: "ckpt_name", value: "SDXL/base.safetensors" }] },
  { id: 3, type: "VAELoader", widgets: [{ name: "vae_name", value: "kl-f8.safetensors" }] },
  { id: 4, type: "SomeCustomNode", widgets: [{ name: "model_name", value: "ignored.safetensors" }] },
];

async function withPage(options, fn) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage(options);
    return await fn(page);
  } finally {
    await browser.close();
  }
}

function track(page) {
  const errors = [];
  const searches = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    if (req.method() === "POST" && req.url().includes("/cft/deps/search")) {
      try { searches.push(JSON.parse(req.postData() || "{}")); } catch { /* 非 JSON 忽略 */ }
    }
  });
  return { errors, searches };
}

async function openHealth(page, nodes) {
  await page.goto(page._base + "/health");
  await page.waitForFunction(() => window.__ready === true && !!window.__cftExt, null, { timeout: 20000 });
  await page.evaluate(async (payload) => {
    window.__app.graph._nodes = payload;
    await window.__cftExt.setup();
  }, nodes);
}

async function triggerMenu(page) {
  await page.evaluate(() => {
    const entry = window.__cftExt.getCanvasMenuOptions().filter(Boolean)
      .find((i) => String(i.content || "").includes("检查模型引用"));
    if (!entry) throw new Error("canvas menu entry missing");
    entry.callback();
  });
}

export async function runHealth(base) {
  return withPage({ viewport: { width: 1280, height: 900 } }, async (page) => {
    page._base = base;
    const { errors, searches } = track(page);
    await openHealth(page, HEALTH_NODES);
    await page.waitForSelector(".cft-wh-banner", { timeout: 15000 });
    assert.match(await page.locator(".cft-wh-banner").innerText(), /3 个模型引用对不上本地/);
    assert.match(await page.locator(".cft-wh-banner").innerText(), /可修复 1/);

    await page.locator(".cft-wh-banner .open").click();
    await page.waitForSelector(".cft-wh-panel");
    assert.equal(await page.locator(".cft-wh-row").count(), 3, "three problem rows");
    assert.deepEqual(await page.$$eval(".cft-wh-row .ty", (els) => els.map((e) => e.textContent)),
      ["LoRA", "Checkpoint", "VAE"]);

    await page.locator('[data-type="checkpoints"]').click();
    assert.equal(await page.locator(".cft-wh-row").count(), 1, "type filter narrows the list");
    await page.locator('[data-type=""]').click();
    assert.equal(await page.locator(".cft-wh-row").count(), 3);

    await page.locator('.cft-wh-row:has-text("SDXL/base.safetensors") [data-node]').click();
    assert.equal(await page.evaluate(() => window.__centered), 2, "node chip centers the node");

    await page.locator(".cft-wh-row").first().focus();
    await page.keyboard.press("ArrowDown");
    assert.equal(await page.evaluate(() => document.activeElement?.dataset?.i), "1");

    await page.locator('.cft-wh-row:has-text("kl-f8.safetensors") [data-ignore]').click();
    assert.equal(await page.locator(".cft-wh-row").count(), 2, "ignored row leaves the problem list");
    assert.match(await page.locator('[data-filter="ignored"]').innerText(), /已忽略 1/);
    await page.locator('[data-filter="ignored"]').click();
    assert.equal(await page.locator(".cft-wh-row").count(), 1, "ignored filter shows it");
    await page.locator(".cft-wh-row [data-unignore]").click();
    await page.locator('[data-filter="problems"]').click();
    assert.equal(await page.locator(".cft-wh-row").count(), 3, "restore brings it back");

    await page.locator('.cft-wh-panel [data-fix]').first().click();
    await page.waitForTimeout(900);
    assert.equal(await page.evaluate(() => window.__app.graph._nodes[0].widgets[0].value),
      "Qwen2.1-白龙娘.safetensors");
    await page.waitForTimeout(700);
    assert.equal(await page.locator(".cft-wh-row").count(), 2);
    assert.match(await page.locator(".cft-wh-banner").innerText(), /2 个模型引用对不上本地/);

    const ckptRow = page.locator('.cft-wh-row:has-text("SDXL/base.safetensors")');
    await ckptRow.locator("[data-find]").click();
    await page.selectOption(".cft-wh-exp [data-sort]", "Most Downloaded");
    await page.locator(".cft-wh-exp [data-search]").click();
    await page.waitForSelector(".cft-wh-cand .c", { timeout: 25000 });
    assert.equal(searches.at(-1).sort, "Most Downloaded", "sort is passed to the desktop");
    assert.match(await page.locator(".cft-wh-cand img.cth").first().getAttribute("src"),
      /^\/cft\/thumb\?u=/);
    assert.equal(await page.locator(".cft-wh-cand .local").count(), 0, "first candidate is not local");

    await page.locator('.cft-wh-cand [data-dl="0"]').click();
    await page.waitForSelector(".cft-wh-prog", { timeout: 10000 });
    await page.waitForFunction(() => {
      const txt = document.querySelector(".cft-wh-prog .txt");
      return txt && /已完成/.test(txt.textContent);
    }, null, { timeout: 25000 });
    const toasts = await page.evaluate(() => window.__toasts || []);
    assert.ok(toasts.some((t) => /下载完成/.test(String(t.summary || ""))), JSON.stringify(toasts));

    await page.locator("[data-more]").click();
    await page.waitForFunction(() => document.querySelectorAll(".cft-wh-cand .c").length === 2,
      null, { timeout: 25000 });
    assert.equal(await page.locator(".cft-wh-cand .local").count(), 1, "second candidate is local");
    await page.locator('.cft-wh-cand [data-uselocal="1"]').click();
    await page.waitForTimeout(900);
    assert.equal(await page.evaluate(() => window.__app.graph._nodes[1].widgets[0].value),
      "SDXL/sd_xl_refiner_1.0.safetensors", "use-local rewrites the checkpoint");

    await page.locator('.cft-wh-row:has-text("kl-f8.safetensors") select[data-hit]').selectOption({ index: 1 });
    await page.locator('.cft-wh-row:has-text("kl-f8.safetensors") [data-adopt]').click();
    await page.waitForTimeout(1000);
    assert.equal(await page.locator(".cft-wh-row").count(), 0);
    assert.equal(await page.locator(".cft-wh-banner").count(), 0, "banner disappears when clean");
    assert.match(await page.locator(".cft-wh-panel").innerText(), /没有需要处理的模型引用/);

    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS health: banner/panel/type-filter/node-focus/keyboard/ignore/fix/search/sort/thumb/progress/local/more/empty");
  });
}

export async function runHealthOk(base) {
  return withPage({ viewport: { width: 1280, height: 900 } }, async (page) => {
    page._base = base;
    const { errors } = track(page);
    await openHealth(page, [
      { id: 7, type: "LoraLoader", widgets: [{ name: "lora_name", value: "Qwen2.1-白龙娘.safetensors" }] },
    ]);
    await page.waitForTimeout(2600);
    assert.equal(await page.locator(".cft-wh-banner").count(), 0);
    assert.equal(await page.locator(".cft-wh-panel").count(), 0);

    await triggerMenu(page);
    await page.waitForSelector(".cft-wh-panel", { timeout: 15000 });
    const text = await page.locator(".cft-wh-panel").innerText();
    assert.match(text, /1 条引用/);
    assert.match(text, /没有需要处理的模型引用/);
    const toasts = await page.evaluate(() => window.__toasts || []);
    assert.ok(toasts.some((t) => /全部在位/.test(String(t.summary || ""))), JSON.stringify(toasts));

    await page.evaluate(() => {
      window.__app.graph._nodes = [];
      window.__toasts = [];
      const entry = window.__cftExt.getCanvasMenuOptions().filter(Boolean)
        .find((i) => String(i.content || "").includes("检查模型引用"));
      entry.callback();
    });
    await page.waitForTimeout(1000);
    const empty = await page.evaluate(() => window.__toasts || []);
    assert.ok(empty.some((t) => /没有模型引用/.test(String(t.summary || ""))), JSON.stringify(empty));
    assert.equal(await page.locator(".cft-wh-panel").count(), 0);

    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS health-ok: panel when clean + empty-workflow hint");
  });
}

export async function runStack(base) {
  return withPage({ viewport: { width: 1100, height: 800 } }, async (page) => {
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(base + "/stack");
    await page.waitForFunction(() => window.__ready === true && !!window.__cftExt, null, { timeout: 20000 });

    await page.evaluate(() => {
      const ext = window.__cftExt;
      function FakeNode() {}
      ext.beforeRegisterNodeDef(FakeNode, { name: "CftLoraStack" });
      const node = {
        id: 7,
        widgets: [{
          name: "loras_json",
          value: JSON.stringify([{ name: "A.safetensors", sm: 1 }, { name: "B.safetensors", sm: 1 },
            { name: "C.safetensors", sm: 1 }]),
        }],
        addDOMWidget(name, type, el, opts) {
          document.body.appendChild(el);
          const widget = { name };
          Object.defineProperty(widget, "value",
            { get: () => opts.getValue(), set: (v) => opts.setValue(v) });
          node.widgets.push(widget);
          return widget;
        },
        onResize() {},
        onConfigure() {},
      };
      window.__node = node;
      FakeNode.prototype.onNodeCreated.call(node);
    });

    await page.waitForSelector(".cft-ls-chip");
    assert.deepEqual(await page.$$eval(".cft-ls-chip .ord", (els) => els.map((e) => e.textContent)),
      ["1", "2", "3"]);
    await page.locator(".cft-ls-chip").first().focus();
    await page.keyboard.press("Alt+ArrowDown");
    assert.deepEqual(await page.$$eval(".cft-ls-chip .nm", (els) => els.map((e) => e.textContent)),
      ["B.safetensors", "A.safetensors", "C.safetensors"]);
    await page.keyboard.press("Space");
    assert.equal(await page.locator(".cft-ls-chip.off").count(), 1);
    await page.keyboard.press("Space");
    assert.equal(await page.locator(".cft-ls-chip.off").count(), 0);
    await page.evaluate(() => {
      const chips = document.querySelectorAll(".cft-ls-chip");
      const from = chips[2];
      const to = chips[0];
      const dt = new DataTransfer();
      from.dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer: dt }));
      const rect = to.getBoundingClientRect();
      const opts = { bubbles: true, cancelable: true, dataTransfer: dt,
        clientX: rect.left + 6, clientY: rect.top + 3 };
      to.dispatchEvent(new DragEvent("dragover", opts));
      to.dispatchEvent(new DragEvent("drop", opts));
      from.dispatchEvent(new DragEvent("dragend", { bubbles: true, dataTransfer: dt }));
    });
    assert.deepEqual(await page.$$eval(".cft-ls-chip .nm", (els) => els.map((e) => e.textContent)),
      ["C.safetensors", "B.safetensors", "A.safetensors"]);
    assert.deepEqual(await page.evaluate(() => JSON.parse(window.__node.widgets
      .find((w) => w.name === "loras_json").value).map((e) => e.name)),
      ["C.safetensors", "B.safetensors", "A.safetensors"]);
    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS stack: chips order / keyboard toggle / drag reorder");
  });
}

export async function runImgs(base) {
  return withPage({ viewport: { width: 1280, height: 860 } }, async (page) => {
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.addInitScript(() => {
      localStorage.setItem("cftip_recent", JSON.stringify(["reference:2"]));
    });
    await page.goto(base + "/imgs");
    await page.waitForSelector(".cftip-card", { timeout: 20000 });
    await page.waitForTimeout(300);
    assert.equal(await page.locator(".cftip-card").count(), 3);

    const kbKey = () => page.evaluate(() => {
      const card = document.querySelector(".cftip-card.kb");
      return card ? card.dataset.key : null;
    });
    assert.equal(await kbKey(), "reference:1");
    await page.keyboard.press("ArrowRight");
    assert.equal(await kbKey(), "reference:2");
    await page.keyboard.press("End");
    assert.equal(await kbKey(), "reference:3");
    await page.keyboard.press("Enter");
    assert.equal(await page.locator(".cftip-card.sel").count(), 1);
    assert.match(await page.locator(".cftip-count").innerText(), /已选 1 张/);
    await page.keyboard.press("Space");
    assert.equal(await page.locator(".cftip-card.multi").count(), 1);
    assert.match(await page.locator(".cftip-count").innerText(), /批量 1 张/);
    assert.equal(await page.locator("[data-apply-many]").isEnabled(), true);
    await page.locator("[data-apply-many]").click();
    await page.waitForTimeout(250);
    assert.deepEqual(await page.evaluate(() => window.__many),
      [{ src: "reference", id: 3, path: "", label: "图三" }]);

    await page.goto(base + "/imgs");
    await page.waitForSelector(".cftip-card", { timeout: 20000 });
    await page.selectOption("[data-sort]", "recent");
    await page.waitForTimeout(300);
    const order = await page.evaluate(() =>
      Array.from(document.querySelectorAll(".cftip-card")).map((c) => c.dataset.key));
    assert.equal(order[0], "reference:2");
    await page.keyboard.press("/");
    assert.equal(await page.evaluate(() => document.activeElement?.getAttribute("data-q") !== null), true);

    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS image picker: keyboard/multi-select/batch apply/recent sort/search focus");
  });
}
