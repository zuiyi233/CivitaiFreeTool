/* 资源库分页：120 条时先渲染 100 条，加载更多补到 120；封面按批读取。 */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const path = require('path');
const fs = require('fs');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const { pathToFileURL } = require('url');

const ROWS = Array.from({ length: 120 }, (_, index) => ({
  path: 'D:\\C站\\model-' + (index + 1) + '.safetensors',
  name: 'model-' + (index + 1) + '.safetensors',
  size: 1000000 + index,
  mtime: 1000 - index,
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
    sidePanel: { open: noop, setPanelBehavior: noop },
    alarms: { create: noop, clear: noop, getAll: async () => [], onAlarm: event() },
    notifications: { create: noop, onClicked: event() },
    windows: { onFocusChanged: event(), get: noop, getAll: async () => [] },
    downloads: { download: noop }, contextMenus: { create: noop, removeAll: noop, onClicked: event() },
    scripting: { executeScript: noop },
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
      else if (request.method === 'get_covers') {
        const covers = {};
        for (const p of (request.args && request.args[0]) || []) covers[p] = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII=';
        result = JSON.stringify(covers);
      }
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
    assert.equal(await page.locator('#libraryMore').isVisible(), true);
    assert((await page.locator('#libraryMore').textContent()).includes('20'));
    assert((await page.locator('#librarySummary').textContent()).includes('显示前 100'));
    await page.waitForFunction(() => !document.querySelector('#libraryList img[data-cover-path]').hidden);
    await page.click('#libraryMore');
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length === 120);
    assert.equal(await page.locator('#libraryMore').isHidden(), true);
    assert((await page.locator('#librarySummary').textContent()).includes('匹配 120 个'));
    assert.equal(errors.length, 0, errors.join('\n'));
    const out = 'C:/Users/11317/.capy/work/cft-library-paging.png';
    await page.screenshot({ path: out, fullPage: true });
    console.log('PASS 资源库分页：100 → 120 条、加载更多、封面按批读取');
    console.log('screenshot: ' + out);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exit(1); });
