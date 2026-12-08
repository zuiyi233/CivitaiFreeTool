/* 应用回收站面板：删除记录可见、非 Windows 只提示系统回收站、不伪造还原。 */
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
const ok = (s) => { console.log('OK ' + s); passed++; };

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
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'operations_list') return { ok: true, entries: [] };
        if (method === 'trash_entries') return {
          ok: true, available: false, platform_note: '当前平台只能到系统回收站还原',
          entries: [{ path: 'D:/models/deleted.safetensors', batch: 'trash-1',
                      deleted_at: 1700000000, status: 'trashed', restorable: false }],
        };
        if (method === 'trash_restore_paths' || method === 'trash_prune') {
          return { ok: false, msg: '当前平台只能到系统回收站还原' };
        }
        return original(method, ...args);
      };
      window.CFTOperationHistory.open(document.body);
    });
    await page.locator('.history-center').waitFor();
    await page.locator('[data-history-trash]').click();
    await page.waitForFunction(() => document.querySelector('.history-center').innerText.includes('deleted.safetensors'));
    const text = await page.locator('.history-center').innerText();
    assert(text.includes('系统回收站'));
    assert(!(await page.locator('[data-trash-restore]').count()));
    assert.equal(await page.locator('[data-trash-prune]').count(), 1, '记录清理入口始终可用');
    assert.equal(errors.length, 0, errors.join('; '));
    ok('应用回收站展示删除记录，非 Windows 不显示自动还原');
    console.log('PASS app trash UI');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
