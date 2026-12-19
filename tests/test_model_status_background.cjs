/* background 下载状态：查询/缓存/离线回退/提交即标下载中/逐标签徽章。
   全离线：fetch 由本文件路由，绝不发真实请求。跑法：node tests/test_model_status_background.cjs */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
let passed = 0; const ok = (s) => { passed++; console.log('OK ' + s); };
const clone = (v) => JSON.parse(JSON.stringify(v));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const IMPORT_RE = /^import\s+['"]([^'"]+)['"]\s*;?\s*$/gm;
function loadScript(file, ctx, seen) {
  const abs = path.resolve(file); if (seen.has(abs)) return; seen.add(abs);
  const src = fs.readFileSync(abs, 'utf8');
  for (const m of src.matchAll(IMPORT_RE)) loadScript(path.resolve(path.dirname(abs), m[1]), ctx, seen);
  vm.runInContext('(function(){\n' + src.replace(IMPORT_RE, '') + '\n})();', ctx, { filename: path.relative(root, abs) });
}
const loadIn = (ctx, rel) => loadScript(path.join(root, rel), ctx, new Set());

function worker(initial) {
  const stored = clone(initial || {});
  if (stored.cftBootWakeAtV1 === undefined) stored.cftBootWakeAtV1 = Date.now();
  const senders = {};
  const actionCalls = [];
  const fetchCalls = [];
  const notifyCalls = [], alarmCalls = [], tabMessages = [];
  const removedTabs = [], updatedTabs = [];
  let tabs = [{ id: 11, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' }];
  let statusPayload = null, statusStatus = 200, failStatus = false, allDown = false;
  let revealStatus = 200, revealBody = null, notifyFail = false;
  let rpcState = { running: false, done: 2, total: 2, newer: 1, msg: '检查完成：1 个模型有更新' };
  let rpcTasks = [];
  let policyAutoClose = false, policyFail = false;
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
  const ext = {
    runtime: mkNs('runtime', {
      id: 'test-id', lastError: undefined,
      sendMessage: async () => undefined,
      getContexts: async () => [], getURL: (p) => 'chrome-extension://test-id/' + p,
    }),
    storage: { local: {
      get: async () => clone(stored),
      set: async (v) => { Object.assign(stored, clone(v)); return true; },
      remove: async (k) => { delete stored[k]; return true; },
    } },
    action: mkNs('action', {
      setBadgeText: async (o) => { actionCalls.push(['text', clone(o)]); },
      setBadgeBackgroundColor: async (o) => { actionCalls.push(['bg', clone(o)]); },
      setTitle: async (o) => { actionCalls.push(['title', clone(o)]); },
    }),
    tabs: mkNs('tabs', {
      query: async () => clone(tabs),
      update: async (id, props) => {
        updatedTabs.push([id, clone(props || {})]);
        const t = tabs.find((x) => x.id === id);
        if (t) Object.assign(t, props || {});
        return clone(t || null);
      },
      remove: async (id) => { removedTabs.push(id); tabs = tabs.filter((x) => x.id !== id); },
      create: async (props) => {
        const t = Object.assign({ id: 900 + tabs.length, windowId: 1 }, props || {});
        tabs.push(t); return clone(t);
      },
      sendMessage: async (tabId, msg) => { tabMessages.push([tabId, clone(msg)]); throw new Error('no receiver'); },
    }),
    offscreen: mkNs('offscreen'), downloads: mkNs('downloads'), contextMenus: mkNs('contextMenus'),
    windows: mkNs('windows'), sidePanel: mkNs('sidePanel'),
    alarms: mkNs('alarms', {
      create: async (name, info) => { alarmCalls.push(['create', name, clone(info || {})]); },
      clear: async (name) => { alarmCalls.push(['clear', name]); },
      // 这些世界代表"扩展已经跑着"的稳态：状态心跳早就在册，冷启动补回刚做过。
      // 冷启动那一路由 tests/test_extension_batch.cjs 专门钉，别在这里污染徽章与请求计数。
      getAll: async () => [{ name: 'cftTabIndex' }, { name: 'cft-status-heartbeat' }],
    }),
    notifications: mkNs('notifications', {
      create: async (id, opts) => {
        if (notifyFail) throw new Error('通知被浏览器拒绝');
        notifyCalls.push([id, clone(opts)]); return id;
      },
      clear: async () => {},
    }),
  };
  const ctx = vm.createContext({
    chrome: ext, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    setInterval, clearInterval, queueMicrotask, console, TextEncoder, TextDecoder,
    structuredClone: clone,
    crypto: { randomUUID: () => '00000000-0000-4000-8000-000000000000' },
    fetch: async (url, o) => {
      const u = String(url);
      let body = null;
      try { body = o && o.body ? JSON.parse(o.body) : null; } catch (_) {}
      fetchCalls.push({ url: u, body, method: (o && o.method) || 'GET' });
      if (allDown) throw new Error('Failed to fetch');
      if (u.includes('/api/ext/tabs/policy')) {
        if (policyFail) throw new Error('Failed to fetch');
        if ((o && o.method) === 'POST') {
          if (body && Object.prototype.hasOwnProperty.call(body, 'auto_close')) policyAutoClose = body.auto_close === true;
          return { ok: true, status: 200, json: async () => ({ ok: true, policy: { auto_close: policyAutoClose } }) };
        }
        return { ok: true, status: 200, json: async () => ({ ok: true, policy: { auto_close: policyAutoClose } }) };
      }
      if (u.includes('/api/model/status')) {
        if (failStatus) throw new Error('Failed to fetch');
        if (statusStatus !== 200) return { ok: false, status: statusStatus, json: async () => ({ ok: false, msg: 'HTTP ' + statusStatus }) };
        return { ok: true, status: 200, json: async () => clone(statusPayload) };
      }
      if (u.includes('/api/download')) return { ok: true, status: 200, json: async () => ({ ok: true, msg: '已开始下载' }) };
      if (u.includes('/api/archive')) return { ok: true, status: 200, json: async () => ({ ok: true }) };
      if (u.includes('/api/reveal')) {
        return { ok: revealStatus === 200, status: revealStatus,
          json: async () => clone(revealBody || { ok: revealStatus === 200, path: body && body.path }) };
      }
      if (u.includes('/api/rpc')) {
        const method = body && body.method;
        if (method === 'mm_check_updates') return { ok: true, status: 200,
          json: async () => ({ ok: true, result: { started: true, msg: '已开始检查 1 个模型' } }) };
        if (method === 'get_mm_update_state') return { ok: true, status: 200, json: async () => ({ ok: true, result: clone(rpcState) }) };
        if (method === 'get_tasks') return { ok: true, status: 200, json: async () => ({ ok: true, result: clone(rpcTasks) }) };
        return { ok: false, status: 404, json: async () => ({ ok: false, msg: '没有这个 RPC' }) };
      }
      return { ok: false, status: 404, json: async () => ({ ok: false }) };
    },
  });
  vm.runInContext(fs.readFileSync(path.join(root, 'chrome-extension/tabs-common.js'), 'utf8'), ctx);
  loadIn(ctx, 'chrome-extension/background.js');
  const message = (type, payload = {}, sender = { id: 'test-id' }) => new Promise((resolve, reject) => {
    const env = { __cft: true, to: 'bg', type, payload };
    let done = false;
    const finish = (v) => { if (!done) { done = true; clearTimeout(timer); resolve(v); } };
    const timer = setTimeout(() => { if (!done) { done = true; reject(new Error('消息无答复: ' + type)); } }, 3000);
    let ret;
    for (const f of (senders['runtime.onMessage'] || [])) {
      ret = f(env, sender, finish);
      if (ret !== false && ret !== undefined) break;
    }
    if (ret && typeof ret.then === 'function') ret.then(finish, () => finish(null));
    else if (ret !== true) finish(ret === false ? null : (ret || null));
  });
  const rawMessage = (msg, sender = { id: 'test-id' }) => new Promise((resolve, reject) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; clearTimeout(timer); resolve(v); } };
    const timer = setTimeout(() => { if (!done) { done = true; reject(new Error('原始消息无答复: ' + msg.type)); } }, 3000);
    let ret;
    for (const f of (senders['runtime.onMessage'] || [])) {
      ret = f(msg, sender, finish);
      if (ret !== false && ret !== undefined) break;
    }
    if (ret && typeof ret.then === 'function') ret.then(finish, () => finish(null));
    else if (ret !== false && ret !== true) finish(ret || null);
  });
  return {
    ctx, stored, actionCalls, fetchCalls, notifyCalls, alarmCalls, tabMessages, senders, message, rawMessage,
    setTabs: (list) => { tabs = clone(list || []); },
    setStatus: (p) => { statusPayload = p; statusStatus = 200; failStatus = false; },
    setStatus404: () => { statusPayload = null; statusStatus = 404; failStatus = false; },
    setOffline: () => { failStatus = true; },
    setReveal: (st, body) => { revealStatus = st; revealBody = body || null; },
    setRpcState: (s) => { rpcState = Object.assign({}, rpcState, s); },
    setRpcTasks: (list) => { rpcTasks = list; },
    setNotifyFail: (v) => { notifyFail = !!v; },
    getTabs: () => clone(tabs),
    removedTabs, updatedTabs,
    setAllDown: (v) => { allDown = !!v; },
    setPolicy: (v) => { policyAutoClose = !!v; },
    setPolicyFail: (v) => { policyFail = !!v; },
    getPolicy: () => policyAutoClose,
  };
}

function backend(over) {
  return Object.assign({
    model_id: '101', version_id: '1001', state: 'downloaded', matched: 'version', version_matched: true,
    local: { source: 'library', version_id: '1001', version_name: 'v1.0', model_name: 'Demo',
      base_model: 'SDXL', path: 'D:\\models\\demo.safetensors', paths: ['D:\\models\\demo.safetensors'],
      file_count: 1, size: 1, exists: true },
    local_versions: [{ version_id: '1001', version_name: 'v1.0', source: 'library', exists: true }],
    download: null, history: null, update: null, reason: '',
  }, over || {});
}
const payload = (items) => ({
  ok: true, generated_at: Math.floor(Date.now() / 1000), library: { ready: true, scanning: false, count: 1 },
  updates: { checked_at: Math.floor(Date.now() / 1000), available: false, records: 0 }, items,
});
const req = [{ key: 'version:1001:file:choose', modelId: '101', versionId: '1001',
  url: 'https://civitai.red/models/101?modelVersionId=1001', tabId: 11 }];

(async () => {
  // 1. 在线查询：返回状态、写缓存、给发起标签设置徽章；新鲜缓存不再打桥
  let w = worker();
  w.setStatus(payload([backend()]));
  let r = await w.message('modelStatusQuery', { items: req, refresh: true });
  assert.equal(r.ok, true);
  assert.equal(r.items[0].state, 'downloaded');
  assert.equal(r.items[0].key, 'version:1001');
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].state, 'downloaded');
  assert(w.actionCalls.some(([kind, o]) => kind === 'text' && o.tabId === 11 && o.text === '✓'),
    JSON.stringify(w.actionCalls));
  const statusCalls = () => w.fetchCalls.filter((c) => c.url.includes('/api/model/status'));
  assert.equal(statusCalls().length, 1);
  assert.deepEqual(statusCalls()[0].body.items, [{ model_id: '101', version_id: '1001', url: req[0].url }]);
  r = await w.message('modelStatusQuery', { items: req, refresh: 'auto' });
  assert.equal(r.cachedOnly, true);
  assert.equal(statusCalls().length, 1, '新鲜缓存不应重复打桥');
  ok('在线查询：状态入缓存、逐标签 ✓ 徽章、请求体只含 ID/URL；新鲜缓存零请求');

  // 2. 离线：保留上次真实状态，只标 offline
  w.setOffline();
  const before = w.stored.cftModelStatusV1.entries['version:1001'];
  r = await w.message('modelStatusQuery', { items: req, refresh: true });
  assert.equal(r.offline, true);
  assert.equal(r.items[0].state, 'downloaded', '离线不能把已下载抹成未知');
  assert.equal(r.items[0].offline, true);
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].state, before.state);
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].offline, true);
  ok('离线回退：保留上次已下载状态并标 offline，绝不显示成未下载');

  // 3. 旧桌面端 404：给出升级提示，不当成离线
  w = worker();
  w.setStatus404();
  r = await w.message('modelStatusQuery', { items: req, refresh: true });
  assert.equal(r.offline, false);
  assert.equal(r.items[0].state, 'unknown');
  assert(r.items[0].reason.includes('版本过旧'), r.items[0].reason);
  ok('旧桌面端 404 与离线分开：提示升级 CFT，而不是“没开软件/未下载”');

  // 4. 缓存只读消息
  w = worker({ cftModelStatusV1: { version: 1, savedAt: 123, entries: {
    'version:1001': { key: 'version:1001', state: 'downloaded', checkedAt: 1, seenAt: 1 },
  } } });
  r = await w.message('modelStatusCache', { modelId: '101', versionId: '1001' });
  assert.equal(r.at, 123);
  assert.equal(r.entries['version:1001'].state, 'downloaded');
  ok('modelStatusCache 按模型/版本取缓存，不发网络');

  // 5. 提交成功立即标下载中（弹层批量发送链路）：等 post → markSubmitted 落缓存
  w = worker();
  const startResp = await w.rawMessage({ type: 'cft-batch-start', urls: [req[0].url] });
  assert.equal(startResp && startResp.ok, true, JSON.stringify(startResp));
  for (let i = 0; i < 100; i++) {
    if (w.stored.cftModelStatusV1 && w.stored.cftModelStatusV1.entries
      && w.stored.cftModelStatusV1.entries['version:1001']
      && w.stored.cftModelStatusV1.entries['version:1001'].state === 'downloading') break;
    await sleep(20);
  }
  const submitted = w.stored.cftModelStatusV1 && w.stored.cftModelStatusV1.entries
    && w.stored.cftModelStatusV1.entries['version:1001'];
  assert(submitted, '提交后应有 version:1001 的状态缓存');
  assert.equal(submitted.state, 'downloading');
  assert.equal(submitted.download.status, 'pending');
  const modelSubmitted = w.stored.cftModelStatusV1.entries['model:101'];
  assert(modelSubmitted, '模型级 key 也要同步，页面没有版本参数时才有提示');
  assert.equal(modelSubmitted.state, 'downloading');
  assert.equal(w.stored.lastBatch.items[0].status, 'sent');
  ok('提交到 CFT 成功即写 downloading（版本级+模型级），不必等解析入队');

  const until = async (fn, ms = 3000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) { if (fn()) return true; await sleep(20); }
    return false;
  };

  // 6. 页面级历史：只记模型页；同标签 30s 内去重；非模型页不写
  w = worker();
  const onUpdated = (w.senders['tabs.onUpdated'] || [])[0];
  assert(onUpdated, 'tabs.onUpdated 监听应已注册');
  const pageUrl = 'https://civitai.red/models/101?modelVersionId=1001';
  onUpdated(11, { url: pageUrl }, { id: 11, title: 'Demo | Civitai', url: pageUrl });
  assert(await until(() => w.stored.cftPageHistoryV1 && w.stored.cftPageHistoryV1.items['version:1001']),
    '模型页应写入页面历史');
  const hist = w.stored.cftPageHistoryV1.items['version:1001'];
  assert.equal(hist.modelId, '101');
  assert.equal(hist.versionId, '1001');
  assert.equal(hist.url, pageUrl);
  assert.equal(hist.title, 'Demo');
  assert.equal(hist.count, 1);
  onUpdated(11, { status: 'complete' }, { id: 11, title: 'Demo | Civitai', url: pageUrl });
  await sleep(60);
  assert.equal(w.stored.cftPageHistoryV1.items['version:1001'].count, 1, '30s 内同标签同一页不重复计数');
  onUpdated(12, { status: 'complete' }, { id: 12, title: 'img', url: 'https://civitai.red/images/123' });
  onUpdated(13, { status: 'complete' }, { id: 13, title: 'download', url: 'https://civitai.red/api/download/models/777' });
  await sleep(60);
  assert.deepEqual(Object.keys(w.stored.cftPageHistoryV1.items), ['version:1001'],
    '图片页与下载直链都不该进页面历史');
  ok('页面历史：只记模型页、标题清洗、同标签 30s 去重，图片页/下载直链不写');

  // 7. badge:false（列表页脚本）只取状态，不动工具栏徽章
  w = worker();
  w.setStatus(payload([backend()]));
  const badgeBefore = w.actionCalls.length;
  r = await w.message('modelStatusQuery', { items: req, refresh: true, badge: false });
  assert.equal(r.ok, true);
  assert.equal(w.actionCalls.length, badgeBefore, 'badge:false 不应产生任何工具栏徽章调用');
  assert(w.stored.cftModelStatusV1.entries['version:1001'], '状态仍应入缓存供列表徽章复用');
  ok('列表页查询 badge:false：缓存照写、工具栏徽章不动');

  // 8. 一键检查更新：同路径去重后交给既有 mm_check_updates；查询进度；来源校验
  w = worker();
  let r2 = await w.message('checkModelUpdates', {
    paths: ['D:\\models\\a.safetensors', 'D:\\models\\a.safetensors', ''],
  });
  assert.equal(r2.ok, true, JSON.stringify(r2));
  assert.equal(r2.started, true);
  const checkCall = w.fetchCalls.find((c) => c.url.endsWith('/api/rpc') && c.body && c.body.method === 'mm_check_updates');
  assert(checkCall, '应调用 mm_check_updates');
  assert.deepEqual(checkCall.body.args, [false, ['D:\\models\\a.safetensors']]);
  const st = await w.message('modelUpdateState');
  assert.equal(st.ok, true);
  assert.equal(st.state.newer, 1);
  assert.equal(st.state.running, false);
  const denied = await w.message('checkModelUpdates', { paths: ['D:\\x'] }, { id: 'other' });
  assert.equal(denied.ok, false);
  ok('检查更新：路径去重+上限、参数 [false,paths]、进度透传、非本扩展来源拒绝');

  // 9. 打开目录：只转发路径；未登记/离线把真实原因带回来；空路径不发请求
  w = worker();
  let rv = await w.message('revealPath', { path: 'D:\\models' });
  assert.equal(rv.ok, true);
  const rvCall = w.fetchCalls.find((c) => c.url.endsWith('/api/reveal'));
  assert.deepEqual(rvCall.body, { path: 'D:\\models' });
  w.setReveal(403, { ok: false, msg: '路径未登记，拒绝打开' });
  rv = await w.message('revealPath', { path: 'C:\\Windows' });
  assert.equal(rv.ok, false);
  assert(rv.msg.includes('未登记'), rv.msg);
  const callsBefore = w.fetchCalls.filter((c) => c.url.endsWith('/api/reveal')).length;
  rv = await w.message('revealPath', { path: '   ' });
  assert.equal(rv.ok, false);
  assert.equal(w.fetchCalls.filter((c) => c.url.endsWith('/api/reveal')).length, callsBefore, '空路径不该发请求');
  w.setReveal(404, { ok: false, msg: 'Not Found' });
  rv = await w.message('revealPath', { path: 'D:\\models' });
  assert.equal(rv.ok, false);
  assert(rv.msg.includes('版本过旧'), '旧桌面端 404 要说升级，不是“未连接”：' + rv.msg);
  ok('打开目录：路径原样转发、拒绝原因透传、404 提示升级、空路径零请求');

  // 10. 完成通知：按 key+phase 去重、落点登记、按钮回调走 reveal
  w = worker();
  let n = await w.message('notifyTaskDone', {
    key: 'version:1001', phase: 'done', name: 'Demo',
    filename: 'demo.safetensors', dest_dir: 'D:\\models',
  });
  assert.equal(n.ok, true, JSON.stringify(n));
  assert.equal(w.notifyCalls.length, 1);
  const nid = w.notifyCalls[0][0], nopts = w.notifyCalls[0][1];
  assert.equal(nopts.title, '下载完成');
  assert(nopts.message.includes('demo.safetensors') && nopts.message.includes('D:\\models'), nopts.message);
  assert.deepEqual(nopts.buttons, [{ title: '打开所在目录' }]);
  assert.equal(w.stored.cftNotifyDestV1[nid], 'D:\\models');
  n = await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', dest_dir: 'D:\\models' });
  assert.equal(n.skipped, true, '同一 key+phase 不应重复弹');
  assert.equal(w.notifyCalls.length, 1);
  n = await w.message('notifyTaskDone', { key: 'version:1001', phase: 'failed' });
  assert.equal(n.ok, true, '阶段变化应重新通知');
  assert.equal(w.notifyCalls.length, 2);
  const onBtn = (w.senders['notifications.onButtonClicked'] || [])[0];
  assert(onBtn, '通知按钮监听应已注册');
  onBtn(nid);
  assert(await until(() => w.fetchCalls.some((c) => c.url.endsWith('/api/reveal'))), '按钮应打开登记落点');
  assert.deepEqual(w.fetchCalls.find((c) => c.url.endsWith('/api/reveal')).body, { path: 'D:\\models' });
  ok('完成通知：终态去重、按钮只在有落点时出现、按钮回调复用 /api/reveal');

  // 11. 后台守望：任务落地即通知，全部终态后自动清 alarm
  w = worker({ cftExtTasks: { at: Date.now(), items: [{
    key: 'version:1001', url: pageUrl, modelId: '101', versionId: '1001', name: 'Demo', cft: null,
  }] } });
  w.setRpcTasks([{ url: pageUrl, status: 'done', filename: 'demo.safetensors', dest_dir: 'D:\\models' }]);
  const onAlarm = (w.senders['alarms.onAlarm'] || [])[0];
  assert(onAlarm, 'alarms.onAlarm 应已注册');
  onAlarm({ name: 'cftTaskWatch' });
  assert(await until(() => w.notifyCalls.length === 1), '守望应给落地任务发通知');
  assert.equal(w.notifyCalls[0][1].title, '下载完成');
  assert(await until(() => w.alarmCalls.some(([op, name]) => op === 'clear' && name === 'cftTaskWatch')),
    '全部终态应清除守望 alarm：' + JSON.stringify(w.alarmCalls));
  ok('后台守望：关掉小窗后仍通知，全部落地即停表');

  // 12. 同模型的旧 done 任务不能冒充这次下载完成：版本不同必须继续等
  w = worker({ cftExtTasks: { at: Date.now(), items: [{
    key: 'version:1001', url: pageUrl, modelId: '101', versionId: '1001', name: 'Demo', cft: null,
  }] } });
  w.setRpcTasks([
    { id: 'old', url: 'https://civitai.red/models/101', version_id: '1000', status: 'done',
      filename: 'old.safetensors', dest_dir: 'D:\\old' },
    { id: 'new', url: 'https://civitai.red/models/101', version_id: '1001', status: 'downloading',
      progress: 50, dest_dir: 'D:\\models' },
  ]);
  const onAlarm2 = (w.senders['alarms.onAlarm'] || [])[0];
  onAlarm2({ name: 'cftTaskWatch' });
  await sleep(250);
  assert.equal(w.notifyCalls.length, 0, '旧版本的 done 任务不能触发“下载完成”');
  assert(!w.alarmCalls.some(([op, name]) => op === 'clear' && name === 'cftTaskWatch'),
    '新任务还在下载，守望不能提前清掉');
  w.setRpcTasks([{ id: 'new', url: 'https://civitai.red/models/101', version_id: '1001', status: 'done',
    filename: 'demo.safetensors', dest_dir: 'D:\\models' }]);
  onAlarm2({ name: 'cftTaskWatch' });
  assert(await until(() => w.notifyCalls.length === 1), '本版本落地后应通知');
  assert.equal(w.stored.cftNotifiedTerminalsV1[0], 'version:1001:done:new',
    '去重键要带 task_id：同版本重下才会再通知');
  ok('任务按版本匹配：旧 done 不冒充、新任务落地才通知、去重键含 task_id');

  // 13. 通知创建失败不能提前写去重（否则这条永远不再提醒）
  w = worker();
  w.setNotifyFail(true);
  let nf = await w.message('notifyTaskDone', { key: 'version:1002', phase: 'done', task_id: 't9' });
  assert.equal(nf.ok, false);
  assert.deepEqual(w.stored.cftNotifiedTerminalsV1 || [], [], '创建失败不应写入已通知集合');
  w.setNotifyFail(false);
  nf = await w.message('notifyTaskDone', { key: 'version:1002', phase: 'done', task_id: 't9' });
  assert.equal(nf.ok, true, JSON.stringify(nf));
  assert.equal(w.notifyCalls.length, 1, '重试成功且只弹一次');
  nf = await w.message('notifyTaskDone', { key: 'version:1002', phase: 'done', task_id: 't9' });
  assert.equal(nf.skipped, true);
  ok('通知失败不写去重：浏览器拒绝后可重试，成功后才记账');

  // 14. 心跳：按模型去重、只查过期项、结果写回缓存；新鲜缓存心跳零请求零广播
  w = worker();
  w.setTabs([
    { id: 11, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 12, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 13, windowId: 1, url: 'https://civitai.red/models/102?modelVersionId=1002' },
  ]);
  w.setStatus(payload([
    backend(),
    backend({ model_id: '102', version_id: '1002', version_matched: true,
      local: Object.assign({}, backend().local, { version_id: '1002', version_name: 'v2.0', model_name: 'Demo2' }) }),
  ]));
  const onAlarmHb = (w.senders['alarms.onAlarm'] || [])[0];
  assert(onAlarmHb, 'alarms.onAlarm 应已注册');
  onAlarmHb({ name: 'cft-status-heartbeat' });
  assert(await until(() => w.stored.cftModelStatusV1 && w.stored.cftModelStatusV1.entries['version:1002']),
    '心跳查询结果应合并写回状态缓存');
  await sleep(120);
  const hbCalls = () => w.fetchCalls.filter((c) => c.url.includes('/api/model/status'));
  assert.equal(hbCalls().length, 1, '一次心跳只打一次桥');
  assert.deepEqual(hbCalls()[0].body.items.map((i) => i.model_id + ':' + i.version_id).sort(),
    ['101:1001', '102:1002'], '同模型多标签应去重后再请求');
  const pushes = () => w.tabMessages.filter(([, m]) => m && m.type === 'modelStatusPush');
  assert.equal(pushes().length, 3, '只向状态被更新的 3 个模型标签推送，实际 ' + pushes().length);
  const reqBefore = hbCalls().length, pushBefore = pushes().length;
  onAlarmHb({ name: 'cft-status-heartbeat' });
  await sleep(150);
  assert.equal(hbCalls().length, reqBefore, '缓存全部新鲜时心跳不应再打桥');
  assert.equal(pushes().length, pushBefore, '缓存全部新鲜时心跳不应再广播页面消息');
  ok('心跳：同模型多标签去重、只查过期项、写回缓存，新鲜缓存零请求零广播');

  // 15. 常驻队列 HUD：1.5s 合并缓存、离线退化与自动恢复、打开/聚焦 CFT
  w = worker();
  w.setRpcTasks([
    { id: 't1', filename: 'a.safetensors', status: 'downloading', progress: 42, speed: 1048576, downloaded: 1048576, total: 2097152 },
    { id: 't2', filename: 'b.safetensors', status: 'pending' },
    { id: 't3', filename: 'c.safetensors', status: 'done' },
    { id: 't4', filename: 'd.safetensors', status: 'error', error: '网络中断' },
    { id: 't5', filename: 'e.safetensors', status: 'paused', progress: 10 },
  ]);
  const rpcGets = () => w.fetchCalls.filter((c) => c.url.endsWith('/api/rpc') && c.body && c.body.method === 'get_tasks').length;
  let h = await w.message('queueHudQuery', { force: true });
  assert.equal(h.ok, true, JSON.stringify(h));
  assert.equal(h.offline, false);
  assert.equal(h.tasks.length, 3, '只保留非终态任务：' + JSON.stringify(h.tasks));
  assert.deepEqual(clone(h.counts), { pending: 1, downloading: 1, retrying: 0, paused: 1, error: 1, done: 1, other: 0 });
  assert.equal(h.tasks[0].progress, 42);
  assert.equal(h.tasks[0].speed, 1048576);
  assert.equal(rpcGets(), 1);
  const h2 = await w.message('queueHudQuery', {});
  assert.equal(rpcGets(), 1, '1.5s 内多个标签共享同一次 get_tasks');
  assert.equal(h2.tasks.length, 3);
  await w.message('queueHudQuery', { force: true });
  assert.equal(rpcGets(), 2, 'force 刷新应绕过短缓存');
  w.setAllDown(true);
  const h3 = await w.message('queueHudQuery', { force: true });
  assert.equal(h3.ok, false);
  assert.equal(h3.offline, true);
  assert.equal(h3.tasks.length, 0);
  await w.message('queueHudQuery', {});
  assert.equal(rpcGets(), 3, '离线结果只缓存 1.5s，不能长期占住');
  await sleep(1600);
  const h4 = await w.message('queueHudQuery', {});
  assert.equal(h4.offline, true);
  assert.equal(rpcGets(), 4, '过期后应自动重试桌面端');
  w.setAllDown(false);
  await sleep(1600);
  const h5 = await w.message('queueHudQuery', {});
  assert.equal(h5.ok, true, '桌面端恢复后自动恢复在线');
  assert.equal(h5.tasks.length, 3);
  assert.equal(rpcGets(), 5);
  ok('常驻队列 HUD：短缓存合并多标签请求、离线 1.5s 退避自动重连、只展示活动任务');

  w = worker();
  w.setTabs([{ id: 5, windowId: 2, url: 'http://127.0.0.1:47531/index.html#/models' }]);
  let op = await w.message('openCft', {});
  assert.equal(op.ok, true);
  assert.equal(op.focused, true, '已有 CFT 页面（含 index.html/hash）应聚焦而不是再开');
  assert.deepEqual(w.updatedTabs[0], [5, { active: true }]);
  assert.equal(w.getTabs().length, 1);
  w.setTabs([{ id: 7, windowId: 1, url: 'https://civitai.red/models/1' }]);
  op = await w.message('openCft', {});
  assert.equal(op.ok, true);
  assert.equal(op.focused, false);
  assert.equal(w.getTabs().length, 2);
  assert.equal(w.getTabs()[1].url, 'http://127.0.0.1:47531/');
  ok('打开 CFT：识别已有页面（含 /index.html 与 hash）并聚焦，否则新开桥地址');

  // 16. 自动收尾设置：默认关闭、开启媒体策略前记住桌面原值并在关闭时恢复
  w = worker();
  let fg = await w.message('finalizeGet', {});
  assert.equal(fg.ok, true);
  assert.deepEqual(clone(fg.prefs), { enabled: false, model: true, media: true, graceMs: 3000 });
  assert.equal(fg.pending, 0);
  assert.equal(w.fetchCalls.filter((c) => c.url.includes('/api/ext/tabs/policy')).length, 0,
    '默认关闭时不得偷改桌面端媒体策略');
  let fs = await w.message('finalizeSet', { enabled: true });
  assert.equal(fs.ok, true);
  assert.equal(fs.prefs.enabled, true);
  assert.equal(fs.mediaSynced, true);
  assert.equal(w.getPolicy(), true, '开启后同步开启 CFT 媒体自动清理');
  assert.deepEqual(w.stored.cftFinalizeMediaPrevV1 && w.stored.cftFinalizeMediaPrevV1.autoClose, false,
    '开启前应记住桌面端原来的 auto_close=false');
  fs = await w.message('finalizeSet', { enabled: false });
  assert.equal(fs.ok, true);
  assert.equal(fs.prefs.enabled, false);
  assert.equal(fs.mediaSynced, true);
  assert.equal(w.getPolicy(), false, '关闭扩展自动收尾应恢复桌面端原来的媒体策略');
  assert.equal(w.stored.cftFinalizeMediaPrevV1, undefined);
  // 离线时开启：设置保存成功但媒体同步失败；桌面恢复后再次同步并补记原值
  w = worker();
  w.setPolicyFail(true);
  fs = await w.message('finalizeSet', { enabled: true });
  assert.equal(fs.ok, true);
  assert.equal(fs.prefs.enabled, true);
  assert.equal(fs.mediaSynced, false);
  assert.equal(fs.mediaMsg, 'CFT 未连接');
  w.setPolicyFail(false);
  fs = await w.message('finalizeSet', { enabled: true, syncMedia: true });
  assert.equal(fs.mediaSynced, true);
  assert.equal(w.getPolicy(), true);
  assert.equal(w.stored.cftFinalizeMediaPrevV1.autoClose, false);
  ok('自动收尾设置：默认关闭零改动；开启先记桌面原值再同步，关闭负责恢复，离线可重试');

  // 17. 默认关闭时下载完成不排收尾、不关闭任何标签页
  w = worker();
  w.setTabs([
    { id: 1, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 2, windowId: 1, url: 'https://civitai.red/models' },
  ]);
  await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', task_id: 't0',
    modelId: '101', versionId: '1001', url: 'https://civitai.red/models/101?modelVersionId=1001', name: 'Demo' });
  await sleep(120);
  assert.equal(w.removedTabs.length, 0);
  assert.equal((w.stored.cftFinalizePendingV1 || []).length, 0);
  ok('自动收尾默认关闭：下载完成不会暗中关闭模型页');

  // 18. 自动收尾模型页：只关同模型同版本普通页；置顶/当前/发声/窗口最后一页/别版本/直链都不动
  w = worker();
  fs = await w.message('finalizeSet', { enabled: true, media: false, model: true, graceMs: 60 });
  assert.equal(fs.ok, true);
  assert.equal(fs.prefs.graceMs, 60);
  w.setTabs([
    { id: 1, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 2, windowId: 1, pinned: true, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 3, windowId: 1, audible: true, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 4, windowId: 1, active: true, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 5, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 6, windowId: 1, url: 'https://civitai.red/models/101' },
    { id: 7, windowId: 1, url: 'https://civitai.red/models/102?modelVersionId=1001' },
    { id: 8, windowId: 1, url: 'https://civitai.red/api/download/models/1001' },
    { id: 21, windowId: 2, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 31, windowId: 3, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 32, windowId: 3, url: 'https://civitai.red/models' },
    { id: 33, windowId: 3, url: 'https://civitai.red/images' },
  ]);
  let nt = await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', task_id: 't1',
    modelId: '101', versionId: '1001', url: 'https://civitai.red/models/101?modelVersionId=1001', name: 'Demo' });
  assert.equal(nt.ok, true, JSON.stringify(nt));
  assert(await until(() => w.stored.cftLastFinalizeV1 && w.stored.cftLastFinalizeV1.at), '应写入收尾记录');
  const rec = w.stored.cftLastFinalizeV1;
  assert.deepEqual(w.removedTabs.slice().sort((a, b) => a - b), [1, 5, 31], '只关普通同版本页：' + JSON.stringify(w.removedTabs));
  assert.equal(rec.closed, 3);
  assert.equal(rec.skipped, 4, 'pinned/audible/active/last_tab 各跳过一个：' + JSON.stringify(rec));
  assert.deepEqual(rec.skippedReasons.map((x) => x.reason).sort(), ['active', 'audible', 'last_tab', 'pinned']);
  assert.equal((w.stored.cftFinalizePendingV1 || []).length, 0);
  assert(w.getTabs().some((t) => t.id === 6) && w.getTabs().some((t) => t.id === 7)
    && w.getTabs().some((t) => t.id === 8) && w.getTabs().some((t) => t.id === 21),
  '无版本号页面、别模型、直链、窗口最后一页都必须保留');
  // 关闭开关后新完成的任务不再排收尾
  await w.message('finalizeSet', { enabled: false, media: false });
  const removedBefore = w.removedTabs.length;
  await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', task_id: 't2',
    modelId: '101', versionId: '1001', url: 'https://civitai.red/models/101?modelVersionId=1001' });
  await sleep(120);
  assert.equal(w.removedTabs.length, removedBefore, '关闭后不能再关闭标签页');
  ok('自动收尾模型页：同模型同版本普通页关闭；置顶/当前/发声/最后一页/无版本/别模型/直链全部保留');

  // 19b. 通知失败不影响自动收尾；重复通知/轮询不会重复排收尾
  w = worker();
  await w.message('finalizeSet', { enabled: true, media: false, model: true, graceMs: 40 });
  w.setTabs([
    { id: 1, windowId: 1, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 2, windowId: 1, url: 'https://civitai.red/models' },
  ]);
  w.setNotifyFail(true);
  const nf1 = await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', task_id: 'tf1',
    modelId: '101', versionId: '1001', url: 'https://civitai.red/models/101?modelVersionId=1001', name: 'Demo' });
  assert.equal(nf1.ok, false, '通知被浏览器拒绝');
  assert(await until(() => w.stored.cftLastFinalizeV1 && w.stored.cftLastFinalizeV1.at),
    '通知失败也必须完成自动收尾');
  assert.deepEqual(w.removedTabs, [1]);
  // 用户又打开同版本标签页；同一次触发重复通知（重试/守望/弹层）不能再把它关掉
  w.setTabs([
    { id: 7, windowId: 2, url: 'https://civitai.red/models/101?modelVersionId=1001' },
    { id: 8, windowId: 2, url: 'https://civitai.red/models' },
  ]);
  w.setNotifyFail(false);
  await w.message('notifyTaskDone', { key: 'version:1001', phase: 'done', task_id: 'tf1',
    modelId: '101', versionId: '1001', url: 'https://civitai.red/models/101?modelVersionId=1001' });
  await sleep(120);
  assert.equal(w.removedTabs.length, 1, '同一次触发去重后不能再排收尾');
  assert(w.getTabs().some((t) => t.id === 7), '用户新开的同版本页面必须保留');
  ok('自动收尾与通知解耦：通知被拒仍收尾一次；重复通知/轮询按触发键去重不再关新开的标签页');

  // 19c. 关闭时桌面离线：记住待恢复，重开设置看到待恢复标记并能补恢复原策略
  w = worker();
  await w.message('finalizeSet', { enabled: true });
  assert.equal(w.getPolicy(), true);
  w.setPolicyFail(true);
  let offDisable = await w.message('finalizeSet', { enabled: false });
  assert.equal(offDisable.ok, true);
  assert.equal(offDisable.mediaSynced, false);
  assert.equal(w.stored.cftFinalizeMediaPrevV1.autoClose, false, '恢复失败时保留原值记录');
  w.setPolicyFail(false);
  let fg2 = await w.message('finalizeGet', {});
  assert.equal(fg2.mediaRestorePending, true, '弹层应能看到媒体策略待恢复');
  const restored = await w.message('finalizeSet', { enabled: false, syncMedia: true });
  assert.equal(restored.ok, true);
  assert.equal(restored.mediaSynced, true);
  assert.equal(w.getPolicy(), false, '重新联网后补恢复桌面原策略');
  fg2 = await w.message('finalizeGet', {});
  assert.equal(fg2.mediaRestorePending, false);
  ok('媒体策略恢复失败可重试：离线关闭保留原值记录，finalizeGet 标待恢复，syncMedia 补恢复并清除');

  // 19. 离线不写 unknown 占位、保留上次真实状态；恢复在线后 offline 条目自动变陈旧并重查清除
  w = worker();
  w.setStatus(payload([backend()]));
  let sr = await w.message('modelStatusQuery', { items: req, refresh: true });
  assert.equal(sr.items[0].state, 'downloaded');
  const at1 = w.stored.cftModelStatusV1.entries['version:1001'].checkedAt;
  w.setOffline();
  const req2 = { key: 'version:2002', modelId: '202', versionId: '2002',
    url: 'https://civitai.red/models/202?modelVersionId=2002' };
  sr = await w.message('modelStatusQuery', { items: [req[0], req2], refresh: true });
  assert.equal(sr.offline, true);
  assert.equal(sr.byKey['version:1001'].state, 'downloaded', '离线应保留上次真实状态，不是 unknown');
  assert.equal(sr.byKey['version:1001'].offline, true);
  assert.equal(sr.byKey['version:2002'].state, 'unknown');
  assert.equal(sr.byKey['version:2002'].offline, true);
  assert.equal(w.stored.cftModelStatusV1.entries['version:2002'], undefined,
    '未缓存过的模型离线失败不能写 unknown 占位');
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].offline, true);
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].checkedAt, at1,
    '离线不是新事实：不能刷新 checkedAt 冒充刚查过');
  await sleep(1600); // 等过 1.5s 并发去重窗口，验证 auto 模式确实因 offline 陈旧而重查
  w.setStatus(payload([backend(), backend({ model_id: '202', version_id: '2002', version_matched: true,
    local: Object.assign({}, backend().local, { version_id: '2002', version_name: 'v2' }) })]));
  sr = await w.message('modelStatusQuery', { items: [req[0], req2], refresh: 'auto' });
  assert.equal(sr.offline, false);
  assert.equal(sr.byKey['version:1001'].state, 'downloaded');
  assert.equal(sr.byKey['version:1001'].offline, false, '在线结果应清除 offline 标记');
  assert.equal(sr.byKey['version:2002'].state, 'downloaded');
  assert.equal(w.stored.cftModelStatusV1.entries['version:1001'].offline, false,
    '恢复在线后 offline 标记应被新结果清除');
  assert(w.stored.cftModelStatusV1.entries['version:1001'].checkedAt > at1);
  ok('离线状态缓存：失败不写 unknown、保留真实状态并标 offline、恢复后自动重查清除 offline');

  console.log(`\n${passed} passed`);
})().catch((e) => { console.error(e); process.exit(1); });
