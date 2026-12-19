/* 多模型标签页常驻开销回归：模型详情页隐藏时停表、隐藏页不响应缓存变更做 DOM 扫描。
 *
 * 背景：Chrome 扩展的 content_scripts 对 /models* 同时注入 model-page.js 与 list-status.js。
 * 以前模型页隐藏时仍保留 5s/15s/1s 多个定时器，且任何状态缓存写入都会触发每个标签页读 DOM。
 * 本测试用真浏览器加载两份脚本，验证：
 *   1) 后台打开的模型标签页 init 后不注册 interval、不挂页面按钮；
 *   2) 切到前台后正常挂载按钮/状态胶囊并启动定时器；
 *   3) 再次隐藏会清掉所有 interval，且隐藏期间的 storage 变更不触发 DOM 查询。
 *
 * 跑法：PLAYWRIGHT_PATH=... PLAYWRIGHT_BROWSERS_PATH=... node tests/test_extension_idle_cost.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwCandidates = [
  process.env.PLAYWRIGHT_PATH,
  path.join(root, '.tools', 'node_modules', 'playwright'),
  path.join(root, 'node_modules', 'playwright'),
].filter(Boolean);
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium = null;
for (const candidate of pwCandidates) {
  try { ({ chromium } = require(candidate)); break; } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.log('SKIP 多标签页常驻开销：playwright 不可用（试过 ' + pwCandidates.join(' / ') + '）');
  process.exit(0);
}

const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const MODEL_URL = 'https://civitai.com/models/101?modelVersionId=1001';

function installMocks() {
  window.__cftHidden = true;
  window.__intervals = new Set();
  window.__intervalMs = {};
  window.__storageListeners = [];
  window.__msgListeners = [];
  window.__qsModels = 0;
  const origSI = window.setInterval.bind(window);
  const origCI = window.clearInterval.bind(window);
  window.setInterval = function (fn, ms) {
    const id = origSI(fn, ms);
    window.__intervals.add(id);
    window.__intervalMs[id] = ms;
    return id;
  };
  window.clearInterval = function (id) {
    window.__intervals.delete(id);
    return origCI(id);
  };
  const origQsa = Document.prototype.querySelectorAll;
  Document.prototype.querySelectorAll = function (sel) {
    if (String(sel).indexOf('/models/') >= 0) window.__qsModels++;
    return origQsa.apply(this, arguments);
  };
  const entry = {
    key: 'version:1001', modelId: '101', versionId: '1001', state: 'downloaded',
    checkedAt: Date.now(), local: { model_name: 'Demo', version_label: 'v1' },
  };
  const cache = { version: 1, savedAt: Date.now(), entries: { 'version:1001': entry, 'model:101': entry } };
  window.__cache = cache;
  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage(msg, cb) {
        if (msg && msg.__cft === true && msg.to === 'bg' && msg.type === 'modelStatusQuery') {
          setTimeout(() => cb({ ok: true, items: [entry], byKey: { 'version:1001': entry } }), 2);
          return;
        }
        setTimeout(() => cb({ ok: true }), 2);
      },
      onMessage: { addListener(fn) { window.__msgListeners.push(fn); } },
    },
    storage: {
      local: {
        get(key, cb) { setTimeout(() => cb({ [key]: window.__cache }), 1); },
        set(_v, cb) { if (typeof cb === 'function') cb(); },
        remove(_k, cb) { if (typeof cb === 'function') cb(); },
      },
      onChanged: { addListener(fn) { window.__storageListeners.push(fn); } },
    },
  };
}

(async () => {
  let passed = 0;
  const ok = (msg) => { passed++; console.log('OK ' + msg); };
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await page.route('https://civitai.com/**', (route) => route.fulfill({
      status: 200, contentType: 'text/html; charset=utf-8',
      body: '<!doctype html><html><body><h1>Demo</h1><a href="/api/download/models/1001">download</a></body></html>',
    }));
    await page.addInitScript(installMocks);
    await page.goto(MODEL_URL);
    // Playwright 页面默认可见；这里在脚本注入前把文档标成后台标签页，模拟“后台打开模型链接”
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, get() { return window.__cftHidden === true; } });
      Object.defineProperty(document, 'visibilityState', {
        configurable: true, get() { return window.__cftHidden ? 'hidden' : 'visible'; },
      });
    });
    for (const rel of ['chrome-extension/lib/util.js', 'chrome-extension/lib/log.js',
      'chrome-extension/lib/model-status.js', 'chrome-extension/content/model-page.js',
      'chrome-extension/content/list-status.js']) {
      await page.addScriptTag({ content: read(rel) });
    }
    await page.waitForTimeout(300);
    const hiddenInit = await page.evaluate(() => ({
      intervals: [...window.__intervals].length,
      button: !!document.getElementById('cft-archive-btn'),
      chip: !!document.getElementById('cft-status-chip'),
    }));
    assert.equal(hiddenInit.intervals, 0, '隐藏模型页 init 不应注册任何 interval（原 5s/15s/1s 三个）');
    assert.equal(hiddenInit.button, false, '隐藏页不应做首次 DOM 挂载');
    assert.equal(hiddenInit.chip, false, '隐藏页不应查询并挂状态胶囊');
    ok('后台打开的模型标签页：0 个常驻定时器、0 次首次挂载');

    await page.evaluate(() => {
      window.__cftHidden = false;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForFunction(() => !!document.getElementById('cft-archive-btn')
      && !!document.getElementById('cft-status-chip'), null, { timeout: 5000 });
    await page.waitForTimeout(150);
    const shown = await page.evaluate(() => ({
      intervals: [...window.__intervals].length,
      ms: Object.values(window.__intervalMs).sort((a, b) => a - b),
      text: document.getElementById('cft-status-chip').textContent,
    }));
    assert.ok(shown.intervals >= 2, '切到前台后应恢复模型页 5s/15s 定时器，实际 ' + shown.intervals);
    assert.ok(shown.ms.includes(5000) && shown.ms.includes(15000), '应恢复 5s 路由复查与 15s 兜底：' + JSON.stringify(shown.ms));
    assert.ok(/已下载/.test(shown.text), '可见后状态胶囊应显示缓存状态：' + shown.text);
    ok('切回前台：正常挂载按钮/胶囊并恢复定时器');

    const reHidden = await page.evaluate(async () => {
      window.__cftHidden = true;
      document.dispatchEvent(new Event('visibilitychange'));
      await new Promise((r) => setTimeout(r, 120));
      const before = window.__qsModels;
      // 隐藏期间来一条状态缓存变更：两份脚本都不该做 DOM 查询/扫描
      for (const fn of window.__storageListeners) {
        fn({ cftModelStatusV1: { newValue: { ...window.__cache, savedAt: Date.now() } } }, 'local');
      }
      await new Promise((r) => setTimeout(r, 180));
      return {
        intervals: [...window.__intervals].length,
        qsDelta: window.__qsModels - before,
        button: !!document.getElementById('cft-archive-btn'),
      };
    });
    assert.equal(reHidden.intervals, 0, '再次隐藏应清掉所有 interval，实际 ' + reHidden.intervals);
    assert.equal(reHidden.qsDelta, 0, '隐藏期间缓存变更不应触发模型链接 DOM 扫描，实际 ' + reHidden.qsDelta);
    assert.equal(reHidden.button, true, '隐藏只是停表，不应拆掉已挂载 UI');
    ok('隐藏后：0 个 interval，缓存变更 0 次 DOM 扫描');

    console.log('PASSED ' + passed);
  } finally {
    await browser.close();
  }
})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });