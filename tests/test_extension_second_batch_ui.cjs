/* 扩展第二批真实浏览器回归（真 Chromium + 假扩展 API，不联网）：
 *   1) 常驻队列 HUD：隐藏页零工作、可见后才轮询/建 DOM、展开任务、离线恢复、打开 CFT、折叠记忆、隐藏停表
 *   2) 详情页版本矩阵：API 版本清单、状态徽章/试跑标记、当前版本、下载/下载新版/目录、storage 同步、重查、DOM 回退
 *   3) 弹层自动收尾开关：默认关闭不乱同步、开启/失败提示/保存失败回滚/最近收尾记录
 *   4) 列表页离线：缓存徽章标离线、未缓存的不冒充、离线提示条、点提示立即重查恢复
 * 跑法：node tests/test_extension_second_batch_ui.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict'), http = require('http');
const root = path.resolve(__dirname, '..');
let passed = 0; const ok = (s) => { passed++; console.log('OK ' + s); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const MODEL_API_777 = {
  modelVersions: [
    { id: 7001, name: 'v1.0', baseModel: 'SDXL 1.0', files: [{ sizeKB: 2048 }], trainedWords: [] },
    { id: 7002, name: 'v2.0', baseModel: 'Pony', files: [{ sizeKB: 3145728 }], trainedWords: [] },
    { id: 7003, name: 'v3.0', baseModel: 'Flux', files: [{ sizeKB: 512 }], trainedWords: [] },
  ],
};

function serve() {
  const apiHits = { 777: 0, 778: 0 };
  const server = http.createServer((req, res) => {
    const u = new URL(req.url, 'http://localhost');
    const p = u.pathname;
    if (p === '/api/v1/models/777') {
      apiHits[777]++; res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify(MODEL_API_777)); return;
    }
    if (p === '/api/v1/models/778') { apiHits[778]++; res.writeHead(404).end(); return; }
    let file = '';
    if (['/popup.html', '/sidepanel.html', '/popup.js', '/popup.css', '/tabs-common.js'].includes(p)
      || p.startsWith('/lib/') || p.startsWith('/icons/')) file = path.join(root, 'chrome-extension', p);
    else if (p.startsWith('/ext/')) file = path.join(root, 'chrome-extension', p.slice(5));
    if (file) {
      fs.readFile(file, (e, b) => {
        if (e) { res.writeHead(404).end(); return; }
        res.setHeader('Content-Type', file.endsWith('.js') ? 'application/javascript'
          : file.endsWith('.css') ? 'text/css' : 'text/html');
        res.end(b);
      });
      return;
    }
    if (p === '/hud') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end('<!doctype html><html><head><meta charset="utf-8"/></head><body><div id="root">hud page</div>'
        + '<script src="/ext/content/queue-hud.js"></script></body></html>');
      return;
    }
    if (p === '/models') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end('<!doctype html><html><head><meta charset="utf-8"/></head><body><div id="grid">'
        + '<article class="card" id="c101"><a href="https://civitai.red/models/101?modelVersionId=1001">Alpha</a></article>'
        + '<article class="card" id="c202"><a href="https://civitai.red/models/202?modelVersionId=2002">Beta</a></article>'
        + '</div><script src="/ext/lib/util.js"></script>'
        + '<script src="/ext/lib/model-status.js"></script>'
        + '<script src="/ext/content/list-status.js"></script></body></html>');
      return;
    }
    if (/^\/models\/\d+/.test(p)) {
      const extra = p.startsWith('/models/778')
        ? '<a href="/models/778?modelVersionId=8002">v2-from-dom</a>' : '';
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end('<!doctype html><html><head><meta charset="utf-8"/></head><body><div id="root">' + extra + '</div>'
        + '<script src="/ext/lib/util.js"></script>'
        + '<script src="/ext/lib/model-status.js"></script>'
        + '<script src="/ext/content/model-page.js"></script></body></html>');
      return;
    }
    res.writeHead(404).end();
  });
  return new Promise((r) => server.listen(0, '127.0.0.1', () => r({ server, base: 'http://127.0.0.1:' + server.address().port, apiHits })));
}

const hudInit = () => {
  window.__hidden = true;
  window.__hudCalls = [];
  window.__openCalls = [];
  window.__hudMode = 'active';
  window.__stored = {};
  try {
    Object.defineProperty(document, 'hidden', { get: () => window.__hidden, configurable: true });
    Object.defineProperty(document, 'visibilityState', { get: () => (window.__hidden ? 'hidden' : 'visible'), configurable: true });
  } catch (_) {}
  const activePayload = () => ({
    ok: true, offline: false, at: Date.now(),
    tasks: [
      { id: 't1', filename: 'alpha.safetensors', status: 'downloading', progress: 50, speed: 1048576, downloaded: 1048576, total: 2097152, error: '' },
      { id: 't2', filename: 'beta.safetensors', status: 'pending', progress: 0, speed: 0, downloaded: 0, total: 0, error: '' },
    ],
    counts: { pending: 1, downloading: 1, retrying: 0, paused: 0, error: 0, done: 2, other: 0 },
  });
  window.chrome = {
    runtime: {
      id: 'test-id', lastError: undefined,
      sendMessage: (m, cb) => {
        if (m && m.type === 'queueHudQuery') {
          window.__hudCalls.push(m.payload || {});
          const r = window.__hudMode === 'active' ? activePayload()
            : { ok: false, offline: true, at: Date.now(), error: 'CFT 未连接', tasks: [], counts: {} };
          setTimeout(() => cb && cb(r), 0);
          return;
        }
        if (m && m.type === 'openCft') {
          window.__openCalls.push(m.payload || {});
          setTimeout(() => cb && cb({ ok: true, focused: true }), 0);
          return;
        }
        setTimeout(() => cb && cb({ ok: true }), 0);
      },
    },
    storage: {
      local: {
        get: (k, cb) => {
          const out = {};
          if (window.__stored[k] !== undefined) out[k] = window.__stored[k];
          setTimeout(() => cb && cb(out), 0);
        },
        set: (o, cb) => { Object.assign(window.__stored, o); setTimeout(() => cb && cb(), 0); },
      },
    },
  };
};

const matrixInit = () => {
  const nowSec = Math.floor(Date.now() / 1000);
  window.__vmStatusCalls = [];
  window.__sent = [];
  window.__reveal = [];
  window.__storageListener = null;
  window.__listeners = [];
  const map = {
    7001: { state: 'downloaded', matched: 'version', version_matched: true, downloaded_at: nowSec,
      local: { version_id: 7001, version_name: 'v1.0', model_name: 'Demo', exists: true, path: 'D:\\models\\v1.safetensors' } },
    7002: { state: 'update_available', matched: 'version', version_matched: true,
      update: { has_update: true, latest_name: 'v2.1', latest_url: 'https://civitai.red/models/777?modelVersionId=7004' } },
    7003: { state: 'not_downloaded' },
    7004: { state: 'not_downloaded' },
    8001: { state: 'downloaded', matched: 'version', version_matched: true,
      local: { version_id: 8001, version_name: 'dom1', exists: true, path: 'D:\\models\\dom1.safetensors' } },
    8002: { state: 'not_downloaded' },
  };
  const handle = (m) => {
    if (!m || typeof m !== 'object') return { ok: true };
    if (m.type === 'modelStatusQuery' && m.__cft) {
      window.__vmStatusCalls.push(JSON.parse(JSON.stringify(m.payload || {})));
      const items = (m.payload && m.payload.items || []).map((it) => Object.assign({
        key: 'version:' + it.versionId, modelId: String(it.modelId || ''), versionId: String(it.versionId || ''),
        checkedAt: Date.now(),
      }, map[String(it.versionId)] || { state: 'unknown', reason: 'no fixture' }));
      const byKey = {}; for (const e of items) byKey[e.key] = e;
      return { ok: true, items, byKey, cacheAt: Date.now(), library: { ready: true, scanning: false }, updates: {}, offline: false };
    }
    if (m.type === 'cft-batch-start') {
      window.__sent.push((m.urls || []).slice());
      return { ok: true, msg: '已接受' };
    }
    if (m.type === 'revealPath' && m.__cft) {
      window.__reveal.push(m.payload && m.payload.path);
      return { ok: true };
    }
    return { ok: true };
  };
  window.chrome = {
    runtime: {
      id: 'test-id', lastError: undefined,
      sendMessage: (m, cb) => {
        const r = handle(m);
        if (typeof cb === 'function') { setTimeout(() => cb(r), 0); return; }
        return Promise.resolve(r);
      },
      onMessage: { addListener: (f) => window.__listeners.push(f) },
    },
    storage: {
      local: { get: async () => ({}), set: async () => true },
      onChanged: { addListener: (f) => { window.__storageListener = f; } },
    },
  };
};

const listOfflineInit = () => {
  const now = Date.now();
  window.__online = false;
  window.__queries = [];
  window.__storageListener = null;
  window.__storeCache = { version: 1, savedAt: now, entries: {
    'version:1001': { key: 'version:1001', modelId: '101', versionId: '1001', state: 'downloaded',
      checkedAt: now, local: { version_id: 1001, version_name: 'v1', exists: true } },
  } };
  window.chrome = {
    runtime: {
      id: 'test-id', lastError: undefined,
      sendMessage: (m, cb) => {
        if (!(m && m.__cft && m.type === 'modelStatusQuery')) { setTimeout(() => cb && cb({ ok: true }), 0); return; }
        window.__queries.push(JSON.parse(JSON.stringify(m.payload || {})));
        const reqs = (m.payload && m.payload.items) || [];
        if (window.__online) {
          const items = reqs.map((it) => {
            const vid = String(it.versionId);
            return { key: 'version:' + vid, modelId: String(it.modelId), versionId: vid,
              state: vid === '1001' ? 'downloaded' : 'not_downloaded', checkedAt: Date.now(),
              offline: false, local: vid === '1001' ? { version_id: 1001, exists: true } : null };
          });
          const byKey = {}; for (const e of items) byKey[e.key] = e;
          setTimeout(() => cb && cb({ ok: true, items, byKey, cacheAt: Date.now(), offline: false }), 0);
        } else {
          const items = reqs.map((it) => {
            const vid = String(it.versionId);
            const cached = window.__storeCache.entries['version:' + vid];
            if (cached) return Object.assign({}, cached, { offline: true });
            return { key: 'version:' + vid, modelId: String(it.modelId), versionId: vid,
              state: 'unknown', reason: '未连接 CFT，且扩展里还没有这个模型的状态缓存', offline: true, checkedAt: Date.now() };
          });
          const byKey = {}; for (const e of items) byKey[e.key] = e;
          setTimeout(() => cb && cb({ ok: true, items, byKey, cacheAt: 0, offline: true }), 0);
        }
      },
    },
    storage: {
      local: {
        get: (k, cb) => {
          const out = {}; out[k] = window.__storeCache;
          setTimeout(() => cb && cb(out), 0);
        },
        set: (o, cb) => { Object.assign(window.__storeCache, o); setTimeout(() => cb && cb(), 0); },
      },
      onChanged: { addListener: (f) => { window.__storageListener = f; } },
    },
  };
};

const popupInit = () => {
  window.__sent = []; window.__job = null; window.__statusQueries = []; window.__checkUpdates = null;
  window.__rpcTasks = [];
  window.__finalizePrefs = { enabled: false, model: true, media: true, graceMs: 3000 };
  window.__finalizeCalls = [];
  window.__finalizeLast = { at: Date.now() - 5000, closed: 2, skipped: 1, failed: 0, kind: 'model' };
  window.__mediaOk = true; window.__saveFail = false;
  window.__store = {};
  window.__statusMap = {
    1001: { state: 'downloaded', matched: 'version', version_matched: true,
      local: { source: 'library', path: 'D:\\models\\alpha.safetensors', version_id: 1001,
        version_name: 'v1', model_name: 'Alpha', exists: true } },
  };
  window.__tabs = [{ id: 1, windowId: 1, title: 'Alpha | Civitai', url: 'https://civitai.red/models/101/a?modelVersionId=1001' }];
  const keyOf = (mid, vid) => vid ? 'version:' + vid : 'model:' + mid;
  const storage = {
    async get(k) { return k in window.__store ? { [k]: window.__store[k] } : {}; },
    async set(o) { Object.assign(window.__store, JSON.parse(JSON.stringify(o))); return true; },
    async remove(k) { delete window.__store[k]; return true; },
  };
  window.chrome = {
    storage: { local: storage, onChanged: { addListener: () => {} } },
    runtime: {
      id: 'test-id', lastError: undefined,
      getURL: (p) => 'chrome-extension://test-id/' + p,
      sendMessage: async (m) => {
        if (m && m.__cft && m.type === 'finalizeGet') {
          return { ok: true, prefs: JSON.parse(JSON.stringify(window.__finalizePrefs)), last: window.__finalizeLast,
            pending: 0, mediaRestorePending: window.__mediaRestorePending === true };
        }
        if (m && m.__cft && m.type === 'finalizeSet') {
          const pl = m.payload || {};
          window.__finalizeCalls.push(JSON.parse(JSON.stringify(pl)));
          if (window.__saveFail) return { ok: false, msg: '模拟保存失败' };
          if (pl.enabled !== undefined) window.__finalizePrefs.enabled = !!pl.enabled;
          if (pl.model !== undefined) window.__finalizePrefs.model = !!pl.model;
          if (pl.media !== undefined) window.__finalizePrefs.media = !!pl.media;
          if (pl.graceMs !== undefined) window.__finalizePrefs.graceMs = Number(pl.graceMs);
          const wantMedia = window.__finalizePrefs.enabled && window.__finalizePrefs.media !== false;
          return { ok: true, prefs: JSON.parse(JSON.stringify(window.__finalizePrefs)),
            mediaSynced: wantMedia ? (window.__mediaOk === true) : null,
            mediaMsg: (wantMedia && window.__mediaOk !== true) ? 'CFT 未连接' : '' };
        }
        if (m && m.type === 'cft-batch-status') return { ok: true, job: window.__job };
        if (m && m.type === 'cft-batch-start') {
          window.__sent.push(m.urls.slice());
          window.__job = { id: 'job-' + window.__sent.length, running: false, completedKeys: [],
            items: m.urls.map((u) => Object.assign({}, CftTabs.modelLink(u), { status: 'sent', msg: '已接受' })) };
          return { ok: true, job: window.__job };
        }
        if (m && m.type === 'cft-batch-clear') { window.__job = null; return { ok: true }; }
        if (m && m.__cft && m.type === 'modelStatusQuery') {
          const p = (m.payload && m.payload.items) || [];
          window.__statusQueries.push(p);
          const items = p.map((it) => {
            const spec = window.__statusMap[String(it.versionId)] || window.__statusMap[String(it.modelId)]
              || { state: 'unknown', reason: '测试没有配置这个版本' };
            return Object.assign({ key: keyOf(it.modelId, it.versionId), modelId: String(it.modelId || ''),
              versionId: String(it.versionId || ''), checkedAt: Date.now() }, spec);
          });
          const byKey = {}; for (const e of items) byKey[e.key] = e;
          return { ok: true, items, byKey, cacheAt: Date.now(),
            library: { ready: true, scanning: false, count: 1 },
            updates: { checked_at: Math.floor(Date.now() / 1000), count: 1 }, offline: false };
        }
        if (m && m.__cft && m.type === 'checkModelUpdates') { window.__checkUpdates = m.payload; return { ok: true, started: true }; }
        if (m && m.__cft && m.type === 'modelUpdateState') {
          return { ok: true, state: { running: false, done: 1, total: 1, newer: 0, msg: '检查完成' } };
        }
        if (m && m.__cft && m.type === 'getArchiveConfig') return { channel: 'browser' };
        if (m && m.__cft && m.type === 'archiveBatchStatus') return { running: false, total: 0 };
        return { ok: true };
      },
    },
    tabs: {
      query: async (q) => (q && q.active) ? [window.__tabs[0]]
        : (q && q.currentWindow) ? window.__tabs.filter((t) => t.windowId === 1) : window.__tabs,
    },
    action: { setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {}, setTitle: async () => {} },
  };
  window.fetch = async (u) => {
    const url = String(u);
    if (url.indexOf('/api/health') >= 0) {
      return { ok: true, status: 200, json: async () => ({ ok: true, app: 'CivitaiFreeTool', version: '2.6.33', mode: 'window', window: true }) };
    }
    if (url.indexOf('/api/rpc') >= 0) {
      if (window.__rpcMethod === 'get_tasks') return { ok: true, status: 200, json: async () => ({ result: window.__rpcTasks }) };
      return { ok: true, status: 200, json: async () => ({ result: [] }) };
    }
    return { ok: false, status: 404, json: async () => null, text: async () => 'null' };
  };
};

(async () => {
  const pwPath = process.env.PLAYWRIGHT_PATH || path.join(root, '.tools', 'node_modules', 'playwright');
  process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
  let chromium = null;
  try { ({ chromium } = require(pwPath)); }
  catch (e) { console.log('SKIP 真浏览器部分：playwright 不可用（' + pwPath + '）：' + e.message); process.exit(0); }
  const { server, base, apiHits } = await serve();
  const browser = await chromium.launch({ headless: true });
  try {
    // ================= 1. 队列 HUD =================
    {
      const context = await browser.newContext();
      await context.addInitScript(hudInit);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto(base + '/hud');
      await sleep(200);
      assert.equal(await page.locator('#cft-queue-hud').count(), 0, '隐藏标签页初始化不应建 HUD DOM');
      assert.equal(await page.evaluate(() => window.__hudCalls.length), 0, '隐藏标签页不应轮询队列');
      await page.evaluate(() => { window.__hidden = false; document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForFunction(() => document.querySelector('#cft-queue-hud') && window.__hudCalls.length === 1);
      assert((await page.textContent('.cft-hud-title')).includes('CFT 下载中 2'), await page.textContent('.cft-hud-title'));
      assert((await page.textContent('.cft-hud-meta')).includes('1 MB/s'), await page.textContent('.cft-hud-meta'));
      assert.equal(await page.locator('.cft-hud-body').isHidden(), true, '默认折叠');
      await page.locator('.cft-hud-head').click();
      await page.waitForFunction(() => document.querySelectorAll('.cft-hud-task').length === 2);
      assert.equal(await page.locator('.cft-hud-body').isVisible(), true);
      const foot = await page.textContent('.cft-hud-foot');
      assert(foot.includes('排队 1') && foot.includes('下载 1') && foot.includes('最近完成 2'), foot);
      assert.equal(await page.evaluate(() => window.__stored.cftQueueHudCollapsedV1), false, '展开应写入折叠偏好');
      await page.locator('.cft-hud-open').click();
      await page.waitForFunction(() => window.__openCalls.length === 1);
      const beforeRefresh = await page.evaluate(() => window.__hudCalls.length);
      await page.locator('.cft-hud-refresh').click();
      await page.waitForFunction((n) => window.__hudCalls.length > n, beforeRefresh);
      assert.equal(await page.evaluate((n) => window.__hudCalls[n].force, beforeRefresh), true, '刷新按钮应强制绕过短缓存');
      await page.evaluate(() => { window.__hudMode = 'offline'; });
      await page.locator('.cft-hud-refresh').click();
      await page.waitForFunction(() => document.querySelector('.cft-hud-title').textContent.includes('CFT 离线'));
      assert((await page.textContent('.cft-hud-list')).includes('未连接 CFT'), await page.textContent('.cft-hud-list'));
      await page.evaluate(() => { window.__hudMode = 'active'; });
      await page.locator('.cft-hud-refresh').click();
      await page.waitForFunction(() => document.querySelector('.cft-hud-title').textContent.includes('CFT 下载中'));
      // 隐藏标签页：停止轮询，切回前台立即补一次
      const beforeHide = await page.evaluate(() => window.__hudCalls.length);
      await page.evaluate(() => { window.__hidden = true; document.dispatchEvent(new Event('visibilitychange')); });
      await sleep(4300);
      assert.equal(await page.evaluate(() => window.__hudCalls.length), beforeHide, '隐藏后必须停止 HUD 轮询');
      await page.evaluate(() => { window.__hidden = false; document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForFunction((n) => window.__hudCalls.length > n, beforeHide);
      assert.equal(await page.locator('.cft-hud-body').isVisible(), true, '切回前台保持展开状态');
      assert.equal(errors.length, 0, 'HUD 脚本错误：' + errors.join('\n'));
      await context.close();
      ok('常驻队列 HUD：隐藏页零轮询/零 DOM，可见后展示活动任务与速度，可展开/刷新/打开 CFT/离线恢复，隐藏停表');
    }

    // ================= 2. 详情页版本矩阵（API 正常路径） =================
    {
      const context = await browser.newContext();
      await context.addInitScript(matrixInit);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto(base + '/models/777/demo?modelVersionId=7001');
      await page.waitForFunction(() => document.querySelectorAll('#cft-version-matrix .cft-vm-row').length === 3);
      assert((await page.textContent('.cft-vm-toggle')).includes('3 个版本'), await page.textContent('.cft-vm-toggle'));
      const summary = await page.textContent('.cft-vm-summary');
      assert(summary.includes('已下载 1') && summary.includes('有更新 1') && summary.includes('未下载 1'), summary);
      const rows = await page.evaluate(() => Array.from(document.querySelectorAll('#cft-version-matrix .cft-vm-row')).map((r) => ({
        id: r.dataset.versionId, cls: r.className, text: r.textContent,
        badge: r.querySelector('.cft-vm-badge')?.textContent || '',
        acts: Array.from(r.querySelectorAll('.cft-vm-act')).map((b) => b.textContent),
        meta: r.querySelector('.cft-vm-row-meta')?.textContent || '',
      })));
      assert.deepEqual(rows.map((r) => r.id), ['7001', '7002', '7003']);
      assert(rows[0].cls.includes('current') && rows[0].text.includes('（当前）'), '当前版本要高亮');
      assert(rows[0].badge.includes('已下载'), rows[0].badge);
      assert(rows[0].badge.includes('待测'), '今日下载且未标记已测应显示待测：' + rows[0].badge);
      assert(rows[0].acts.includes('目录'), '已下载且有本地路径要提供目录按钮');
      assert(rows[1].badge.includes('有更新') && rows[1].acts.includes('下载新版'), JSON.stringify(rows[1]));
      assert(rows[2].badge.includes('未下载') && rows[2].acts.includes('下载'), JSON.stringify(rows[2]));
      assert(rows[0].meta.includes('SDXL 1.0') && rows[0].meta.includes('2.0 MB'), rows[0].meta);
      assert(rows[1].meta.includes('3.00 GB'), rows[1].meta);
      const matrixCalls = await page.evaluate(() => window.__vmStatusCalls.filter((c) => c.items && c.items.length === 3));
      assert.equal(matrixCalls.length, 1, '版本矩阵首屏应对 3 个版本各查一次（单批）');
      assert.equal(matrixCalls[0].badge, false, '矩阵查询不能写工具栏徽章');
      assert.deepEqual(matrixCalls[0].items.map((i) => i.versionId), ['7001', '7002', '7003']);
      assert.equal(matrixCalls[0].refresh, 'auto');
      // 操作：目录 / 下载新版 / 下载
      await page.locator('.cft-vm-row[data-version-id="7001"] .cft-vm-act', { hasText: '目录' }).click();
      await page.waitForFunction(() => window.__reveal.length === 1);
      assert.equal(await page.evaluate(() => window.__reveal[0]), 'D:\\models\\v1.safetensors');
      await page.locator('.cft-vm-row[data-version-id="7002"] .cft-vm-act', { hasText: '下载新版' }).click();
      await page.waitForFunction(() => window.__sent.length === 1);
      await page.waitForFunction(() => (document.querySelector('#cft-version-matrix .cft-vm-msg')?.textContent || '').includes('已提交'));
      assert.deepEqual(await page.evaluate(() => window.__sent[0]), ['https://civitai.red/models/777?modelVersionId=7004']);
      assert((await page.textContent('#cft-version-matrix .cft-vm-msg')).includes('已提交'), '提交反馈要可见');
      await page.locator('.cft-vm-row[data-version-id="7003"] .cft-vm-act', { hasText: '下载' }).click();
      await page.waitForFunction(() => window.__sent.length === 2);
      assert.deepEqual(await page.evaluate(() => window.__sent[1]), [base + '/models/777?modelVersionId=7003']);
      // storage 同步：版本 7003 下载完成 → 行徽章/汇总即时变化，不再打后台
      const callsBefore = await page.evaluate(() => window.__vmStatusCalls.length);
      await page.evaluate(() => {
        window.__storageListener({ cftModelStatusV1: { newValue: { entries: {
          'version:7003': { key: 'version:7003', modelId: '777', versionId: '7003', state: 'downloaded',
            checkedAt: Date.now(), local: { version_id: 7003, exists: true } },
        } } } }, 'local');
      });
      await page.waitForFunction(() => document.querySelector('.cft-vm-row[data-version-id="7003"] .cft-vm-badge').textContent.includes('已下载'));
      assert.equal(await page.locator('.cft-vm-row[data-version-id="7003"] .cft-vm-act').count(), 0,
        '已下载且无本地路径时不再显示下载按钮');
      assert.equal(await page.evaluate(() => window.__vmStatusCalls.length), callsBefore, 'storage 变更只重绘不再查询');
      const sum2 = await page.textContent('.cft-vm-summary');
      assert(sum2.includes('已下载 2') && !sum2.includes('未下载 1'), '汇总应同步更新：' + sum2);
      // 重查：重新拉 API 并强制刷新状态
      const hitsBefore = apiHits[777];
      await page.locator('.cft-vm-refresh').click();
      await page.waitForFunction((n) => window.__vmStatusCalls.filter((c) => c.items && c.items.length === 3).length > n, 1);
      const reloadCalls = await page.evaluate(() => window.__vmStatusCalls.filter((c) => c.items && c.items.length === 3));
      assert.equal(apiHits[777], hitsBefore + 1, '重查应重新请求版本 API');
      assert.equal(reloadCalls[reloadCalls.length - 1].refresh, true, '重查应强制刷新版本状态');
      assert.equal(errors.length, 0, '版本矩阵脚本错误：' + errors.join('\n'));
      await context.close();
      ok('详情页版本矩阵：列出全部版本、当前高亮、已下载/待测/有更新/未下载徽章、目录/下载新版/下载、storage 同步、重查强制刷新');
    }

    // ================= 3. 版本矩阵 API 失败回退页面链接 =================
    {
      const context = await browser.newContext();
      await context.addInitScript(matrixInit);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto(base + '/models/778/fallback?modelVersionId=8001');
      await page.waitForFunction(() => document.querySelectorAll('#cft-version-matrix .cft-vm-row').length === 2);
      const note = await page.textContent('.cft-vm-note');
      assert(note.includes('版本 API 读取失败') && note.includes('页面链接'), note);
      const ids = await page.evaluate(() => Array.from(document.querySelectorAll('#cft-version-matrix .cft-vm-row')).map((r) => r.dataset.versionId));
      assert.deepEqual(ids.sort(), ['8001', '8002']);
      await page.waitForFunction(() => {
        const b = document.querySelector('.cft-vm-row[data-version-id="8001"] .cft-vm-badge');
        const b2 = document.querySelector('.cft-vm-row[data-version-id="8002"] .cft-vm-badge');
        return b && b2 && b.textContent.includes('已下载') && b2.textContent.includes('未下载');
      });
      const q = await page.evaluate(() => window.__vmStatusCalls.filter((c) => c.badge === false));
      assert(q.length === 1 && q[0].items.length === 2, '回退路径也要查询两个版本的状态：' + JSON.stringify(q));
      assert.equal(errors.length, 0, '回退路径脚本错误：' + errors.join('\n'));
      await context.close();
      ok('详情页版本矩阵回退：API 404 时按当前版本 + 页面链接列版本，仍能查询状态与下载');
    }

    // ================= 4. 弹层自动收尾开关 =================
    {
      const context = await browser.newContext();
      await context.addInitScript(popupInit);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto(base + '/popup.html');
      await page.locator('#modeTasks').click();
      await page.locator('#finalizeAuto').waitFor({ state: 'visible' });
      await page.waitForFunction(() => document.querySelector('#finalizeAuto')
        && document.querySelector('#finalizeStatus').textContent.includes('最近收尾'));
      assert.equal(await page.locator('#finalizeAuto').isChecked(), false, '默认关闭');
      assert((await page.textContent('#finalizeStatus')).includes('已关闭'), await page.textContent('#finalizeStatus'));
      assert((await page.textContent('#finalizeStatus')).includes('关闭 2 个模型页'), '应展示最近收尾结果');
      assert.equal(await page.evaluate(() => window.__finalizeCalls.length), 0, '默认关闭时打开弹层不得同步桌面策略');
      // 开启但媒体同步失败：显示失败原因，勾选仍保存成功
      await page.evaluate(() => { window.__mediaOk = false; });
      await page.locator('#finalizeAuto').check();
      await page.waitForFunction(() => window.__finalizeCalls.length === 1);
      await page.waitForFunction(() => document.querySelector('#finalizeStatus').textContent.includes('媒体页同步失败'));
      assert.equal(await page.locator('#finalizeAuto').isChecked(), true);
      assert((await page.textContent('#finalizeStatus')).includes('CFT 未连接'), await page.textContent('#finalizeStatus'));
      // 保存失败：勾选回滚并报错
      await page.evaluate(() => { window.__saveFail = true; window.__mediaOk = true; });
      await page.locator('#finalizeAuto').click();
      await page.waitForFunction(() => document.querySelector('#finalizeStatus').textContent.includes('保存失败'));
      assert.equal(await page.locator('#finalizeAuto').isChecked(), true, '保存失败要回滚勾选状态');
      // 保存恢复：关闭成功
      await page.evaluate(() => { window.__saveFail = false; });
      await page.locator('#finalizeAuto').uncheck();
      await page.waitForFunction(() => document.querySelector('#finalizeStatus').textContent.includes('已关闭'));
      assert.equal(await page.locator('#finalizeAuto').isChecked(), false);
      // 再次开启成功：同步媒体策略
      await page.locator('#finalizeAuto').check();
      await page.waitForFunction(() => document.querySelector('#finalizeStatus').textContent.includes('媒体页：已开启'));
      assert((await page.textContent('#finalizeStatus')).includes('已开启'), await page.textContent('#finalizeStatus'));
      assert.equal(errors.length, 0, '弹层脚本错误：' + errors.join('\n'));
      await context.close();
      ok('弹层自动收尾开关：默认关闭零同步、开启/媒体同步失败提示/保存失败回滚/关闭恢复/最近收尾记录都可见');
    }

    // ================= 5. 列表页离线提示与恢复 =================
    {
      const context = await browser.newContext();
      await context.addInitScript(listOfflineInit);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.goto(base + '/models');
      await page.waitForFunction(() => window.__queries.length >= 1);
      await page.waitForFunction(() => {
        const a = document.querySelector('#c101 .cft-list-status');
        return a && a.textContent.includes('已下载') && a.className.includes('offline');
      });
      const b1 = await page.evaluate(() => document.querySelector('#c101 .cft-list-status').className);
      assert(b1.includes('offline'), '缓存条目离线时应带 offline/dashed 样式：' + b1);
      assert.equal(await page.locator('#c202 .cft-list-status').count(), 0, '未缓存且离线时不能冒充未下载');
      const off = page.locator('[data-cft-offline]');
      await off.waitFor({ state: 'visible' });
      assert((await off.textContent()).includes('CFT 未连接'), await off.textContent());
      // 桌面端恢复 → 点离线提示立即重查 → 徽章实心、未下载补齐、提示隐藏
      await page.evaluate(() => { window.__online = true; });
      const qBefore = await page.evaluate(() => window.__queries.length);
      await off.click();
      await page.waitForFunction((n) => window.__queries.length > n, qBefore);
      await page.waitForFunction(() => document.querySelector('#c202 .cft-list-status')?.textContent.includes('未下载'));
      const b1b = await page.evaluate(() => document.querySelector('#c101 .cft-list-status').className);
      assert(!b1b.includes('offline'), '在线结果应去掉离线虚线样式：' + b1b);
      await page.waitForFunction(() => document.querySelector('[data-cft-offline]').hidden === true);
      assert.equal(errors.length, 0, '列表离线脚本错误：' + errors.join('\n'));
      await context.close();
      ok('列表页离线：缓存徽章标离线、未缓存不贴假徽章、显示离线提示，恢复后点提示重查补齐并清除离线样式');
    }
  } finally {
    await browser.close();
    await new Promise((r) => server.close(r));
  }
  console.log('PASSED ' + passed);
})().catch((e) => { console.error(e); process.exitCode = 1; });