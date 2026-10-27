/* 以图找相似浮层：目标/匹配渲染、重新检测、打开详情、空态与 AI 关闭。 */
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
      window.__calls = { similar: 0, args: [], writes: [] };
      window.__mode = 'ok';
      window.__opened = 0;
      window.libShowDetail = (id) => { window.__opened = id; };
      window.__sim = {
        ok: true,
        target: { id: 7, name: 'target.png', path: 'D:/media/target.png', relpath: 'target.png',
                  size: 12345, width: 64, height: 64, dhash: '0000000000000000' },
        matches: [
          { id: 8, name: 'close.png', path: 'D:/media/close.png', relpath: 'close.png',
            size: 2048, width: 64, height: 64, distance: 2, level: 'very_close' },
          { id: 9, name: 'near.png', path: 'D:/media/near.png', relpath: 'near.png',
            size: 4096, width: 64, height: 64, distance: 12, level: 'close' },
        ],
        totals: { images: 10, hashed: 9, computed: 2, reused: 7, unhashed: 1, matches: 2, shown: 2 },
        truncated: {}, warnings: ['测试夹具：只读'],
      };
      api.call = async (method, ...args) => {
        if (method === 'lib_similar') {
          window.__calls.similar++;
          window.__calls.args.push(args);
          if (window.__mode === 'empty') {
            return JSON.stringify({ ok: true, target: window.__sim.target, matches: [],
              totals: { images: 3, hashed: 3, computed: 0, reused: 3, unhashed: 0, matches: 0, shown: 0 },
              truncated: {}, warnings: [] });
          }
          if (window.__mode === 'error') {
            return JSON.stringify({ ok: false, msg: '目标图片无法生成指纹：无法解码',
              target: null, matches: [], totals: {}, truncated: {}, warnings: [] });
          }
          return JSON.stringify(window.__sim);
        }
        if (method === 'lib_get_thumbs') return '{}';
        if (/^(lib_delete|lib_tag_save|lib_smart_album|lib_missing|model_archive|dl_action)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftSimilar.open(7));
    await page.locator('.msim-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.similar === 1);
    await page.waitForFunction(() => document.querySelector('.msim-dialog').innerText.includes('close.png'));
    let text = await page.locator('.msim-dialog').innerText();
    assert(text.includes('找相似图片') && text.includes('target.png'));
    assert(text.includes('距离 2 · 很接近') && text.includes('距离 12 · 接近'));
    assert(text.includes('不是语义相似') && text.includes('测试夹具：只读'));
    assert.deepEqual(await page.evaluate(() => window.__calls.args[0]), [7, 20, false]);
    ok('相似浮层展示目标、匹配距离档位与只读说明');

    await page.locator('[data-sim-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.similar === 2);
    assert.deepEqual(await page.evaluate(() => window.__calls.args[1]), [7, 20, true]);
    ok('重新检测只重发只读请求并带 refresh');

    await page.locator('[data-sim-id="8"]').click();
    await page.waitForFunction(() => window.__opened === 8);
    await page.locator('.msim-dialog').waitFor({ state: 'detached' });
    ok('点击匹配项打开既有详情并关闭浮层');

    await page.evaluate(() => { window.__mode = 'empty'; window.CftSimilar.open(7); });
    await page.waitForFunction(() => window.__calls.similar === 3);
    await page.waitForFunction(() => document.querySelector('.msim-dialog').innerText.includes('没有找到'));
    ok('空结果显示明确说明');

    await page.evaluate(() => { window.__mode = 'error'; window.CftSimilar.open(7); });
    await page.waitForFunction(() => window.__calls.similar === 4);
    await page.waitForFunction(() => document.querySelector('.msim-dialog').innerText.includes('无法生成指纹'));
    ok('目标不可用显示错误');

    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('相似浮层不调用任何写操作');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.msim-dialog').waitFor({ state: 'detached' });
    ok('相似浮层可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' media similar UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
