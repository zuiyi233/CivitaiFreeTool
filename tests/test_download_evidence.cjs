/* Download evidence dialog: queue + history entrypoints, two themes, narrow viewport. */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const server = require("../scripts/preview_endfield_settings.cjs");
const assert = require("node:assert/strict");

(async () => {
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch();
  try {
    for (const theme of ["dark_endfield", "light_endfield"]) {
      const page = await browser.newPage({ viewport: { width: 1280, height: 850 } });
      const errors = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.goto("http://127.0.0.1:" + server.address().port + "/?transfer=queue");
      await page.waitForFunction(() => window.__ready && document.querySelector("#dlTable tr[data-task-id]"));
      await page.evaluate((name) => {
        state.cfg.theme = name;
        applyUiAppearance();
        const original = api.call.bind(api);
        api.call = async (method, ...args) => {
          if (method === "asset_audit") {
            return {
              ok: true, total: 12, problem_total: 5, health: "attention",
              summary: { total: 12, verified: 8, present: 9, counts: { verified: 8, missing: 2, failed: 1, present_unverified: 1 } },
              problems: {
                missing: { count: 2, items: [
                  { key: "model:1:2", status: "missing", title: "Gone A", path: "D:/Demo/gone-a.safetensors", kind: "model" },
                  { key: "model:3:4", status: "missing", title: "Gone B", path: "D:/Demo/gone-b.safetensors", kind: "model" },
                ] },
                present_unverified: { count: 1, items: [
                  { key: "model:5:6", status: "present_unverified", title: "Maybe", path: "D:/Demo/maybe.safetensors", kind: "model" },
                ] },
                failed: { count: 1, items: [
                  { key: "model:7:8", status: "failed", title: "Failed", path: "D:/Demo/failed.safetensors", kind: "model", note: "HTTP 429" },
                ] },
                unknown: { count: 0, items: [] },
              },
              duplicates: { count: 1, group_total: 1, groups: [
                { sha256: "b".repeat(64), count: 2, items: [
                  { path: "D:/Demo/copy-a.safetensors" }, { path: "D:/Demo/copy-b.safetensors" },
                ] },
              ] },
            };
          }
          if (method === "asset_sync") {
            return { ok: true, persisted: true, total: 12, added: 12, updated: 0 };
          }
          if (method === "download_evidence") {
            return {
              ok: true,
              job: {
                id: args[0], label: "demo.safetensors", status: "done",
                total: 2147483648, done: 2147483648, attempts: 2,
                updated_at: 1792800300, payload: {
                  filename: "demo.safetensors", dest_dir: "D:/Demo/Models",
                },
                result: { sha256: "a".repeat(64), verification: "verified" },
              },
              asset: { status: "verified" },
              events: [
                { at: 1792800000, event: "created", from_status: "", to_status: "queued", data: {} },
                { at: 1792800010, event: "download_running", from_status: "queued", to_status: "running", data: {} },
                { at: 1792800020, event: "download_done", from_status: "running", to_status: "done", data: {} },
              ],
            };
          }
          return original(method, ...args);
        };
      }, theme);

      await page.locator("[data-dl-evidence]").first().click();
      await page.waitForSelector("#evidenceTitle");
      assert.equal(await page.locator("#evidenceTitle").textContent(), "下载证据");
      assert.equal(await page.locator(".evidence-event").count(), 3);
      assert(await page.locator(".evidence-timeline").textContent().then((text) => text.includes("完成并校验")));
      assert(await page.locator(".evidence-kv").count() >= 9);
      assert(await page.locator(".evidence-kv").allTextContents().then((rows) => rows.join(" ").includes("资产状态")));
      const width = await page.locator(".evidence-dialog").evaluate((node) => node.getBoundingClientRect().width);
      assert(width <= 1280, "evidence dialog must fit viewport");
      await page.screenshot({ path: ".test_tmp/evidence-" + theme + ".png" });
      await page.locator("#evidenceClose").click();
      await page.waitForSelector("#evidenceTitle", { state: "detached" });

      await page.locator("#dlHistoryTab").click();
      await page.locator("#dlAssetAudit").click();
      await page.waitForSelector("#assetAuditTitle");
      assert.equal(await page.locator("#assetAuditTitle").textContent(), "资产体检");
      assert.equal(await page.locator(".audit-item").count(), 5);
      assert(await page.locator(".audit-summary").textContent().then((text) => text.includes("待处理")));
      assert(await page.locator(".audit-body").textContent().then((text) => text.includes("HTTP 429")));
      assert(await page.locator(".audit-body").textContent().then((text) => text.includes("b".repeat(64))));
      assert(await page.locator("#assetAuditSyncNote").textContent().then((text) => text.includes("同步只更新")));
      await page.locator("#assetAuditSync").click();
      await page.waitForFunction(() => document.querySelector("#assetAuditSyncNote").classList.contains("is-ok"));
      assert(await page.locator("#assetAuditSyncNote").textContent().then((text) => text.includes("已同步 12 条")));
      const auditWidth = await page.locator(".asset-audit-dialog").evaluate((node) => node.getBoundingClientRect().width);
      assert(auditWidth <= 1280, "asset audit dialog must fit viewport");
      await page.screenshot({ path: ".test_tmp/asset-audit-" + theme + ".png" });
      await page.locator("#assetAuditClose").click();
      await page.waitForSelector("#assetAuditTitle", { state: "detached" });

      await page.waitForSelector("[data-history-evidence]");
      await page.locator("[data-history-evidence]").first().click();
      await page.waitForSelector("#evidenceTitle");
      assert.equal(await page.locator(".evidence-event").count(), 3);
      await page.setViewportSize({ width: 900, height: 760 });
      await page.evaluate(() => { state.cfg.ui_zoom = 125; applyUiAppearance(); });
      await page.waitForTimeout(200);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2),
        "no horizontal overflow with evidence dialog at narrow / 125%");
      await page.screenshot({ path: ".test_tmp/evidence-narrow-" + theme + ".png" });
      await page.locator("#evidenceClose").click();
      await page.locator("#dlAssetAudit").click();
      await page.waitForSelector("#assetAuditTitle");
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2),
        "no horizontal overflow with asset audit at narrow / 125%");
      await page.screenshot({ path: ".test_tmp/asset-audit-narrow-" + theme + ".png" });
      await page.locator("#assetAuditClose").click();
      assert.deepEqual(errors, []);
      await page.close();
      console.log("PASS", theme, "queue/history evidence dialog");
    }
  } finally {
    await browser.close();
    server.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
  server.close();
});
