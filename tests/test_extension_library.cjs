/* Extension library v1: local model index, filtering and on-demand AI dossier. */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const assert = require("node:assert/strict");

const ROWS = [
  {
    path: "D:\\C站\\H3_Fight_Flow_V1.safetensors",
    name: "H3_Fight_Flow_V1.safetensors",
    size: 155110296,
    mtime: 300,
    type: "LORA",
    type_filter: "LORA",
    base: "MiniMax H3",
    ver: "v1.0",
    url: "https://civitai.com/models/2989579",
    trainedWords: ["Unarmed combat interaction", "Melee weapon interaction"],
    civitai_name: "H3 Fight Flow V1 | Continuous Fight Interaction LoRA",
  },
  {
    path: "D:\\C站\\SDXL_Checkpoint.safetensors",
    name: "SDXL_Checkpoint.safetensors",
    size: 6442450944,
    mtime: 200,
    type: "Checkpoint",
    type_filter: "Checkpoint",
    base: "SDXL 1.0",
    ver: "v2.1",
    url: "https://civitai.com/models/100",
    trainedWords: [],
    civitai_name: "SDXL Base Checkpoint",
  },
  {
    path: "D:\\C站\\Flux_LoRA.safetensors",
    name: "Flux_LoRA.safetensors",
    size: 104857600,
    mtime: 100,
    type: "LORA",
    type_filter: "LORA",
    base: "Flux.1 D",
    ver: "v1.0",
    url: "https://civitai.com/models/200",
    trainedWords: ["flux style"],
    civitai_name: "Flux Style LoRA",
  },
];

function mockInit(mockRows) {
  const event = () => ({ addListener() {}, removeListener() {} });
  const noop = async () => ({});
  const store = {};
  window.__toolCalls = [];
  window.__scanMode = "ok";
  window.chrome = {
    runtime: { id: "test", getManifest: () => ({ version: "2.8.5" }), sendMessage: noop,
      getURL: (value) => value, onMessage: event(), onInstalled: event(), onStartup: event(), lastError: null },
    storage: { local: {
      get: (key, cb) => {
        const value = key ? { [key]: store[key] } : { ...store };
        if (typeof cb === "function") { cb(value); return; }
        return value;
      },
      set: (value, cb) => { Object.assign(store, value); if (typeof cb === "function") cb(); return Promise.resolve(); },
      remove: async (key) => { delete store[key]; },
    } },
    tabs: { query: async () => [], create: noop, sendMessage: noop, onCreated: event(),
      onUpdated: event(), onRemoved: event(), onActivated: event(), onMoved: event() },
    action: { setBadgeText: noop, setTitle: noop, setBadgeBackgroundColor: noop, onClicked: event() },
    sidePanel: { open: noop, setPanelBehavior: noop },
    alarms: { create: noop, clear: noop, getAll: async () => [], onAlarm: event() },
    notifications: { create: noop, onClicked: event() },
    windows: { onFocusChanged: event(), get: noop, getAll: async () => [] },
    downloads: { download: noop },
    contextMenus: { create: noop, removeAll: noop, onClicked: event() },
    scripting: { executeScript: noop },
  };
  window.fetch = async (url, options) => {
    const text = String(url);
    let body = { ok: true };
    if (text.includes("/api/health")) {
      body = { ok: true, app: "CivitaiFreeTool", version: "2.13.6",
        bridge: { protocol: 1, features: ["download_evidence", "asset_audit", "asset_sync"] } };
    } else if (text.includes("/api/automation/tool")) {
      let request = {};
      try { request = JSON.parse((options && options.body) || "{}"); } catch (_) {}
      window.__toolCalls.push(request);
      body = {
        ok: true, tool: "cft_describe_model",
        data: { model: "H3 Fight Flow V1", type: "LORA", base_model: "MiniMax H3",
          trigger_words: ["Unarmed combat interaction"] },
        content: [{ type: "text", text: "模型: H3 Fight Flow V1\n类型: LORA\n底模: MiniMax H3\n触发词: Unarmed combat interaction\n#1 D:\\C站\\H3.images\\sample.png" }],
      };
    } else if (text.includes("/api/rpc")) {
      let request = {};
      try { request = JSON.parse((options && options.body) || "{}"); } catch (_) {}
      let result = [];
      if (request.method === "get_scan_rows") {
        result = window.__scanMode === "error" ? "not-json" : JSON.stringify(mockRows);
      } else if (request.method === "download_queue_stats") {
        result = { active_downloads: 0, download_workers: 0, connections_active: 0, max_files: 5,
          connections_per_file: 8, auto_tune: { enabled: true, files: 5, connections: 8 } };
      } else if (request.method === "get_covers") {
        const paths = (request.args && request.args[0]) || [];
        const covers = {};
        for (const p of paths) if (p === mockRows[0].path) covers[p] = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII=";
        result = JSON.stringify(covers);
      }
      body = { ok: true, result };
    }
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
  };
}

(async () => {
  for (const dir of ["chrome-extension", "firefox-extension"]) {
    for (const file of ["popup.html", "sidepanel.html"]) {
      const html = fs.readFileSync(path.join(dir, file), "utf8");
      for (const marker of ["id=\"modeLibrary\"", "id=\"libraryPanel\"", "id=\"librarySearch\"",
        "id=\"libraryType\"", "id=\"libraryRefresh\"", "id=\"libraryAiPanel\"", "id=\"libraryAiText\"", "id=\"libraryAdvisor\"", "id=\"libraryAdvisorQuery\"", "id=\"taskQueueStats\""]) {
        assert(html.includes(marker), dir + "/" + file + " missing library marker " + marker);
      }
    }
  }
  for (const dir of ["chrome-extension", "firefox-extension"]) {
    const js = fs.readFileSync(path.join(dir, "popup.js"), "utf8");
    for (const marker of ["get_scan_rows", "cft_describe_model", "automationTool", "LIBRARY_RENDER_LIMIT"]) {
      assert(js.includes(marker), dir + "/popup.js missing library marker " + marker);
    }
  }

  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 420, height: 760 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.addInitScript(mockInit, ROWS);
    await page.goto(pathToFileURL(path.resolve("chrome-extension/popup.html")).href);
    await page.waitForSelector("#modeLibrary", { timeout: 15000 });
    await page.click("#modeLibrary");
    await page.waitForSelector("#libraryPanel:not([hidden])", { timeout: 15000 });
    await page.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 3, null, { timeout: 15000 });

    const initial = await page.evaluate(() => ({
      count: document.querySelectorAll("#libraryList .lib-item").length,
      badge: document.getElementById("libraryCount").textContent,
      summary: document.getElementById("librarySummary").textContent,
      types: Array.from(document.getElementById("libraryType").options).map((option) => option.value),
      active: document.getElementById("modeLibrary").getAttribute("aria-pressed"),
      batchHidden: document.getElementById("batchPanel").hidden,
      taskHidden: document.getElementById("taskPanel").hidden,
    }));
    assert.equal(initial.count, 3);
    assert.equal(initial.badge, "3");
    assert(initial.summary.includes("索引 3 个模型"));
    assert.deepEqual(initial.types, ["", "Checkpoint", "LORA"]);
    assert.equal(initial.active, "true");
    assert.equal(initial.batchHidden, true);
    assert.equal(initial.taskHidden, true);
    await page.waitForFunction(() => {
      const image = document.querySelector("#libraryList img[data-cover-path]");
      return !!image && String(image.src || "").startsWith("data:image/");
    });

    await page.fill("#librarySearch", "flux");
    await page.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 1);
    assert.equal(await page.locator("#libraryList .lib-item strong").textContent(), "Flux Style LoRA");
    await page.fill("#librarySearch", "");
    await page.selectOption("#libraryType", "Checkpoint");
    await page.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 1);
    assert(await page.locator("#libraryList .lib-item strong").textContent() === "SDXL Base Checkpoint");

    await page.selectOption("#libraryType", "LORA");
    await page.fill("#librarySearch", "h3");
    await page.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 1);
    await page.click("#libraryList [data-lib-action=\"ai\"]");
    await page.waitForFunction(() => {
      const text = document.getElementById("libraryAiText").textContent || "";
      return text.includes("H3 Fight Flow V1") && !text.includes("正在请求");
    });
    const ai = await page.evaluate(() => ({
      text: document.getElementById("libraryAiText").textContent,
      status: document.getElementById("libraryAiStatus").textContent,
      panelHidden: document.getElementById("libraryAiPanel").hidden,
      calls: window.__toolCalls,
    }));
    assert(ai.text.includes("类型: LORA"));
    assert(!ai.text.includes("D:\\"), "model summary should not dump local sample paths");
    assert(ai.status.includes("cft_describe_model"));
    assert.equal(ai.panelHidden, false);
    assert.equal(ai.calls.length, 1);
    assert.equal(ai.calls[0].name, "cft_describe_model");
    assert.equal(ai.calls[0].arguments.path, ROWS[0].path);
    assert.equal(ai.calls[0].arguments.limit_images, 2);
    await page.click("#libraryList [data-lib-action=\"details\"]");
    await page.waitForSelector("#libraryDetail:not([hidden])");
    assert.equal(await page.locator("#libraryDetailTitle").textContent(), "H3 Fight Flow V1 | Continuous Fight Interaction LoRA");
    assert((await page.locator("#libraryDetailWords").textContent()).includes("Unarmed combat interaction"));
    assert.equal(await page.locator("#libraryDetailCopy").isEnabled(), true);
    await page.click("#libraryDetailClose");
    await page.fill("#librarySearch", "");
    await page.selectOption("#libraryType", "");
    await page.selectOption("#librarySort", "name");
    await page.waitForFunction(() => document.querySelector("#libraryList .lib-item strong")?.textContent === "Flux Style LoRA");
    const savedLibrary = await page.evaluate(() => JSON.parse(localStorage.getItem("cftExtLibraryFiltersV1")));
    assert.equal(savedLibrary.sort, "name");
    await page.selectOption("#librarySort", "recent");

    await page.click("#libraryAiClose");
    assert.equal(await page.locator("#libraryAiPanel").isHidden(), true);

    await page.evaluate(() => { window.__scanMode = "error"; });
    await page.click("#libraryRefresh");
    await page.waitForFunction(() => (document.getElementById("librarySummary").textContent || "").includes("资源库读取失败"));
    assert((await page.locator("#librarySummary").textContent()).includes("不是有效 JSON"));
    await page.evaluate(() => { window.__scanMode = "ok"; });
    await page.click("#libraryRefresh");
    await page.waitForFunction(() => (document.getElementById("librarySummary").textContent || "").includes("索引 3 个模型"));

    await page.click("#modeTasks");
    await page.waitForSelector("#taskQueueStats:not([hidden])", { timeout: 15000 });
    const queue = await page.locator("#taskQueueStats").textContent();
    assert(queue.includes("活动下载 0"));
    assert(queue.includes("自动调优 5 文件 × 8 连接"));
    assert.equal(await page.locator("#libraryPanel").isHidden(), true);
    await page.click("#modeLibrary");
    await page.waitForSelector("#libraryPanel:not([hidden])");
    await page.fill("#librarySearch", "");
    await page.selectOption("#libraryType", "");
    await page.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 3);
    await page.locator("#libraryList [data-lib-action=\"ai\"]").first().click();
    await page.waitForFunction(() => {
      const text = document.getElementById("libraryAiText").textContent || "";
      return text.includes("H3 Fight Flow V1") && !text.includes("正在请求");
    });

    await page.setViewportSize({ width: 320, height: 760 });
    await page.waitForTimeout(100);
    const narrow = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      bodyOverflow: document.body.scrollWidth - document.body.clientWidth,
      navLines: document.querySelector("nav").getBoundingClientRect().height,
      aiPanelWidth: document.getElementById("libraryAiPanel").getBoundingClientRect().width,
    }));
    assert(narrow.overflow <= 0 && narrow.bodyOverflow <= 0, "320px library must not scroll horizontally: " + JSON.stringify(narrow));
    assert.equal(errors.length, 0, "library page errors: " + errors.join(" | "));

    const light320 = "C:/Users/11317/.capy/work/cft-extension-library-320.png";
    await page.screenshot({ path: path.resolve(light320), fullPage: true });
    await page.setViewportSize({ width: 420, height: 760 });
    await page.waitForTimeout(150);
    const lightBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const light420 = "C:/Users/11317/.capy/work/cft-extension-library-420.png";
    await page.screenshot({ path: path.resolve(light420), fullPage: true });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.waitForTimeout(150);
    const darkBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    assert.notEqual(darkBg, lightBg, "library must follow the dark theme");
    const dark420 = "C:/Users/11317/.capy/work/cft-extension-library-dark-420.png";
    await page.screenshot({ path: path.resolve(dark420), fullPage: true });
    const firefox = await browser.newPage({ viewport: { width: 420, height: 760 } });
    const ffErrors = [];
    firefox.on("pageerror", (error) => ffErrors.push(error.message));
    await firefox.addInitScript(mockInit, ROWS);
    await firefox.goto(pathToFileURL(path.resolve("firefox-extension/popup.html")).href);
    await firefox.waitForSelector("#modeLibrary", { timeout: 15000 });
    await firefox.click("#modeLibrary");
    await firefox.waitForSelector("#libraryPanel:not([hidden])", { timeout: 15000 });
    await firefox.waitForFunction(() => document.querySelectorAll("#libraryList .lib-item").length === 3, null, { timeout: 15000 });
    assert.equal(await firefox.locator("#libraryList .lib-item").count(), 3);
    assert.equal(await firefox.locator("#libraryCount").textContent(), "3");
    assert.deepEqual(ffErrors, []);
    await firefox.close();

    console.log("PASS extension library: " + initial.count + " local models, filters, AI dossier, error recovery, 320px no overflow, light/dark, Firefox");
    console.log("screenshots: " + [light320, light420, dark420].join(", "));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error && error.stack || error);
  process.exit(1);
});
