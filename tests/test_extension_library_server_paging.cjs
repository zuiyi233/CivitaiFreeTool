/* 资源库服务端分页：小窗只拉当前页，搜索/类型/排序由 get_scan_library_page 处理。
 *
 * 背景：旧实现一次 get_scan_rows 拉全部行再前端筛选。939 条实测可用，10k 级会拖；
 * 新接口在服务端过滤/排序后再切页，小窗按页加载，滚动到底或点「加载更多」继续。
 *
 * 跑法：PLAYWRIGHT_BROWSERS_PATH=... node tests/test_extension_library_server_paging.cjs
 */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const path = require('path');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('url');
const root = path.resolve(__dirname, '..');

const ROWS = Array.from({ length: 260 }, (_, index) => ({
  path: 'D:\\C站\\model-' + (index + 1) + '.safetensors',
  name: 'model-' + String(index + 1).padStart(3, '0') + '.safetensors',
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
  window.__fullFetched = false;
  window.__pageCalls = [];
  window.chrome = {
    runtime: { id: 'test', getManifest: () => ({ version: '2.8.7' }), sendMessage: noop,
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
      body = { ok: true, app: 'CivitaiFreeTool', version: '2.13.8', bridge: { protocol: 1, features: [] } };
    } else if (text.includes('/api/rpc')) {
      let request = {};
      try { request = JSON.parse((options && options.body) || '{}'); } catch (_) {}
      let result = null;
      if (request.method === 'get_scan_library_page') {
        const args = request.args || [];
        const offset = Number(args[0]) || 0;
        const limit = Number(args[1]) || 80;
        const query = String(args[2] || '').trim().toLowerCase();
        const type = String(args[3] || '');
        const sort = String(args[4] || 'recent');
        window.__pageCalls.push({ offset, limit, query, type, sort });
        let list = rows.slice();
        if (type) list = list.filter(row => (row.type_filter || row.type) === type);
        if (query) {
          list = list.filter(row => [row.name, row.civitai_name, row.path, row.base, row.author,
            (row.trainedWords || []).join(' '), row.type_filter || row.type]
            .filter(Boolean).join(' ').toLowerCase().includes(query));
        }
        if (sort === 'name') list.sort((a, b) => String(a.civitai_name || a.name).localeCompare(String(b.civitai_name || b.name), 'zh-CN'));
        else if (sort === 'size') list.sort((a, b) => b.size - a.size);
        else list.sort((a, b) => b.mtime - a.mtime);
        result = { ok: true, total: list.length, offset, limit,
          rows: list.slice(offset, offset + limit),
          types: [...new Set(rows.map(row => row.type_filter || row.type))].sort() };
      } else if (request.method === 'get_scan_rows') {
        window.__fullFetched = true;
        result = JSON.stringify(rows);
      } else if (request.method === 'get_covers') {
        const covers = {};
        for (const p of (request.args && request.args[0]) || []) covers[p] = '__missing__';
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
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length === 80, null, { timeout: 15000 });
    let summary = await page.textContent('#librarySummary');
    assert(summary.includes('索引 260 个模型') && summary.includes('已加载 80 个'), summary);
    assert((await page.textContent('#libraryMore')).includes('180'), '加载更多应显示剩余数量');
    ok('首屏只拉 80 行，摘要给出总索引与已加载');

    await page.click('#libraryMore');
    await page.waitForFunction(() => /已加载 160 个/.test(document.querySelector('#librarySummary').textContent), null, { timeout: 15000 });
    summary = await page.textContent('#librarySummary');
    assert(summary.includes('已加载 160 个'), summary);
    assert((await page.locator('#libraryList .lib-item').count()) >= 20, '160 行后进入窗口化渲染，不是空列表');
    ok('加载更多：第二页追加到 160 行');

    await page.fill('#librarySearch', 'Model 25');
    await page.waitForFunction(() => {
      const text = document.querySelector('#librarySummary').textContent;
      return /索引 10 个模型/.test(text);
    }, null, { timeout: 10000 });
    assert.equal(await page.locator('#libraryList .lib-item').count(), 10, '搜索命中 10 条');
    const lastCall = await page.evaluate(() => window.__pageCalls[window.__pageCalls.length - 1]);
    assert.equal(lastCall.query, 'model 25', '搜索词交给服务端（小写）');
    assert.equal(lastCall.offset, 0, '新搜索从第一页开始');
    ok('搜索：服务端过滤，重置到第一页');

    await page.fill('#librarySearch', '');
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length === 80, null, { timeout: 10000 });
    await page.selectOption('#libraryType', { label: 'LORA' });
    await page.waitForFunction(() => /索引 130 个模型/.test(document.querySelector('#librarySummary').textContent), null, { timeout: 10000 });
    assert.equal(await page.locator('#libraryType').inputValue(), 'LORA');
    const typeCall = await page.evaluate(() => window.__pageCalls[window.__pageCalls.length - 1]);
    assert.equal(typeCall.type, 'LORA', '类型筛选交给服务端');
    ok('类型筛选：服务端过滤，总数随筛选变化');

    assert.equal(await page.evaluate(() => window.__fullFetched), false, '分页模式不应调用 get_scan_rows 拉全量');
    assert.deepEqual(errors, [], errors.join('\n'));
    console.log('PASSED 4');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exit(1); });

function ok(name) { console.log('OK ' + name); }
