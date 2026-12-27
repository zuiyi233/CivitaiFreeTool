/* 扩展「收集模式」：开始收集 → 浏览 → 完成收集并提交；收集期间索引带 collecting 标记。
 * 跑法：node tests/test_extension_collect.cjs
 */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
let passed = 0;
const ok = (s) => { passed++; console.log('OK ' + s); };
const IMPORT_RE = /^import\s+['"]([^'"]+)['"]\s*;?\s*$/gm;
function loadScript(file, ctx, seen) {
  const abs = path.resolve(file); if (seen.has(abs)) return; seen.add(abs);
  const src = fs.readFileSync(abs, 'utf8');
  for (const m of src.matchAll(IMPORT_RE)) loadScript(path.resolve(path.dirname(abs), m[1]), ctx, seen);
  vm.runInContext('(function(){\n' + src.replace(IMPORT_RE, '') + '\n})();', ctx, { filename: path.relative(root, abs) });
}
const loadIn = (ctx, rel) => loadScript(path.join(root, rel), ctx, new Set());
const common = fs.readFileSync(path.join(root, 'chrome-extension/tabs-common.js'), 'utf8');
const MANIFEST = JSON.parse(fs.readFileSync(path.join(root, 'chrome-extension/manifest.json'), 'utf8'));
const COLLECT_KEY = 'cftCollectSession';

function worker(options = {}) {
  const stored = {};
  if (options.stored) Object.assign(stored, options.stored);
  const requests = [], senders = {};
  let tabs = (options.tabs || []).map((t) => Object.assign({}, t));
  let fetchFails = options.fetchFails === true;
  const mkNs = (name, over = {}) => {
    const t = Object.assign({}, over);
    return new Proxy(t, {
      get(o, k) {
        const key = String(k);
        if (key in o) return o[key];
        if (/^on[A-Z]/.test(key)) {
          o[key] = { addListener: (f) => { (senders[name + '.' + key] = senders[name + '.' + key] || []).push(f); return true; }, removeListener: () => {} };
          return o[key];
        }
        o[key] = () => Promise.resolve(undefined); return o[key];
      },
      set(o, k, v) { o[k] = v; return true; },
    });
  };
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const ext = {
    runtime: mkNs('runtime', {
      id: 'test-id', sendMessage: async () => undefined,
      getManifest: () => Object.assign({}, MANIFEST),
      reload: () => {}, getContexts: async () => [], getURL: (p) => 'chrome-extension://test-id/' + p, lastError: undefined,
    }),
    storage: {
      local: {
        get: async () => clone(stored),
        set: async (v) => Object.assign(stored, clone(v)),
        remove: async (k) => { delete stored[k]; },
      },
    },
    action: mkNs('action'),
    tabs: mkNs('tabs', { query: async () => tabs.map((t) => Object.assign({}, t)) }),
    offscreen: mkNs('offscreen'), downloads: mkNs('downloads'), contextMenus: mkNs('contextMenus'),
    windows: mkNs('windows'), sidePanel: mkNs('sidePanel'), alarms: mkNs('alarms'), notifications: mkNs('notifications'),
  };
  const ctx = vm.createContext({
    chrome: ext, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    setInterval, clearInterval, queueMicrotask, console, TextEncoder, TextDecoder,
    structuredClone: (v) => clone(v), crypto: { randomUUID: () => '00000000-0000-4000-8000-000000000000' },
    fetch: async (url, o) => {
      const body = o && o.body ? JSON.parse(o.body) : {};
      requests.push({ url: String(url), body });
      if (fetchFails) throw new Error('offline');
      const payload = Object.assign({ ok: true }, String(url).includes('/api/ext/tabs/collect')
        ? (options.collectResult || { ok: true, added: 2, skipped: 1, failed: 0, msg: '已加入队列 2 项，跳过 1 项' }) : {});
      return { ok: true, status: 200, json: async () => payload };
    },
  });
  vm.runInContext(common, ctx);
  loadIn(ctx, 'chrome-extension/background.js');
  const message = (type, payload, sender = { id: 'test-id' }) => new Promise((resolve, reject) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; clearTimeout(timer); resolve(v); } };
    const timer = setTimeout(() => { if (!done) { done = true; reject(new Error('消息无答复: ' + type)); } }, 3000);
    for (const f of (senders['runtime.onMessage'] || [])) {
      const ret = f({ __cft: true, to: 'bg', type, payload: payload || {} }, sender, finish);
      if (ret !== false && ret !== undefined) break;
    }
  });
  return {
    ctx, requests, stored, message, senders,
    setTabs: (next) => { tabs = next.map((t) => Object.assign({}, t)); },
    setOffline: (v) => { fetchFails = v === true; },
  };
}
const wait = async (f) => { for (let i = 0; i < 200; i++) { if (await f()) return; await new Promise((r) => setTimeout(r, 10)); } throw Error('timeout'); };

(async () => {
  const modelA = { id: 1, windowId: 1, title: 'Alpha | Civitai', url: 'https://civitai.red/models/101/alpha?modelVersionId=1001&token=SECRET' };
  const modelB = { id: 2, windowId: 1, title: 'Beta | Civitai', url: 'https://www.civitai.com/models/202/beta' };
  const other = { id: 3, windowId: 1, title: 'Example', url: 'https://example.invalid/private' };
  const w = worker({ tabs: [modelA, other] });

  assert.equal((await w.message('collectStart', {}, { id: 'other' })).ok, false);
  assert.equal(w.stored[COLLECT_KEY], undefined);
  ok('拒绝其它来源的收集指令');

  const started = await w.message('collectStart', {});
  assert.equal(started.ok, true);
  assert.equal(started.active, true);
  assert.equal(started.count, 1);
  assert.equal(started.items[0].modelId, '101');
  assert.equal(started.items[0].title, 'Alpha');
  assert(!JSON.stringify(started).includes('SECRET'), '收集会话不得带 token');
  assert.equal(w.stored[COLLECT_KEY].active, true);
  ok('开始收集：快照当前已打开的模型标签页（排除站外页与 token）');

  // 收集期间新开标签页：索引上报带 collecting:true，会话自动纳入新模型
  w.setTabs([modelA, modelB, other]);
  const statusBefore = await w.message('collectStatus', {});
  assert.equal(statusBefore.count, 1);
  // 通过 onUpdated 事件触发去抖上报
  for (const f of (w.senders['tabs.onUpdated'] || [])) f(2, { url: modelB.url }, modelB);
  await wait(() => w.requests.some((r) => r.url.includes('/api/ext/tabs') && r.body && r.body.collecting === true));
  const idxReq = [...w.requests].reverse().find((r) => r.url.includes('/api/ext/tabs') && r.body && r.body.collecting === true);
  assert.equal(idxReq.body.tabs.length, 2);
  assert.equal(w.stored[COLLECT_KEY].items['202'].modelId, '202');
  ok('收集期间索引带 collecting:true，新开的模型标签页进入收集会话');

  const status = await w.message('collectStatus', {});
  assert.equal(status.active, true);
  assert.equal(status.count, 2);
  ok('收集状态返回已收集数量与列表');

  // 离线提交失败：会话保留，不丢已收集内容
  w.setOffline(true);
  const failed = await w.message('collectFinish', {});
  assert.equal(failed.ok, false);
  assert.equal(w.stored[COLLECT_KEY].active, true);
  assert.equal(w.stored[COLLECT_KEY].items['202'].modelId, '202');
  ok('桌面端离线时提交失败且保留收集会话');

  w.setOffline(false);
  const finished = await w.message('collectFinish', {});
  assert.equal(finished.ok, true);
  assert.equal(finished.accepted, true);
  assert.equal(finished.count, 2);
  assert.equal(finished.added, 2);
  assert.equal(finished.skipped, 1);
  assert.equal(w.stored[COLLECT_KEY], undefined);
  const collectReq = [...w.requests].reverse().find((r) => r.url.includes('/api/ext/tabs/collect'));
  assert(collectReq, '必须 POST /api/ext/tabs/collect');
  assert.equal(collectReq.body.urls.length, 2);
  assert(collectReq.body.urls.some((u) => u.includes('/models/101/')));
  assert(collectReq.body.urls.some((u) => u.includes('/models/202/')));
  assert.equal(collectReq.body.titles[collectReq.body.urls[0]], 'Alpha');
  assert(!JSON.stringify(collectReq.body).includes('SECRET'), '提交载荷不得带 token');
  ok('完成收集：整体提交到 /api/ext/tabs/collect 并清空会话');

  // 收集结束后索引不再带 collecting
  await wait(() => w.requests.some((r) => r.url.includes('/api/ext/tabs') && r.body && r.body.collecting === undefined && r.body.tabs && r.body.tabs.length === 2));
  ok('收集结束后索引恢复普通上报（不带 collecting）');

  // 取消收集：清空会话、不提交
  const w2 = worker({ tabs: [modelA] });
  await w2.message('collectStart', {});
  const cancelled = await w2.message('collectCancel', {});
  assert.equal(cancelled.ok, true);
  assert.equal(cancelled.active, false);
  assert.equal(w2.stored[COLLECT_KEY], undefined);
  assert(!w2.requests.some((r) => r.url.includes('/api/ext/tabs/collect')));
  ok('取消收集：清空会话且不提交');

  // 没有进行中的收集时完成 → 明确失败
  const none = await w2.message('collectFinish', {});
  assert.equal(none.ok, false);
  ok('没有进行中的收集时完成会明确失败');

  console.log(`\n${passed} passed`);
})().catch((e) => { console.error(e); process.exit(1); });
