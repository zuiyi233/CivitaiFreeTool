/* 资源库大列表：超过阈值后窗口化渲染，滚动查看后续模型。 */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const path = require('path');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('url');
const root = path.resolve(__dirname, '..');

const ROWS = Array.from({ length: 400 }, (_, index) => ({
  path: 'D:\\C站\\model-' + (index + 1) + '.safetensors',
  name: 'model-' + (index + 1) + '.safetensors',
  size: 1000000 + index,
  mtime: 10000 - index,
  type: index % 2 ? 'LORA' : 'Checkpoint',
  type_filter: index % 2 ? 'LORA' : 'Checkpoint',
  base: 'Base ' + (index % 3),
  ver: 'v1.0',
  url: 'https://civitai.com/models/' + (1000 + index),
  trainedWords: ['word-' + index],
  civitai_name: 'Model ' + String(index + 1).padStart(3, '0'),
}));

function mockInit(rows) {
  const event = () => ({ addListener() {}, removeListener() {} });
  const noop = async () => ({});
  const store = {};
  window.chrome = {
    runtime: { id: 'test', getManifest: () => ({ version: '2.8.5' }), sendMessage: noop,
      getURL: (value) => value, onMessage: event(), onInstalled: event(), onStartup: event(), lastError: null },
    storage: { local: {
      get: (key, cb) => { const value = key ? { [key]: store[key] } : { ...store }; if (typeof cb === 'function') { cb(value); return; } return value; },
      set: (value, cb) => { Object.assign(store, value); if (typeof cb === 'function') cb(); return Promise.resolve(); },
      remove: async (key) => { delete store[key]; },
    } },
    tabs: { query: async () => [], create: noop, sendMessage: noop, onCreated: event(), onUpdated: event(), onRemoved: event(), onActivated: event(), onMoved: event() },
    action: { setBadgeText: noop, setTitle: noop, setBadgeBackgroundColor: noop, onClicked: event() },
    sidePanel: { open: noop, setPanelBehavior: noop }, alarms: { create: noop, clear: noop, getAll: async () => [], onAlarm: event() },
    notifications: { create: noop, onClicked: event() }, windows: { onFocusChanged: event(), get: noop, getAll: async () => [] },
    downloads: { download: noop }, contextMenus: { create: noop, removeAll: noop, onClicked: event() }, scripting: { executeScript: noop },
  };
  window.fetch = async (url, options) => {
    const text = String(url);
    let body = { ok: true };
    if (text.includes('/api/health')) {
      body = { ok: true, app: 'CivitaiFreeTool', version: '2.13.6', bridge: { protocol: 1, features: [] } };
    } else if (text.includes('/api/rpc')) {
      let request = {};
      try { request = JSON.parse((options && options.body) || '{}'); } catch (_) {}
      let result = [];
      if (request.method === 'get_scan_rows') result = JSON.stringify(rows);
      else if (request.method === 'get_covers') result = JSON.stringify({});
      else if (request.method === 'download_queue_stats') result = { active_downloads: 0, download_workers: 0, connections_active: 0, max_files: 5, connections_per_file: 8, auto_tune: { enabled: true, files: 5, connections: 8 } };
      body = { ok: true, result };
    }
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
  };
}

(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 420, height: 760 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.addInitScript(mockInit, ROWS);
    await page.goto(pathToFileURL(path.join(root, 'chrome-extension/popup.html')).href);
    await page.click('#modeLibrary');
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length === 100, null, { timeout: 15000 });
    assert((await page.locator('#libraryMore').textContent()).includes('300'));

    await page.click('#libraryMore');
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length < 100 && document.querySelectorAll('#libraryList .lib-spacer').length === 2);
    const virtual = await page.evaluate(() => ({
      rendered: document.querySelectorAll('#libraryList .lib-item').length,
      top: document.querySelector('#libraryList .lib-spacer').style.height,
      summary: document.getElementById('librarySummary').textContent,
      first: document.querySelector('#libraryList .lib-item strong')?.textContent || '',
    }));
    assert(virtual.rendered <= 60, '窗口化后 DOM 不应重新堆到 200：' + JSON.stringify(virtual));
    assert(virtual.first.includes('Model 001'));
    assert(virtual.summary.includes('显示前 200'));

    await page.click('#libraryMore');
    await page.click('#libraryMore');
    await page.waitForFunction(() => document.getElementById('libraryMore').hidden === true);
    assert((await page.locator('#libraryList .lib-item').count()) <= 60);

    await page.evaluate(() => {
      const list = document.getElementById('libraryList');
      list.scrollTop = list.scrollHeight;
    });
    await page.waitForFunction(() => {
      const titles = Array.from(document.querySelectorAll('#libraryList .lib-item strong')).map(node => node.textContent);
      return titles.includes('Model 400') && !titles.includes('Model 001');
    }, null, { timeout: 15000 });
    const bottom = await page.evaluate(() => ({
      rendered: document.querySelectorAll('#libraryList .lib-item').length,
      first: document.querySelector('#libraryList .lib-item strong')?.textContent || '',
      last: Array.from(document.querySelectorAll('#libraryList .lib-item strong')).at(-1)?.textContent || '',
    }));
    assert(bottom.rendered <= 60, '底部窗口仍应受上限约束：' + JSON.stringify(bottom));
    assert(bottom.last.includes('Model 400'));

    await page.setViewportSize({ width: 320, height: 760 });
    await page.waitForTimeout(150);
    const overflow = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      body: document.body.scrollWidth - document.body.clientWidth,
    }));
    assert(overflow.doc <= 0 && overflow.body <= 0, '320px 资源库虚拟列表不应横向滚动：' + JSON.stringify(overflow));
    assert.equal(errors.length, 0, '资源库虚拟列表脚本错误：' + errors.join('\n'));

    const out = 'C:/Users/11317/.capy/work/cft-library-virtual.png';
    await page.screenshot({ path: out, fullPage: true });
    console.log('PASS 资源库虚拟列表：200 条后窗口化、滚动到末尾、320px');
    console.log('screenshot: ' + out);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exit(1); });
