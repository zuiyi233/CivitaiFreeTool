/* 扩展状态上收：桌面权威 + 本机缓存的同步语义。
   跑法：node tests/test_ext_state_sync.cjs
   全离线：fetch 由本文件路由，绝不发真实请求；不碰任何用户数据。
   判据来自 docs/ext-state-contract.md §4：先推后读、404 退回今天的行为、限流、空历史才回填。 */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
let passed = 0; const ok = (s) => { passed++; console.log('OK ' + s); };
const clone = (v) => JSON.parse(JSON.stringify(v));
const DEFAULTS = {
  coverSaveMode: 'video', downloadImages: true, downloadVideos: true,
  sendModelToSoftware: true, maxPics: 100, badgeEnabled: true,
  globalConcurrency: 4, fallbackDirPrefix: 'CivitaiArchive', autoConfirmDuplicate: false,
  interceptDownloads: false,
};

const IMPORT_RE = /^import\s+['"]([^'"]+)['"]\s*;?\s*$/gm;
function loadScript(file, ctx, seen) {
  const abs = path.resolve(file); if (seen.has(abs)) return; seen.add(abs);
  const src = fs.readFileSync(abs, 'utf8');
  for (const m of src.matchAll(IMPORT_RE)) loadScript(path.resolve(path.dirname(abs), m[1]), ctx, seen);
  vm.runInContext('(function(){\n' + src.replace(IMPORT_RE, '') + '\n})();', ctx, { filename: path.relative(root, abs) });
}
const loadIn = (ctx, rel) => loadScript(path.join(root, rel), ctx, new Set());

// 一份「什么都不缺」的 chrome.storage：get 恒返回全量，与既有测试基座同一套路
function fakeStorage(stored) {
  return {
    local: {
      get: async () => clone(stored),
      set: async (v) => { Object.assign(stored, clone(v)); return true; },
      remove: async (k) => { (Array.isArray(k) ? k : [k]).forEach((key) => { delete stored[key]; }); return true; },
    },
  };
}

/* ============ 1. lib/config.js 与 lib/history.js 的纯逻辑 ============ */
(async () => {
  const g = vm.createContext({ console, chrome: {} });
  const stored = {};
  g.chrome = { storage: fakeStorage(stored) };
  loadIn(g, 'chrome-extension/lib/config.js');
  const cfg = g.CFT.config;

  const applied = await cfg.desktopApply({ maxPics: 12, coverSaveMode: 'image', cookie: 'x', nested: { a: 1 } });
  assert.equal(applied.maxPics, 12);
  assert.equal(applied.coverSaveMode, 'image');
  assert.equal(applied.downloadVideos, true, '缺的键要按默认补齐，页面读到的永远是完整形状');
  assert.equal('cookie' in applied, false);
  assert.equal(stored.cft_config_v1.maxPics, 12);
  assert.deepEqual(stored.cftConfigSyncedV1, stored.cft_config_v1, '快照必须与缓存一致，否则下次会误报本机改动');
  ok('desktopApply：写缓存 + 记快照，未知键就地丢掉');

  // 跨 vm realm 的对象原型不同，deepStrictEqual 会误判 → 一律先 clone 回宿主 realm 再比
  assert.deepEqual(clone(await cfg.localEdits()), {}, '无快照＝第一次还没和桌面比过，不该往外推');
  assert.deepEqual(clone(await cfg.localEdits()), {}, '本机与快照一致＝没有改动');
  stored.cft_config_v1.autoConfirmDuplicate = true;   // 模拟 AI 调试/手工直接动 storage（今天唯一的写入口）
  let edits = clone(await cfg.localEdits());
  assert.deepEqual(edits, { autoConfirmDuplicate: true }, '只报被改过的那一个键');
  await cfg.desktopApply({ maxPics: 12, coverSaveMode: 'image', autoConfirmDuplicate: true });
  assert.deepEqual(clone(await cfg.localEdits()), {}, '同步之后差集必须归零');
  ok('localEdits：认出本机被外部改过的键，同步后差集归零');

  // 归档历史回填：用 Map 顶掉 IndexedDB 那一层
  const rows = new Map();
  g.CFT.idb = {
    idbGetAll: async () => [...rows.values()],
    idbGet: async (k) => rows.get(k),
    idbSet: async (k, v) => { rows.set(k, v); return true; },
    idbDelete: async (k) => { rows.delete(k); return true; },
    idbClear: async () => { rows.clear(); return true; },
  };
  loadIn(g, 'chrome-extension/lib/history.js');
  const hist = g.CFT.history;
  const rec = (id, ver) => ({ modelId: String(id), modelVersionId: String(ver), modelName: 'M' + ver,
    archiveTime: '2026-01-0' + ver + 'T00:00:00.000Z' });
  assert.equal(await hist.restoreFrom([]), 0, '桌面没记录时不该动本地');
  assert.equal(await hist.restoreFrom('不是数组'), 0);
  assert.equal(await hist.restoreFrom([rec(1, 1), rec(2, 2)]), 2, '本地为空时整批回填');
  assert.equal((await hist.all()).length, 2);
  assert.equal(await hist.restoreFrom([rec(3, 3)]), 0, '本地非空就不能再用桌面副本覆盖');
  assert.equal((await hist.all()).length, 2, '回填不能把已有记录挤掉');
  assert.equal(await hist.restoreFrom([rec(1, 1)]), 0);
  ok('restoreFrom：只在本地为空时回填，非空一律不动');

  /* ============ 2. background 的同步编排 ============ */
  const worker = (opts) => {
    const o = opts || {};
    const stored2 = o.stored || {};
    if (stored2.cftBootWakeAtV1 === undefined) stored2.cftBootWakeAtV1 = Date.now();
    const senders = {};
    const fetchCalls = [];
    const server = { config: clone(o.serverConfig || DEFAULTS), history: o.history || [],
                     configStatus: o.configStatus || 200, historyStatus: o.historyStatus || 200,
                     appendStatus: o.appendStatus || 200 };
    const mkNs = (name, over = {}) => new Proxy(Object.assign({}, over), {
      get(t, k) {
        const key = String(k);
        if (key in t) return t[key];
        if (/^on[A-Z]/.test(key)) {
          t[key] = { addListener: (f) => { (senders[name + '.' + key] = senders[name + '.' + key] || []).push(f); return true; }, removeListener: () => {} };
          return t[key];
        }
        t[key] = () => Promise.resolve(undefined); return t[key];
      },
      set(t, k, v) { t[k] = v; return true; },
    });
    const ext = {
      runtime: mkNs('runtime', { id: 'test-id', getURL: (p) => 'chrome-extension://test-id/' + p,
        getContexts: async () => [], sendMessage: async () => undefined }),
      storage: fakeStorage(stored2),
      action: mkNs('action'), tabs: mkNs('tabs', { query: async () => [], sendMessage: async () => { throw new Error('no receiver'); } }),
      offscreen: mkNs('offscreen'), downloads: mkNs('downloads'), contextMenus: mkNs('contextMenus'),
      windows: mkNs('windows'), sidePanel: mkNs('sidePanel'), notifications: mkNs('notifications'),
      alarms: mkNs('alarms', { getAll: async () => [{ name: 'cftTabIndex' }, { name: 'cft-status-heartbeat' }] }),
    };
    const ctx = vm.createContext({
      chrome: ext, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
      setInterval, clearInterval, queueMicrotask, console, TextEncoder, TextDecoder,
      structuredClone: clone, crypto: { randomUUID: () => '00000000-0000-4000-8000-000000000000' },
      fetch: async (url, init) => {
        const u = String(url);
        let body = null;
        try { body = init && init.body ? JSON.parse(init.body) : null; } catch (_) {}
        fetchCalls.push({ url: u, method: (init && init.method) || 'GET', body });
        if (o.offline) throw new Error('Failed to fetch');
        if (u.includes('/api/ext/config')) {
          if (server.configStatus === 404) return { ok: false, status: 404, json: async () => ({ ok: false, msg: 'Not Found' }) };
          if ((init && init.method) === 'POST') {
            Object.assign(server.config, (body && body.patch) || {});
            return { ok: true, status: 200, json: async () => ({ ok: true, config: clone(server.config), warnings: ['服务端示例告警'] }) };
          }
          return { ok: true, status: 200, json: async () => ({ ok: true, source: 'desktop', config: clone(server.config) }) };
        }
        if (u.includes('/api/ext/history/append')) {
          if (server.appendStatus === 404) return { ok: false, status: 404, json: async () => ({ ok: false, msg: 'Not Found' }) };
          return { ok: true, status: 200, json: async () => ({ ok: true, total: server.history.length + 1, changed: 1 }) };
        }
        if (u.includes('/api/ext/history')) {
          if (server.historyStatus === 404) return { ok: false, status: 404, json: async () => ({ ok: false, msg: 'Not Found' }) };
          return { ok: true, status: 200, json: async () => ({ ok: true, total: server.history.length, records: clone(server.history) }) };
        }
        if (u.includes('/api/archive')) return { ok: true, status: 200, json: async () => ({ ok: true }) };
        if (u.includes('/api/model/status')) return { ok: true, status: 200, json: async () => ({ ok: true, items: [] }) };
        return { ok: false, status: 404, json: async () => ({ ok: false }) };
      },
    });
    loadIn(ctx, 'chrome-extension/background.js');
    const message = (type, payload = {}) => new Promise((resolve) => {
      let done = false;
      const finish = (v) => { if (!done) { done = true; resolve(v); } };
      for (const f of (senders['runtime.onMessage'] || [])) {
        const ret = f({ __cft: true, to: 'bg', type, payload }, { id: 'test-id' }, finish);
        if (ret !== false && ret !== undefined) break;
      }
    });
    return { ctx, server, stored: stored2, fetchCalls, message,
      paths: () => fetchCalls
        .filter((c) => c.url.includes('/api/ext/config') || c.url.includes('/api/ext/history'))
        .map((c) => c.method + ' ' + c.url.replace('http://127.0.0.1:47531', '')) };
  };

  // 预置限流时间戳：模块加载时那次自动同步会被跳过，各场景只测显式调用
  const armed = { cftExtStateSyncAtV1: Date.now() };

  const w1 = worker({ stored: clone(armed), serverConfig: Object.assign({}, DEFAULTS, { maxPics: 42 }) });
  let r = await w1.message('syncExtState', { force: true });
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.equal(r.applied, true);
  assert.equal(w1.stored.cft_config_v1.maxPics, 42);
  assert.deepEqual(w1.stored.cftConfigSyncedV1, w1.stored.cft_config_v1);
  assert.equal(w1.paths()[0], 'GET /api/ext/config', '本机没改动时不该先发 POST');
  ok('强制同步：桌面值落进缓存并记快照');

  // 本机改过 → 必须先推后读，否则离线编辑会被在线拉取静默覆盖
  const stored2 = clone(armed);
  stored2.cft_config_v1 = Object.assign({}, DEFAULTS, { autoConfirmDuplicate: true });
  stored2.cftConfigSyncedV1 = clone(DEFAULTS);
  const w2 = worker({ stored: stored2, serverConfig: clone(DEFAULTS) });
  r = await w2.message('syncExtState', { force: true });
  assert.deepEqual(w2.paths().slice(0, 2), ['POST /api/ext/config', 'GET /api/ext/config'], JSON.stringify(w2.paths()));
  assert.deepEqual(w2.fetchCalls[0].body, { patch: { autoConfirmDuplicate: true } });
  assert.equal(r.pushed, 1);
  assert.equal(w2.server.config.autoConfirmDuplicate, true, '本机改动要落到桌面权威值里');
  assert.equal(w2.stored.cft_config_v1.autoConfirmDuplicate, true, '推上去之后回读要保住它');
  assert.deepEqual(clone(await w2.ctx.CFT.config.localEdits()), {}, '推完差集归零，下次不会重复推');
  ok('先推后读：离线编辑不被在线拉取覆盖，且只推一次');

  // 老桌面端 404：本地值一字不改，并写下限流标记（不能每 30 秒再探一次）
  const stored3 = { cftExtStateSyncAtV1: Date.now(), cft_config_v1: Object.assign({}, DEFAULTS, { maxPics: 77 }) };
  const w3 = worker({ stored: stored3, configStatus: 404 });
  r = await w3.message('syncExtState', { force: true });
  assert.equal(r.reason, 'too-old', JSON.stringify(r));
  assert.equal(w3.stored.cft_config_v1.maxPics, 77, '老桌面端不能把本机值改成默认值');
  assert.equal(w3.stored.cftConfigSyncedV1, undefined, '没同步成功就不该记快照');
  assert.equal(w3.paths().some((p) => p.includes('/api/ext/history')), false);
  const before3 = w3.paths().length;
  r = await w3.message('syncExtState', {});
  assert.equal(r.skipped, true, '404 之后要退避，不能每次探活都打桥');
  assert.equal(w3.paths().length, before3);
  ok('老桌面端：整体退回上收前的行为，并退避重试');

  // 限流：非强制调用在窗口内零请求（MV3 的 SW 每隔几十秒就可能重起一次）
  const w4 = worker({ stored: clone(armed) });
  const before4 = w4.paths().length;
  r = await w4.message('syncExtState', {});
  assert.equal(r.skipped, true);
  assert.equal(w4.paths().length, before4, '新鲜时间戳内不该打桥');
  ok('限流跨 SW 重启生效：同步时间戳存在 storage 而不是内存');

  // 桥不通：保持本机缓存，不报错、不改值
  const w5 = worker({ stored: clone(armed), offline: true });
  r = await w5.message('syncExtState', { force: true });
  assert.equal(r.ok, false);
  assert.equal(r.reason, 'offline');
  assert.equal(w5.stored.cftConfigSyncedV1, undefined);
  ok('桥不通：按本机缓存继续，行为与上收前一致');

  // 历史回填只在本地为空时做
  const w6 = worker({ stored: clone(armed), history: [
    { modelId: '9', modelVersionId: '9', archiveTime: '2026-01-01T00:00:00.000Z' }] });
  r = await w6.message('syncExtState', { force: true });
  // 这个环境里的 IndexedDB 层是静默 no-op，restored 计的是「桌面给了几条被交回给回填路径」；
  // 「真的写进 IDB、非空不覆盖」由上面纯逻辑段钉死。
  assert.equal(r.restored, 1, JSON.stringify(r));
  const histCall = w6.paths().find((p) => p.startsWith('GET /api/ext/history'));
  assert.equal(histCall, 'GET /api/ext/history?limit=2000');
  const w7 = worker({ stored: clone(armed), history: [{ modelId: '1', modelVersionId: '1' }] });
  w7.ctx.CFT.history.all = async () => [{ modelId: '1', modelVersionId: '1' }];
  await w7.message('syncExtState', { force: true });
  assert.equal(w7.paths().some((p) => p.startsWith('GET /api/ext/history')), false, '本地已有历史就不该每次同步都拖 2000 条');
  ok('回填判据：IndexedDB 为空才拉历史，且一次拉满 2000 条上限');

  // 归档记录上收：成功 / 老桌面端 unsupported / 离线
  const w8 = worker({ stored: clone(armed) });
  r = await w8.message('appendExtHistory', { modelId: '5', modelVersionId: '6', archiveTime: '2026-01-01T00:00:00.000Z' });
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.deepEqual(w8.fetchCalls[w8.fetchCalls.length - 1].body.modelId, '5');
  const w9 = worker({ stored: clone(armed), appendStatus: 404 });
  r = await w9.message('appendExtHistory', { modelId: '5', modelVersionId: '6' });
  assert.equal(r.unsupported, true, 'unsupported 是 offscreen 退回磁盘镜像的信号');
  const w10 = worker({ stored: clone(armed), offline: true });
  r = await w10.message('appendExtHistory', { modelId: '5', modelVersionId: '6' });
  assert.equal(r.ok, false);
  assert.match(r.msg, /未连接/);
  ok('appendExtHistory：成功 / 404 unsupported / 离线各有明确回包');

  /* ============ 3. offscreen 的历史上收与降级（pushArchiveHistory） ============ */
  const offscreen = (behavior) => {
    const log = { bg: [] };
    const ext = {
      runtime: { id: 'test-id', getURL: (p) => 'chrome-extension://test-id/' + p,
        getContexts: async () => [{ url: 'offscreen' }],
        sendMessage: async (m) => {
          const type = m && m.type;
          log.bg.push({ type, relPath: m.payload && m.payload.relPath });
          if (type === 'appendExtHistory') {
            if (behavior.append === 'throw') throw new Error('Extension context invalidated');
            return behavior.append === 'ok' ? { ok: true, total: 3, changed: 1 } : { ok: false, unsupported: true };
          }
          if (type === 'writeFile') {
            return behavior.mirror === 'ok' ? { ok: true } : { ok: false, msg: '软件写盘失败' };
          }
          return { ok: true };
        } },
      storage: fakeStorage({}),
    };
    const ctx = vm.createContext({
      chrome: ext, console, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
      setInterval, clearInterval, queueMicrotask, TextEncoder, TextDecoder, btoa, atob,
      unescape: typeof unescape === 'function' ? unescape : undefined,
      escape: typeof escape === 'function' ? escape : undefined,
      structuredClone: clone, fetch: async () => { throw new Error('不该发请求'); },
    });
    loadIn(ctx, 'chrome-extension/offscreen/archive-worker.js');
    return { ctx, log, push: ctx.__cftArchiveTest.pushArchiveHistory };
  };

  const rec2 = { modelId: '1', modelVersionId: '2', archiveTime: '2026-01-01T00:00:00.000Z' };
  const w11 = offscreen({ append: 'ok', mirror: 'ok' });
  assert.equal(typeof w11.push, 'function', '归档 worker 必须暴露这条上收/降级分支给回归');
  assert.equal(await w11.push(rec2, { errors: [] }), 'desktop');
  assert.deepEqual(w11.log.bg.map((c) => c.type), ['appendExtHistory'], '桌面收下了就不该再写镜像');
  ok('上收成功：不再重复写磁盘镜像');

  const w12 = offscreen({ append: 'unsupported', mirror: 'ok' });
  const bag12 = { errors: [] };
  assert.equal(await w12.push(rec2, bag12), 'mirror');
  assert.deepEqual(w12.log.bg.map((c) => c.type), ['appendExtHistory', 'writeFile']);
  assert.equal(w12.log.bg[1].relPath, '_civitai_archive_history.json', '老桌面端要退回原来那份镜像');
  assert.deepEqual(bag12.errors, [], '退回镜像成功就不算失败，不该留错误');
  ok('老桌面端：自动退回磁盘镜像通道，归档结论不变');

  const w13 = offscreen({ append: 'unsupported', mirror: 'fail' });
  const bag13 = { errors: [] };
  assert.equal(await w13.push(rec2, bag13), 'none');
  assert.match(bag13.errors.join('|'), /上收与镜像均未落地/);
  ok('两条通道都没落成：可见留痕，不静默');

  const w14 = offscreen({ append: 'throw', mirror: 'ok' });
  assert.equal(await w14.push(rec2, { errors: [] }), 'mirror', '上收通道本身抛错也要降级');
  console.log('PASSED ' + passed);
})().catch((e) => { console.error(e); process.exitCode = 1; });
