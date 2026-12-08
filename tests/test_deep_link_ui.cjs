/* 深链只接受数字 ID：模型 ID 通过本地扫描行解析，不把本机路径写进 URL。 */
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
      window.__opened = null;
      window.revealManagedModel = async (path) => { window.__opened = path; };
      state.models = [{ path: 'D:/models/a.safetensors', modelId: 123, verId: 456 }];
      history.replaceState(null, '', '#modelId=123&versionId=456');
    });
    await page.evaluate(() => handleDeepLink());
    assert.equal(await page.evaluate(() => window.__opened), 'D:/models/a.safetensors');
    assert.equal(await page.evaluate(() => location.hash), '');
    ok('模型深链通过本地行解析并清理 URL');

    await page.evaluate(() => { window.__opened = null; history.replaceState(null, '', '#modelId=abc'); });
    await page.evaluate(() => handleDeepLink());
    assert.equal(await page.evaluate(() => window.__opened), null);
    ok('非数字深链不打开任何模型');
    assert.equal(errors.length, 0, errors.join('; '));
    console.log('PASS deep link UI');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
