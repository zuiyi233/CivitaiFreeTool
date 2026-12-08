/* 资源库大列表分帧建设：首帧只建一批，最终仍完整；不因 1000 行一次 innerHTML 卡死。 */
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
    const firstCount = await page.evaluate(() => {
      const rows = Array.from({ length: 1000 }, (_, i) => ({
        id: i + 1, path: 'D:/out/' + i + '.png', filename: i + '.png',
        kind: 'image', size: 1024, mtime: 1700000000, width: 512, height: 512,
        has_meta: true, group: i < 500 ? 'A' : 'B',
      }));
      lib.rows = rows;
      lib.total = rows.length;
      libRenderGrid();
      return document.querySelectorAll('#libGrid .lib-card').length;
    });
    assert(firstCount > 0 && firstCount < 1000, '首帧不应一次建完 1000 张卡：' + firstCount);
    await page.waitForFunction(() => document.querySelector('#libGrid').dataset.rendering === 'false',
                               null, { timeout: 15000 });
    assert.equal(await page.locator('#libGrid .lib-card').count(), 1000);
    assert.equal(errors.length, 0, errors.join('; '));
    ok('1000 张资源卡分帧建设且最终完整');
    console.log('PASS library render runtime');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
