/* Extension layout v3: list-first batch view, drawer filters, sticky actions, narrow sidepanel. */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const assert = require("node:assert/strict");

function mockInit() {
  const event = () => ({ addListener() {}, removeListener() {} });
  const noop = async () => ({});
  const store = {};
  window.chrome = {
    runtime: { id: "test", getManifest: () => ({ version: "2.8.4" }), sendMessage: noop,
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
    } else if (text.includes("/api/rpc")) {
      let request = {};
      try { request = JSON.parse((options && options.body) || "{}"); } catch (_) {}
      const result = request.method === "asset_audit"
        ? { ok: true, summary: { total: 2020, verified: 1109, counts: { present_unverified: 887, missing: 12, failed: 12 } },
            problem_total: 914, duplicates: { count: 3 } }
        : [];
      body = { ok: true, result };
    }
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
  };
}

(async () => {
  for (const dir of ["chrome-extension", "firefox-extension"]) {
    for (const file of ["popup.html", "sidepanel.html"]) {
      const html = fs.readFileSync(path.join(dir, file), "utf8");
      for (const marker of ["id=\"filterPanel\"", "class=\"batch-action-bar\"", "class=\"asset-strip\"", "id=\"aboutPanel\"", "id=\"taskHelp\"", "id=\"modeTasks\"", "id=\"taskEmpty\"", "id=\"modeLibrary\"", "id=\"libraryPanel\"", "id=\"libraryAiPanel\""]) {
        assert(html.includes(marker), dir + "/" + file + " missing layout marker " + marker);
      }
    }
  }

  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 420, height: 760 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.addInitScript(mockInit);
    await page.goto(pathToFileURL(path.resolve("chrome-extension/popup.html")).href);
    await page.waitForSelector("#modeBatch", { timeout: 15000 });
    await page.click("#modeBatch");
    await page.waitForSelector("#batchPanel:not([hidden])", { timeout: 15000 });

    const initial = await page.evaluate(() => {
      const filter = document.getElementById("filterPanel");
      const list = document.getElementById("tabList").getBoundingClientRect();
      const action = document.querySelector(".batch-action-bar").getBoundingClientRect();
      return {
        filterOpen: filter.open,
        filterText: document.getElementById("filterState").textContent,
        aboutOpen: document.getElementById("aboutPanel").open,
        taskHelpOpen: document.getElementById("taskHelp").open,
        listBottom: list.bottom,
        actionBottom: action.bottom,
        actionPosition: getComputedStyle(document.querySelector(".batch-action-bar")).position,
        viewport: innerHeight,
        scrollHeight: document.documentElement.scrollHeight,
        overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        bodyOverflow: document.body.scrollWidth - document.body.clientWidth,
      };
    });
    assert.equal(initial.filterOpen, false, "filters should start collapsed");
    assert.equal(initial.filterText, "全部");
    assert.equal(initial.aboutOpen, false, "about/privacy should start collapsed");
    assert.equal(initial.taskHelpOpen, false);
    assert(initial.listBottom <= initial.viewport + 1, "the list should be visible without scrolling: " + JSON.stringify(initial));
    assert(initial.actionBottom <= initial.viewport + 1, "primary actions should be in the first viewport");
    assert.equal(initial.actionPosition, "sticky");
    assert(initial.overflow <= 0 && initial.bodyOverflow <= 0, "420px popup must not scroll horizontally: " + JSON.stringify(initial));
    assert.equal(initial.scrollHeight, initial.viewport, "empty popup should not need a scrollbar");

    await page.click("#modeTasks");
    await page.waitForSelector("#taskPanel:not([hidden])", { timeout: 15000 });
    const taskView = await page.evaluate(() => ({
      batchHidden: document.getElementById("batchPanel").hidden,
      currentHidden: document.getElementById("currentPanel").hidden,
      taskHidden: document.getElementById("taskPanel").hidden,
      emptyVisible: !document.getElementById("taskEmpty").hidden,
      active: document.getElementById("modeTasks").getAttribute("aria-pressed"),
    }));
    assert.equal(taskView.batchHidden, true);
    assert.equal(taskView.currentHidden, true);
    assert.equal(taskView.taskHidden, false);
    assert.equal(taskView.emptyVisible, true);
    assert.equal(taskView.active, "true");
    await page.click("#modeBatch");
    await page.waitForSelector("#batchPanel:not([hidden])", { timeout: 15000 });

    await page.click("#filterPanel > summary");
    await page.selectOption("#fDl", "not");
    await page.waitForFunction(() => document.getElementById("filterState").textContent.includes("已启用 1 项"));
    await page.click("#filterPanel > summary");
    const drawer = await page.evaluate(() => ({
      open: document.getElementById("filterPanel").open,
      text: document.getElementById("filterState").textContent,
    }));
    assert.equal(drawer.open, false);
    assert(drawer.text.includes("已启用 1 项"), "filter drawer summary must keep the active count");
    const savedFilter = await page.evaluate(async () => {
      const raw = await new Promise((resolve) => chrome.storage.local.get("cftExtFiltersV1", resolve));
      return raw && raw.cftExtFiltersV1 && raw.cftExtFiltersV1.values;
    });
    assert.equal(savedFilter.fDl, "not", "filter changes must be persisted");

    await page.evaluate(async () => {
      await new Promise((resolve) => chrome.storage.local.set({ cftExtFiltersV1: {
        version: 1, values: { fDl: "downloaded" },
      } }, resolve));
      await loadFilters();
    });
    assert.equal(await page.evaluate(() => document.getElementById("fDl").value), "downloaded");
    assert((await page.textContent("#filterState")).includes("已启用 1 项"));

    await page.click("#filterPanel > summary");
    assert.equal(await page.locator("#clearFilters").isDisabled(), false, "active filters should enable reset");
    await page.click("#clearFilters");
    await page.waitForFunction(() => document.getElementById("filterState").textContent === "全部");
    assert.equal(await page.evaluate(() => document.getElementById("fDl").value), "");
    assert.equal(await page.locator("#clearFilters").isDisabled(), true);
    const cleared = await page.evaluate(async () => {
      const raw = await new Promise((resolve) => chrome.storage.local.get("cftExtFiltersV1", resolve));
      return raw && raw.cftExtFiltersV1 && raw.cftExtFiltersV1.values;
    });
    assert.equal(cleared.fDl, "");

    const lightBg = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--bg").trim());
    await page.emulateMedia({ colorScheme: "dark" });
    const darkBg = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--bg").trim());
    assert(lightBg && darkBg && lightBg !== darkBg, "both color schemes must be available");
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: ".test_tmp/extension-layout-light.png" });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: ".test_tmp/extension-layout-dark.png" });
    assert.deepEqual(errors, []);
    await page.close();

    const side = await browser.newPage({ viewport: { width: 320, height: 760 } });
    const sideErrors = [];
    side.on("pageerror", (error) => sideErrors.push(error.message));
    await side.addInitScript(mockInit);
    await side.goto(pathToFileURL(path.resolve("chrome-extension/sidepanel.html")).href);
    await side.waitForSelector("#modeBatch", { timeout: 15000 });
    await side.click("#modeBatch");
    await side.waitForSelector("#batchPanel:not([hidden])", { timeout: 15000 });
    const narrow = await side.evaluate(() => ({
      flexDirection: getComputedStyle(document.querySelector(".batch-action-bar")).flexDirection,
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      bodyOverflow: document.body.scrollWidth - document.body.clientWidth,
    }));
    assert.equal(narrow.flexDirection, "column", "320px sidepanel should stack primary actions");
    assert(narrow.overflow <= 0 && narrow.bodyOverflow <= 0, "320px sidepanel must not scroll horizontally: " + JSON.stringify(narrow));
    assert.deepEqual(sideErrors, []);
    await side.screenshot({ path: ".test_tmp/extension-layout-sidepanel-320.png" });
    await side.close();
    console.log("PASS extension layout v3: list-first, drawer filters, sticky actions, 320px sidepanel");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
