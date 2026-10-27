/* 近重复图片浮层：只读分组、默认勾选、取消零调用、确认后只提交勾选 id、AI 关闭。 */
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
      window.__calls = { plan: [], remove: [], thumbs: 0, after: 0 };
      window.__confirm = false;
      window.confirmBox = async () => window.__confirm;
      window.libAfterBatchMutate = async () => { window.__calls.after++; };
      window.__plan = {
        ok: true, threshold: 8,
        groups: [{
          key: 'D:/media/a.png', count: 3, bytes: 6000, wasted: 3500,
          identical_hash: false, truncated: false,
          keeper: { id: 1, path: 'D:/media/a.png', name: 'a.png', relpath: 'a.png',
                    size: 3000, width: 128, height: 128, mtime: 1700000000,
                    starred: false, is_keeper: true, keeper_reason: '分辨率最高' },
          members: [
            { id: 1, path: 'D:/media/a.png', name: 'a.png', relpath: 'a.png',
              size: 3000, width: 128, height: 128, mtime: 1700000000,
              starred: false, is_keeper: true, keeper_reason: '分辨率最高' },
            { id: 2, path: 'D:/media/b.png', name: 'b.png', relpath: 'sub/b.png',
              size: 2000, width: 96, height: 96, mtime: 1700000100,
              starred: false, is_keeper: false },
            { id: 3, path: 'D:/media/c.png', name: 'c.png', relpath: 'sub/c.png',
              size: 1000, width: 64, height: 64, mtime: 1700000200,
              starred: false, is_keeper: false },
          ],
        }],
        totals: { images: 3, hashed: 3, computed: 3, reused: 0, unhashed: 0,
                  groups: 1, wasted_bytes: 3500 },
        truncated: { groups: false, members: false, pairs: false },
        warnings: ['测试夹具：阈值 8'],
      };
      api.call = async (method, ...args) => {
        if (method === 'lib_dup_plan') {
          window.__calls.plan.push({ threshold: args[0], refresh: args[1] });
          return JSON.stringify(window.__plan);
        }
        if (method === 'lib_get_thumbs') { window.__calls.thumbs++; return '{}'; }
        if (method === 'lib_delete_batch') {
          const ids = JSON.parse(args[0] || '[]');
          window.__calls.remove.push(ids);
          return JSON.stringify({ ok: true, deleted: ids.length, missing: 0 });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftMediaDuplicates.open());
    await page.locator('.md-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.plan.length === 1);
    await page.waitForFunction(() => document.querySelector('.md-dialog').innerText.includes('可省'));
    const text = await page.locator('.md-dialog').innerText();
    assert(text.includes('近重复图片') && text.includes('保留 · 分辨率最高'));
    assert(text.includes('已选') && text.includes('3 张'));
    ok('近重复面板打开后只读加载分组与汇总');

    assert(await page.locator('[data-md-id="1"]').isDisabled());
    assert(await page.locator('[data-md-id="2"]').isChecked());
    assert(await page.locator('[data-md-id="3"]').isChecked());
    assert(!(await page.locator('[data-md-act="recycle"]').isDisabled()));
    ok('保留项默认不勾且禁用，其余项默认勾选');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-md-act="recycle"]').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__calls.remove.length), 0);
    assert.equal(await page.evaluate(() => window.__calls.after), 0);
    ok('取消删除确认时零删除调用、零刷新');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-md-act="recycle"]').click();
    await page.waitForFunction(() => window.__calls.remove.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.remove[0]), ['2', '3']);
    await page.waitForFunction(() => window.__calls.after === 1);
    await page.waitForFunction(() => window.__calls.plan.length >= 2);
    ok('确认后只提交非保留且被勾选的 id，并刷新分组');

    await page.locator('[data-md-threshold]').selectOption('12');
    await page.waitForFunction(() => window.__calls.plan.length >= 3);
    const lastPlan = await page.evaluate(() => window.__calls.plan.at(-1));
    assert.deepEqual(lastPlan, { threshold: 12, refresh: false });
    ok('阈值变化按新阈值重查（复用缓存）');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.md-dialog').waitFor({ state: 'detached' });
    ok('近重复面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' media duplicates UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
