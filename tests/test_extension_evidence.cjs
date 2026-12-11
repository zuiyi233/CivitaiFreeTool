/* Extension download evidence: shared renderer + task-row toggle, no CFT connection. */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const assert = require("node:assert/strict");

(async () => {
  for (const dir of ["chrome-extension", "firefox-extension"]) {
    const popup = fs.readFileSync(path.join(dir, "popup.html"), "utf8");
    assert(popup.includes("lib/evidence.js"), dir + " must load the shared evidence renderer");
    assert(popup.includes("taskEvidence"), dir + " needs a stable evidence host outside the task list");
    assert(popup.indexOf("lib/evidence.js") < popup.indexOf("popup.js"), dir + " evidence must load before popup.js");
    const script = fs.readFileSync(path.join(dir, "popup.js"), "utf8");
    assert(script.includes("CftEvidence.toggle"), dir + " task rows must expose evidence");
    assert(script.includes("asset_audit") && script.includes("bridgeFeatures"), dir + " asset health must consume bridge features");
  }

  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 420, height: 700 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setContent('<main id="host"></main>');
    await page.addScriptTag({ path: path.resolve("chrome-extension/lib/evidence.js") });
    const rendered = await page.evaluate(() => {
      const data = {
        job: {
          status: "done", attempts: 2, updated_at: 1792800300,
          payload: { filename: "demo.safetensors", dest_dir: "D:/Demo" },
          result: { sha256: "a".repeat(64), verification: "verified" },
        },
        asset: { status: "verified" },
        events: [
          { at: 1792800000, event: "created", from_status: "", to_status: "queued", data: {} },
          { at: 1792800020, event: "download_done", from_status: "downloading", to_status: "done", data: {} },
        ],
      };
      const box = CftEvidence.render(data);
      document.querySelector("#host").append(box);
      return {
        text: box.innerText,
        rows: box.querySelectorAll(".te-row").length,
        events: box.querySelectorAll(".te-event").length,
      };
    });
    assert(rendered.rows >= 8, "evidence must show the job/asset fields");
    assert.equal(rendered.events, 2);
    assert(rendered.text.includes("已完成"));
    assert(rendered.text.includes("已校验"));
    assert(rendered.text.includes("demo.safetensors"));
    const diagnoses = await page.evaluate(() => [
      CftEvidence.diagnose({ job: { status: "error", error: "HTTP 429" } }),
      CftEvidence.diagnose({ job: { status: "error", error: "403 Forbidden" } }),
      CftEvidence.diagnose({ job: { status: "done", result: { verification: "mismatch" } } }),
      CftEvidence.diagnose({ job: { status: "error", error: "ENOSPC: no space left" } }),
      CftEvidence.diagnose({ job: {}, asset: { status: "missing" } }),
      CftEvidence.diagnose({ job: { status: "done", result: { verification: "verified" } }, asset: { status: "verified" } }),
    ]);
    assert(diagnoses[0].includes("限流"));
    assert(diagnoses[1].includes("鉴权"));
    assert(diagnoses[2].includes("校验不一致"));
    assert(diagnoses[3].includes("磁盘空间不足"));
    assert(diagnoses[4].includes("文件缺失"));
    assert.equal(diagnoses[5], "");

    const toggled = await page.evaluate(async () => {
      const host = document.createElement("div");
      const button = document.createElement("button");
      button.textContent = "证据";
      host.append(button);
      document.body.append(host);
      const fake = async () => ({
        ok: true,
        result: {
          job: { status: "error", attempts: 1, error: "HTTP 429", payload: {}, result: {} },
          events: [{ at: 1, event: "download_failed", data: { error: "HTTP 429" } }],
        },
      });
      await CftEvidence.toggle(button, "t1", fake, host);
      const box = host.querySelector(".task-evidence");
      const openText = box ? box.innerText : "";
      const close = box && box.querySelector(".te-close");
      if (close) close.click();
      return { openText, afterClose: !!host.querySelector(".task-evidence"), button: button.textContent };
    });
    assert(toggled.openText.includes("失败"));
    assert(toggled.openText.includes("HTTP 429"));
    assert(toggled.openText.includes("建议"));
    assert(toggled.openText.includes("限流"));
    assert.equal(toggled.afterClose, false);
    assert.equal(toggled.button, "证据");

    const failed = await page.evaluate(async () => {
      const host = document.createElement("div");
      const button = document.createElement("button");
      host.append(button);
      document.body.append(host);
      await CftEvidence.toggle(button, "old-task", async () => ({ ok: false, error: "CFT 未连接" }), host);
      return { text: host.querySelector(".task-evidence")?.innerText || "", button: button.textContent };
    });
    assert(failed.text.includes("CFT 未连接"));
    assert.equal(failed.button, "收起证据");
    assert.deepEqual(errors, []);
    await page.screenshot({ path: ".test_tmp/extension-evidence.png" });

    const popupPage = await browser.newPage({ viewport: { width: 420, height: 700 } });
    const popupErrors = [];
    popupPage.on("pageerror", (error) => popupErrors.push(error.message));
    await popupPage.addInitScript(() => {
      const event = () => ({ addListener() {}, removeListener() {} });
      const noop = async () => ({});
      const store = {
        cftExtTasks: {
          at: Date.now(),
          items: [{
            key: "k1", url: "https://civitai.com/models/1/demo", name: "Demo Model",
            modelId: "1", versionId: "2", sent: true,
            cft: { phase: "done", terminal: true, status: "done", task_id: "t1", text: "已完成" },
          }],
        },
      };
      window.chrome = {
        runtime: { id: "test", getManifest: () => ({ version: "2.8.5" }), sendMessage: noop,
          getURL: (value) => value, onMessage: event(), onInstalled: event(), onStartup: event(), lastError: null },
        storage: { local: { get: async () => store, set: async (value) => Object.assign(store, value),
          remove: async (key) => { delete store[key]; } } },
        tabs: { query: async () => [{ id: 1, active: true, windowId: 1,
          url: "https://civitai.com/models/1/demo", title: "Demo" }],
          create: noop, sendMessage: noop, onCreated: event(), onUpdated: event(),
          onRemoved: event(), onActivated: event(), onMoved: event() },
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
          body = { ok: true, app: "CivitaiFreeTool", version: "2.13.6", mode: "browser",
            bridge: { protocol: 1, features: ["download_evidence", "asset_audit", "asset_sync"] } };
        } else if (text.includes("/api/rpc")) {
          let request = {};
          try { request = JSON.parse((options && options.body) || "{}"); } catch (_) {}
          if (request.method === "download_evidence") {
            body = { ok: true, result: {
              job: { status: "done", attempts: 2, updated_at: 1792800300,
                payload: { filename: "demo.safetensors", dest_dir: "D:/Demo" },
                result: { sha256: "a".repeat(64), verification: "verified" } },
              asset: { status: "verified" },
              events: [{ at: 1792800000, event: "created", data: {} },
                { at: 1792800020, event: "download_done", from_status: "downloading", to_status: "done", data: {} }],
            } };
          } else if (request.method === "asset_audit") {
            body = { ok: true, result: { ok: true, summary: { total: 2020, verified: 1109,
                counts: { present_unverified: 887, missing: 12, failed: 12 } },
              problem_total: 914, duplicates: { count: 3, group_total: 2 } } };
          } else if (request.method === "dl_failure_report") {
            body = { ok: true, result: { ok: true, failures: [{
              id: "t1", filename: "demo.safetensors", category: "http_429", label: "请求过多",
              error: "HTTP 429: Too Many Requests", suggestion: "等待一段时间再重试，避免并发。",
            }], summary: { http_429: 1 }, totals: { failures: 1, analyzed: 1 }, warnings: [] } };
          } else if (request.method === "get_tasks") {
            body = { ok: true, result: [] };
          } else if (request.method === "get_parse_state") {
            body = { ok: true, result: { items: [] } };
          }
        }
        return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
      };
    });
    await popupPage.goto(pathToFileURL(path.resolve("chrome-extension/popup.html")).href);
    await popupPage.waitForSelector("#taskPanel:not([hidden])", { timeout: 15000 });
    const taskRow = popupPage.locator("#taskList .task-item").first();
    assert((await taskRow.innerText()).includes("Demo Model"));
    assert.equal(await popupPage.textContent("#taskCount"), "1", "task panel should show its count");
    const evidenceButton = taskRow.getByRole("button", { name: "证据", exact: true });
    assert.equal(await evidenceButton.count(), 1, "task row evidence button missing");
    await evidenceButton.click();
    await popupPage.waitForSelector("#taskEvidence .task-evidence", { timeout: 15000 });
    const evidenceText = await popupPage.locator("#taskEvidence .task-evidence").innerText();
    assert(evidenceText.includes("demo.safetensors"));
    await popupPage.evaluate(() => renderTasks());
    await popupPage.waitForSelector("#taskEvidence .task-evidence", { timeout: 15000 });
    assert.equal(await popupPage.locator("#taskEvidence .task-evidence").count(), 1,
      "background task refresh must not wipe the open evidence panel");
    assert(evidenceText.includes("已校验"));
    assert(evidenceText.includes("完成并校验"));

    await popupPage.click("#modeTasks");
    assert.equal(await popupPage.evaluate(() => document.getElementById("batchPanel").hidden), true);
    assert.equal(await popupPage.evaluate(() => document.getElementById("taskPanel").hidden), false);
    assert.equal(await popupPage.getAttribute("#modeTasks", "aria-pressed"), "true");
    assert.equal(await popupPage.textContent("#modeTaskCount"), "1");
    await popupPage.waitForSelector("#taskDiagnosis:not([disabled])", { timeout: 15000 });
    await popupPage.click("#taskDiagnosis");
    await popupPage.waitForSelector("#diagnosisPanel:not([hidden])", { timeout: 15000 });
    const diagnosisText = await popupPage.locator("#diagnosisPanel").innerText();
    assert(diagnosisText.includes("请求过多"), diagnosisText);
    assert(diagnosisText.includes("HTTP 429"), diagnosisText);
    assert(diagnosisText.includes("等待一段时间"), diagnosisText);
    await popupPage.click("#diagnosisClose");
    assert.equal(await popupPage.evaluate(() => document.getElementById("diagnosisPanel").hidden), true);

    await popupPage.click("#modeBatch");
    await popupPage.waitForSelector("#assetHealthBtn:not([disabled])", { timeout: 15000 });
    await popupPage.click("#assetHealthBtn");
    await popupPage.waitForSelector("#assetHealthSummary:not([hidden])", { timeout: 15000 });
    const healthText = await popupPage.locator("#assetHealthSummary").innerText();
    assert(healthText.includes("资产 2020"));
    assert(healthText.includes("已校验 1109"));
    assert(healthText.includes("存在未校验 887"));
    assert(healthText.includes("缺失 12"));
    assert(healthText.includes("重复 3"));
    const unsupported = await popupPage.evaluate(async () => {
      const oldFetch = window.fetch;
      window.fetch = async (url, options) => {
        if (String(url).includes("/api/health")) {
          const body = { ok: true, version: "2.13.6", bridge: { protocol: 1, features: ["download_evidence"] } };
          return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
        }
        return oldFetch(url, options);
      };
      await health();
      const button = document.querySelector("#assetHealthBtn");
      const disabled = button.disabled, title = button.title;
      window.fetch = oldFetch;
      await health();
      return { disabled, title, restored: !button.disabled };
    });
    assert.equal(unsupported.disabled, true, "missing asset_audit feature must disable asset health");
    assert(unsupported.title.includes("2.13.6"));
    assert.equal(unsupported.restored, true);
    assert.deepEqual(popupErrors, []);
    await popupPage.screenshot({ path: ".test_tmp/extension-evidence-popup.png" });
    await popupPage.close();
    console.log("PASS extension evidence renderer/toggle and popup task-row integration");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
