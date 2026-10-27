/* 扩展「当前页依赖」：真实 popup.html + 假 chrome/假桥；Chrome 与 Firefox 各跑一遍。
   只验证只读检查与显式交接：扩展从不直接下载。 */
const fs = require('node:fs'), http = require('node:http'), path = require('node:path'), assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(__dirname, '..');
const TARGETS = [
  { name: 'Chrome', dir: 'chrome-extension', apis: ['chrome'] },
  { name: 'Firefox', dir: 'firefox-extension', apis: ['browser', 'chrome'] },
];
const server = http.createServer((req, res) => {
  const p = path.resolve(root, '.' + decodeURIComponent(new URL(req.url, 'http://localhost').pathname));
  if (!p.startsWith(root + path.sep)) { res.writeHead(403).end(); return; }
  fs.readFile(p, (e, b) => {
    if (e) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript' : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };
(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ headless: true });
  try {
    for (const target of TARGETS) {
      const context = await browser.newContext();
      await context.addInitScript((apis) => {
        const stored = {};
        const tab = { id: 11, windowId: 1, title: 'Alpha Model | Civitai', url: 'https://civitai.com/models/101/alpha?modelVersionId=1001' };
        window.__pageResp = null;
        window.__batchResp = null;
        window.__resolveResp = null;
        window.__sendResp = { ok: true, count: 2, rev: 1 };
        window.__resolveRefs = [];
        window.__sentRefs = [];
        window.__sentPayload = null;
        const fake = {
          id: 'test-id',
          storage: { local: {
            get: async (key) => (stored[key] === undefined ? {} : { [key]: stored[key] }),
            set: async (obj) => { Object.assign(stored, obj); return true; },
            remove: async (key) => { delete stored[key]; return true; },
          } },
          tabs: {
            query: async (q) => [tab],
            onRemoved: { addListener: () => {} },
            sendMessage: async () => { throw new Error('no content script'); },
          },
          runtime: {
            id: 'test-id', getURL: (p) => 'chrome-extension://test-id/' + p,
            getManifest: () => ({ version: '2.7.0' }),
            sendMessage: async (m) => {
              if (m && m.__cft) {
                if (m.type === 'pageDependencies') return window.__pageResp;
                if (m.type === 'pageDependenciesBatch') return window.__batchResp;
                if (m.type === 'dependencyResolve') { window.__resolveRefs = m.payload.refs; return window.__resolveResp; }
                if (m.type === 'dependencySend') {
                  window.__sentRefs = m.payload.refs;
                  window.__sentPayload = m.payload;
                  return window.__sendResp;
                }
                if (m.type === 'getArchiveConfig') return { channel: 'software', archiveRoot: 'D:/archive', softwareOnline: true };
                return { ok: true };
              }
              if (m && m.type === 'cft-batch-status') return { ok: true, job: null };
              if (m && m.type === 'cft-batch-start') return { ok: true, job: null };
              if (m && m.type === 'cft-batch-clear') return { ok: true };
              return { ok: true };
            },
          },
          sidePanel: { open: async () => {} },
        };
        // 真实 Firefox 同时提供 browser.* 与 chrome.*；两套都指到同一个假实现
        for (const api of apis) window[api] = fake;
        window.fetch = async (url) => {
          const u = String(url);
          if (u.includes('/api/health')) {
            return { ok: true, status: 200, json: async () => ({ ok: true, app: 'CivitaiFreeTool', version: '2.8.0', mode: 'window' }), text: async () => '{}' };
          }
          if (u.includes('/api/model/status')) {
            return { ok: true, status: 200, json: async () => ({ ok: true, items: [] }), text: async () => '{}' };
          }
          return { ok: false, status: 404, json: async () => ({}), text: async () => '{}' };
        };
      }, target.apis);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto('http://127.0.0.1:' + server.address().port + '/' + target.dir + '/popup.html');
      await page.waitForFunction(() => document.querySelector('#connection').classList.contains('connected'));
      await page.locator('#depPanel').waitFor();
      assert.equal(await page.locator('#depPanel').isVisible(), true);
      assert((await page.locator('#modelName').innerText()).includes('Alpha'));
      ok(target.name + ' 模型页显示「当前页依赖」检查入口');
      await page.evaluate(() => {
        window.__pageResp = { ok: true, kind: 'model', refs: [
          { name: 'alpha.safetensors', modelId: '101', modelVersionId: '1001' },
          { name: 'local.safetensors', modelId: '102', modelVersionId: '1002' },
          { name: 'maybe.safetensors' },
        ], warnings: [] };
        window.__resolveResp = { ok: true, library_ready: true, items: [
          { ref: 'alpha', name: 'alpha.safetensors', local: false, match: 'exact', model_id: '101', version_id: '1001' },
          { ref: 'local', name: 'local.safetensors', local: true, match: 'local', path: 'D:/models/local.safetensors' },
          { ref: 'maybe', name: 'maybe.safetensors', local: false, match: 'candidate' },
        ] };
      });
      await page.locator('#depCheck').click();
      await page.waitForFunction(() => document.querySelectorAll('#depList .dep-row').length === 3);
      const rows = await page.locator('#depList .dep-row').evaluateAll((nodes) => nodes.map((n) => ({
        text: n.innerText,
        checked: n.querySelector('input').checked,
        disabled: n.querySelector('input').disabled,
      })));
      assert(rows[0].text.includes('可精确补齐') && rows[0].checked && !rows[0].disabled);
      assert(rows[1].text.includes('本地已有') && !rows[1].checked && rows[1].disabled);
      assert(rows[2].text.includes('需确认') && rows[2].checked);
      assert((await page.locator('#depSend').innerText()).includes('（2）'));
      assert.deepEqual(await page.evaluate(() => window.__resolveRefs.map((r) => r.name)), ['alpha.safetensors', 'local.safetensors', 'maybe.safetensors']);
      ok(target.name + ' 检查结果区分本地已有/精确可补/需确认，默认只勾待处理项');
      await page.locator('#depSend').click();
      await page.waitForFunction(() => window.__sentRefs.length === 2);
      assert.deepEqual(await page.evaluate(() => window.__sentRefs.map((r) => r.name)), ['alpha.safetensors', 'maybe.safetensors']);
      assert((await page.locator('#depStatus').innerText()).includes('已交给桌面端'));
      assert((await page.locator('#depSend').innerText()).includes('在桌面端补齐'));
      ok(target.name + ' 交接只发送勾选项，成功提示依赖面板在 CFT 中打开');
      await page.evaluate(() => { window.__sendResp = { ok: false, msg: 'CFT 版本过旧，请升级到 2.8.0 及以上再使用依赖交接' }; });
      await page.locator('#depCheck').click();
      await page.waitForFunction(() => document.querySelectorAll('#depList .dep-row').length === 3);
      await page.locator('#depSend').click();
      await page.waitForFunction(() => document.querySelector('#depStatus').innerText.includes('版本过旧'));
      assert((await page.locator('#depStatus').innerText()).includes('升级'));
      assert.equal(await page.locator('#depSend').isDisabled(), false);
      ok(target.name + ' 桌面端过旧时明确要求升级，不伪装成交接成功');
      await page.evaluate(() => {
        window.__batchResp = {
          ok: true,
          pages: [
            { url: 'https://civitai.com/models/101/a?modelVersionId=1001', title: 'Alpha', kind: 'model',
              refs: [{ name: 'alpha.safetensors', modelId: '101', modelVersionId: '1001' }], warnings: [] },
            { url: 'https://civitai.red/images/9001', title: 'Image', kind: 'image',
              refs: [{ name: 'maybe.safetensors' }], warnings: ['公开接口已降级'] },
          ],
          refs: [
            { name: 'alpha.safetensors', modelId: '101', modelVersionId: '1001' },
            { name: 'local.safetensors', modelId: '102', modelVersionId: '1002' },
            { name: 'maybe.safetensors' },
          ],
          warnings: ['公开接口已降级'],
          summary: { pages: 2, refs: 3, skipped: 1, duplicates: 1, dropped: 0, truncated: false },
        };
        window.__sendResp = { ok: true, count: 2, rev: 2, warnings: [] };
        window.__resolveResp = { ok: true, library_ready: true, items: [
          { ref: 'alpha', name: 'alpha.safetensors', local: false, match: 'exact' },
          { ref: 'local', name: 'local.safetensors', local: true, match: 'local' },
          { ref: 'maybe', name: 'maybe.safetensors', local: false, match: 'candidate' },
        ] };
        document.querySelector('#modeBatch').click();
      });
      await page.locator('#depBatchCollect').click();
      await page.waitForFunction(() => !document.querySelector('#depBatchPanel').hidden
        && document.querySelectorAll('#depBatchList .dep-row').length === 3);
      const batchText = await page.locator('#depBatchPanel').innerText();
      assert(batchText.includes('来自 2 个页面') && batchText.includes('去重后 3 个引用'));
      assert(batchText.includes('公开接口已降级'));
      assert.equal(await page.locator('#depBatchPages .dep-batch-page').count(), 2);
      const batchRows = await page.locator('#depBatchList .dep-row').evaluateAll((nodes) => nodes.map((n) => ({
        checked: n.querySelector('input').checked, disabled: n.querySelector('input').disabled,
      })));
      assert(batchRows[0].checked && batchRows[2].checked && !batchRows[1].checked && batchRows[1].disabled);
      assert((await page.locator('#depBatchSend').innerText()).includes('（2）'));
      await page.locator('#depBatchSend').click();
      await page.waitForFunction(() => window.__sentPayload && window.__sentPayload.pages
        && window.__sentPayload.pages.length === 2);
      const sent = await page.evaluate(() => window.__sentPayload);
      assert.deepEqual(sent.refs.map((r) => r.name), ['alpha.safetensors', 'maybe.safetensors']);
      assert.deepEqual(sent.pages.map((p) => p.title), ['Alpha', 'Image']);
      assert((await page.locator('#depBatchStatus').innerText()).includes('来自 2 个页面'));
      ok(target.name + ' 批量收集按页面分组、跨页去重、默认只勾待处理项并一次交接');
      assert.equal(errors.length, 0, target.name + ' 前端异常: ' + JSON.stringify(errors));
      ok(target.name + ' 无前端异常');
      await context.close();
    }
    console.log('PASS ' + passed + ' page dependency popup checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
