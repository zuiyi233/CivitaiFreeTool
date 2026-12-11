/* 模型列表：下载状态浮层筛选（只隐藏卡片，不改 C 站数据）。 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwPath = process.env.PLAYWRIGHT_PATH || path.join(root, '.tools', 'node_modules', 'playwright');
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium;
try { ({ chromium } = require(pwPath)); }
catch (e) { console.log('SKIP 状态筛选：playwright 不可用：' + e.message); process.exit(0); }
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

function installChromeMock() {
  const now = Date.now();
  const entries = {
    'model:1': { key: 'model:1', modelId: '1', versionId: '', state: 'downloaded', checkedAt: now },
    'model:2': { key: 'model:2', modelId: '2', versionId: '', state: 'not_downloaded', checkedAt: now },
    'model:3': { key: 'model:3', modelId: '3', versionId: '', state: 'update_available', checkedAt: now },
    'model:4': { key: 'model:4', modelId: '4', versionId: '', state: 'downloaded', checkedAt: now },
  };
  window.__cache = { version: 1, savedAt: now, entries };
  window.__sent = [];
  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage(msg, cb) {
        window.__sent.push(msg);
        if (msg && msg.type === 'modelStatusQuery') {
          const byKey = {};
          for (const item of (msg.payload && msg.payload.items) || []) {
            if (entries[item.key]) byKey[item.key] = entries[item.key];
          }
          setTimeout(() => cb({ ok: true, byKey }), 0);
          return;
        }
        if (typeof cb === 'function') setTimeout(() => cb({ ok: true }), 0);
      },
      onMessage: { addListener() {} },
    },
    storage: {
      local: {
        get(key, cb) { cb({ cftModelStatusV1: window.__cache }); },
        set(value, cb) { if (typeof cb === 'function') cb(); },
      },
      onChanged: { addListener() {} },
    },
  };
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1000, height: 900 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const cards = Array.from({ length: 5 }, (_, i) => {
      const id = i + 1;
      return '<article class="card" style="height:150px;border:1px solid #ccc">'
        + '<a href="https://civitai.com/models/' + id + '">model ' + id + '</a></article>';
    }).join('');
    await page.route('https://civitai.com/**', (route) => route.fulfill({
      status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + cards + '</body>',
    }));
    await page.addInitScript(installChromeMock);
    await page.goto('https://civitai.com/models');
    await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
    await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
    await page.waitForSelector('#cft-selection-bar', { timeout: 15000 });
    await page.waitForFunction(() => document.querySelectorAll('.cft-list-status').length === 4, null, { timeout: 15000 });

    const text = async (key) => page.locator('#cft-selection-bar [data-cft-filter="' + key + '"] .cft-filter-count').textContent();
    assert.equal(await text('all'), '5');
    assert.equal(await text('not_downloaded'), '1');
    assert.equal(await text('downloaded'), '2');
    assert.equal(await text('update_available'), '1');

    await page.click('#cft-selection-bar [data-cft-filter="not_downloaded"]');
    await page.waitForFunction(() => document.querySelectorAll('.card:not(.cft-filtered-out)').length === 1);
    assert((await page.locator('.card:not(.cft-filtered-out)').textContent()).includes('model 2'));
    assert.equal(await page.locator('.cft-filtered-out').count(), 4);
    assert.equal(await page.locator('#cft-selection-bar [data-cft-filter="not_downloaded"]').getAttribute('aria-pressed'), 'true');

    await page.click('#cft-selection-bar [data-cft-filter="downloaded"]');
    await page.waitForFunction(() => document.querySelectorAll('.card:not(.cft-filtered-out)').length === 2);
    const downloaded = await page.locator('.card:not(.cft-filtered-out)').allTextContents();
    assert.equal(downloaded.length, 2);
    assert(downloaded.some((value) => value.includes('model 1')));
    assert(downloaded.some((value) => value.includes('model 4')));

    await page.click('#cft-selection-bar [data-cft-filter="all"]');
    await page.waitForFunction(() => document.querySelectorAll('.card:not(.cft-filtered-out)').length === 5);
    assert.equal(await page.locator('.cft-filtered-out').count(), 0);
    await page.setViewportSize({ width: 320, height: 900 });
    await page.waitForTimeout(150);
    const narrow = await page.evaluate(() => {
      const bar = document.getElementById('cft-selection-bar');
      const rect = bar.getBoundingClientRect();
      return {
        doc: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        left: rect.left,
        right: rect.right,
        viewport: document.documentElement.clientWidth,
      };
    });
    assert(narrow.doc <= 0, '320px model list overflow: ' + JSON.stringify(narrow));
    assert(narrow.left >= 0 && narrow.right <= narrow.viewport + 0.5, '320px filter bar outside viewport: ' + JSON.stringify(narrow));
    assert.equal(errors.length, 0, '状态筛选脚本错误：' + errors.join('\n'));

    const out = 'C:/Users/11317/.capy/work/cft-selection-bar.png';
    await page.screenshot({ path: out, fullPage: true });
    console.log('PASS 模型列表状态筛选：计数、未下载/已下载过滤、恢复全部、未知项不冒充');
    console.log('screenshot: ' + out);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
