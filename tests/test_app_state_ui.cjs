/* 数据与备份面板：自检、导出覆盖确认、恢复预览/确认与 AI 安全关闭。 */
const fs = require('node:fs'), http = require('node:http'), path = require('node:path'), assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(__dirname, '..'), web = path.join(root, 'web');
const source = fs.readFileSync(path.join(__dirname, 'test_ui_preferences.cjs'), 'utf8').replace(/\r\n/g, '\n');
const begin = source.indexOf('await page.addInitScript(') + 'await page.addInitScript('.length;
const end = source.indexOf('\n    });\n    const url', begin) + 6;
const init = eval('(' + source.slice(begin, end) + ')');

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const p = path.resolve(web, '.' + decodeURIComponent(url.pathname === '/' ? '/index.html' : url.pathname));
  if (!p.startsWith(web + path.sep)) { res.writeHead(403).end(); return; }
  fs.readFile(p, (e, b) => {
    if (e) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript'
      : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0;
function ok(s) { console.log('OK ' + s); passed++; }

(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.addInitScript(init);
    await page.goto('http://127.0.0.1:' + server.address().port);
    await page.waitForFunction(() => window.__ready);

    await page.evaluate(() => {
      window.__auditCalls = 0;
      window.__backupCalls = [];
      window.__restoreCalls = [];
      window.__pickDirCalls = 0;
      window.__pickZipCalls = 0;
      window.__backupNeedConfirm = true;
      const audit = () => ({
        ok: true, dir: "D:/data", summary: { ok: 3, missing: 0, invalid: 1, recoverable: 1, warnings: 1 },
        files: [
          { name: "user_config.json", label: "设置", exists: true, size: 2048, valid: true,
            backup_available: true, backup_valid: true, recoverable: false, warnings: [] },
          { name: "download_tasks.json", label: "下载队列", exists: true, size: 12, valid: false,
            backup_available: true, backup_valid: true, recoverable: true, warnings: ["JSON 读取失败"] },
        ],
        sqlite: { name: "media_library.db", exists: true, integrity: "ok", items: 12, tags: 4, warnings: [] },
        warnings: ["download_tasks.json：JSON 读取失败"],
      });
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'app_state_audit') { window.__auditCalls++; return JSON.stringify(audit()); }
        if (method === 'pick_dir') { window.__pickDirCalls++; return "D:/backup"; }
        if (method === 'app_state_backup') {
          window.__backupCalls.push(args);
          if (window.__backupNeedConfirm && !args[3]) {
            return JSON.stringify({ ok: false, need_confirm: true, msg: "目标备份已存在，确认后才覆盖" });
          }
          return JSON.stringify({ ok: true, path: args[0], size: 4096,
            redacted_keys: ["api_key", "webhook_secret"] });
        }
        if (method === 'pick_state_backup') { window.__pickZipCalls++; return "D:/backup/state.zip"; }
        if (method === 'app_state_restore_preview') {
          return JSON.stringify({ ok: true, need_confirm: true, preview: {
            zip: args[0], redacted_keys: ["api_key"],
            files: [{ name: "user_config.json", label: "设置", size: 2048, current_exists: true },
                    { name: "download_tasks.json", label: "下载队列", size: 12, current_exists: true }],
          } });
        }
        if (method === 'app_state_restore') {
          window.__restoreCalls.push(args);
          return JSON.stringify({ ok: true, restored: ["download_tasks.json", "jobs.json"],
            restart_required: ["download_tasks.json", "jobs.json"],
            pre_backup: "D:/data/CFT-state-backup-1.zip",
            msg: "已恢复；下载队列、历史与作业记录将在下次启动时生效" });
        }
        return original(method, ...args);
      };
    });

    await page.locator('.nav-tab[data-page="settings"]').click();
    await page.waitForFunction(() => document.querySelector('#page-settings').classList.contains('active'));
    await page.locator('#appStateOpen').click();
    await page.locator('.appst-dialog').waitFor();
    await page.waitForFunction(() => window.__auditCalls === 1);
    const text = await page.locator('.appst-dialog').textContent();
    assert(/有效\s*3/.test(text));
    assert(/无效\s*1/.test(text));
    assert(/可恢复\s*1/.test(text));
    assert(text.includes('完整性 ok'));
    assert(text.includes('.bak 可恢复'));
    assert(text.includes('JSON 读取失败'));
    ok('数据与备份打开后完成状态自检，损坏与可恢复项可见');

    await page.locator('[data-app-act="export"]').click();
    await page.waitForFunction(() => window.__pickDirCalls === 1);
    await page.locator('.appst-confirm').waitFor();
    assert((await page.locator('.appst-confirm').innerText()).includes('确认覆盖'));
    const callsAfterFirst = await page.evaluate(() => window.__backupCalls.length);
    assert.equal(callsAfterFirst, 1);
    await page.locator('[data-app-act="export-cancel"]').click();
    assert.equal(await page.evaluate(() => window.__backupCalls.length), 1);
    await page.locator('[data-app-act="export"]').click();
    await page.waitForFunction(() => window.__backupCalls.length === 2);
    await page.locator('.appst-confirm').waitFor();
    await page.locator('[data-app-act="export-yes"]').click();
    await page.waitForFunction(() => window.__backupCalls.length === 3);
    assert.equal(await page.evaluate(() => window.__backupCalls[2][3]), true);
    assert((await page.locator('.appst-dialog').innerText()).includes('已导出'));
    ok('导出先预览覆盖，确认后才用 confirm_overwrite=true');

    await page.locator('[data-app-act="pick-restore"]').click();
    await page.waitForFunction(() => window.__pickZipCalls === 1);
    await page.locator('.appst-preview').waitFor();
    const previewText = await page.locator('.appst-preview').innerText();
    assert(previewText.includes('恢复预览'));
    assert(previewText.includes('api_key'));
    assert(previewText.includes('本机已有，将先备份'));
    await page.locator('[data-app-act="restore-cancel"]').click();
    assert.equal(await page.evaluate(() => window.__restoreCalls.length), 0);
    ok('恢复先显示预览；取消不写任何状态');

    await page.locator('[data-app-act="pick-restore"]').click();
    await page.waitForFunction(() => window.__pickZipCalls === 2);
    await page.locator('.appst-preview').waitFor();
    await page.locator('[data-app-act="restore-yes"]').click();
    await page.waitForFunction(() => window.__restoreCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__restoreCalls[0]),
      ['D:/backup/state.zip', true, true, ['download_tasks.json']]);
    await page.waitForFunction(() => window.__auditCalls === 2);
    const resultText = await page.locator('.appst-dialog').innerText();
    assert(resultText.includes('恢复完成'));
    assert(resultText.includes('CFT-state-backup-1.zip'));
    assert(resultText.includes('下次启动'));
    assert(resultText.includes('作业记录'));
    ok('确认恢复使用当前密钥选项，恢复前备份路径与重启提示可见');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.appst-dialog').waitFor({ state: 'detached' });
    const before = await page.evaluate(() => window.__restoreCalls.length + window.__backupCalls.length);
    await page.evaluate(() => CftAppState.open());
    await page.locator('.appst-dialog').waitFor();
    await page.waitForFunction(() => window.__auditCalls === 3);
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.appst-dialog').waitFor({ state: 'detached' });
    const after = await page.evaluate(() => window.__restoreCalls.length + window.__backupCalls.length);
    assert.equal(after, before);
    ok('AI 关闭数据与备份面板不触发导出或恢复');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' app state UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
