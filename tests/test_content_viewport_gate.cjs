/* 内容脚本的视口闸门回归：C 站图片页/模型列表很长时，徽章与参考图预检不能对整页一次性开闸。
 *
 * 这是实浏览器行为测试（Playwright + 假页面 + 假 chrome.runtime/storage）：
 *   1) 图片页只给视口附近的图片挂 SAVE/参考图徽章，也只发对应的 checkReferenceImage；
 *      向下滚到远处图片后才补挂、补预检。
 *   2) 模型列表只给视口附近的卡片贴状态徽章；状态查询只带附近卡片，滚过去才查新卡片。
 * 用真实 IntersectionObserver，避免只测纯函数导致“逻辑对、DOM 仍全量”的假绿。
 *
 * 跑法：PLAYWRIGHT_PATH=... PLAYWRIGHT_BROWSERS_PATH=... node tests/test_content_viewport_gate.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwPath = process.env.PLAYWRIGHT_PATH || path.join(root, '.tools', 'node_modules', 'playwright');
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium;
try { ({ chromium } = require(pwPath)); }
catch (e) {
  console.log('SKIP 视口闸门：playwright 不可用（' + pwPath + '）：' + e.message);
  process.exit(0);
}

const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII=', 'base64');
const MARGIN = 320;

function installChromeMock() {
  window.__sent = [];
  window.__cache = { version: 1, savedAt: 0, entries: {} };
  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage(msg, cb) {
        window.__sent.push(msg);
        if (msg && msg.type === 'modelStatusQuery') {
          const byKey = {};
          for (const it of (msg.payload && msg.payload.items) || []) {
            byKey[it.key] = { key: it.key, modelId: it.modelId, versionId: it.versionId || '', state: 'downloaded', checkedAt: Date.now() };
          }
          setTimeout(() => cb({ ok: true, byKey }), 0);
          return;
        }
        if (typeof cb === 'function') setTimeout(() => cb({ ok: true, payload: { ok: true, saved: false } }), 0);
      },
      onMessage: { addListener() {} },
    },
    storage: {
      local: {
        get(key, cb) { cb({ cftModelStatusV1: window.__cache }); },
        set(v, cb) { if (typeof cb === 'function') cb(); },
      },
      onChanged: { addListener() {} },
    },
  };
}

function pageErrors(page) {
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  return errors;
}

function remoteBadges(page, selector, from, to) {
  return page.evaluate(([sel, margin, start, end]) => {
    return [...document.querySelectorAll(sel)].slice(start, end).filter((node) => {
      const r = node.getBoundingClientRect();
      return (r.bottom < -margin || r.top > innerHeight + margin)
        && !!node.querySelector('.cft-badge, .cft-badge-ref, .cft-list-status');
    }).length;
  }, [selector, MARGIN, from || 0, to || Number.MAX_SAFE_INTEGER]);
}

(async () => {
  let passed = 0;
  const ok = (s) => { passed++; console.log('OK ' + s); };
  const browser = await chromium.launch({ headless: true });
  try {
    {
      const page = await browser.newPage({ viewport: { width: 1000, height: 700 } });
      const errors = pageErrors(page);
      const tiles = Array.from({ length: 60 }, (_, i) => {
        const id = i + 1;
        return '<div class="tile" style="height:200px"><a href="https://civitai.com/images/' + id + '">'
          + '<img src="https://image.civitai.com/x/' + id + '.png" width="100" height="100"></a></div>';
      }).join('');
      await page.route('https://civitai.com/**', (route) => route.fulfill({
        status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + tiles + '</body>',
      }));
      await page.route('https://image.civitai.com/**', (route) => route.fulfill({ status: 200, contentType: 'image/png', body: PNG }));
      await page.addInitScript(installChromeMock);
      await page.goto('https://civitai.com/images/999');
      await page.addScriptTag({ content: read('chrome-extension/content/image-badge.js') });
      await page.waitForFunction(() => document.querySelectorAll('a[data-cft-badge-anchor="true"]').length >= 1);
      await page.waitForTimeout(400);

      const before = await page.evaluate(() => ({
        badges: document.querySelectorAll('a[data-cft-badge-anchor="true"]').length,
        refs: window.__sent.filter((m) => m && m.type === 'checkReferenceImage').map((m) => String(m.payload.imageId)),
      }));
      assert(before.badges >= 1, '首屏至少要挂出可见图片的徽章');
      assert(before.badges < 30, '60 张图不能一次全挂徽章，实际 ' + before.badges);
      assert.equal(await remoteBadges(page, '.tile'), 0, '视口外的图片不应有 SAVE/参考图徽章');
      assert.equal(before.refs.length, before.badges, '预检请求数应与已挂参考图徽章数一致');
      assert(before.refs.every((id) => Number(id) <= 15), '首屏预检不应覆盖远处图片：' + before.refs.join(','));
      assert.equal(errors.length, 0, '图片页脚本错误：' + errors.join('\n'));
      ok('图片页：只给视口附近图片挂徽章并预检，远处图片零 DOM、零桥请求');

      await page.locator('.tile').nth(40).scrollIntoViewIfNeeded();
      await page.waitForFunction(() => !!document.querySelectorAll('.tile')[40].querySelector('.cft-badge'));
      await page.waitForTimeout(300);
      const after = await page.evaluate(() => ({
        target: !!document.querySelectorAll('.tile')[40].querySelector('.cft-badge'),
        refs: window.__sent.filter((m) => m && m.type === 'checkReferenceImage').map((m) => String(m.payload.imageId)),
      }));
      assert.equal(after.target, true, '滚到远处图片后应补挂徽章');
      assert(after.refs.includes('41'), '滚到第 41 张图后应补发它的参考图预检：' + after.refs.join(','));
      assert.equal(await remoteBadges(page, '.tile', 10, 35), 0, '滚动后仍不应给未进入过视口的远处图片挂徽章');
      assert.equal(errors.length, 0, '图片页脚本错误：' + errors.join('\n'));
      await page.close();
      ok('图片页：滚动后才为进入视口的图片补挂徽章、补预检');
    }

    {
      const page = await browser.newPage({ viewport: { width: 1000, height: 700 } });
      const errors = pageErrors(page);
      const cards = Array.from({ length: 40 }, (_, i) => {
        const id = i + 1;
        return '<article class="card" style="height:240px;border:1px solid #ccc">'
          + '<a href="https://civitai.com/models/' + id + '">model ' + id + '</a></article>';
      }).join('');
      await page.route('https://civitai.com/**', (route) => route.fulfill({
        status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + cards + '</body>',
      }));
      await page.addInitScript(installChromeMock);
      await page.goto('https://civitai.com/models');
      await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
      await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
      await page.waitForFunction(() => document.querySelectorAll('.cft-list-status').length >= 1);
      await page.waitForTimeout(500);

      const before = await page.evaluate(() => ({
        badges: document.querySelectorAll('.cft-list-status').length,
        queries: window.__sent.filter((m) => m && m.type === 'modelStatusQuery')
          .map((m) => m.payload.items.map((x) => x.key)),
      }));
      assert(before.badges >= 1 && before.badges < 20, '首屏只贴附近卡片，实际 ' + before.badges);
      assert.equal(await remoteBadges(page, '.card'), 0, '视口外的模型卡片不应有状态徽章');
      assert(before.queries.length >= 1, '应查询首屏附近卡片的状态');
      assert(before.queries.every((keys) => keys.every((key) => Number(key.split(':')[1]) <= 10)),
        '首屏查询不应带上远处的模型：' + JSON.stringify(before.queries));
      assert.equal(errors.length, 0, '模型列表脚本错误：' + errors.join('\n'));
      ok('模型列表：只贴附近卡片徽章，状态查询只覆盖附近卡片');

      await page.locator('.card').nth(30).scrollIntoViewIfNeeded();
      await page.waitForFunction(() => !!document.querySelectorAll('.card')[30].querySelector('.cft-list-status'), null, { timeout: 5000 });
      await page.waitForTimeout(300);
      const after = await page.evaluate(() => ({
        target: !!document.querySelectorAll('.card')[30].querySelector('.cft-list-status'),
        queries: window.__sent.filter((m) => m && m.type === 'modelStatusQuery')
          .map((m) => m.payload.items.map((x) => x.key)),
      }));
      assert.equal(after.target, true, '滚到第 31 张卡片后应补贴徽章');
      assert(after.queries.some((keys) => keys.includes('model:31')), '滚动后应补查第 31 张卡片：' + JSON.stringify(after.queries));
      assert.equal(await remoteBadges(page, '.card'), 0, '滚动后远处卡片仍不应保留徽章');
      assert.equal(errors.length, 0, '模型列表脚本错误：' + errors.join('\n'));
      await page.close();
      ok('模型列表：滚动到新卡片后补查并补贴，远处卡片不保留徽章');
    }

    {
      const page = await browser.newPage({ viewport: { width: 1000, height: 700 } });
      const errors = pageErrors(page);
      const cards = Array.from({ length: 30 }, (_, i) => {
        const id = i + 1;
        return '<article class="card" style="height:240px;border:1px solid #ccc">'
          + '<a href="https://civitai.com/models/' + id + '">model ' + id + '</a></article>';
      }).join('');
      await page.route('https://civitai.com/**', (route) => route.fulfill({
        status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + cards + '</body>',
      }));
      await page.addInitScript(() => {
        window.IntersectionObserver = class {
          constructor() {}
          observe() {}
          unobserve() {}
          disconnect() {}
        };
      });
      await page.addInitScript(installChromeMock);
      await page.goto('https://civitai.com/models');
      await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
      await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
      await page.waitForFunction(() => document.querySelectorAll('.cft-list-status').length >= 1);
      await page.waitForTimeout(500);
      const before = await page.evaluate(() => ({
        badges: document.querySelectorAll('.cft-list-status').length,
        queries: window.__sent.filter((m) => m && m.type === 'modelStatusQuery').length,
      }));
      assert(before.badges >= 1 && before.badges < 20, '观察器不回告时仍应按几何位置贴首屏徽章，实际 ' + before.badges);
      assert(before.queries >= 1, '几何兜底也应查询首屏卡片');
      assert.equal(await remoteBadges(page, '.card'), 0, '几何兜底不应给视口外卡片贴徽章');
      await page.evaluate(() => window.scrollTo(0, 6800));
      await page.waitForFunction(() => !!document.querySelectorAll('.card')[29].querySelector('.cft-list-status'), null, { timeout: 5000 });
      const after = await page.evaluate(() => ({
        target: !!document.querySelectorAll('.card')[29].querySelector('.cft-list-status'),
        badges: document.querySelectorAll('.cft-list-status').length,
      }));
      assert.equal(after.target, true, '观察器不回告时，滚动后也应由几何兜底补挂徽章');
      assert(after.badges >= 1, '几何兜底应至少保留一枚徽章');
      assert.equal(errors.length, 0, '几何兜底脚本错误：' + errors.join('\n'));
      await page.close();
      ok('模型列表：IntersectionObserver 不回告时，几何兜底仍贴首屏并在滚动后补贴');
    }

    {
      // IO 只在初始 observe 时回报一次，之后滚动完全沉默：滚动停下后的几何审计要兜底
      const page = await browser.newPage({ viewport: { width: 1000, height: 700 } });
      const errors = pageErrors(page);
      const cards = Array.from({ length: 30 }, (_, i) => {
        const id = i + 1;
        return '<article class="card" style="height:240px;border:1px solid #ccc">'
          + '<a href="https://civitai.com/models/' + id + '">model ' + id + '</a></article>';
      }).join('');
      await page.route('https://civitai.com/**', (route) => route.fulfill({
        status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + cards + '</body>',
      }));
      await page.addInitScript(() => {
        window.IntersectionObserver = class {
          constructor(cb) { this.cb = cb; this.fired = false; }
          observe(el) {
            if (this.fired) return;
            this.fired = true;
            setTimeout(() => this.cb([{ target: el, isIntersecting: true }]), 0);
          }
          unobserve() {}
          disconnect() {}
        };
      });
      await page.addInitScript(installChromeMock);
      await page.goto('https://civitai.com/models');
      await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
      await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
      await page.waitForFunction(() => document.querySelectorAll('.cft-list-status').length >= 1);
      await page.waitForTimeout(500);
      // 初始 IO 行为只够覆盖首个被 observe 的卡片，后续卡片靠几何审计/闸门补齐
      await page.evaluate(() => window.scrollTo(0, 6800));
      await page.waitForFunction(() => !!document.querySelectorAll('.card')[29].querySelector('.cft-list-status'), null, { timeout: 5000 });
      const after = await page.evaluate(() => ({
        target: !!document.querySelectorAll('.card')[29].querySelector('.cft-list-status'),
        badges: document.querySelectorAll('.cft-list-status').length,
      }));
      assert.equal(after.target, true, 'IO 只回报一次后沉默：滚动停下应靠几何审计补贴第 30 张卡徽章');
      assert(after.badges >= 1, '审计后至少保留一枚徽章');
      assert.equal(errors.length, 0, 'IO 单次回报脚本错误：' + errors.join('\n'));
      await page.close();
      ok('模型列表：IO 只回报一次后沉默，滚动几何审计仍能补徽章');
    }
  } finally {
    await browser.close();
  }
  console.log('PASSED ' + passed);
})().catch((e) => { console.error(e); process.exit(1); });
