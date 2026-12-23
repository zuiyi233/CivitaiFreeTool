/* 扩展接管浏览器下载 / 右键直链下载回归（全离线，不碰真实浏览器与用户数据）。
   跑法：node tests/test_extension_download_intercept.cjs
   覆盖：默认关闭不拦截；开启后暂停→POST /api/download/direct→取消并通知；
        桌面端拒绝时恢复浏览器下载；跳过 data/blob/自身扩展/本机桥；
        右键「用 CivitaiFreeTool 下载此链接」直链与 C 站模型页分流。 */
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

function fakeStorage(stored) {
  return {
    local: {
      get: async () => clone(stored),
      set: async (v) => { Object.assign(stored, clone(v)); return true; },
      remove: async (k) => { (Array.isArray(k) ? k : [k]).forEach((key) => { delete stored[key]; }); return true; },
    },
  };
}

function worker(opts) {
  const o = opts || {};
  const stored = o.stored || {};
  const senders = {};
  const fetchCalls = [];
  const calls = { pause: [], resume: [], cancel: [], erase: [], notifications: [], badges: [], titles: [] };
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
  const downloads = mkNs('downloads', {
    pause: async (id) => { calls.pause.push(id); },
    resume: async (id) => { calls.resume.push(id); },
    cancel: async (id) => { calls.cancel.push(id); },
    erase: async (q) => { calls.erase.push(q); },
    download: async () => 1,
  });
  const notifications = mkNs('notifications', {
    create: async (id, opts2) => { calls.notifications.push({ id, opts: opts2 }); return id; },
  });
  const action = mkNs('action', {
    setBadgeText: async (x) => { calls.badges.push(x); },
    setBadgeBackgroundColor: async () => {},
    setTitle: async (x) => { calls.titles.push(x); },
  });
  const ext = {
    runtime: mkNs('runtime', { id: 'test-id', getURL: (p) => 'chrome-extension://test-id/' + p,
      getContexts: async () => [], sendMessage: async () => undefined }),
    storage: fakeStorage(stored),
    action,
    tabs: mkNs('tabs', { query: async () => [], sendMessage: async () => { throw new Error('no receiver'); } }),
    offscreen: mkNs('offscreen'), downloads, contextMenus: mkNs('contextMenus'),
    windows: mkNs('windows'), sidePanel: mkNs('sidePanel'), notifications,
    alarms: mkNs('alarms', { getAll: async () => [] }),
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
      if (u.includes('/api/download/direct')) {
        if (o.directFail) return { ok: false, status: 400, json: async () => ({ ok: false, msg: 'HTTP 403: Forbidden' }) };
        return { ok: true, status: 200, json: async () => ({ ok: true, msg: '已开始下载', filename: 'file.zip', dest_dir: 'D:/Downloads/Archives' }) };
      }
      if (u.includes('/api/download')) return { ok: true, status: 200, json: async () => ({ ok: true, started: true, msg: '已提交' }) };
      if (u.includes('/api/ext/config')) {
        if ((init && init.method) === 'POST') return { ok: true, status: 200, json: async () => ({ ok: true, config: clone(o.serverConfig || DEFAULTS), warnings: [] }) };
        return { ok: true, status: 200, json: async () => ({ ok: true, source: 'desktop', config: clone(o.serverConfig || DEFAULTS) }) };
      }
      if (u.includes('/api/model/status')) return { ok: true, status: 200, json: async () => ({ ok: true, items: [] }) };
      if (u.includes('/api/ext/tabs')) return { ok: true, status: 200, json: async () => ({ ok: true }) };
      return { ok: false, status: 404, json: async () => ({ ok: false }) };
    },
  });
  loadScript(path.join(root, 'chrome-extension/background.js'), ctx, new Set());
  return {
    ctx, stored, fetchCalls, calls, senders,
    async ready() { await ctx.CFT.config.load(); await new Promise((r) => setTimeout(r, 20)); },
    fireCreated(item) {
      for (const f of (senders['downloads.onCreated'] || [])) f(item);
    },
    fireMenu(info) {
      for (const f of (senders['contextMenus.onClicked'] || [])) f(info);
    },
  };
}

(async () => {
  // 1. 默认关闭：不暂停、不请求、不取消
  {
    const w = worker({ stored: { cft_config_v1: clone(DEFAULTS), cftConfigSyncedV1: clone(DEFAULTS) } });
    await w.ready();
    w.fireCreated({ id: 1, url: 'https://example.com/file.zip', filename: 'C:\\Downloads\\file.zip' });
    await new Promise((r) => setTimeout(r, 30));
    assert.deepEqual(w.calls.pause, [], '默认关闭不应暂停浏览器下载');
    assert.equal(w.fetchCalls.some((c) => c.url.includes('/api/download/direct')), false);
    ok('默认关闭：不接管浏览器下载');
  }

  // 2. 开启：暂停 → POST 直链 → 取消并擦除 → 通知
  {
    const cfg = Object.assign({}, DEFAULTS, { interceptDownloads: true });
    const w = worker({ stored: { cft_config_v1: clone(cfg), cftConfigSyncedV1: clone(cfg) }, serverConfig: cfg });
    await w.ready();
    w.fireCreated({ id: 7, url: 'https://example.com/file.zip', referrer: 'https://example.com/page',
      filename: 'C:\\Users\\me\\Downloads\\file.zip' });
    await new Promise((r) => setTimeout(r, 60));
    assert.deepEqual(w.calls.pause, [7], '应先暂停浏览器下载');
    const post = w.fetchCalls.find((c) => c.url.includes('/api/download/direct'));
    assert.ok(post, '应调用 /api/download/direct');
    assert.equal(post.body.url, 'https://example.com/file.zip');
    assert.equal(post.body.referrer, 'https://example.com/page');
    assert.equal(post.body.filename, 'file.zip', '只传纯文件名，不泄露本机下载目录');
    assert.deepEqual(w.calls.cancel, [7], '桌面端接收后应取消浏览器下载');
    assert.equal(w.calls.erase.length, 1);
    assert.equal(w.calls.erase[0].id, 7, '取消后应擦除下载记录');
    assert.equal(w.calls.notifications.length, 1);
    assert.match(w.calls.notifications[0].opts.title, /已交给 CivitaiFreeTool/);
    assert.match(w.calls.notifications[0].opts.message, /file\.zip/);
    ok('开启接管：暂停 → 直链提交 → 取消浏览器下载并通知');
  }

  // 3. 桌面端拒绝：恢复浏览器下载，不取消
  {
    const cfg = Object.assign({}, DEFAULTS, { interceptDownloads: true });
    const w = worker({ stored: { cft_config_v1: clone(cfg), cftConfigSyncedV1: clone(cfg) }, serverConfig: cfg, directFail: true });
    await w.ready();
    w.fireCreated({ id: 8, url: 'https://example.com/blocked.zip', filename: 'C:\\Downloads\\blocked.zip' });
    await new Promise((r) => setTimeout(r, 60));
    assert.deepEqual(w.calls.pause, [8]);
    assert.deepEqual(w.calls.resume, [8], '桌面端拒绝后应恢复浏览器下载');
    assert.deepEqual(w.calls.cancel, [], '失败时不能取消浏览器下载');
    assert.equal(w.calls.notifications.length, 0);
    ok('桌面端拒绝：自动恢复浏览器下载');
  }

  // 4. 跳过非 http(s)、自身扩展、本机桥
  {
    const cfg = Object.assign({}, DEFAULTS, { interceptDownloads: true });
    const w = worker({ stored: { cft_config_v1: clone(cfg), cftConfigSyncedV1: clone(cfg) }, serverConfig: cfg });
    await w.ready();
    w.fireCreated({ id: 11, url: 'data:application/octet-stream;base64,AAAA', filename: 'a.bin' });
    w.fireCreated({ id: 12, url: 'blob:https://example.com/abc', filename: 'b.bin' });
    w.fireCreated({ id: 13, url: 'https://example.com/own.zip', byExtensionId: 'test-id', filename: 'own.zip' });
    w.fireCreated({ id: 14, url: 'http://127.0.0.1:47531/api/media?path=x', filename: 'x.bin' });
    await new Promise((r) => setTimeout(r, 40));
    assert.deepEqual(w.calls.pause, [], '这些下载不应被接管');
    assert.equal(w.fetchCalls.some((c) => c.url.includes('/api/download/direct')), false);
    ok('跳过 data/blob、扩展自身下载与本机桥地址');
  }

  // 5. 右键直链：POST /api/download/direct，带页面 Referer，徽标反馈
  {
    const w = worker({ stored: { cft_config_v1: clone(DEFAULTS), cftConfigSyncedV1: clone(DEFAULTS) } });
    await w.ready();
    w.fireMenu({ menuItemId: 'cft-dl-direct', linkUrl: 'https://example.com/a.bin', pageUrl: 'https://example.com/page' });
    await new Promise((r) => setTimeout(r, 60));
    const post = w.fetchCalls.find((c) => c.url.includes('/api/download/direct'));
    assert.ok(post, '右键直链应调用 /api/download/direct');
    assert.equal(post.body.url, 'https://example.com/a.bin');
    assert.equal(post.body.referrer, 'https://example.com/page');
    assert.ok(w.calls.badges.some((b) => b.text === '↓'), '成功应显示下载徽标');
    ok('右键「用 CivitaiFreeTool 下载此链接」：直链提交并反馈');
  }

  // 6. 右键 C 站模型页：走 /api/download（模型解析），不走直链
  {
    const w = worker({ stored: { cft_config_v1: clone(DEFAULTS), cftConfigSyncedV1: clone(DEFAULTS) } });
    await w.ready();
    w.fireMenu({ menuItemId: 'cft-dl-direct', linkUrl: 'https://civitai.com/models/123?modelVersionId=456', pageUrl: 'https://civitai.com/' });
    await new Promise((r) => setTimeout(r, 80));
    const direct = w.fetchCalls.find((c) => c.url.includes('/api/download/direct'));
    assert.equal(direct, undefined, 'C 站模型页不应走直链下载');
    const modelPost = w.fetchCalls.find((c) => c.url.endsWith('/api/download') && c.method === 'POST');
    assert.ok(modelPost, 'C 站模型页应走 /api/download');
    assert.equal(modelPost.body.url, 'https://civitai.com/models/123?modelVersionId=456');
    ok('右键 C 站模型页：走模型解析提交');
  }

  console.log('PASSED ' + passed);
})().catch((e) => { console.error(e); process.exit(1); });
