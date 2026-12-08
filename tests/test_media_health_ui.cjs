/* 媒体健康弹窗：报告、重链与孤儿海报二次确认。 */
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
      window.__mhCalls = [];
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'media_health_report') {
          window.__mhCalls.push([method, ...args]);
          return JSON.stringify({
            ok: true,
            stats: { total: 12, missing: 2, no_meta: 1 },
            missing: { total: 2, stats: { relinkable: 1, ambiguous: 1, none: 0 }, truncated: false, warnings: [] },
            cache: { orphans: { posters: [{ path: 'D:/posters/x.jpg', size: 10 }] },
              totals: { posters: 1, bytes: 10 }, warnings: [] },
            roots: [{ id: 'root-1', path: 'D:/media' }],
            reclaim_bytes: 10, warnings: [],
          });
        }
        if (method === 'media_health_relink') {
          window.__mhCalls.push([method, ...args]);
          return JSON.stringify({ ok: true, moved: 3 });
        }
        if (method === 'media_health_cleanup') {
          window.__mhCalls.push([method, ...args]);
          if (args[1] === false) {
            return JSON.stringify({ ok: false, need_confirm: true, paths: ['D:/posters/x.jpg'] });
          }
          return JSON.stringify({ ok: true, removed: ['D:/posters/x.jpg'], failed: [] });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.switchPage('library'));
    await page.locator('#libHealthBtn').click();
    await page.locator('.mh-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.mh-dialog .appst-summary'));
    const text = await page.locator('.mh-dialog').innerText();
    assert(text.includes('媒体'));
    assert(text.includes('缺失'));
    assert(text.includes('可回收'));
    assert(text.includes('可重链 1'));
    assert(text.includes('孤儿海报 1 个'));
    assert.equal(await page.locator('.mh-dialog .appst-error').count(), 0);
    if (process.env.CFT_SCREENSHOT_DIR) {
      const dir = process.env.CFT_SCREENSHOT_DIR;
      fs.mkdirSync(dir, { recursive: true });
      await page.screenshot({ path: path.join(dir, 'media-health-light.png') });
      await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
      await page.screenshot({ path: path.join(dir, 'media-health-dark.png') });
      await page.setViewportSize({ width: 520, height: 760 });
      await page.screenshot({ path: path.join(dir, 'media-health-narrow.png') });
      await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
      await page.setViewportSize({ width: 1280, height: 900 });
    }
    console.log('OK 媒体健康汇总展示缺失、重链候选与可回收体积');

    await page.locator('[data-mh-act="relink"]').click();
    await page.waitForFunction(() => window.__mhCalls.some((call) => call[0] === 'media_health_relink'));
    const relinkCall = await page.evaluate(() => window.__mhCalls.find((call) => call[0] === 'media_health_relink'));
    assert.deepEqual(relinkCall, ['media_health_relink', ['root-1']]);
    await page.waitForFunction(() => document.querySelector('.mh-dialog .appst-message'));
    assert((await page.locator('.mh-dialog .appst-message').innerText()).includes('已重链 3 条'));
    console.log('OK 重链只使用当前根目录并回报条数');

    await page.locator('[data-mh-act="cleanup"]').click();
    await page.waitForFunction(() => window.__mhCalls.some((call) => call[0] === 'media_health_cleanup'));
    await page.waitForFunction(() => document.querySelector('.mh-dialog .appst-message'));
    assert((await page.locator('.mh-dialog .appst-message').innerText()).includes('将回收 1 个孤儿海报'));
    const first = await page.evaluate(() => window.__mhCalls.find((call) => call[0] === 'media_health_cleanup'));
    assert.deepEqual(first, ['media_health_cleanup', [], false]);
    await page.locator('[data-mh-act="cleanup"]').click();
    await page.waitForFunction(() => window.__mhCalls.filter((call) => call[0] === 'media_health_cleanup').length === 2);
    const second = await page.evaluate(() => window.__mhCalls.filter((call) => call[0] === 'media_health_cleanup')[1]);
    assert.deepEqual(second, ['media_health_cleanup', [], true]);
    console.log('OK 孤儿海报回收需要二次确认');

    await page.locator('.mh-dialog .appst-close').last().click();
    await page.locator('.mh-dialog').waitFor({ state: 'detached' });
    assert.equal(errors.length, 0, JSON.stringify(errors));
    console.log('PASS 4 media health UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
