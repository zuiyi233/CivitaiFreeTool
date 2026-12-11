/* 下载任务页：批量动作与只读下载历史（分页/搜索）。 */
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const path = require('path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const { pathToFileURL } = require('url');

function mockInit() {
  const event = () => ({ addListener() {}, removeListener() {} });
  const noop = async () => ({});
  const store = {
    cftExtTasks: { at: Date.now(), items: [
      { url: 'https://civitai.com/models/123', name: 'Task A', modelId: '123', versionId: '', cft: { phase: 'downloading', status: 'downloading', task_id: 't1', terminal: false, text: '下载中' } },
      { url: 'https://civitai.com/models/124', name: 'Task B', modelId: '124', versionId: '', cft: { phase: 'failed', status: 'error', task_id: 't2', terminal: true, text: '失败' } },
    ] },
  };
  const history = [
    { id: 'h1', filename: 'alpha.safetensors', modelName: 'Alpha', status: 'done', total: 2048, finished_at: 1765000000, dest_dir: 'D:\\models', model_url: 'https://civitai.com/models/123' },
    { id: 'h2', filename: 'beta.safetensors', modelName: 'Beta', status: 'error', total: 4096, finished_at: 1765000100, dest_dir: 'D:\\models', error: 'http_403' },
  ];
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
      if (request.method === 'get_tasks') {
        result = [
          { url: 'https://civitai.com/models/123', status: 'downloading', task_id: 't1', progress: 10, downloaded: 204, total: 2048, filename: 'alpha.safetensors', dest_dir: 'D:\\models' },
          { url: 'https://civitai.com/models/124', status: 'error', task_id: 't2', error: 'http_403', filename: 'beta.safetensors' },
        ];
      } else if (request.method === 'get_parse_state') {
        result = { items: [] };
      } else if (request.method === 'download_queue_stats') {
        result = { active_downloads: 1, download_workers: 1, connections_active: 1, max_files: 5, connections_per_file: 8, auto_tune: { enabled: true, files: 5, connections: 8 } };
      } else if (request.method === 'download_task_action') {
        result = { ok: true, msg: '动作已提交' };
      } else if (request.method === 'get_download_history') {
        const page = Number(request.args && request.args[0]) || 1;
        const q = String((request.args && request.args[2]) || '').toLowerCase();
        const rows = q ? history.filter(row => (row.filename + ' ' + row.modelName).toLowerCase().includes(q)) : history;
        result = { items: rows, total: rows.length, all_total: history.length, page, page_size: 20, pages: 1, paged: true };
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
    await page.addInitScript(mockInit);
    await page.goto(pathToFileURL(path.join(root, 'chrome-extension/popup.html')).href);
    await page.click('#modeTasks');
    await page.waitForSelector('#taskPanel:not([hidden])');
    await page.waitForFunction(() => !document.querySelector('#taskPauseAll').disabled && !document.querySelector('#taskRetryFailed').disabled);
    assert.equal(await page.locator('#taskResumeAll').isDisabled(), true);

    page.once('dialog', (dialog) => dialog.accept());
    await page.click('#taskPauseAll');
    await page.waitForFunction(() => (document.querySelector('#feedback').textContent || '').includes('暂停完成'));

    const retryDialogs = [];
    page.on('dialog', (dialog) => { retryDialogs.push(dialog.message()); dialog.accept(); });
    await page.click('#taskRetryFailed');
    await page.waitForFunction(() => (document.querySelector('#feedback').textContent || '').includes('重试完成'));
    assert(retryDialogs.some(message => message.includes('重试「beta.safetensors」')), '失败项应逐项确认：' + JSON.stringify(retryDialogs));

    await page.click('#historyPanel > summary');
    await page.waitForFunction(() => document.querySelectorAll('#historyList .history-item').length === 2);
    assert((await page.locator('#historySummary').textContent()).includes('共 2 条'));
    assert((await page.locator('#historyList').textContent()).includes('alpha.safetensors'));

    await page.fill('#historySearch', 'alpha');
    await page.waitForFunction(() => document.querySelectorAll('#historyList .history-item').length === 1 && (document.querySelector('#historySummary').textContent || '').includes('共 1 条'));
    assert((await page.locator('#historyList').textContent()).includes('alpha.safetensors'));

    await page.getByRole('button', { name: '查看任务' }).first().click();
    await page.waitForFunction(() => document.querySelector('#historyPanel').open === false);
    await page.waitForFunction(() => !!document.querySelector('#taskList .task-jump-highlight'));

    await page.locator('#taskList .task-item').filter({ hasText: 'Task A' }).getByRole('button', { name: '历史' }).click();
    await page.waitForFunction(() => document.querySelector('#historyPanel').open === true && document.querySelector('#historySearch').value === 'alpha.safetensors');
    await page.waitForFunction(() => document.querySelectorAll('#historyList .history-item').length === 1);
    assert((await page.locator('#historySummary').textContent()).includes('共 1 条'));
    await page.setViewportSize({ width: 320, height: 760 });
    await page.waitForTimeout(150);
    const overflow = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      body: document.body.scrollWidth - document.body.clientWidth,
    }));
    assert(overflow.doc <= 0 && overflow.body <= 0, '320px task history overflow: ' + JSON.stringify(overflow));
    assert.equal(errors.length, 0, '任务历史脚本错误：' + errors.join('\n'));

    const out = 'C:/Users/11317/.capy/work/cft-task-history.png';
    await page.screenshot({ path: out, fullPage: true });
    console.log('PASS 下载任务：批量暂停、只读历史加载与搜索');
    console.log('screenshot: ' + out);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exit(1); });
