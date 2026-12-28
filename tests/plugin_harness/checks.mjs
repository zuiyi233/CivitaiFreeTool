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
  const posts = { settings: [], report: [], queue: [], snapshots: [], collect: [] };
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    if (req.method() !== "POST") return;
    const url = req.url();
    let body = null;
    try { body = JSON.parse(req.postData() || "{}"); } catch { /* 非 JSON 忽略 */ }
    if (url.includes("/cft/deps/search")) searches.push(body || {});
    if (url.includes("/cft/settings")) posts.settings.push(body || {});
    if (url.includes("/cft/report")) posts.report.push(body || {});
    if (url.includes("/cft/deps/queue")) posts.queue.push(body || {});
    if (url.includes("/cft/snapshots")) posts.snapshots.push(body || {});
    if (url.includes("/cftimg/collect")) posts.collect.push(body || {});
  });
  return { errors, searches, posts };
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
    const { errors, searches, posts } = track(page);
    await openHealth(page, HEALTH_NODES);
    await page.waitForSelector(".cft-wh-banner", { timeout: 15000 });
    assert.match(await page.locator(".cft-wh-banner").innerText(), /3 个模型引用对不上本地/);
    assert.match(await page.locator(".cft-wh-banner").innerText(), /可修复 1/);

    await page.locator(".cft-wh-banner .open").click();
    await page.waitForSelector(".cft-wh-panel");

    // 提交前体检档位：改一次就写回插件设置
    await page.selectOption('.cft-wh-head [data-role="preflight"]', "strict");
    await page.waitForTimeout(250);
    assert.ok(posts.settings.some((b) => (b.settings || b).preflight === "strict"),
      "preflight setting is posted");

    // 诊断面板
    await page.locator('[data-act="diag"]').click();
    await page.waitForSelector(".cft-wh-diag pre");
    assert.match(await page.locator(".cft-wh-diag pre").innerText(), /plugin/);
    await page.locator('.cft-wh-diag [data-act="x"]').click();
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
    assert.ok(posts.snapshots.length >= 1, "fix takes a snapshot first");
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

    // 排队（写进服务端队列，跨重启可见）
    await page.locator('.cft-wh-cand [data-enq="0"]').click();
    await page.waitForTimeout(400);
    assert.ok(posts.queue.some((b) => Array.isArray(b.items) && b.items.length === 1), "queue post");
    assert.match(await page.locator(".cft-wh-queue").innerText(), /下载队列/);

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

    // 体检报告导出（请求带 refs 与工作流名）
    await page.locator('[data-act="report"]').click();
    await page.waitForTimeout(400);
    assert.ok(posts.report.length >= 1, "report posted");
    assert.ok((posts.report.at(-1).refs || []).length >= 1, "report carries refs");

    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS health: banner/panel/settings/diag/snapshot/fix/search/sort/thumb/queue/report/more/empty");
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

export async function runPicker(base) {
  return withPage({ viewport: { width: 1280, height: 900 } }, async (page) => {
    const errors = [];
    const posts = { presets: [] };
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (req) => {
      if (req.method() !== "POST" || !req.url().includes("/cft/presets")) return;
      let body = null;
      try { body = JSON.parse(req.postData() || "{}"); } catch { /* 忽略 */ }
      posts.presets.push(body || {});
    });
    await page.addInitScript(() => {
      window.prompt = () => "验收预设";
      window.confirm = () => true;
    });
    await page.goto(base + "/");
    await page.waitForSelector(".cftpk-card", { timeout: 20000 });
    assert.ok(await page.locator(".cftpk-card .cftpk-ph").count() >= 1,
      "无预览图的卡片显示占位块");
    await page.locator(".cftpk-card").nth(0).click();
    await page.waitForTimeout(400);
    await page.locator(".cftpk-card").nth(1).click();
    await page.waitForTimeout(400);
    assert.match(await page.locator(".cftpk-count").innerText(), /已选 2/);
    await page.locator("[data-preset-save]").click();
    await page.waitForFunction(() => {
      const sel = document.querySelector("[data-preset]");
      return sel && Array.from(sel.options).some((o) => o.textContent.includes("验收预设"));
    }, null, { timeout: 10000 });
    assert.equal((posts.presets.at(-1).items || []).length, 2, "预设带上当前选择");
    await page.locator(".cftpk-clear").click();
    await page.waitForTimeout(200);
    assert.match(await page.locator(".cftpk-count").innerText(), /已选 0/);
    await page.selectOption("[data-preset]", "p1");
    await page.waitForTimeout(400);
    assert.match(await page.locator(".cftpk-count").innerText(), /已选 2/, "预设套用回选择");
    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS picker: placeholder / preset save / preset apply");
  });
}

export async function runTestrun(base) {
  return withPage({ viewport: { width: 1280, height: 900 } }, async (page) => {
    const errors = [];
    const posts = { runs: [], mark: [], profile: [] };
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (req) => {
      if (req.method() !== "POST") return;
      const url = req.url();
      let body = null;
      try { body = JSON.parse(req.postData() || "{}"); } catch { /* 忽略 */ }
      if (url.includes("/cft/testrun/runs")) posts.runs.push(body || {});
      if (url.includes("/cft/testrun/mark")) posts.mark.push(body || {});
      if (new URL(url).pathname === "/cft/testrun/profile") posts.profile.push(body || {});
    });
    await page.goto(base + "/testrun");
    await page.waitForSelector(".cfttr", { timeout: 20000 });
    await page.waitForSelector("[data-real]", { timeout: 10000 });
    assert.ok((await page.inputValue("[data-real]")).length > 0, "真实版提示词有默认值");
    assert.ok((await page.inputValue("[data-cartoon]")).length > 0, "卡通版提示词有默认值");
    await page.locator("[data-start]").click();
    await page.waitForSelector(".cfttr-rowitem", { timeout: 10000 });
    assert.equal((posts.runs.at(-1).loras || []).length, 2, "提交 2 个 LoRA");
    assert.ok((posts.runs.at(-1).prompts || {}).real.length > 0, "提交真实版提示词");
    assert.equal(await page.locator(".cfttr-rowitem").count(), 3, "基线 + 2 个 LoRA 共 3 行");
    await page.locator(".cfttr-rowitem").nth(1).locator("[data-mark=keep]").click();
    await page.waitForFunction(() => document.querySelectorAll(".cfttr-rowitem.keep").length === 1,
      null, { timeout: 5000 });
    assert.equal(posts.mark.at(-1).mark, "keep");

    // 档案编辑器：自动触发词 → 手动覆盖 → 保存 → 摘要更新 → 恢复自动
    const loraRow = page.locator(".cfttr-rowitem").nth(1);
    await loraRow.locator("[data-profile]").click();
    await page.waitForSelector(".cfttr-prof-in", { timeout: 5000 });
    assert.match(await page.locator("[data-p-trigger]").getAttribute("placeholder"), /@harness/,
      "档案弹窗展示自动触发词");
    await page.locator("[data-p-trigger]").fill("mychar, pixel art");
    await page.locator("[data-p-strength]").fill("0.65");
    await page.locator("[data-p-promptmode]").selectOption("custom");
    await page.locator("[data-p-real]").fill("custom real {trigger}");
    await page.locator("[data-p-save]").click();
    await page.waitForFunction(() => !document.querySelector(".cfttr-prof-in"), null, { timeout: 5000 });
    const saved = posts.profile.at(-1) || {};
    assert.equal(saved.lora_name, "Qwen2.1-白龙娘.safetensors", "保存档案带 LoRA 名");
    assert.equal(saved.profile.trigger, "mychar, pixel art");
    assert.equal(saved.profile.strength, 0.65);
    assert.equal(saved.profile.prompt_mode, "custom");
    assert.equal(saved.profile.prompt_real, "custom real {trigger}");
    await page.waitForFunction(() => {
      const el = document.querySelector(".cfttr-rowitem .cfttr-prof");
      return el && el.textContent.includes("mychar");
    }, null, { timeout: 5000 });
    assert.match(await page.locator(".cfttr-rowitem").nth(1).locator(".cfttr-prof").innerText(),
      /自定义提示词/, "摘要显示提示词模式");
    await page.locator(".cfttr-rowitem").nth(1).locator("[data-profile]").click();
    await page.waitForSelector(".cfttr-prof-in", { timeout: 5000 });
    await page.locator("[data-p-reset]").click();
    await page.waitForFunction(() => !document.querySelector(".cfttr-prof-in"), null, { timeout: 5000 });
    assert.equal((posts.profile.at(-1) || {}).reset, true, "恢复自动提交 reset");
    await page.waitForFunction(() => {
      const el = document.querySelector(".cfttr-rowitem .cfttr-prof");
      return el && el.textContent.includes("@harness");
    }, null, { timeout: 5000 });
    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS testrun: defaults / start / grid / mark / profile editor");
  });
}

export async function runImgs(base) {
  return withPage({ viewport: { width: 1280, height: 860 } }, async (page) => {
    const errors = [];
    const { posts } = track(page);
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

    // output 源 + 对比 + 收藏
    await page.locator('[data-src="output"]').click();
    await page.waitForFunction(() => document.querySelectorAll(".cftip-card").length === 2,
      null, { timeout: 15000 });
    assert.match(await page.evaluate(() => document.querySelector(".cftip-card").dataset.key), /^output:/);
    await page.locator(".cftip-card .cftip-mt").nth(0).click();
    await page.locator(".cftip-card .cftip-mt").nth(1).click();
    await page.waitForTimeout(200);
    assert.equal(await page.locator("[data-compare]").isEnabled(), true);
    await page.locator("[data-compare]").click();
    await page.waitForSelector(".cftip-cmp .cell");
    assert.equal(await page.locator(".cftip-cmp .cell").count(), 2, "compare shows two images");
    await page.locator(".cftip-cmp [data-x]").click();
    await page.locator("[data-collect]").click();
    await page.waitForTimeout(500);
    assert.ok(posts.collect.some((b) => (b.items || []).length === 2), "collect posts both items");

    assert.deepEqual(errors, [], "no page errors");
    console.log("PASS image picker: keyboard/multi-select/batch apply/sort/output/compare/collect");
  });
}
