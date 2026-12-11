/* 图片页徽章性能回归：懒加载图片只能走增量队列，不能整页重扫或读几何。
 *
 * 背景：模型列表页曾因每次 DOM 插入都全表扫描 + 逐卡读 getBoundingClientRect 而越滚越卡。
 * 图片页（/images、/posts）走的是另一套 image-badge.js：这里钉住它躲开同类退化——
 * 给已有卡片插入 <img> 时只入队该锚点，不触发整页查询，也不读任何布局。
 *
 * 跑法：PLAYWRIGHT_BROWSERS_PATH=... node tests/test_image_badge_perf.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwCandidates = [process.env.PLAYWRIGHT_PATH, path.join(root, '.tools', 'node_modules', 'playwright'),
  path.join(root, 'node_modules', 'playwright')].filter(Boolean);
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium = null;
for (const candidate of pwCandidates) {
  try { ({ chromium } = require(candidate)); break; } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.log('SKIP 图片页性能：playwright 不可用（试过 ' + pwCandidates.join(' / ') + '）');
  process.exit(0);
}

const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const COUNT = 320;
const PAGE = `<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;font:14px sans-serif}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;padding:8px}
.card{background:#eee;border-radius:8px;overflow:hidden}.card img,.card .ph{display:block;width:100%;height:180px;background:#ddd}
</style></head><body><div class="grid" id="grid">${Array.from({ length: COUNT }, (_, i) =>
  `<a class="card" href="/images/${100000 + i}?modelVersionId=${200000 + i}"><div class="ph"></div></a>`).join('')}</div></body></html>`;

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**://civitai.com/images/**', (r) => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
    await page.addInitScript(() => {
      window.chrome = {
        runtime: { id: 'test', lastError: null, getManifest: () => ({ version: '2.8.7' }),
          sendMessage(_m, cb) { setTimeout(() => cb && cb({ ok: false }), 2); }, onMessage: { addListener() {} } },
        storage: { local: { get(_k, cb) { setTimeout(() => cb({}), 1); }, set(_v, cb) { cb && cb(); } }, onChanged: { addListener() {} } },
      };
      window.__imgQueries = 0;
      window.__rectReads = 0;
      const qsa = Document.prototype.querySelectorAll;
      Document.prototype.querySelectorAll = function (sel) {
        if (String(sel).indexOf('/images/') >= 0) window.__imgQueries++;
        return qsa.apply(this, arguments);
      };
      const rect = Element.prototype.getBoundingClientRect;
      Element.prototype.getBoundingClientRect = function () {
        window.__rectReads++;
        return rect.apply(this, arguments);
      };
    });
    await page.goto('https://civitai.com/images/123');
    for (const f of ['lib/util.js', 'lib/log.js', 'lib/idb.js', 'lib/model-status.js', 'content/image-badge.js']) {
      await page.addScriptTag({ content: read('chrome-extension/' + f) });
    }
    await page.waitForTimeout(1200);
    const before = await page.evaluate(() => ({ q: window.__imgQueries, r: window.__rectReads }));
    await page.evaluate(async () => {
      const img = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
      const grid = document.getElementById('grid');
      for (let step = 0; step < 180; step++) {
        const cards = grid.querySelectorAll('a.card');
        for (let k = 0; k < 3; k++) {
          const c = cards[(step * 3 + k) % cards.length];
          if (c && !c.querySelector('img')) {
            const im = document.createElement('img');
            im.src = img;
            c.appendChild(im);
          }
        }
        if (step % 20 === 0) window.scrollBy(0, 600);
        await new Promise((r) => requestAnimationFrame(r));
      }
    });
    await page.waitForTimeout(400);
    const after = await page.evaluate(() => ({
      q: window.__imgQueries, r: window.__rectReads,
      marked: document.querySelectorAll('[data-cft-badge-anchor="true"]').length,
    }));
    assert.equal(after.q - before.q, 0,
      '懒加载插入图片不应触发整页 /images 查询，实际 ' + (after.q - before.q));
    assert.equal(after.r - before.r, 0,
      '图片页徽章不应读几何，实际 ' + (after.r - before.r));
    assert.ok(after.marked >= 20, '视口附近的图片仍要挂上徽章，实际 ' + after.marked);
    assert.deepEqual(errors, [], '页面脚本错误：' + errors.join('\n'));
    console.log('OK 插入 540 张懒加载图片：0 次整页查询、0 次布局读取，' + after.marked + ' 个锚点已挂徽章');
    console.log('PASSED 1');
  } finally {
    await browser.close();
  }
})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });
