/* 资源库大列表分帧建设 + 内容窗口化：首帧只建一批、最终完整；离屏卡片内容移入片段，
   滚回近区恢复。1000 行覆盖分帧、占位、恢复与滚动位置保持。 */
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
      document.querySelector('#page-library').classList.add('active');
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
    await page.waitForFunction(() => {
      const s = window.CFTLibraryVirtual?.stats();
      return s && s.queued === 0 && s.stubbed > 900;
    }, null, { timeout: 20000 });
    const virt = await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('#libGrid .lib-card'));
      const stubs = cards.filter((c) => c.dataset.libStub === '1');
      return { total: cards.length, stubbed: stubs.length, connected: cards.length - stubs.length,
               empty: stubs.filter((c) => c.childNodes.length === 0).length,
               firstStub: cards[0]?.dataset.libStub === '1',
               lastStub: cards[cards.length - 1]?.dataset.libStub === '1' };
    });
    assert.equal(virt.total, 1000);
    assert(virt.stubbed > 900, '离屏占位应覆盖绝大多数卡片：' + virt.stubbed);
    assert.equal(virt.empty, virt.stubbed, '占位卡应把内容全部移入片段');
    assert.equal(virt.firstStub, false, '首屏第一张卡必须保留内容');
    assert.equal(virt.lastStub, true, '首屏以下的远端卡片应被占位');
    await page.evaluate(() => { lib.sel.add('1'); libPaintAllCards(); });
    await page.evaluate(() => {
      const vp = document.getElementById('libViewport');
      vp.scrollTop = vp.scrollHeight;
      vp.dispatchEvent(new Event('scroll'));
      return vp.scrollTop;
    });
    await page.waitForFunction(() => {
      const cards = document.querySelectorAll('#libGrid .lib-card');
      const last = cards[cards.length - 1];
      return cards.length === 1000 && last && last.dataset.libStub !== '1';
    }, null, { timeout: 15000 });
    await page.waitForFunction(() => {
      const first = document.querySelector('#libGrid .lib-card');
      return first && first.dataset.libStub === '1';
    }, null, { timeout: 15000 });
    assert.equal(await page.evaluate(() => document.querySelectorAll('#libGrid .lib-card').length), 1000);
    assert.equal(await page.evaluate(() => document.querySelector('#libGrid .lib-card').dataset.libStub), '1',
                 '滚到底部后首张离屏卡仍应占位');
    assert((await page.evaluate(() => document.getElementById('libViewport').scrollTop)) > 0,
           '滚到底部后滚动位置不应被占位清空');
    await page.evaluate(() => {
      const vp = document.getElementById('libViewport');
      vp.scrollTop = 0;
      vp.dispatchEvent(new Event('scroll'));
    });
    await page.waitForFunction(() => {
      const first = document.querySelector('#libGrid .lib-card');
      return first && first.dataset.libStub !== '1';
    }, null, { timeout: 15000 });
    const selected = await page.evaluate(() => {
      const card = document.querySelector('#libGrid .lib-card[data-id="1"]');
      return !!card && card.classList.contains('checked') && !!card.querySelector('.ms-check .cbox.on');
    });
    assert.equal(selected, true, '滚回后已选卡片的勾选状态应恢复');
    assert.equal(errors.length, 0, errors.join('; '));
    ok('1000 张资源卡分帧建设、离屏内容有界并在滚回时恢复');
    console.log('PASS library render runtime');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
