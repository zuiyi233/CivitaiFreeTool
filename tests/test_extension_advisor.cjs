/* 资源库：本机 AI 选型助手（本地排序 + cft_describe_model 对比）。 */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const fs = require('fs');
const path = require('path');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('url');

const ROWS = [
  { path: 'D:\\C站\\SDXL_Checkpoint.safetensors', name: 'SDXL_Checkpoint.safetensors', size: 6442450944, mtime: 300,
    type: 'Checkpoint', type_filter: 'Checkpoint', base: 'SDXL 1.0', ver: 'v2.1',
    url: 'https://civitai.com/models/100', trainedWords: [], civitai_name: 'SDXL Base Checkpoint' },
  { path: 'D:\\C站\\Flux_LoRA.safetensors', name: 'Flux_LoRA.safetensors', size: 104857600, mtime: 200,
    type: 'LORA', type_filter: 'LORA', base: 'Flux.1 D', ver: 'v1.0',
    url: 'https://civitai.com/models/200', trainedWords: ['flux style'], civitai_name: 'Flux Style LoRA' },
  { path: 'D:\\C站\\H3_Fight_Flow_V1.safetensors', name: 'H3_Fight_Flow_V1.safetensors', size: 155110296, mtime: 100,
    type: 'LORA', type_filter: 'LORA', base: 'MiniMax H3', ver: 'v1.0',
    url: 'https://civitai.com/models/2989579', trainedWords: ['Unarmed combat interaction'],
    civitai_name: 'H3 Fight Flow V1 | Continuous Fight Interaction LoRA' },
];

function mockInit(mockRows) {
  const event = () => ({ addListener() {}, removeListener() {} });
  const noop = async () => ({});
  const store = {};
  window.__advisorCalls = [];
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
    } else if (text.includes('/api/automation/tool')) {
      let request = {};
      try { request = JSON.parse((options && options.body) || '{}'); } catch (_) {}
      window.__advisorCalls.push(request);
      if (String(request.name) !== 'cft_describe_model') body = { ok: false, data: { msg: 'unexpected tool' } };
      else {
        const args = request.arguments || {};
        body = { ok: true, data: { model: 'SDXL Base Checkpoint', type: 'Checkpoint', base_model: 'SDXL 1.0',
          base_model_family: 'sdxl', trigger_words: ['sdxl base', 'photo'] } };
        if (String(args.path || '').includes('Flux')) body.data = { model: 'Flux Style', type: 'LORA', base_model: 'Flux.1 D', base_model_family: 'flux', trigger_words: ['flux style'] };
      }
    } else if (text.includes('/api/rpc')) {
      let request = {};
      try { request = JSON.parse((options && options.body) || '{}'); } catch (_) {}
      let result = [];
      if (request.method === 'get_scan_rows') result = JSON.stringify(mockRows);
      else if (request.method === 'download_queue_stats') result = { active_downloads: 0, download_workers: 0, connections_active: 0, max_files: 5, connections_per_file: 8, auto_tune: { enabled: true, files: 5, connections: 8 } };
      else if (request.method === 'get_covers') result = JSON.stringify({});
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
    await page.goto(pathToFileURL(path.resolve('chrome-extension/popup.html')).href);
    await page.waitForSelector('#modeLibrary', { timeout: 15000 });
    await page.click('#modeLibrary');
    await page.waitForFunction(() => document.querySelectorAll('#libraryList .lib-item').length === 3, null, { timeout: 15000 });

    await page.click('#libraryAdvisor > summary');
    await page.fill('#libraryAdvisorQuery', 'SDXL 人像');
    await page.click('#libraryAdvisorRun');
    await page.waitForFunction(() => document.querySelectorAll('#libraryAdvisorResults .advisor-item').length === 1);
    await page.waitForFunction(() => (document.getElementById('libraryAdvisorStatus').textContent || '').includes('已用本机'));
    const first = await page.evaluate(() => ({
      title: document.querySelector('#libraryAdvisorResults .advisor-title').textContent,
      status: document.getElementById('libraryAdvisorStatus').textContent,
      facts: document.querySelector('#libraryAdvisorResults .advisor-facts').textContent,
      words: document.querySelector('#libraryAdvisorResults .advisor-words').textContent,
      calls: window.__advisorCalls,
    }));
    assert(first.title.includes('SDXL Base Checkpoint'));
    assert(first.facts.includes('SDXL'));
    assert(first.words.includes('sdxl base'));
    assert(first.status.includes('只读') && first.status.includes('不产生 API 费用'));
    assert.equal(first.calls.length, 1);
    assert.equal(first.calls[0].name, 'cft_describe_model');
    assert.equal(first.calls[0].arguments.path, ROWS[0].path);
    assert.equal(first.calls[0].arguments.limit_images, 0);
    assert.equal(first.calls[0].arguments.include_prompts, false);

    await page.fill('#libraryAdvisorQuery', 'Flux 风格');
    await page.click('#libraryAdvisorRun');
    await page.waitForFunction(() => document.querySelector('#libraryAdvisorResults .advisor-title')?.textContent.includes('Flux Style LoRA'));
    assert.equal(await page.locator('#libraryAdvisorResults .advisor-item').count(), 1);

    await page.fill('#libraryAdvisorQuery', 'zzzz');
    await page.click('#libraryAdvisorRun');
    await page.waitForFunction(() => (document.getElementById('libraryAdvisorStatus').textContent || '').includes('没有明显匹配'));
    assert.equal(await page.locator('#libraryAdvisorResults .advisor-item').count(), 0);

    await page.setViewportSize({ width: 320, height: 760 });
    await page.fill('#libraryAdvisorQuery', 'LoRA');
    await page.click('#libraryAdvisorRun');
    await page.waitForFunction(() => document.querySelectorAll('#libraryAdvisorResults .advisor-item').length === 2);
    const overflow = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      body: document.body.scrollWidth - document.body.clientWidth,
    }));
    assert(overflow.doc <= 0 && overflow.body <= 0, '320px 选型助手不应横向滚动：' + JSON.stringify(overflow));
    assert.equal(errors.length, 0, '选型助手脚本错误：' + errors.join('\n'));

    const out = 'C:/Users/11317/.capy/work/cft-library-advisor.png';
    await page.screenshot({ path: out, fullPage: true });
    console.log('PASS 资源库选型助手：本机排序、cft_describe_model 对比、空结果、320px');
    console.log('screenshot: ' + out);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exit(1); });
