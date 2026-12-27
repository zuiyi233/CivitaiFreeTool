// background.js —— SW 消息路由 + 批量提交 + offscreen 管理 + 写盘通道 + bridge 客户端（MV3 module）
// 上游 v1.3.0 能力：批量标签页提交（cft-batch-start/status/clear）+ tabs-common.js 抽取，完整保留；
// 归档助手 2.0 能力：CFT_* 信封路由 / ensureOffscreen / writeFile 降级 / bridge 客户端 / 一键归档入口，并接入新消息总线。
import './lib/util.js';
import './lib/civitai-api.js';
import './lib/scheduler.js';
import './lib/idb.js';
import './lib/history.js';
import './lib/config.js';
import './lib/log.js';
import './lib/model-status.js';
import './tabs-common.js';
import './lib/page-deps.js';
import './lib/tab-index.js';

const ext = typeof browser !== 'undefined' ? browser : chrome;
const MS = CFT.modelStatus;
const STATUS_KEY = MS.CACHE_KEY;
const STATUS_MAX_ITEMS = 500;      // 与桌面端 /api/model/status 的上限一致
const STATUS_DEDUPE_MS = 1500;     // popup 与多个页面同时刷新时合并成本机桥一次请求
const HISTORY_KEY = 'cftPageHistoryV1';
const HISTORY_MAX = 500;
const NOTIFIED_KEY = 'cftNotifiedTerminalsV1';
const NOTIFY_DEST_KEY = 'cftNotifyDestV1';
const TASK_WATCH_ALARM = 'cftTaskWatch';
const TASK_WATCH_DONE_KEY = 'cftTaskWatchDoneV1';
const TASK_WATCH_MAX_MS = 2 * 60 * 60 * 1000;   // 守望上限 2 小时，避免永久每分钟轮询
const TAB_INDEX_ALARM = 'cftTabIndex';
const TAB_INDEX_DEBOUNCE_MS = 1200;
const DEV_RELOAD_SEEN_KEY = 'cftDevReloadSeenV1';
const BRIDGE_CAPS_KEY = 'cftBridgeCapsV1';
const TAB_CLOSE_SAFETY = {skipPinned:true,skipActive:true,skipAudible:true,keepLastTab:true};
const BRIDGE = 'http://127.0.0.1:47531';
const CIVITAI_RE = /^https?:\/\/(www\.)?civitai\.(red|com)\/(api\/download\/)?models\//i;
const OFFSCREEN_URL = 'offscreen/archive-worker.html';
const RAW_SIZE_SOFTWARE_MAX = 32 * 1024 * 1024; // 软件通道原始大小上限
const RAW_SIZE_DOWNLOADS_MAX = 20 * 1024 * 1024; // downloads 降级上限
const ARCHIVE_CONFIG_TTL_MS = 30 * 1000; // getArchiveConfig 缓存 30s
const ARCHIVE_BATCH_MAX_ROWS = 500; // 批量归档上限（契约 8.1）
const ARCHIVE_BATCH_COLLECT_MS = 5000; // 逐页 collectPage 超时（契约 8.3）
// 软件写盘超时随体积放大：固定 15s 会把「慢盘上的合法大封面」误判成失败（桥侧 body 上限 128MB /
// 解码后 64MB，browser_bridge.py:36-37，比本扩展 32MB 原始上限宽松，放大超时不与服务器冲突）。
const SW_WRITE_TIMEOUT_BASE_MS = 15000;
const SW_WRITE_TIMEOUT_PER_MB_MS = 1500; // 每 1MB 原始数据追加，桥要解码 + 落盘
const SW_WRITE_TIMEOUT_MAX_MS = 60000; // 32MB 原始 → 15+48=63s 收口到 60s；sendBg 无宿主超时
const STORE = 'lastBatch';

// 批量提交状态（上游 v1.3.0）
let job = null, starting = false;
// 下载状态：批量归档运行期间让出工具栏徽章（归档进度优先），结束后从缓存补回
let _statusBatchRunning = false;
const _statusInflight = new Map();

function bgLog(lvl, msg, err) {
  try { CFT.log.log(lvl, 'bg', msg, err); } catch (_) {}
}

// 扩展环形日志上报：调用方只在本地写环，最多每 8 秒把最新 200 条推给本机桥一次。
// 桥侧还会再次脱敏/去重；旧桌面端没有该端点时静默失败，不影响任何按钮。
let _logSyncTimer = null;
function scheduleLogSync() {
  if (_logSyncTimer) return;
  _logSyncTimer = setTimeout(async () => {
    _logSyncTimer = null;
    try {
      const entries = CFT.log.read(200);
      if (!entries.length) return;
      await bridgeFetch('/api/ext/logs', { method: 'POST', body: { entries }, timeoutMs: 8000 });
    } catch (_) { /* 旧版桌面/桥离线：保留本地环，不重试风暴 */ }
  }, 8000);
}
try {
  const _rawLog = CFT.log.log;
  CFT.log.log = function () {
    const entry = _rawLog.apply(CFT.log, arguments);
    scheduleLogSync();
    return entry;
  };
} catch (_) {}
CFT.config.load().then(() => bgLog('info', 'background 启动，配置已加载')).catch(() => {});

// ---- 批量提交：上次批次恢复（上游 v1.3.0） ----
const ready = (async () => {
  const old = (await ext.storage.local.get(STORE))[STORE];
  if (old) {
    job = old;
    if (job.running) {
      job.running = false;
      for (const row of job.items) {
        if (row.status === 'sending') {row.status = 'uncertain'; row.msg = '提交中断，请先在 CFT 核对，避免重复下载';}
        else if (row.status === 'waiting') {row.status = 'failed'; row.msg = '尚未提交，可重新勾选';}
      }
      await save();
    }
  }
})();

// badge：ms 可选。缺省持久显示（批量 job 常驻徽标）；传 ms 则到时自动清除（归档反馈）
function badge(text, color, ms) {
  ext.action.setBadgeText({ text }).catch(() => {});
  ext.action.setBadgeBackgroundColor({ color }).catch(() => {});
  if (ms) setTimeout(() => { ext.action.setBadgeText({ text: '' }).catch(() => {}); }, ms);
}
async function save() { await ext.storage.local.set({ [STORE]: job }); }
async function post(url) {
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 12000);
  try {
    const res = await fetch(BRIDGE + '/api/download', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url, caps: ['bundle'] }), signal: ctrl.signal });
    const data = await res.json();
    if (!res.ok || !data.ok) return { status: 'failed', msg: data.msg || 'CFT 未接受请求' };
    // 已提交即标下载中：页面胶囊 / 弹层徽章不必等 CFT 解析入队
    await markSubmitted(url);
    return { status: 'sent', msg: submitResultMsg(data) };
  } catch (_) {
    // The server may have accepted it before the response was lost. Never retry implicitly.
    return { status: 'uncertain', msg: '未收到确认，请在 CFT 核对后再发送' };
  } finally { clearTimeout(timer); }
}
// 落点回显（新桌面端 /api/download 会带 dest_dir + routed）：老版本没有这两个字段时
// 文案逐字不变，避免"扩展升到新协议、桌面还是旧版"时列表行冒出看不出所以然的话。
// 注意：**绝不把 bundle 令牌写进 job/存储** —— 令牌是一次性落点凭据，行状态会被持久化到
// storage.local 并在重启后恢复，把令牌显示出来只会诱导用户复制一个已经无意义的字符串。
function submitResultMsg(data) {
  const d = data || {};
  const dest = String(d.dest_dir || '').trim();
  if (!dest) return '已提交，在 CFT 查看解析结果';
  return (d.routed === true ? '已提交，将按类型保存到 ' : '已提交，将保存到 ') + dest;
}
async function run() {
  try {
    // 多条走一次批次端点：127 条逐条 POST 会把 C 站元数据 API 打到 429。
    // 老桌面端没有该端点时（404/405）才退回逐条提交，绝不因一次网络错误重发。
    if (job.items.length > 1) {
      for (const row of job.items) row.status = 'sending';
      await save();
      const res = await bridgeFetch('/api/download/batch', {
        method: 'POST', timeoutMs: 30000,
        body: { urls: job.items.map((row) => row.url), label: '扩展批量提交' },
      });
      const data = res.data || {};
      if (res.status === 404 || res.status === 405) {
        for (const row of job.items) row.status = 'waiting';
        await save();
      } else if (res.httpOk && data.ok) {
        job.batchId = String(data.batch_id || '');
        for (const row of job.items) {
          row.status = 'sent';
          row.msg = '已提交批次 ' + (data.batch_id || '') + '，在 CFT 查看解析结果';
          try { await markSubmitted(row.url); } catch (_) {}
        }
        await save();
        return;
      } else {
        for (const row of job.items) {
          row.status = 'failed';
          row.msg = data.msg || ('批次提交失败（HTTP ' + res.status + '）');
        }
        await save();
        return;
      }
    }
    for (const row of job.items) {
      row.status = 'sending'; await save();
      Object.assign(row, await post(row.url)); await save();
      badge(String(job.items.filter(r => r.status === 'sent').length), '#0a84ff');
    }
  } catch (_) {
    for (const row of job.items) {
      if (row.status === 'sending') { row.status = 'uncertain'; row.msg = '提交中断，请在 CFT 核对'; }
      else if (row.status === 'waiting') { row.status = 'failed'; row.msg = '尚未提交'; }
    }
  } finally {
    job.running = false; await save();
    scheduleStatusBadges(300);
    const sent = job.items.filter(r => r.status === 'sent').length;
    badge(sent === job.items.length ? '✓' : '!', sent === job.items.length ? '#0a84ff' : '#c23d50');
    ext.action.setTitle({ title: `已提交 ${sent}/${job.items.length}，点击图标查看结果` }).catch(() => {});
  }
}
async function start(urls) {
  await ready;
  if (starting || job?.running) return { ok: false, msg: '上一批正在提交，请稍候', job };
  starting = true;
  try {
    if (!Array.isArray(urls) || !urls.length || urls.length > 500) return { ok: false, msg: '请勾选 1–500 个模型页' };
    const links = urls.map(CftTabs.modelLink);
    if (links.some(v => !v)) return { ok: false, msg: '含无效模型链接，未发送任何页面' };
    const completedKeys = [...new Set([...(job?.completedKeys || []), ...(job?.items || []).filter(r => ['sent', 'uncertain'].includes(r.status)).map(r => r.key)])];
    const items = [...new Map(links.map(v => [v.key, { ...v, status: 'waiting', msg: '' }])).values()].filter(r => !completedKeys.includes(r.key));
    if (!items.length) return { ok: false, msg: '这些页面已提交或待核对；如确需再次发送，请先清除提交记录' };
    job = { id: Date.now().toString(), running: true, completedKeys, items };
    await save();
    ensureTaskWatch(true);
    void run();
    return { ok: true, job };
  } finally { starting = false; }
}

// ---- 通用 bridge 请求（GET/POST，超时抛错，调用方处理） ----
async function bridgeFetch(path, opts) {
  const o = opts || {};
  const ctrl = new AbortController();
  const timer = setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, o.timeoutMs || 10000);
  try {
    const res = await fetch(BRIDGE + path, {
      method: o.method || 'GET',
      headers: o.body ? { 'Content-Type': 'application/json' } : undefined,
      body: o.body ? JSON.stringify(o.body) : undefined,
      signal: ctrl.signal,
    });
    const data = await res.json().catch(() => ({}));
    return { httpOk: res.ok, status: res.status, data };
  } finally {
    clearTimeout(timer);
  }
}

// ---- 收集模式：显式「开始收集 → 浏览 → 完成收集并提交」的一次会话 ----
// 只记录 C 站模型页的 URL/标题/模型 ID（与标签页索引同一份只读信息）；收集期间索引带
// collecting:true，桌面端据此不把新标签页放进待确认列表，完成时由 /api/ext/tabs/collect 整体提交。
const COLLECT_KEY = 'cftCollectSession';
let collectCache = null;
async function readCollectSession() {
  if (collectCache) return collectCache;
  try {
    const raw = await ext.storage.local.get(COLLECT_KEY);
    const s = raw && raw[COLLECT_KEY];
    collectCache = s && s.active === true && typeof s === 'object' ? s : null;
  } catch (_) { collectCache = null; }
  return collectCache;
}
async function writeCollectSession(session) {
  collectCache = session && session.active === true ? session : null;
  try {
    if (collectCache) await ext.storage.local.set({ [COLLECT_KEY]: collectCache });
    else await ext.storage.local.remove(COLLECT_KEY);
  } catch (_) {}
}
function collectAddTabs(session, tabs) {
  const items = session.items && typeof session.items === 'object' ? session.items : {};
  const now = Date.now();
  for (const tab of tabs || []) {
    const link = CftTabs && typeof CftTabs.modelLink === 'function' ? CftTabs.modelLink(tab && tab.url) : null;
    if (!link) continue;
    const title = CftTabs.cleanTitle(tab.title, 'Civitai 模型');
    const prev = items[link.id];
    if (!prev) items[link.id] = { modelId: link.id, url: link.url, title, first_seen: now };
    else if (title && title !== 'Civitai 模型') prev.title = title;
  }
  session.items = items;
  return session;
}
async function collectSnapshot(session) {
  try {
    const tabs = await ext.tabs.query({});
    collectAddTabs(session, tabs);
  } catch (_) {}
  return session;
}
function collectStatusPayload(session) {
  const items = session && session.items ? Object.values(session.items) : [];
  return { ok: true, active: !!(session && session.active), started_at: (session && session.started_at) || 0,
    count: items.length, items: items.slice(0, 500) };
}
async function handleCollectStart() {
  const session = { active: true, started_at: Date.now(), items: {} };
  await collectSnapshot(session);
  await writeCollectSession(session);
  scheduleTabIndexPush(200);
  return collectStatusPayload(session);
}
async function handleCollectStatus() {
  return collectStatusPayload(await readCollectSession());
}
async function handleCollectCancel() {
  await writeCollectSession(null);
  scheduleTabIndexPush(200);
  return { ok: true, active: false, started_at: 0, count: 0, items: [] };
}
async function handleCollectFinish() {
  const session = await readCollectSession();
  if (!session) return { ok: false, msg: '当前没有进行中的收集' };
  await collectSnapshot(session);
  const items = Object.values(session.items || {});
  if (!items.length) return { ok: false, msg: '本次收集没有模型标签页', count: 0 };
  const urls = items.map((x) => x.url);
  const titles = {};
  for (const x of items) { titles[x.url] = x.title; titles[x.modelId] = x.title; }
  const res = await bridgeFetch('/api/ext/tabs/collect', { method: 'POST', body: { urls, titles }, timeoutMs: 180000 });
  if (!res.httpOk || !res.data || typeof res.data !== 'object') {
    return { ok: false, msg: (res.data && res.data.msg) || ('桌面端未接受收集结果（HTTP ' + res.status + '）'), count: items.length };
  }
  await writeCollectSession(null);
  scheduleTabIndexPush(200);
  return Object.assign({}, res.data, {
    ok: true, accepted: true, count: items.length,
    added: Number(res.data.added) || 0, skipped: Number(res.data.skipped) || 0,
    failed: Number(res.data.failed) || 0, msg: String(res.data.msg || ''),
  });
}

// ---- 打开的模型页索引：只读上报给本机桥（契约见 docs/browser-tabs-bridge.md） ----
// 只使用 tabs 的 title/url/id；不读页面正文、Cookie、API Key，也不上报非 C 站页面。
let tabIndexTimer = null, tabIndexInFlight = false, tabIndexAgain = false;
let pendingCloseResult = null;
function scheduleTabIndexPush(delay) {
  if (tabIndexTimer) clearTimeout(tabIndexTimer);
  tabIndexTimer = setTimeout(() => {
    tabIndexTimer = null;
    void pushTabIndex();
  }, Math.max(150, Number(delay) || TAB_INDEX_DEBOUNCE_MS));
}
async function pushTabIndex() {
  if (!CftTabIndex || typeof CftTabIndex.buildPayload !== 'function') return;
  if (tabIndexInFlight) { tabIndexAgain = true; return; }
  tabIndexInFlight = true;
  try {
    const tabs = await ext.tabs.query({});
    const source = 'chrome-extension';
    const sentCloseResult = pendingCloseResult;
    const payload = CftTabIndex.buildPayload(tabs, {
      source, extVersion: extensionVersion(), commandResult: sentCloseResult,
    });
    const collectSession = await readCollectSession();
    if (collectSession) {
      const before = Object.keys(collectSession.items || {}).length;
      collectAddTabs(collectSession, tabs);
      if (Object.keys(collectSession.items || {}).length !== before) await writeCollectSession(collectSession);
      payload.collecting = true;
    }
    const res = await bridgeFetch('/api/ext/tabs', { method: 'POST', body: payload, timeoutMs: 5000 });
    try {
      const caps = res && res.data && res.data.bridge;
      await ext.storage.local.set({ [BRIDGE_CAPS_KEY]: caps && typeof caps === 'object'
        ? { protocol: Number(caps.protocol) || 1, features: Array.isArray(caps.features) ? caps.features.slice(0, 32) : [] }
        : { protocol: 1, features: [] } });
    } catch (_) { /* 能力提示是增强项，写不进去不影响索引 */ }
    if (sentCloseResult && pendingCloseResult === sentCloseResult) pendingCloseResult = null;
    await maybeDevReload(res);
    await maybeCloseTabs(res);
  } catch (_) {
    // 桌面端未启动/端口未开：下次标签页事件或心跳再试；不要把 URL 写进日志
  } finally {
    tabIndexInFlight = false;
    if (tabIndexAgain) { tabIndexAgain = false; scheduleTabIndexPush(300); }
  }
}
function ensureTabIndexAlarm() {
  if (!ext.alarms) return;
  try { ext.alarms.create(TAB_INDEX_ALARM, { periodInMinutes: 1 }); } catch (_) {}
}

function extensionVersion() {
  try {
    const manifest = ext.runtime && typeof ext.runtime.getManifest === 'function'
      ? ext.runtime.getManifest() : null;
    const version = manifest && manifest.version ? String(manifest.version) : '';
    return /^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$/.test(version) ? version : '';
  } catch (_) { return ''; }
}

// 开发态重载：桥在索引上报的响应里带 dev_reload_at；只认新时间戳，存 storage 防重载循环。
async function maybeDevReload(resp) {
  const at = Number(resp && resp.data && resp.data.dev_reload_at) || 0;
  if (!at) return;
  let seen = 0;
  try {
    const saved = await ext.storage.local.get(DEV_RELOAD_SEEN_KEY);
    seen = Number(saved && saved[DEV_RELOAD_SEEN_KEY]) || 0;
  } catch (_) { return; }
  if (at <= seen) return;
  try { await ext.storage.local.set({ [DEV_RELOAD_SEEN_KEY]: at }); } catch (_) { return; }
  try { ext.runtime.reload(); } catch (_) {}
}

// 关闭/重开标签页：桥在索引上报的响应里带显式指令；执行前再复核 URL 与安全阀。
// 不认标题/模型名，不在名单里的标签页一概不碰；置顶、当前激活、正在发声、窗口最后一页默认跳过。
async function maybeCloseTabs(resp) {
  const cmd = CftTabIndex && typeof CftTabIndex.parseCloseCommand === 'function'
    ? CftTabIndex.parseCloseCommand(resp && resp.data) : null;
  if (!cmd) return;
  if (cmd.kind === 'reopen') {
    const opened = [];
    for (const row of cmd.rows || []) {
      try {
        const props = { url: row.url, active: false };
        if (row.windowId) props.windowId = row.windowId;
        const tab = await ext.tabs.create(props);
        if (tab && Number.isInteger(tab.id)) opened.push(tab.id);
      } catch (_) { /* 窗口已关/URL 被浏览器拒绝：不扩大影响范围 */ }
    }
    pendingCloseResult = { id: cmd.id, closed: [], skipped: [], failed: [], opened };
    scheduleTabIndexPush(400);
    return;
  }
  const result = { id: cmd.id, closed: [], skipped: [], failed: [], opened: [] };
  const safety = Object.assign({}, TAB_CLOSE_SAFETY, cmd.safety && typeof cmd.safety === 'object' ? cmd.safety : {});
  for (const tabId of cmd.tabIds) {
    let tab = null;
    try { tab = await ext.tabs.get(tabId); }
    catch (_) { result.skipped.push({ tabId, reason: 'gone' }); continue; }
    if (!tab || !CftTabIndex.isCivitaiSite(tab.url)) {
      result.skipped.push({ tabId, reason: 'not_civitai' });
      continue;
    }
    if (!cmd.force) {
      if (safety.skipPinned && tab.pinned) { result.skipped.push({ tabId, reason: 'pinned' }); continue; }
      if (safety.skipActive && tab.active) { result.skipped.push({ tabId, reason: 'active' }); continue; }
      if (safety.skipAudible && tab.audible) { result.skipped.push({ tabId, reason: 'audible' }); continue; }
      if (safety.keepLastTab) {
        try {
          const siblings = await ext.tabs.query({ windowId: tab.windowId });
          if ((siblings || []).length <= 1) { result.skipped.push({ tabId, reason: 'last_tab' }); continue; }
        } catch (_) { /* 查询失败不阻断，但不会因此误关；继续走 remove */ }
      }
    }
    try { await ext.tabs.remove(tabId); result.closed.push(tabId); }
    catch (_) { result.failed.push({ tabId, reason: 'remove_failed' }); }
  }
  pendingCloseResult = result;
  scheduleTabIndexPush(400);   // 立刻回传回执 + 新索引：关掉的页要尽快从索引里消失
}

// ---- 下载状态：缓存 / 查询 / 徽章（契约见 docs/extension-model-status.md） ----
async function readStatusCache() {
  try {
    const raw = await ext.storage.local.get(STATUS_KEY);
    return MS.sanitizeCache(raw ? raw[STATUS_KEY] : null);
  } catch (_) { return MS.sanitizeCache(null); }
}
async function writeStatusCache(cache) {
  try { await ext.storage.local.set({ [STATUS_KEY]: cache }); } catch (_) { /* 存储满/权限变化都不影响下载 */ }
}
function uniqueStatusItems(items) {
  const map = new Map();
  for (const raw of items || []) {
    const it = MS.buildItem(raw);
    if (!it.modelId && !it.versionId && !it.url) continue;
    const key = MS.keyOf(it.modelId, it.versionId) || it.key;
    if (!key) continue;
    if (!map.has(key)) map.set(key, Object.assign({}, it, { key }));
  }
  return Array.from(map.values()).slice(0, STATUS_MAX_ITEMS);
}
// 本机桥失败要区分「没开 CFT」和「CFT 太旧没有这个端点」：两者动作不同
async function queryBridgeStatus(items) {
  let r;
  try {
    r = await bridgeFetch('/api/model/status', {
      method: 'POST', timeoutMs: 6000,
      body: { items: items.map((i) => ({
        model_id: i.modelId, version_id: i.versionId, url: i.url,
        ...(Array.isArray(i.hashes) && i.hashes.length ? { hashes: i.hashes } : {}),
      })), include_updates: true },
    });
  } catch (_) {
    return MS.offlineResponse(items, { error: '未连接 CFT' });
  }
  if (r.httpOk && r.data && r.data.ok) return MS.normalizeResponse(r.data, { items });
  if (r.status === 404) {
    return MS.offlineResponse(items, {
      offline: false,
      error: '桌面端版本过旧，不支持下载状态查询（需 CFT 2.7.0 及以上）',
      reason: '桌面端版本过旧，不支持下载状态查询（需 CFT 2.7.0 及以上）',
    });
  }
  return MS.offlineResponse(items, { error: (r.data && (r.data.msg || r.data.error)) || ('HTTP ' + r.status) });
}
// 只读缓存：没有条目也要给出 unknown，不能因为“没查过”就显示成未下载
function statusFromCache(items, cache, now) {
  const out = [], byKey = {};
  for (const req of items) {
    const key = MS.keyOf(req.modelId, req.versionId) || req.key;
    const prev = MS.getEntry(cache, req.modelId, req.versionId);
    const entry = prev || MS.normalizeItem(
      { state: 'unknown', reason: '扩展里还没有这个模型的状态缓存，点「刷新」查询 CFT' },
      { now, keyHint: key, seenUrls: req.url ? [req.url] : [] });
    entry.key = entry.key || key;
    out.push(entry); byKey[entry.key] = entry;
  }
  return { ok: true, items: out, byKey, cacheAt: cache.savedAt || 0, library: {}, updates: {}, offline: false, cachedOnly: true };
}
function queryStatusOnce(items, force) {
  const sig = items.map((i) => i.key + ':' + i.modelId + ':' + i.versionId).sort().join('|');
  const now = Date.now();
  const hit = _statusInflight.get(sig);
  // 主动刷新（用户点刷新/离线后重试）必须真的再打一次桥；dedupe 只服务并发的自动查询
  if (!force && hit && now - hit.at < STATUS_DEDUPE_MS) return hit.promise;
  const promise = queryBridgeStatus(items).finally(() => {
    setTimeout(() => {
      const cur = _statusInflight.get(sig);
      if (cur && cur.promise === promise) _statusInflight.delete(sig);
    }, STATUS_DEDUPE_MS);
  });
  _statusInflight.set(sig, { at: now, promise });
  return promise;
}
// 桥没开着（或桌面端太旧）时，离线占位不该盖掉上次已知状态：徽章与胶囊继续显示缓存里
// 那一版结论，只额外打「离线」标记——把"没查到"说成"未下载/未知"是这套口径最不能犯的错。
function entryForItem(it, result, cache) {
  const key = MS.keyOf(it.modelId, it.versionId) || it.key;
  const fresh = (result && result.byKey && (result.byKey[key] || result.byKey[it.key])) || null;
  const cached = MS.getEntry(cache, it.modelId, it.versionId);
  const degraded = !result || result.ok === false || result.offline === true;
  if (cached && degraded && fresh) return Object.assign({}, cached, { offline: true });
  return fresh || cached || null;
}
async function applyBadge(tabId, entry, offline) {
  if (_statusBatchRunning || !Number.isFinite(Number(tabId))) return;
  const lab = entry ? MS.labelOf(entry, { offline: offline === true || entry.offline === true }) : null;
  try {
    await ext.action.setBadgeText({ tabId, text: lab ? lab.badge : '' });
    if (lab) await ext.action.setBadgeBackgroundColor({ tabId, color: lab.color });
    await ext.action.setTitle({
      tabId,
      title: lab ? (lab.label + (lab.detail ? ' · ' + lab.detail : '') + '\n' + lab.title) : 'CivitaiFreeTool 一键下载',
    });
  } catch (_) { /* 标签已关 / 浏览器不支持 tabId 徽章：跳过 */ }
}
async function applyBadgesForItems(items, result, cache) {
  const byTab = new Map();
  for (const it of items) {
    const tid = Number(it.tabId);
    if (!Number.isFinite(tid) || byTab.has(tid)) continue;
    byTab.set(tid, entryForItem(it, result, cache));
  }
  const offline = !!(result && result.offline);
  await Promise.all(Array.from(byTab.entries()).map(([tid, entry]) => applyBadge(tid, entry, offline)));
}
// popup 批量刷新后把状态推给页面胶囊：页面不用再多打一轮本机桥
async function pushStatusToTabs(items, result, cache) {
  const byTab = new Map();
  for (const it of items) {
    const tid = Number(it.tabId);
    if (!Number.isFinite(tid) || byTab.has(tid)) continue;
    const entry = entryForItem(it, result, cache);
    if (entry) byTab.set(tid, entry);
  }
  await Promise.all(Array.from(byTab.entries()).map(async ([tabId, entry]) => {
    try {
      await chrome.tabs.sendMessage(tabId, { __cft: true, to: 'content', type: 'modelStatusPush', payload: { entry } });
    } catch (_) { /* 页面没有 content script（非模型页/未刷新） */ }
  }));
}
async function reapplyStatusBadges() {
  if (_statusBatchRunning) return;
  const cache = await readStatusCache();
  let tabs = [];
  try { tabs = await ext.tabs.query({}); } catch (_) { return; }
  for (const tab of tabs) {
    const link = CftTabs.modelLink(tab && tab.url);
    if (!link) continue;
    const entry = MS.getEntry(cache, link.id, link.version);
    if (entry) await applyBadge(tab.id, entry);
  }
}
async function clearStatusBadges() {
  let tabs = [];
  try { tabs = await ext.tabs.query({}); } catch (_) { return; }
  await Promise.all(tabs.map((tab) => {
    if (!CftTabs.modelLink(tab && tab.url)) return Promise.resolve();
    return ext.action.setBadgeText({ tabId: tab.id, text: '' }).catch(() => {});
  }));
}
// 批量提交/归档会连续写很多条状态：把徽章重算合并成一次，别每条都遍历全部标签
let _statusBadgeTimer = null;
function scheduleStatusBadges(delayMs) {
  if (_statusBadgeTimer) return;
  _statusBadgeTimer = setTimeout(() => {
    _statusBadgeTimer = null;
    void reapplyStatusBadges();
  }, Math.max(50, Number(delayMs) || 300));
}

// 免点击自动显示：后台自己把已打开的模型页查一遍，点亮徽章并把状态推给页面。
// 缺了这一步就只有"打开弹层"才会填缓存，用户看到的正是"页面没状态、必须点图标"。
const STATUS_HEARTBEAT_ALARM = 'cft-status-heartbeat';
const STATUS_TAB_LIMIT = 60;   // 一次最多查这么多标签；桥侧上限 500，这里先按实际用量收口
let _statusRefreshInFlight = null;
const _diagState = {
  startedAt: Date.now(), lastRefreshAt: 0, lastRefreshOk: null, lastRefreshReason: '',
  lastRefreshCount: 0, lastRefreshQueried: 0, lastRefreshTabs: 0,
};
function noteRefreshDiag(out, reason) {
  try {
    _diagState.lastRefreshAt = Date.now();
    _diagState.lastRefreshOk = !out || out.ok !== false;
    _diagState.lastRefreshReason = (out && out.reason) || reason || '';
    _diagState.lastRefreshCount = Number(out && out.count) || 0;
    _diagState.lastRefreshQueried = Number(out && out.queried) || 0;
    _diagState.lastRefreshTabs = Number(out && out.tabs) || 0;
  } catch (_) {}
}

function ensureStatusAlarm() {
  if (!ext.alarms) return;
  try { ext.alarms.create(STATUS_HEARTBEAT_ALARM, { periodInMinutes: 2 }); } catch (_) {}
}

function collectOpenModelTabs() {
  return ext.tabs.query({}).then((tabs) => {
    const out = [];
    for (const tab of tabs || []) {
      if (!tab || tab.discarded || !Number.isFinite(Number(tab.id))) continue;
      const link = CftTabs.modelLink(tab.url || '');
      if (!link || !link.id) continue;
      out.push({
        tabId: tab.id,
        modelId: link.id,
        versionId: link.version || '',
        key: MS.keyOf(link.id, link.version || ''),
        // 发清洗过的链接，不发标签页原始 URL：原始地址里可能带着 token 之类的追踪参数
        url: link.url || '',
      });
      if (out.length >= STATUS_TAB_LIMIT) break;
    }
    return out;
  }).catch(() => []);
}

function refreshOpenTabsStatus(reason) {
  if (_statusRefreshInFlight) return _statusRefreshInFlight;
  return collectOpenModelTabs().then((items) => {
    if (!items.length) {
      const emptyOut = { ok: true, count: 0, reason: reason || '' };
      noteRefreshDiag(emptyOut, reason);
      return emptyOut;
    }
    const run = readStatusCache().then(async (cache) => {
      const now = Date.now();
      // 心跳只查过期/缺失的模型；同模型多标签去重，结果合并回状态缓存（storage 变更会通知各标签页）
      const queryByKey = new Map();
      for (const it of items) {
        if (queryByKey.has(it.key)) continue;
        const entry = MS.getEntry(cache, it.modelId, it.versionId);
        if (MS.isStale(entry, now)) queryByKey.set(it.key, it);
      }
      const queryItems = Array.from(queryByKey.values());
      if (!queryItems.length) {
        return { ok: true, count: items.length, queried: 0,
          reason: reason || '', skippedFresh: items.length };
      }
      const result = await queryStatusOnce(queryItems);
      const merged = MS.mergeCache(cache, result, { items: queryItems, now });
      const nextCache = merged.cache;
      await writeStatusCache(nextCache);
      const touched = new Set(queryItems.map((it) => it.key));
      const staleTabs = items.filter((it) => touched.has(it.key));
      await Promise.all([
        applyBadgesForItems(staleTabs, result, nextCache),
        pushStatusToTabs(staleTabs, result, nextCache),
      ]);
      return { ok: true, count: items.length, queried: queryItems.length,
        tabs: staleTabs.length, reason: reason || '' };
    });
    _statusRefreshInFlight = run.catch(() => ({ ok: false, count: items.length, reason: reason || '' }))
      .then((out) => { _statusRefreshInFlight = null; noteRefreshDiag(out, reason); return out; });
    return _statusRefreshInFlight;
  });
}

// 注入面收得很紧：只用 chrome.scripting 把 manifest 自己声明过的文件注回已匹配的 C 站页面，
// 不注入任意代码、不注入站外页面、不碰休眠标签（它们唤醒时走正常声明式注入）。
function contentScriptSpecs() {
  let manifest = null;
  try { manifest = ext.runtime.getManifest(); } catch (_) { return []; }
  return (manifest && manifest.content_scripts || []).map((cs) => ({
    matches: (cs && cs.matches) || [],
    js: (cs && cs.js) || [],
    css: (cs && cs.css) || [],
  }));
}

function urlMatchesPattern(pattern, url) {
  const source = String(pattern || '').replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*');
  if (!source) return false;
  try { return new RegExp('^' + source + '$').test(String(url || '')); } catch (_) { return false; }
}

function matchSpecFor(specs, url) {
  for (const spec of specs) {
    if (!spec.js.length) continue;
    for (const pattern of spec.matches) {
      if (urlMatchesPattern(pattern, url)) return spec;
    }
  }
  return null;
}

// 先探一下页面里有没有接收者：有就不重复注入，没有才补
function hasContentScript(tabId) {
  return ext.tabs.sendMessage(tabId, { __cft: true, to: 'content', type: 'ping' })
    .then(() => true)
    .catch(() => false);
}

// 并发合并：SW 启动的 bootWake 与 onInstalled/onStartup 可能几乎同时触发补注，
// 两轮 ping 在脚本还没注册监听时都会失败，于是同一页面被注两遍。合并成一次执行，
// 页面侧文件另有幂等保护（lib/log.js 用 CFT.log 哨兵挡住重复求值）。
let _reinjectInFlight = null;
function reinjectContentScripts() {
  if (_reinjectInFlight) return _reinjectInFlight;
  _reinjectInFlight = reinjectContentScriptsOnce().then(
    (result) => { _reinjectInFlight = null; return result; },
    (error) => { _reinjectInFlight = null; throw error; },
  );
  return _reinjectInFlight;
}

function reinjectContentScriptsOnce() {
  if (!ext.scripting || typeof ext.scripting.executeScript !== 'function') {
    return Promise.resolve({ ok: false, reason: 'no-scripting-api', injected: 0, skipped: 0, failed: 0 });
  }
  const specs = contentScriptSpecs();
  return ext.tabs.query({}).then((tabs) => {
    let injected = 0, skipped = 0, failed = 0;
    const chain = [];
    for (const tab of tabs || []) {
      if (!tab || tab.discarded || !Number.isFinite(Number(tab.id)) || !tab.url) continue;
      const spec = matchSpecFor(specs, tab.url);
      if (!spec) continue;
      const tabId = tab.id;
      chain.push(hasContentScript(tabId).then((alive) => {
        if (alive) { skipped += 1; return null; }
        return ext.scripting.executeScript({ target: { tabId }, files: spec.js })
          .then(() => {
            if (spec.css.length && ext.scripting.insertCSS) {
              return ext.scripting.insertCSS({ target: { tabId }, files: spec.css });
            }
            return null;
          })
          .then(() => { injected += 1; })
          .catch(() => { failed += 1; });
      }));
    }
    return Promise.all(chain).then(() => ({ ok: true, injected, skipped, failed }));
  }).catch(() => ({ ok: false, reason: 'query-failed', injected: 0, skipped: 0, failed: 0 }));
}

// 重载/更新后：先把脚本补回已有页面，再查一遍状态；两步都失败也不影响用户手动刷新。
// 与 bootWake 的分工：这里不设短时去重——重复一轮只是"再 ping 一次"（页面已有脚本会被跳过），
// 状态查询另有 1.5 秒合并窗口；而"重复唤醒白打桥"由 bootWake 的闹钟/时间戳判据挡住。
function wakeOpenTabs(reason) {
  return reinjectContentScripts()
    .then(() => refreshOpenTabsStatus(reason))
    .catch(() => ({ ok: false, reason }));
}

// SW 每次醒来都把状态心跳登记好，并且判断"这是不是一次冷启动"。
// 为什么要在模块级做：chrome.runtime.reload()（开发态重载就是它）之后 Chrome 不一定
// 再把 onInstalled 交给新的 SW，只等事件把 SW 唤醒；只挂在 onInstalled/onStartup 上的话，
// "重载后补回脚本"这条链就永远不会跑——正是用户看到的"必须刷新页面"。
const BOOT_WAKE_KEY = 'cftBootWakeAtV1';
const BOOT_WAKE_MIN_MS = 90 * 1000;   // 90 秒内的重复唤醒不补整轮
function bootWake() {
  ensureStatusAlarm();
  const probeAlarm = ext.alarms && typeof ext.alarms.getAll === 'function'
    ? ext.alarms.getAll().then((all) => (all || []).some((a) => a && a.name === STATUS_HEARTBEAT_ALARM))
      .catch(() => true)
    : Promise.resolve(true);
  return Promise.all([probeAlarm, ext.storage.local.get(BOOT_WAKE_KEY)]).then(([hasAlarm, saved]) => {
    const now = Date.now();
    const last = Number(saved && saved[BOOT_WAKE_KEY]) || 0;
    // 心跳没了＝刚被重载/更新过（Chrome 会清掉闹钟）；时间戳过期＝浏览器重启后第一次醒
    if (hasAlarm && now - last < BOOT_WAKE_MIN_MS) return { ok: true, skipped: true };
    try { ext.storage.local.set({ [BOOT_WAKE_KEY]: now }); } catch (_) { /* 写不进去也要继续补 */ }
    return wakeOpenTabs('boot');
  }).catch(() => ({ ok: false }));
}

function idsFromUrl(url, pageUrl) {
  const link = CftTabs.modelLink(pageUrl || url || '');
  let modelId = link ? link.id : '';
  let versionId = link ? (link.version || '') : '';
  const m = /\/api\/download\/models\/([1-9]\d*)/i.exec(String(url || ''));
  if (m) versionId = m[1];
  if (!modelId) {
    const mm = /\/models\/([1-9]\d*)/i.exec(String(url || ''));
    if (mm) modelId = mm[1];
  }
  return { modelId, versionId };
}
// 提交成功即标「下载中」：CFT 解析/入队前的这几十秒也要有反馈，而不是仍显示“未下载”
async function markSubmitted(url, pageUrl) {
  const ids = idsFromUrl(url, pageUrl);
  if (!ids.modelId && !ids.versionId) return;
  const cache = await readStatusCache();
  const now = Date.now();
  const seen = new Set();
  if (pageUrl) seen.add(pageUrl);
  const make = (key, versionId) => {
    const prev = cache.entries[key] || {};
    const urls = new Set([...(Array.isArray(prev.seenUrls) ? prev.seenUrls : []), ...seen]);
    const entry = Object.assign({}, prev, {
      key, modelId: ids.modelId, versionId,
      state: 'downloading', matched: versionId ? 'version' : 'model',
      versionMatched: !!versionId,
      download: { status: 'pending', progress: 0, version_matched: !!versionId, task_count: 1, filename: '', dest_dir: '' },
      local: prev.local || null, localVersions: prev.localVersions || [],
      update: prev.update || null, history: prev.history || null,
      reason: '已提交到 CFT，等待解析/入队',
      checkedAt: now, seenAt: now, seenUrls: Array.from(urls).slice(-5),
      offline: false, libraryReady: true, libraryScanning: false,
      updatesCheckedAt: prev.updatesCheckedAt || 0,
    });
    cache.entries[key] = entry;
    return entry;
  };
  make(MS.keyOf(ids.modelId, ids.versionId) || ('model:' + ids.modelId), ids.versionId);
  if (ids.modelId) make('model:' + ids.modelId, '');
  await writeStatusCache(cache);
  scheduleStatusBadges(300);
}
async function handleModelStatusQuery(payload, sender) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const senderTab = sender && sender.tab && Number.isFinite(Number(sender.tab.id)) ? Number(sender.tab.id) : null;
  const raw = Array.isArray(p.items) ? p.items : [];
  const items = [];
  for (const row of raw) {
    const item = MS.buildItem(row, row && row.tabId != null ? row.tabId : senderTab);
    if (!item.modelId && !item.versionId && !item.url) continue;
    items.push(item);
  }
  const uniq = uniqueStatusItems(items);
  if (!uniq.length) {
    return { ok: true, items: [], byKey: {}, cacheAt: 0, offline: false, library: {}, updates: {}, error: '' };
  }
  const cache = await readStatusCache();
  const now = Date.now();
  const mode = p.refresh === true ? 'force' : (p.refresh === false ? 'cache' : 'auto');
  const need = mode === 'force' || (mode === 'auto' && uniq.some((it) => MS.isStale(MS.getEntry(cache, it.modelId, it.versionId), now)));
  let result;
  if (need) {
    result = await queryStatusOnce(uniq, mode === 'force');
  } else {
    result = statusFromCache(uniq, cache, now);
  }
  let nextCache = cache;
  if (!result.cachedOnly) {
    const merged = MS.mergeCache(cache, result, { items: uniq, now });
    nextCache = merged.cache;
    await writeStatusCache(nextCache);
    if (result.ok === false) {
      // 离线/旧桌面端：返回给界面的应是“上次已知状态 + offline”，不是离线占位的 unknown
      const items2 = uniq.map((req) => nextCache.entries[MS.keyOf(req.modelId, req.versionId) || req.key]
        || MS.getEntry(nextCache, req.modelId, req.versionId) || result.byKey[req.key]).filter(Boolean);
      const byKey2 = {};
      for (const e of items2) byKey2[e.key] = e;
      result = Object.assign({}, result, { items: items2, byKey: byKey2 });
    }
  }
  // 列表页一次查多个模型，没有单一模型身份：不写工具栏徽章、不推页面胶囊
  const wantBadge = p.badge !== false;
  if (wantBadge) {
    await applyBadgesForItems(items, result, nextCache);
    if (!result.cachedOnly) await pushStatusToTabs(items, result, nextCache);
  }
  return {    ok: true, items: result.items, byKey: result.byKey,
    cacheAt: result.cacheAt || nextCache.savedAt || 0,
    cachedOnly: !!result.cachedOnly, offline: !!result.offline,
    library: result.library || {}, updates: result.updates || {},
    error: result.error || '',
  };
}
async function handleModelTrialSet(payload) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const path = String(p.path || '').trim();
  if (!path) return { ok: false, msg: '缺少本地模型路径' };
  const done = p.done !== false;
  let r;
  try {
    r = await bridgeFetch('/api/model/trial', {
      method: 'POST', timeoutMs: 6000, body: { path, done },
    });
  } catch (_) {
    return { ok: false, msg: 'CFT 未连接，无法保存试跑标记' };
  }
  const d = r.data || {};
  if (r.status === 404) return { ok: false, msg: '桌面端版本过旧，不支持试跑标记（需升级 CFT）' };
  if (r.status === 503) return { ok: false, msg: d.msg || '桌面端试跑标记服务未就绪，请升级 CFT' };
  if (!(r.httpOk && d.ok)) return { ok: false, msg: d.msg || ('保存试跑标记失败（HTTP ' + r.status + '）') };
  const now = Date.now();
  const cache = await readStatusCache();
  const updated = MS.updateTrialInCache(cache, path, done, Number(d.marked_at) || 0, now);
  await writeStatusCache(updated.cache);
  const entries = {};
  for (const key of updated.touched) if (updated.cache.entries[key]) entries[key] = updated.cache.entries[key];
  return { ok: true, path, done, marked_at: Number(d.marked_at) || 0, entries, touched: updated.touched };
}
async function handleModelStatusCache(payload) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const cache = await readStatusCache();
  if (p.modelId != null || p.versionId != null) {
    const entry = MS.getEntry(cache, p.modelId, p.versionId);
    return { ok: true, at: cache.savedAt || 0, entries: entry ? { [entry.key]: entry } : {} };
  }
  const keys = Array.isArray(p.keys) ? new Set(p.keys.map(String)) : null;
  if (!keys) return { ok: true, at: cache.savedAt || 0, entries: cache.entries };
  const entries = {};
  for (const key of keys) if (cache.entries[key]) entries[key] = cache.entries[key];
  return { ok: true, at: cache.savedAt || 0, entries };
}

// ---- 常驻下载队列 HUD：所有页面共用一份短缓存，多个标签不会各自打桥 ----
const QUEUE_HUD_TTL_MS = 1500;
let _queueHudCache = null;
let _queueHudInFlight = null;
function _queueHudNumber(v) {
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? n : 0;
}
async function handleQueueHudQuery(payload) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const now = Date.now();
  if (!p.force && _queueHudCache && now - _queueHudCache.at < QUEUE_HUD_TTL_MS) return _queueHudCache;
  if (_queueHudInFlight) return _queueHudInFlight;
  const run = (async () => {
    let r;
    try {
      r = await bridgeFetch('/api/rpc', { method: 'POST', timeoutMs: 3500,
        body: { method: 'get_tasks', args: [] } });
    } catch (_) {
      return { ok: false, offline: true, at: now, error: 'CFT 未连接', tasks: [], counts: {} };
    }
    if (!(r.httpOk && r.data && !r.data.error && Array.isArray(r.data.result))) {
      return { ok: false, offline: true, at: now,
        error: String((r.data && (r.data.error || r.data.msg)) || ('HTTP ' + (r.status || 0))),
        tasks: [], counts: {} };
    }
    const raw = r.data.result || [];
    const counts = { pending: 0, downloading: 0, retrying: 0, paused: 0, error: 0, done: 0, other: 0 };
    const active = [];
    for (const t of raw) {
      if (!t || typeof t !== 'object') continue;
      const status = String(t.status || '').toLowerCase() || 'pending';
      if (status in counts) counts[status] += 1; else counts.other += 1;
      if (['done', 'error', 'canceled'].includes(status)) continue;
      if (active.length >= 20) continue;
      active.push({
        id: String(t.id || t.task_id || '').slice(0, 64),
        filename: String(t.filename || t.name || '下载任务').replace(/\s+/g, ' ').trim().slice(0, 160),
        status: status.slice(0, 16),
        progress: Math.max(0, Math.min(100, Math.round(_queueHudNumber(t.progress)))),
        speed: _queueHudNumber(t.speed),
        downloaded: _queueHudNumber(t.downloaded),
        total: _queueHudNumber(t.total),
        error: String(t.error || '').replace(/\s+/g, ' ').trim().slice(0, 160),
      });
    }
    return { ok: true, offline: false, at: now, tasks: active, counts };
  })();
  _queueHudInFlight = run.then((out) => {
    _queueHudCache = out;
    _queueHudInFlight = null;
    return out;
  }, () => {
    _queueHudInFlight = null;
    return { ok: false, offline: true, at: Date.now(), error: 'CFT 未连接', tasks: [], counts: {} };
  });
  return _queueHudInFlight;
}
function isCftTabUrl(url) {
  if (typeof url !== 'string' || !url) return false;
  try {
    const u = new URL(url);
    const base = new URL(BRIDGE);
    return u.origin === base.origin && (u.pathname === '/' || u.pathname === '' || u.pathname === '/index.html');
  } catch (_) { return false; }
}
async function handleOpenCft() {
  try {
    const tabs = await ext.tabs.query({});
    const existing = (tabs || []).find((t) => t && isCftTabUrl(t.url));
    if (existing && Number.isFinite(Number(existing.id))) {
      await ext.tabs.update(existing.id, { active: true });
      if (Number.isFinite(Number(existing.windowId)) && ext.windows && ext.windows.update) {
        try { await ext.windows.update(existing.windowId, { focused: true }); } catch (_) {}
      }
      return { ok: true, focused: true };
    }
    const tab = await ext.tabs.create({ url: BRIDGE + '/' });
    return { ok: true, focused: false, tabId: tab && tab.id };
  } catch (e) {
    return { ok: false, msg: String((e && e.message) || e) };
  }
}

async function handleExtDiagnostics() {
  const cache = await readStatusCache();
  let version = '';
  try { version = ext.runtime.getManifest().version || ''; } catch (_) {}
  const entries = cache.entries || {};
  const now = Date.now();
  let downloaded = 0, today = 0, pending = 0;
  for (const key of Object.keys(entries)) {
    const e = entries[key];
    if (!e) continue;
    if (e.state === 'downloaded' || e.state === 'update_available' || e.state === 'other_version') downloaded++;
    let f = null;
    try { f = MS.trialFlagsOf ? MS.trialFlagsOf(e, { now }) : null; } catch (_) {}
    if (f) { if (f.today) today++; if (f.pending) pending++; }
  }
  return {
    ok: true, version,
    diag: Object.assign({}, _diagState),
    cache: { savedAt: Number(cache.savedAt) || 0, entries: Object.keys(entries).length,
      downloaded, today, pending },
    inFlight: !!_statusRefreshInFlight,
  };
}

// ---- 页面级历史：只记 C 站模型页 URL/标题/时间，仅本地；与下载历史无关 ----
const _visitSeen = new Map();   // tabId -> 30s 去重签名
function historyKeyOf(link) {
  return MS.keyOf(link && link.id, link && link.version) || (link && link.key) || '';
}
async function readPageHistory() {
  try {
    const raw = (await ext.storage.local.get(HISTORY_KEY))[HISTORY_KEY];
    const items = raw && raw.items && typeof raw.items === 'object' ? raw.items : {};
    return { version: 1, savedAt: Number(raw && raw.savedAt) || 0, items: Object.assign({}, items) };
  } catch (_) { return { version: 1, savedAt: 0, items: {} }; }
}
async function rememberVisit(tab) {
  try {
    if (!tab || !tab.url) return;
    // 下载直链不是“看过的模型页”：modelLink 会把 /api/download/models/<vid> 的版本号当模型 ID
    try {
      if (/^\/api\/download\//i.test(new URL(tab.url).pathname)) return;
    } catch (_) { return; }
    const link = CftTabs.modelLink(tab.url);
    if (!link) return;
    const key = historyKeyOf(link);
    if (!key) return;
    const now = Date.now();
    const sig = key + '@' + Math.floor(now / 30000);
    if (_visitSeen.get(tab.id) === sig) return;
    _visitSeen.set(tab.id, sig);
    if (_visitSeen.size > 400) _visitSeen.clear();
    const h = await readPageHistory();
    const prev = h.items[key] || {};
    h.items[key] = {
      key, modelId: link.id, versionId: link.version || '',
      url: link.url, title: CftTabs.cleanTitle(tab.title),
      firstAt: Number(prev.firstAt) || now, lastAt: now,
      count: (Number(prev.count) || 0) + 1,
    };
    const keys = Object.keys(h.items);
    if (keys.length > HISTORY_MAX) {
      keys.sort((a, b) => (Number(h.items[b].lastAt) || 0) - (Number(h.items[a].lastAt) || 0));
      for (const k of keys.slice(HISTORY_MAX)) delete h.items[k];
    }
    h.savedAt = now;
    await ext.storage.local.set({ [HISTORY_KEY]: h });
  } catch (_) { /* 历史记录失败不影响标签/徽章 */ }
}
async function rememberOpenTabs() {
  try {
    const tabs = await ext.tabs.query({});
    for (const tab of tabs) await rememberVisit(tab);
  } catch (_) { /* ignore */ }
}

// ---- 本机桥 RPC / 更新检查 / 打开目录 ----
async function bridgeRpc(method, args, timeoutMs) {
  try {
    const r = await bridgeFetch('/api/rpc', {
      method: 'POST', timeoutMs: timeoutMs || 12000,
      body: { method, args: args || [] },
    });
    const d = r.data || {};
    if (r.httpOk && d.ok !== false && !d.error) return { ok: true, result: d.result };
    return { ok: false, msg: d.error || d.msg || ('HTTP ' + r.status), requiresApiKey: /api\s*key/i.test(String(d.error || d.msg || '')) };
  } catch (e) {
    return { ok: false, msg: 'CFT 未连接' };
  }
}
async function handleCheckModelUpdates(payload) {
  const paths = [...new Set((payload && Array.isArray(payload.paths) ? payload.paths : [])
    .map((p) => String(p || '')).filter(Boolean))].slice(0, 50);
  if (!paths.length) return { ok: false, msg: '当前列表没有模型库命中的本地模型路径' };
  const r = await bridgeRpc('mm_check_updates', [false, paths], 20000);
  if (!r.ok) return { ok: false, msg: r.msg, requiresApiKey: r.requiresApiKey };
  const res = r.result || {};
  return { ok: true, started: res.started === true, recent: res.recent === true,
    msg: res.msg || (res.started ? '已开始检查更新' : '检查没有启动') };
}
async function handleModelUpdateState() {
  const r = await bridgeRpc('get_mm_update_state', [], 8000);
  return r.ok ? { ok: true, state: r.result || {} } : { ok: false, msg: r.msg };
}

// ---- 当前页依赖：页面分类 → refs → 桌面依赖面板；不抓正文/不读 Cookie ----
function dependencyRefs(payload) {
  const P = globalThis.CftPageDeps;
  return P ? P.normalizeRefs((payload && payload.refs) || []) : [];
}
function asResult(raw) {
  if (raw && typeof raw === 'object') return raw;
  try { return JSON.parse(String(raw || '{}')); } catch (_) { return {}; }
}
async function handlePageDependencies(payload) {
  const P = globalThis.CftPageDeps;
  if (!P) return { ok: false, msg: '扩展缺少页面依赖模块，请重新加载扩展' };
  const page = P.classify(String((payload && payload.url) || ''));
  if (page.kind === 'model') {
    return {
      ok: true, kind: 'model', page,
      refs: P.modelRefs(page, (payload && payload.title) || ''),
      warnings: [],
    };
  }
  if (page.kind !== 'image') {
    return { ok: false, kind: page.kind, msg: '当前页不是 C 站模型页或图片页' };
  }
  const warnings = [];
  let refs = [];
  const desk = await bridgeRpc('parse_image_models', [page.url], 20000);
  if (desk.ok) {
    const data = asResult(desk.result);
    if (data.ok && Array.isArray(data.resources) && data.resources.length) {
      refs = P.normalizeRefs(data.resources.map((r) => ({
        name: r.name || r.modelName || '',
        modelId: r.modelId,
        modelVersionId: r.versionId ?? r.modelVersionId,
        type: r.type || r.modelType,
      })));
    } else if (!data.ok) {
      warnings.push('桌面端未解析出图片资源：' + String(data.msg || '未知原因').slice(0, 120));
    }
  } else {
    warnings.push('桌面端未连接，改用扩展公开接口读取图片资源');
  }
  if (!refs.length) {
    try {
      const core = await CFT.api.getImageGenerationData(page.imageId, page.url);
      refs = P.imageRefs(core);
      if (core && core.reason) warnings.push('公开接口未找到完整生成元数据：' + String(core.reason));
      if (core && core.pageError) warnings.push('页面通道失败：' + String(core.pageError).slice(0, 120));
    } catch (e) {
      warnings.push('公开接口读取失败：' + String((e && e.message) || e).slice(0, 120));
    }
  }
  return { ok: true, kind: 'image', page, refs, warnings };
}

async function handlePageDependenciesBatch(payload) {
  const P = globalThis.CftPageDeps;
  if (!P) return { ok: false, msg: '扩展缺少页面依赖模块，请重新加载扩展' };
  let raw = payload && Array.isArray(payload.pages) ? payload.pages : null;
  let fromTabs = false;
  if (!raw || !raw.length) {
    try {
      raw = (await ext.tabs.query({})).map((tab) => ({ url: tab && tab.url, title: tab && tab.title }));
    } catch (_) { raw = []; }
    fromTabs = true;
  }
  const picked = P.batchPages(raw);
  if (!picked.pages.length) {
    return { ok: false, msg: '没有找到 C 站模型页或图片页',
      warnings: ['只收集 civitai.com / civitai.red 的模型页与图片页'] };
  }
  const entries = await P.mapLimit(picked.pages, 4, async (page) => {
    try {
      const res = await handlePageDependencies({ url: page.url, title: page.title });
      return { url: page.url, title: page.title, kind: res.kind || page.kind,
        refs: res.refs || [], warnings: res.warnings || [] };
    } catch (e) {
      return { url: page.url, title: page.title, kind: page.kind, refs: [],
        warnings: ['读取失败：' + String((e && e.message) || e).slice(0, 120)] };
    }
  });
  return { ...P.mergeBatch(entries, picked), source: fromTabs ? 'tabs' : 'pages' };
}

async function handleDependencyResolve(payload) {
  const refs = dependencyRefs(payload);
  if (!refs.length) return { ok: false, msg: '当前页没有可解析的模型引用' };
  const r = await bridgeRpc('resolve_model_dependencies', [refs, false], 15000);
  if (!r.ok) return { ok: false, msg: r.msg || 'CFT 未连接', requiresApiKey: r.requiresApiKey };
  const data = asResult(r.result);
  if (!data.ok) return { ok: false, msg: data.msg || '依赖解析失败' };
  return { ok: true, refs, items: Array.isArray(data.items) ? data.items : [],
    library_ready: !!data.library_ready, indexed: Number(data.indexed || 0) };
}

async function handleDependencySend(payload) {
  const P = globalThis.CftPageDeps;
  const refs = dependencyRefs(payload);
  if (!refs.length) return { ok: false, msg: '没有勾选要交给桌面端的引用' };
  const pages = P ? P.batchPages(payload && payload.pages).pages
    .map((p) => ({ url: p.url, title: p.title })) : [];
  const args = pages.length ? [refs, 'extension', pages] : [refs, 'extension'];
  let r = await bridgeRpc('set_pending_dependency_request', args, 10000);
  const warnings = [];
  if (!r.ok && pages.length && /positional|argument|参数|takes|too many/i.test(String(r.msg || ''))) {
    // 旧桌面端只认两个参数：明确降级并保留页面清单提示，不伪装成带页面来源。
    r = await bridgeRpc('set_pending_dependency_request', [refs, 'extension'], 10000);
    if (r.ok) warnings.push('当前桌面端不支持页面来源，已按单页依赖交接');
  }
  if (!r.ok) {
    const msg = String(r.msg || '');
    if (/不存在|not found|不允许的方法/i.test(msg)) {
      return { ok: false, msg: 'CFT 版本过旧，请升级到 2.8.0 及以上再使用依赖交接' };
    }
    return { ok: false, msg: msg || 'CFT 未连接' };
  }
  const data = asResult(r.result);
  if (!data.ok) return { ok: false, msg: data.msg || '交接失败' };
  return { ok: true, count: Number(data.count || refs.length), rev: Number(data.rev || 0),
    pages: pages.length, warnings: warnings.concat(Array.isArray(data.warnings) ? data.warnings : []) };
}
async function handleRevealPath(payload) {
  const path = String((payload && payload.path) || '').trim();
  if (!path) return { ok: false, msg: '路径无效' };
  try {
    const r = await bridgeFetch('/api/reveal', { method: 'POST', timeoutMs: 6000, body: { path } });
    const d = r.data || {};
    if (r.status === 404) return { ok: false, msg: '桌面端版本过旧，不支持打开目录（需 CFT 2.7.0 及以上）' };
    if (r.status === 503) return { ok: false, msg: d.msg || '桌面端打开目录服务未就绪，请升级 CFT' };
    return { ok: !!(r.httpOk && d.ok), msg: d.msg || (r.httpOk ? '' : 'CFT 未应答'), path: d.path || '' };
  } catch (_) { return { ok: false, msg: 'CFT 未连接，无法打开目录' }; }
}

// ---- 完成通知：按 key+phase 去重，持久化避免 SW 重启后重复弹 ----
async function readJson(key, fallback) {
  try { const raw = (await ext.storage.local.get(key))[key]; return raw == null ? fallback : raw; }
  catch (_) { return fallback; }
}
async function writeJson(key, value) {
  try { await ext.storage.local.set({ [key]: value }); } catch (_) {}
}
const _notifying = new Set();
// ---- 下载完成后自动收尾标签页（默认关闭，安全阀：置顶/当前/发声/窗口最后一页跳过） ----
const FINALIZE_PREFS_KEY = 'cftAutoFinalizeV1';
const FINALIZE_LAST_KEY = 'cftLastFinalizeV1';
const FINALIZE_PENDING_KEY = 'cftFinalizePendingV1';
// 开启媒体自动清理前记住桌面端原有策略，关闭扩展开关时恢复，避免静默改掉桌面端自己的设置
const FINALIZE_MEDIA_PREV_KEY = 'cftFinalizeMediaPrevV1';
// 已完成过一次收尾排程的触发键（key+phase+task_id）：通知被拒/去重/重复轮询都不能重复排收尾
const FINALIZE_TRIGGERS_KEY = 'cftFinalizeTriggersV1';
const FINALIZE_ALARM = 'cft-auto-finalize';
const DEFAULT_FINALIZE_PREFS = { enabled: false, model: true, media: true, graceMs: 3000 };
let finalizeTimer = null;
function normalizeFinalizePrefs(raw) {
  const r = (raw && typeof raw === 'object') ? raw : {};
  let grace = Number(r.graceMs);
  if (!Number.isFinite(grace)) grace = DEFAULT_FINALIZE_PREFS.graceMs;
  grace = Math.max(0, Math.min(60000, Math.round(grace)));
  return {
    enabled: r.enabled === true,
    model: r.model !== false,
    media: r.media !== false,
    graceMs: grace,
  };
}
async function readFinalizePrefs() {
  try {
    const raw = await ext.storage.local.get(FINALIZE_PREFS_KEY);
    return normalizeFinalizePrefs(raw ? raw[FINALIZE_PREFS_KEY] : null);
  } catch (_) { return normalizeFinalizePrefs(null); }
}
async function readFinalizeLast() {
  try {
    const raw = await ext.storage.local.get(FINALIZE_LAST_KEY);
    return (raw && raw[FINALIZE_LAST_KEY] && typeof raw[FINALIZE_LAST_KEY] === 'object') ? raw[FINALIZE_LAST_KEY] : null;
  } catch (_) { return null; }
}
async function handleFinalizeGet() {
  const prefs = await readFinalizePrefs();
  const pending = await readJson(FINALIZE_PENDING_KEY, []);
  let mediaRestorePending = false;
  try {
    const saved = await ext.storage.local.get(FINALIZE_MEDIA_PREV_KEY);
    mediaRestorePending = !!(saved && saved[FINALIZE_MEDIA_PREV_KEY] && typeof saved[FINALIZE_MEDIA_PREV_KEY] === 'object');
  } catch (_) {}
  return { ok: true, prefs, last: await readFinalizeLast(), pending: Array.isArray(pending) ? pending.length : 0,
    mediaRestorePending };
}
async function readDesktopMediaAutoClose() {
  try {
    const r = await bridgeFetch('/api/ext/tabs/policy', { method: 'GET', timeoutMs: 3000 });
    const d = r && r.data ? r.data : {};
    const pol = d.policy && typeof d.policy === 'object' ? d.policy : null;
    if (r && r.httpOk && d.ok === true && pol) return { known: true, autoClose: pol.auto_close === true };
    return { known: false, autoClose: false };
  } catch (_) { return { known: false, autoClose: false }; }
}
async function syncMediaAutoClose(enabled) {
  try {
    const r = await bridgeFetch('/api/ext/tabs/policy', { method: 'POST', timeoutMs: 4000, body: { auto_close: enabled === true } });
    const d = r && r.data ? r.data : {};
    if (r && r.httpOk && d.ok === true) return { synced: true, msg: '' };
    return { synced: false, msg: String(d.msg || ('HTTP ' + ((r && r.status) || 0))) };
  } catch (_) { return { synced: false, msg: 'CFT 未连接' }; }
}
async function clearFinalizePending() {
  if (finalizeTimer) { clearTimeout(finalizeTimer); finalizeTimer = null; }
  try { await ext.storage.local.set({ [FINALIZE_PENDING_KEY]: [] }); } catch (_) {}
  try { if (ext.alarms) ext.alarms.clear(FINALIZE_ALARM); } catch (_) {}
}
async function handleFinalizeSet(payload) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const old = await readFinalizePrefs();
  const next = normalizeFinalizePrefs(Object.assign({}, old, p));
  try { await ext.storage.local.set({ [FINALIZE_PREFS_KEY]: next }); } catch (_) {
    return { ok: false, msg: '无法保存自动收尾设置' };
  }
  if (!next.enabled) await clearFinalizePending();
  let media = { synced: null, msg: '' };
  if (next.media && (p.enabled !== undefined || p.syncMedia === true)) {
    if (next.enabled) {
      try {
        const prev = await ext.storage.local.get(FINALIZE_MEDIA_PREV_KEY);
        if (!prev || !prev[FINALIZE_MEDIA_PREV_KEY] || typeof prev[FINALIZE_MEDIA_PREV_KEY] !== 'object') {
          const cur = await readDesktopMediaAutoClose();
          if (cur.known) {
            await ext.storage.local.set({ [FINALIZE_MEDIA_PREV_KEY]: { autoClose: cur.autoClose, at: Date.now() } });
          }
        }
      } catch (_) {}
      media = await syncMediaAutoClose(true);
    } else if (p.enabled === false || p.syncMedia === true) {
      try {
        const saved = await ext.storage.local.get(FINALIZE_MEDIA_PREV_KEY);
        const prev = saved && saved[FINALIZE_MEDIA_PREV_KEY];
        if (prev && typeof prev === 'object') {
          media = await syncMediaAutoClose(prev.autoClose === true);
          if (media.synced) await ext.storage.local.remove(FINALIZE_MEDIA_PREV_KEY);
        }
      } catch (_) {}
    }
  }
  return { ok: true, prefs: next, mediaSynced: media.synced, mediaMsg: media.msg };
}
function ensureFinalizeAlarm() {
  try { if (ext.alarms) ext.alarms.create(FINALIZE_ALARM, { periodInMinutes: 0.5 }); } catch (_) {}
}
function scheduleFinalizeTimer(ms) {
  if (finalizeTimer) { clearTimeout(finalizeTimer); finalizeTimer = null; }
  finalizeTimer = setTimeout(function () {
    finalizeTimer = null;
    void runDueFinalizes();
  }, Math.max(30, Number(ms) || 30));
  try { if (finalizeTimer && finalizeTimer.unref) finalizeTimer.unref(); } catch (_) {}
}
function finalizeTargetOf(payload) {
  const p = payload || {};
  const key = String(p.key || '');
  let modelId = String(p.modelId || '').replace(/[^0-9]/g, '');
  let versionId = String(p.versionId || '').replace(/[^0-9]/g, '');
  if (!modelId || !versionId) {
    try {
      const link = CftTabs.modelLink(p.url || '');
      if (link) {
        if (!modelId) modelId = link.id;
        if (!versionId && link.version) versionId = link.version;
      }
    } catch (_) {}
  }
  let m = /^model:(\d+)/.exec(key);
  if (m && !modelId) modelId = m[1];
  m = /^version:(\d+)/.exec(key);
  if (m) versionId = versionId || m[1];
  return { modelId, versionId };
}
async function maybeScheduleModelFinalize(payload) {
  const p = payload || {};
  if (p.phase !== 'done' && p.phase !== 'library') return;
  const prefs = await readFinalizePrefs();
  if (!prefs.enabled || !prefs.model) return;
  const target = finalizeTargetOf(p);
  if (!target.modelId && !target.versionId) return;
  const triggerKey = String(p.key || '') + ':' + String(p.phase) + ':' + String(p.task_id || '');
  let triggers = [];
  try { triggers = await readJson(FINALIZE_TRIGGERS_KEY, []); } catch (_) { triggers = []; }
  triggers = Array.isArray(triggers) ? triggers.map(String) : [];
  if (triggers.indexOf(triggerKey) >= 0) return;
  let pending = [];
  try { pending = await readJson(FINALIZE_PENDING_KEY, []); } catch (_) { pending = []; }
  pending = Array.isArray(pending) ? pending.filter((x) => x && Number(x.dueAt) > 0) : [];
  if (pending.some((x) => x.modelId === target.modelId && x.versionId === target.versionId)) return;
  triggers.push(triggerKey);
  try { await writeJson(FINALIZE_TRIGGERS_KEY, triggers.slice(-100)); } catch (_) { return; }
  const now = Date.now();
  pending.push({
    id: 'fin-' + now + '-' + Math.random().toString(36).slice(2, 7),
    kind: 'model', modelId: target.modelId, versionId: target.versionId,
    name: String(p.name || p.filename || '').slice(0, 120),
    taskId: String(p.task_id || '').slice(0, 64),
    at: now, dueAt: now + prefs.graceMs,
  });
  try { await ext.storage.local.set({ [FINALIZE_PENDING_KEY]: pending.slice(-40) }); } catch (_) { return; }
  ensureFinalizeAlarm();
  const wait = Math.max(30, prefs.graceMs);
  if (wait <= 60) void runDueFinalizes();
  else scheduleFinalizeTimer(wait);
}
async function finalizeModelTabs(entry) {
  let tabs = [];
  try { tabs = await ext.tabs.query({}); } catch (_) { tabs = []; }
  const all = Array.isArray(tabs) ? tabs : [];
  const byWindow = new Map();
  for (const t of all) {
    if (!t || !Number.isFinite(Number(t.windowId))) continue;
    byWindow.set(t.windowId, (byWindow.get(t.windowId) || 0) + 1);
  }
  const skipped = [], failed = [], closed = [];
  for (const tab of all) {
    if (!tab || !Number.isFinite(Number(tab.id)) || !tab.url) continue;
    let u = null;
    try { u = new URL(tab.url); } catch (_) { continue; }
    // 只处理模型详情页，不碰 /api/download 直链页
    if (!/^\/models\/[1-9]\d*(?:\/|$)/i.test(u.pathname)) continue;
    const link = CftTabs.modelLink(tab.url);
    if (!link) continue;
    if (entry.modelId && link.id !== entry.modelId) continue;
    // 已知下载版本时只关闭同一版本的标签页：没写版本号或停在别的版本的页面保持不动
    if (entry.versionId && link.version !== entry.versionId) continue;
    const reason = tab.pinned ? 'pinned'
      : tab.audible ? 'audible'
      : tab.active ? 'active'
      : (byWindow.get(tab.windowId) || 0) <= 1 ? 'last_tab' : '';
    if (reason) { skipped.push({ tabId: tab.id, reason }); continue; }
    try {
      if (!ext.tabs || typeof ext.tabs.remove !== 'function') throw new Error('no_remove');
      await ext.tabs.remove(tab.id);
      closed.push(tab.id);
      byWindow.set(tab.windowId, Math.max(0, (byWindow.get(tab.windowId) || 1) - 1));
    } catch (_) { failed.push({ tabId: tab.id, reason: 'remove_failed' }); }
  }
  const rec = {
    at: Date.now(), kind: 'model', name: entry.name || '', modelId: entry.modelId || '', versionId: entry.versionId || '',
    closed: closed.length, skipped: skipped.length, failed: failed.length,
    closedIds: closed.slice(0, 10), skippedReasons: skipped.slice(0, 10), failedIds: failed.slice(0, 10),
  };
  try { await ext.storage.local.set({ [FINALIZE_LAST_KEY]: rec }); } catch (_) {}
  if (closed.length) { try { scheduleTabIndexPush(300); } catch (_) {} }
  return rec;
}
let _finalizeRunning = null;
function runDueFinalizes() {
  if (_finalizeRunning) return _finalizeRunning;
  _finalizeRunning = (async () => {
    let pending = [];
    try { pending = await readJson(FINALIZE_PENDING_KEY, []); } catch (_) { pending = []; }
    pending = Array.isArray(pending) ? pending.filter((x) => x && Number(x.dueAt) > 0) : [];
    if (!pending.length) { try { if (ext.alarms) ext.alarms.clear(FINALIZE_ALARM); } catch (_) {} return []; }
    const now = Date.now();
    const due = pending.filter((x) => Number(x.dueAt) <= now);
    const rest = pending.filter((x) => Number(x.dueAt) > now);
    if (due.length) {
      try { await ext.storage.local.set({ [FINALIZE_PENDING_KEY]: rest }); } catch (_) {}
      for (const item of due) {
        if (item.kind === 'model') {
          try { await finalizeModelTabs(item); } catch (_) {}
        }
      }
    }
    if (rest.length) {
      const nextAt = Math.min.apply(null, rest.map((x) => Number(x.dueAt)));
      scheduleFinalizeTimer(nextAt - Date.now());
    } else {
      try { if (ext.alarms) ext.alarms.clear(FINALIZE_ALARM); } catch (_) {}
    }
    return due.length;
  })();
  return _finalizeRunning.finally(() => { _finalizeRunning = null; });
}

async function notifyTaskDone(payload) {
  const p = payload || {};
  if (!p.key || !p.phase) return { ok: false, msg: '缺少任务标识' };
  // 同一版本重下会产生新的 task_id：去重键必须带上它，否则第二次永远静默
  const key = String(p.key) + ':' + String(p.phase) + (p.task_id ? ':' + String(p.task_id) : '');
  if (_notifying.has(key)) return { ok: true, skipped: true };
  _notifying.add(key);
  // 自动收尾与通知解耦：浏览器拒绝通知、去重跳过或重复轮询都不影响只排一次收尾
  try { await maybeScheduleModelFinalize(p); } catch (_) {}
  try {
    const raw = await readJson(NOTIFIED_KEY, []);
    const list = Array.isArray(raw) ? raw.map(String) : [];
    if (list.indexOf(key) >= 0) return { ok: true, skipped: true };
    if (!ext.notifications || typeof ext.notifications.create !== 'function') {
      return { ok: false, msg: '此浏览器不支持通知' };
    }
    const title = p.phase === 'done' ? '下载完成' : p.phase === 'failed' ? '下载失败'
      : p.phase === 'library' ? '已在模型库中' : '任务状态更新';
    const dest = String(p.dest_dir || '');
    const message = [String(p.name || p.filename || '模型'),
      p.filename ? '文件：' + p.filename : '', dest ? '落点：' + dest : ''].filter(Boolean).join('\n');
    const id = 'cft-task-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6);
    const opts = { type: 'basic', iconUrl: ext.runtime.getURL('icons/icon128.png'),
      title, message, contextMessage: 'CivitaiFreeTool', priority: 1 };
    if (dest) opts.buttons = [{ title: '打开所在目录' }];
    // 先 create 再写去重：创建失败/浏览器拒绝时不能把这条永久标记成“已通知”
    try { await ext.notifications.create(id, opts); } catch (e) { return { ok: false, msg: String((e && e.message) || e) }; }
    list.push(key);
    await writeJson(NOTIFIED_KEY, list.slice(-200));
    if (dest) {
      const map = await readJson(NOTIFY_DEST_KEY, {});
      map[id] = dest;
      const keys = Object.keys(map).slice(-100);
      const trimmed = {}; for (const k of keys) trimmed[k] = map[k];
      await writeJson(NOTIFY_DEST_KEY, trimmed);
    }
    return { ok: true, id };
  } finally { _notifying.delete(key); }
}
async function revealNotification(id) {
  const map = await readJson(NOTIFY_DEST_KEY, {});
  const dest = map[id] || '';
  if (dest) return handleRevealPath({ path: dest });
  return { ok: false, msg: '这条通知没有登记落点' };
}
if (ext.notifications && ext.notifications.onButtonClicked) {
  ext.notifications.onButtonClicked.addListener((id) => { void revealNotification(id); });
}
if (ext.notifications && ext.notifications.onClicked) {
  ext.notifications.onClicked.addListener((id) => {
    void (async () => {
      try { await ext.tabs.create({ url: BRIDGE + '/' }); } catch (_) {}
      try { await ext.notifications.clear(id); } catch (_) {}
    })();
  });
}

// ---- 后台守望：弹层/侧栏关掉后仍能在任务落地时发通知（最多 2 小时） ----
function ensureTaskWatch(fresh) {
  try {
    if (!ext.alarms) return;
    ext.alarms.create(TASK_WATCH_ALARM, { periodInMinutes: 1 });
    void ext.storage.local.set({ cftTaskWatchSince: Date.now() });
    if (fresh) void ext.storage.local.set({ [TASK_WATCH_DONE_KEY]: [] });
  } catch (_) {}
}
function clearTaskWatch() {
  try { if (ext.alarms) ext.alarms.clear(TASK_WATCH_ALARM); } catch (_) {}
  try { void ext.storage.local.remove(['cftTaskWatchSince', TASK_WATCH_DONE_KEY]); } catch (_) {}
}
async function trackedPendingItems() {
  await ready;
  const raw = await readJson('cftExtTasks', null);
  const fromPopup = raw && Array.isArray(raw.items) ? raw.items.filter((it) => it && it.url && (!it.cft || !it.cft.terminal)) : [];
  if (fromPopup.length) return fromPopup;
  return (job?.items || []).filter((r) => ['sent', 'waiting', 'sending', 'uncertain'].includes(r.status))
    .map((r) => ({ key: r.key, url: r.url, modelId: r.id, versionId: r.version, name: r.title, cft: null }));
}
// get_tasks 的 version_id 是新增字段；旧桌面端没有时从任务 URL 兜底取。
function taskVersionId(t) {
  const direct = String((t && (t.version_id || t.versionId)) || '');
  if (/^[1-9]\d*$/.test(direct)) return direct;
  const s = String((t && t.url) || '');
  const m = /[?&]modelVersionId=([1-9]\d*)/i.exec(s) || /\/api\/download\/models\/([1-9]\d*)/i.exec(s);
  return m ? m[1] : '';
}
async function watchTasks() {
  const since = Number(await readJson('cftTaskWatchSince', 0)) || 0;
  if (since && Date.now() - since > TASK_WATCH_MAX_MS) { clearTaskWatch(); return; }
  const items = await trackedPendingItems();
  if (!items.length) { clearTaskWatch(); return; }
  const [tr, pr] = await Promise.all([bridgeRpc('get_tasks', [], 8000), bridgeRpc('get_parse_state', [], 8000)]);
  if (!tr.ok && !pr.ok) return;
  const tasks = Array.isArray(tr.result) ? tr.result : [];
  const rawDone = await readJson(TASK_WATCH_DONE_KEY, []);
  const doneSet = new Set(Array.isArray(rawDone) ? rawDone.map(String) : []);
  let anyActive = false;
  for (const it of items) {
    const itemKey = String(it.key || it.url || '');
    const link = CftTabs.modelLink(it.url || '');
    const mid = String(it.modelId || '') || (link ? link.id : '');
    const wantedVid = String(it.versionId || '');
    const mine = tasks.filter((t) => {
      if (!t || !t.url) return false;
      const m = /\/models\/([1-9]\d*)/i.exec(String(t.url));
      if (!m || m[1] !== mid) return false;
      const tv = taskVersionId(t);
      // 有版本信息就只认这个版本；旧桌面端没有版本时仍按模型级匹配
      return !wantedVid || !tv || tv === wantedVid;
    });
    if (mine.some((t) => !['done', 'error', 'canceled'].includes(t.status))) anyActive = true;
    const done = mine.find((t) => t.status === 'done');
    const bad = mine.find((t) => ['error', 'canceled'].includes(t.status));
    let phase = '', dest = '', filename = '';
    if (done) { phase = 'done'; dest = done.dest_dir || ''; filename = done.filename || ''; }
    else if (bad) { phase = 'failed'; dest = bad.dest_dir || ''; filename = bad.filename || ''; }
    else if (!mine.length && it.versionId) {
      const chk = await bridgeRpc('library_check', [it.versionId], 6000);
      if (chk.ok && chk.result && chk.result.found) {
        phase = 'library'; dest = (chk.result.paths || [])[0] || '';
      }
    }
    if (phase) {
      await notifyTaskDone({ key: itemKey, phase, name: it.name || '', task_id: (done && done.id) || (bad && bad.id) || '',
        filename, dest_dir: dest, modelId: mid, versionId: wantedVid || (done ? taskVersionId(done) : ''),
        url: (link && link.url) || it.url || '' });
      doneSet.add(itemKey);
    }
  }
  await writeJson(TASK_WATCH_DONE_KEY, Array.from(doneSet).slice(-200));
  // 所有跟踪项都有落地结论且没有活动任务 → 停止守望；否则最多跑到 2 小时上限
  if (!anyActive && items.every((it) => doneSet.has(String(it.key || it.url || '')))) {
    clearTaskWatch();
  }
}
if (ext.alarms && ext.alarms.onAlarm) {
  ext.alarms.onAlarm.addListener((alarm) => {
    if (!alarm) return;
    if (alarm.name === TASK_WATCH_ALARM) void watchTasks();
    else if (alarm.name === TAB_INDEX_ALARM) void pushTabIndex();
    else if (alarm.name === STATUS_HEARTBEAT_ALARM) void refreshOpenTabsStatus('heartbeat');
    else if (alarm.name === FINALIZE_ALARM) void runDueFinalizes();
  });
}


// ---- 接管浏览器下载 / 右键直链下载 ----
const CIVITAI_PAGE_RE = /^https?:\/\/(www\.)?civitai\.(red|com)\/models\//i;
const INTERCEPT_NOTIFY_ID = 'cft-intercept';
const _intercepting = new Set();

function interceptFilename(item) {
  const raw = String((item && item.filename) || '');
  const base = raw.split(/[\\/]/).pop() || '';
  return base.replace(/\.crdownload$/i, '');
}

async function notifyIntercept(title, message) {
  try {
    if (!ext.notifications || typeof ext.notifications.create !== 'function') return;
    await ext.notifications.create(INTERCEPT_NOTIFY_ID, {
      type: 'basic', iconUrl: ext.runtime.getURL('icons/icon128.png'),
      title, message, contextMessage: 'CivitaiFreeTool', priority: 0,
    });
  } catch (_) {}
}

async function submitDirectLink(url, referrer, filename) {
  const body = { url };
  if (referrer) body.referrer = String(referrer).slice(0, 2000);
  if (filename) body.filename = String(filename).slice(0, 300);
  const r = await bridgeFetch('/api/download/direct', { method: 'POST', body, timeoutMs: 20000 });
  const ok = !!(r.httpOk && r.data && r.data.ok);
  return { ok, msg: ok ? '' : String((r.data && (r.data.msg || r.data.error)) || ('HTTP ' + r.status)), data: r.data || {} };
}

async function interceptBrowserDownload(item) {
  const id = item && item.id;
  if (id === undefined || id === null) return;
  if (_intercepting.has(id)) return;
  const url = String(item.url || item.finalUrl || '');
  if (!/^https?:\/\//i.test(url)) return;
  if (item.byExtensionId && item.byExtensionId === ext.runtime.id) return;
  try {
    const host = new URL(url).host;
    if (host === '127.0.0.1:47531' || host === 'localhost:47531') return;
  } catch (_) { return; }
  const cfg = CFT.config.get() || {};
  if (cfg.interceptDownloads !== true) return;
  _intercepting.add(id);
  try {
    try { await ext.downloads.pause(id); } catch (_) {}
    const name = interceptFilename(item);
    const r = await submitDirectLink(url, item.referrer || '', name);
    if (r.ok) {
      try { await ext.downloads.cancel(id); } catch (_) {}
      try { await ext.downloads.erase({ id }); } catch (_) {}
      const saved = String(r.data.filename || name || '下载任务');
      bgLog('info', '已接管浏览器下载: ' + saved);
      void notifyIntercept('已交给 CivitaiFreeTool 下载',
        saved + (r.data.dest_dir ? '\n落点：' + r.data.dest_dir : ''));
      return;
    }
    bgLog('warn', '接管浏览器下载失败，恢复浏览器下载: ' + r.msg);
    try { await ext.downloads.resume(id); } catch (_) {}
  } catch (e) {
    bgLog('warn', '接管浏览器下载异常，恢复浏览器下载', e);
    try { await ext.downloads.resume(id); } catch (_) {}
  } finally {
    _intercepting.delete(id);
  }
}

if (ext.downloads && ext.downloads.onCreated) {
  ext.downloads.onCreated.addListener((item) => { void interceptBrowserDownload(item); });
}

async function downloadLinkFromMenu(info) {
  const url = String((info && (info.linkUrl || info.pageUrl)) || '').trim();
  if (!/^https?:\/\//i.test(url)) {
    badge('!', '#c23d50');
    ext.action.setTitle({ title: '仅支持 http/https 链接' }).catch(() => {});
    return;
  }
  if (CIVITAI_PAGE_RE.test(url)) {
    const r = await start([url]);
    if (!r || !r.ok) {
      badge('!', '#c23d50');
      ext.action.setTitle({ title: (r && r.msg) || '发送失败' }).catch(() => {});
    }
    return;
  }
  try {
    const r = await submitDirectLink(url, (info && info.pageUrl) || '', '');
    if (!r.ok) {
      badge('!', '#c23d50');
      ext.action.setTitle({ title: r.msg || '发送失败' }).catch(() => {});
      return;
    }
    badge('↓', '#2f7d4f', 2500);
    const saved = String(r.data.filename || '下载任务');
    void notifyIntercept('已交给 CivitaiFreeTool 下载',
      saved + (r.data.dest_dir ? '\n落点：' + r.data.dest_dir : ''));
  } catch (_) {
    badge('!', '#c23d50');
    ext.action.setTitle({ title: '发送失败，请检查扩展状态后重试' }).catch(() => {});
  }
}

ext.runtime.onInstalled.addListener(() => {
  ext.contextMenus.removeAll(() => {
    ext.contextMenus.create({ id: 'cft-dl', title: '发送到 CivitaiFreeTool', contexts: ['page', 'link'] });
    ext.contextMenus.create({ id: 'cft-dl-direct', title: '用 CivitaiFreeTool 下载此链接', contexts: ['link'] });
  });
  ensureTabIndexAlarm();
  ensureStatusAlarm();
  scheduleTabIndexPush(800);
  // 安装/更新/重载都会杀掉旧 content script：先补回脚本，再免点击查一遍状态
  void wakeOpenTabs('installed');
});
// 标签页跳转：记录页面历史（仅 C 站模型页）；徽章只从缓存补/清，不发网络
ext.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!changeInfo) return;
  scheduleTabIndexPush(TAB_INDEX_DEBOUNCE_MS);
  if (changeInfo.url !== undefined || changeInfo.status === 'complete') {
    void rememberVisit(tab || { id: tabId, url: changeInfo.url, title: '' });
  }
  if (changeInfo.url === undefined) return;
  (async () => {
    if (_statusBatchRunning) return;
    const link = CftTabs.modelLink(changeInfo.url || '');
    if (!link) {
      await ext.action.setBadgeText({ tabId, text: '' }).catch(() => {});
      return;
    }
    const cache = await readStatusCache();
    const entry = MS.getEntry(cache, link.id, link.version);
    if (entry) await applyBadge(tabId, entry);
  })().catch(() => {});
});
// 打开/关闭/移动/切换标签页都会改变索引；去抖合并成一次上报。
for (const name of ['onCreated', 'onActivated', 'onMoved', 'onAttached', 'onDetached']) {
  try { ext.tabs[name].addListener(() => scheduleTabIndexPush(TAB_INDEX_DEBOUNCE_MS)); } catch (_) {}
}
ext.tabs.onRemoved.addListener(() => scheduleTabIndexPush(300));
ensureTabIndexAlarm();
scheduleTabIndexPush(1200);
void bootWake();
ext.runtime.onStartup.addListener(() => {
  scheduleStatusBadges(500);
  void rememberOpenTabs();
  ensureTabIndexAlarm();
  ensureStatusAlarm();
  scheduleTabIndexPush(800);
  void wakeOpenTabs('startup');
  // 上次关浏览器时还有未落地的提交：恢复后台守望
  void (async () => {
    const raw = await readJson('cftExtTasks', null);
    const pending = (raw && Array.isArray(raw.items) ? raw.items : []).some((it) => it && (!it.cft || !it.cft.terminal));
    if (pending) ensureTaskWatch();
  })();
});

ext.contextMenus.onClicked.addListener(info => {
  if (info.menuItemId === 'cft-dl-direct') {
    void downloadLinkFromMenu(info);
    return;
  }
  if (info.menuItemId !== 'cft-dl') return;
  // 失败必须给出可读原因：徽标只说明「没成功」，标题才说明为什么
  start([info.linkUrl || info.pageUrl]).then(r => {
    if (!r || !r.ok) { badge('!', '#c23d50'); ext.action.setTitle({ title: (r && r.msg) || '发送失败' }).catch(() => {}); }
  }, () => {
    badge('!', '#c23d50');
    ext.action.setTitle({ title: '发送失败，请检查扩展状态后重试' }).catch(() => {});
  }).catch(() => {}); // setTitle 本身异常也不该冒成 unhandled rejection
});

// ---- offscreen 管理（并发防抖 + 已存在竞态兜底） ----
let _offscreenPromise = null;
async function hasOffscreen() {
  try {
    const ctxs = await chrome.runtime.getContexts({ contextTypes: ['OFFSCREEN_DOCUMENT'] });
    return !!(ctxs && ctxs.length);
  } catch (_) {
    return false;
  }
}
async function ensureOffscreen() {
  // 同步临界区：检查+赋值同一同步段完成，并发调用共享同一 promise，无 unhandled rejection
  if (_offscreenPromise) return _offscreenPromise;
  _offscreenPromise = (async () => {
    try {
      if (await hasOffscreen()) return await waitOffscreenReady();
      try {
        await chrome.offscreen.createDocument({
          url: OFFSCREEN_URL,
          reasons: ['DOM_PARSER'],
          justification: '归档长任务需要 DOM 解析与持续网络/写盘，SW 无 DOM 且会被休眠',
        });
      } catch (e) {
        if (!(await hasOffscreen())) throw e; // 已存在竞态（并发/残留）：继续等就绪
      }
      // createDocument 只保证文档已创建，模块里的 onMessage 监听可能还没注册。
      // 不握手就直接发 archive，消息会被静默丢弃（sendMessage 的 .catch 吞掉），
      // 页面按钮永远停在「准备归档…」—— 实测复现过。
      return await waitOffscreenReady();
    } finally {
      _offscreenPromise = null;
    }
  })();
  return _offscreenPromise;
}

// 等 offscreen 模块真正能应答 ping；超时抛错，让上层把「离屏文档未就绪」明确报给用户
async function waitOffscreenReady(timeoutMs = 4000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const r = await chrome.runtime.sendMessage({ __cft: true, to: 'offscreen', type: 'ping', payload: {} });
      if (r && r.ready) return true;
    } catch (_) { /* 监听还没注册：继续等 */ }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error('离屏文档未就绪（模块加载超时）');
}

// ---- getArchiveConfig（探活 2.5s + 认人 + 读软件归档配置，缓存 30s） ----
let _archiveCfgCache = null;
// 显式失效：改目录/写盘失败后 30s TTL 会让扩展继续按旧目标写，光靠 TTL 不够。
// 消费方（popup 设置区 / offscreen）改完软件端配置后发 invalidateArchiveConfig 即可立刻生效。
function invalidateArchiveConfigCache(reason) {
  if (!_archiveCfgCache) return;
  _archiveCfgCache = null;
  if (reason) bgLog('info', '归档配置缓存失效: ' + reason);
}
async function handleGetArchiveConfig() {
  const now = Date.now();
  if (_archiveCfgCache && now - _archiveCfgCache.at < ARCHIVE_CONFIG_TTL_MS) {
    return _archiveCfgCache.value;
  }
  // 桌面端比扩展晚启动是常态：这次既然已经连上了桥，就把没做成的状态同步补上（内部限流）
  void syncExtStateWithDesktop();
  // archiveRoot=软件归档根（旧语义：落盘实际位置）。分流落地后模型本体其实在
  // <ComfyUI>\models\<类型>\ 下，这里只是附属文件与历史镜像所在的根；弹层把它当"实际落点"
  // 展示已经不再准确，真实落点要看 /api/download 回包的 dest_dir（见 submitResultMsg）。
  // downloadDir=软件下载目录（仅展示，二者可不同）
  const out = { softwareOnline: false, archiveRoot: '', channel: 'downloads', downloadDir: '', version: '', reason: 'offline' };
  try {
    const h = await bridgeFetch('/api/health', { timeoutMs: 2500 });
    // 只认「应答方确实是 CFT 且版本够」：端口上挂着别的服务或旧版 exe 一律算离线
    const health = CftTabs.cftHealth(h.httpOk ? h.data : null);
    out.version = health.version;
    out.reason = health.reason;
    if (health.ok) {
      out.softwareOnline = true;
      try {
        const c = await bridgeFetch('/api/archive/config', { timeoutMs: 5000 });
        if (c.httpOk && c.data && c.data.ok) {
          // webui.archive_config 服务端已把 archive_root 回落过 download_dir（webui.py:2916-2919
          // 与写盘用的 _archive_root() 同规则），archive_root 就是权威落盘根；
          // download_dir 只是原始下载目录，绝不能再当根目录用。
          out.archiveRoot = String(c.data.archive_root || '');
          out.downloadDir = String(c.data.download_dir || '');
        }
      } catch (e) {
        bgLog('warn', '读取软件归档配置失败', e);
      }
    } else if (health.reason !== 'offline') {
      bgLog('warn', '端口应答方不可用作 CFT: ' + health.reason + ' ' + health.version);
    }
  } catch (_) {
    // 软件离线：保持 downloads 降级
  }
  if (out.softwareOnline && out.archiveRoot) out.channel = 'software';
  _archiveCfgCache = { at: now, value: out };
  return out;
}

// ---- 扩展状态与桌面端同步（权威在桌面，本机 storage/IndexedDB 只是缓存）----
// 浏览器被重置会把扩展的 storage 与 IndexedDB 一起摘掉，而下载本来就由桌面执行；
// 这里醒来时拉一次权威值、把本机改过的键推回去、本地历史为空时回填。
// 限流写在 storage 里而不是内存：MV3 的 SW 每隔几十秒就可能重起一次，内存标记等于没有限流。
// 老桌面端（无这两个端点）回 404 时整体退回今天的行为，不报错也不静默改值。
const EXT_HISTORY_RESTORE_LIMIT = 2000;
const EXT_STATE_SYNC_KEY = 'cftExtStateSyncAtV1';
const EXT_STATE_SYNC_MIN_MS = 10 * 60 * 1000;
let _extStateInFlight = null;
async function syncExtStateWithDesktop(force) {
  // 去重只合并「顺路」的同步；调用方明确 force 时要真的跑，不能复用一次已经被限流跳过的 in-flight
  if (_extStateInFlight && !force) return _extStateInFlight;
  const armThrottle = async () => { try { await writeJson(EXT_STATE_SYNC_KEY, Date.now()); } catch (_) {} };
  const run = (async () => {
    const out = { ok: false, applied: false, pushed: 0, restored: 0, warnings: [], reason: 'offline' };
    try {
      if (!force) {
        const last = Number(await readJson(EXT_STATE_SYNC_KEY, 0)) || 0;
        if (Date.now() - last < EXT_STATE_SYNC_MIN_MS) return { ok: true, skipped: true, reason: 'fresh' };
      }
      // 1) 本机相对上次快照改过的键先推上去，避免「离线编辑被在线拉取静默覆盖」
      let edits = {};
      try { edits = (await CFT.config.localEdits()) || {}; } catch (_) { edits = {}; }
      if (Object.keys(edits).length) {
        const p = await bridgeFetch('/api/ext/config', { method: 'POST', body: { patch: edits }, timeoutMs: 5000 });
        if (p.status === 404) { await armThrottle(); return { ok: true, reason: 'too-old', skipped: true }; }
        if (p.httpOk && p.data && p.data.ok) {
          out.pushed = Object.keys(edits).length;
          out.warnings = Array.isArray(p.data.warnings) ? p.data.warnings : [];
        }
      }
      // 2) 拉权威值写回缓存：content script 与 offscreen 的读取路径一行没改，只是这份缓存现在有人喂
      const g = await bridgeFetch('/api/ext/config', { timeoutMs: 4000 });
      if (g.status === 404) { await armThrottle(); return { ok: true, reason: 'too-old', skipped: true }; }
      if (!(g.httpOk && g.data && g.data.ok && g.data.config)) return out;
      out.reason = 'desktop';
      await CFT.config.desktopApply(g.data.config);
      out.ok = true;
      out.applied = true;
      // 3) 归档历史：只有本地 IndexedDB 是空的才回填（重置后的回血路径，不是每次同步都拖 2000 条）
      let localRows = [];
      try { localRows = (await CFT.history.all()) || []; } catch (_) { localRows = []; }
      if (!localRows.length) {
        const h = await bridgeFetch('/api/ext/history?limit=' + EXT_HISTORY_RESTORE_LIMIT, { timeoutMs: 6000 });
        if (h.httpOk && h.data && h.data.ok && Array.isArray(h.data.records)) {
          out.restored = (await CFT.history.restoreFrom(h.data.records)) || 0;
        }
      }
      await writeJson(EXT_STATE_SYNC_KEY, Date.now());
      return out;
    } catch (_) {
      return out;
    }
  })();
  _extStateInFlight = run;
  run.then(() => { _extStateInFlight = null; }, () => { _extStateInFlight = null; });
  return run;
}

// appendExtHistory：一条归档记录交给桌面端存权威副本。
// unsupported 是明确信号：调用方（offscreen）要因此退回旧的磁盘镜像通道，不能两头都不写。
async function handleAppendExtHistory(record) {
  try {
    const r = await bridgeFetch('/api/ext/history/append', { method: 'POST', body: record, timeoutMs: 6000 });
    if (r.status === 404) return { ok: false, unsupported: true };
    const d = r.data || {};
    return { ok: !!(r.httpOk && d.ok), total: d.total, changed: d.changed, msg: d.msg || '' };
  } catch (_) {
    return { ok: false, msg: 'CFT 未连接，归档历史未上收' };
  }
}

// SW 醒来即同步一次：放在函数定义之后，模块顶层的执行顺序还没走到 let 声明时不能提前调用。
void syncExtStateWithDesktop().then((r) => {
  if (r && (r.restored || r.pushed || r.applied)) {
    bgLog('info', '扩展状态已与桌面端同步: 推送 ' + (r.pushed || 0) + ' 项，回填 ' + (r.restored || 0) + ' 条');
  }
}).catch(() => {});

// ---- writeFile（通道顺序：软件 POST → downloads data:URL 降级，降级必须可见） ----
// 两种请求形态（与桌面端 browser_bridge.py 约定，两端都要向后兼容）：
//   新：{bundle, filename, data_b64} —— bundle 是 /api/download 返回的不透明落点令牌，
//       filename 必须是**纯文件名**（不含路径分隔符），目录由桌面端解析令牌决定，
//       于是图片/提示词/example.json/评论能跟模型本体进同一个嵌套目录。
//   旧：{rel_path, data_b64} —— 老桌面端、以及"桌面端判定不分流"（没有 bundle）时继续走这条，
//       行为与历史完全一致（rel_path 相对软件归档根）。
// 判定权在桌面端：扩展只负责「有令牌就用令牌」，绝不自己算分流目录（扩展看不到文件头/类型）。
function pureBundleFilename(name) {
  const s = String(name || '');
  if (!s || s === '.' || s === '..') return '';
  // 含路径分隔符就不是"纯文件名"：不送进 bundle 通道（否则桌面端 4xx，或更糟——写到令牌目录之外）
  if (/[\\/]/.test(s)) return '';
  return s;
}
async function trySoftwareWrite(target, dataB64) {
  const rawSize = Math.floor(dataB64.length * 3 / 4);
  const mb = Math.max(1, Math.ceil(rawSize / 1048576));
  const body = target.bundle
    ? { bundle: target.bundle, filename: target.filename, data_b64: dataB64 }
    : { rel_path: target.relPath, data_b64: dataB64 };
  const r = await bridgeFetch('/api/archive/file', {
    method: 'POST',
    body,
    timeoutMs: Math.min(SW_WRITE_TIMEOUT_MAX_MS, SW_WRITE_TIMEOUT_BASE_MS + mb * SW_WRITE_TIMEOUT_PER_MB_MS),
  });
  const ok = !!(r.httpOk && r.data && r.data.ok);
  // 失败原因要带出来（令牌过期/文件名非法这类 4xx 只有桌面端知道），否则降级文案只能说"写盘失败"
  const msg = ok ? '' : String((r.data && (r.data.msg || r.data.error)) || ('软件写盘失败（HTTP ' + r.status + '）'));
  return { ok, msg, path: ok ? String((r.data && r.data.path) || '') : '' };
}
async function tryDownloadsWrite(relPath, dataB64) {
  const cfg = CFT.config.get() || {};
  const prefix = cfg.fallbackDirPrefix || 'CivitaiArchive';
  const filename = prefix + '/' + String(relPath).replace(/^\/+/, '');
  await chrome.downloads.download({
    url: 'data:application/octet-stream;base64,' + dataB64,
    filename,
    saveAs: false,
    conflictAction: 'overwrite',
  });
  return filename;
}
const DEGRADED_SOFTWARE_MSG = '软件归档通道写盘失败，本文件改落到浏览器下载目录，归档可能不完整';
async function handleWriteFile(payload) {
  const p = payload || {};
  const relPath = String(p.relPath || p.rel_path || '');
  const dataB64 = String(p.dataB64 || p.data_b64 || '');
  const bundle = String(p.bundle || '');
  const filename = pureBundleFilename(p.filename);
  const useBundle = !!(bundle && filename);
  // bundle 形态缺 filename（或 filename 带路径分隔符）时退回 rel_path：调用方传了 relPath 就还有
  // 老通道可用；两者都没有才是真的参数错误。
  if (useBundle ? !dataB64 : (!relPath || !dataB64)) {
    return { ok: false, saved: '', channel: 'downloads', msg: useBundle ? 'dataB64 不能为空' : 'relPath 与 dataB64 不能为空' };
  }
  const target = useBundle ? { bundle, filename, relPath } : { relPath };
  // downloads 降级时的落点名：bundle 形态理论上不依赖 relPath，但调用方一般两者都带；
  // 只带了 bundle 就用纯文件名兜底，绝不因为走了新形态就把文件丢掉。
  const downloadsRelPath = relPath || filename;
  const rawSize = Math.floor(dataB64.length * 3 / 4);
  if (rawSize > RAW_SIZE_SOFTWARE_MAX) {
    return { ok: false, saved: '', channel: 'downloads', msg: '文件过大（约 ' + (rawSize / 1048576).toFixed(1) + 'MB，超过 32MB 上限）' };
  }
  const cfg = await handleGetArchiveConfig();
  // 软件通道本该可用 → 后面任何 downloads 落盘/放弃都算「降级」，要在响应里显式暴露
  const degraded = cfg.channel === 'software';
  let softwareErrMsg = '';
  if (degraded) {
    try {
      const w = await trySoftwareWrite(target, dataB64);
      if (w.ok) {
        return { ok: true, saved: 'software', channel: 'software', msg: '', path: w.path };
      }
      softwareErrMsg = w.msg;
      invalidateArchiveConfigCache('软件写盘返回失败，缓存的软件通道已不可信');
      bgLog('warn', '软件写盘返回失败，降级 downloads: ' + (useBundle ? 'bundle:' + filename : relPath) + ' — ' + w.msg);
    } catch (e) {
      softwareErrMsg = String((e && e.message) || e);
      invalidateArchiveConfigCache('软件写盘异常，缓存的软件通道已不可信');
      bgLog('warn', '软件写盘异常，降级 downloads: ' + (useBundle ? 'bundle:' + filename : relPath), e);
    }
  }
  if (rawSize > RAW_SIZE_DOWNLOADS_MAX) {
    return {
      ok: false, saved: '', channel: cfg.channel, degraded,
      msg: (degraded ? '软件写盘失败，且文件过大无法降级（约 ' : '文件过大且软件未在线（约 ') + (rawSize / 1048576).toFixed(1) + 'MB，降级上限 20MB）',
      degradedMsg: degraded ? DEGRADED_SOFTWARE_MSG + '（该文件未落任何目录）' + (softwareErrMsg ? '：' + softwareErrMsg : '') : '',
    };
  }
  try {
    const savedName = await tryDownloadsWrite(downloadsRelPath, dataB64);
    return {
      ok: true, saved: 'downloads', channel: 'downloads', msg: '', degraded,
      degradedMsg: degraded ? DEGRADED_SOFTWARE_MSG + '：' + savedName + (softwareErrMsg ? '（软件侧原因: ' + softwareErrMsg + '）' : '') : '',
    };
  } catch (e) {
    return {
      ok: false, saved: '', channel: 'downloads', degraded,
      msg: '浏览器下载失败: ' + String((e && e.message) || e),
      degradedMsg: degraded ? DEGRADED_SOFTWARE_MSG + '（浏览器下载也失败）' + (softwareErrMsg ? '：' + softwareErrMsg : '') : '',
    };
  }
}

async function handleRecordMediaLedger(payload) {
  const p = payload || {};
  const kind = String(p.kind || 'image').slice(0, 8);
  const imageId = String(p.imageId || p.id || '').slice(0, 40);
  if (!/^\d+$/.test(imageId) || !['image', 'post'].includes(kind)) {
    return { ok: false, msg: '无效的媒体 ID' };
  }
  const body = { items: [{
    kind, id: imageId, url: String(p.url || p.pageUrl || ''),
    title: String(p.title || '').slice(0, 300),
    status: p.status === 'archived' ? 'archived' : 'downloaded',
    path: String(p.path || '').slice(0, 1000),
    bytes: Number(p.bytes) >= 0 ? Math.floor(Number(p.bytes)) : 0,
    sha256: String(p.sha256 || '').slice(0, 128),
    source: 'chrome-extension',
  }] };
  try {
    const r = await bridgeFetch('/api/ext/media/ledger', { method: 'POST', body, timeoutMs: 8000 });
    const d = (r && r.data) || {};
    const accepted = d.accepted || 0;
    if (!(r.httpOk && d.ok && accepted)) {
      bgLog('warn', '媒体账本上报未被桌面端接受: ' + String(d.msg || ('HTTP ' + r.status)),
        { kind, id: imageId, accepted, rejected: d.rejected || 0 });
    }
    return { ok: !!(r.httpOk && d.ok && accepted), accepted,
      autoClose: d.auto_close || null, msg: String(d.msg || '') };
  } catch (_) {
    return { ok: false, unreachable: true, msg: '桌面端未响应' };
  }
}

// ---- sendModelToSoftware（模型本体转发软件下载，10s 超时 + badge） ----
// 响应除 {ok, msg} 外，还要把桌面端的落点三件套原样回传给 offscreen：
//   bundle   —— 本次模型的不透明落点令牌，后续附属文件（封面/配图/提示词/example.json/评论）
//                用它写进"模型本体真正所在的那个目录"；老桌面端没有 → 空串
//   dest_dir —— 人类可读的绝对落点（只用于展示，扩展绝不解析它来拼路径）
//   routed   —— 桌面端是否真的按类型分流了
// 三者缺失时形状保持不变（空串/false），worker 会完整退回旧的 destSubdir/dirName 行为。
function softwareRouteInfo(data) {
  const d = data || {};
  return {
    bundle: typeof d.bundle === 'string' ? d.bundle : '',
    destDir: typeof d.dest_dir === 'string' ? d.dest_dir : '',
    routed: d.routed === true,
  };
}
async function handleSendModelToSoftware(payload) {
  const url = String((payload && (payload.downloadUrl || payload.url)) || '');
  if (!url || !CIVITAI_RE.test(url)) return { ok: false, msg: '仅支持 Civitai 模型页链接', ...softwareRouteInfo(null) };
  try {
    // caps:["bundle"] 是能力协商：告诉桌面端「本扩展收得住落点令牌」。
    // 桌面端只有看到这个才允许按类型分流 —— 分流后本体进 ComfyUI 目录，附属文件必须靠令牌才
    // 能跟着走；不带 caps 的老桌面/老扩展组合下，桌面端会保持 <归档根>/<目录名> 的旧落点。
    const r = await bridgeFetch('/api/download', {
      method: 'POST', body: { url, dest_subdir: String((payload && payload.destSubdir) || ''), caps: ['bundle'] }, timeoutMs: 10000,
    });
    const route = softwareRouteInfo(r.data);
    if (r.httpOk && r.data && r.data.ok) {
      badge('✓', '#1a73e8', 3000);
      await markSubmitted(url, String((payload && payload.pageUrl) || ''));
      return { ok: true, msg: r.data.msg || '已开始下载', ...route };
    }
    badge('!', '#d93025', 3000);
    // 失败也带回 dest_dir：桌面端多半已经把任务落到某个目录了，用户看得到位置比只看"失败"有用
    return { ok: false, msg: (r.data && r.data.msg) || '下载启动失败', ...route };
  } catch (_) {
    badge('!', '#d93025', 3000);
    return { ok: false, msg: '无法连接 CivitaiFreeTool（请先打开软件）', ...softwareRouteInfo(null) };
  }
}

// ---- checkLibrary（软件离线一律 {found:false}） ----
async function handleCheckLibrary(payload) {
  const vid = String((payload && (payload.versionId || payload.version_id)) || '');
  try {
    const r = await bridgeFetch('/api/library/check?version_id=' + encodeURIComponent(vid), { timeoutMs: 8000 });
    if (r.httpOk && r.data && r.data.ok) {
      return { ok: true, found: !!r.data.found, paths: r.data.paths || [] };
    }
  } catch (_) {
    // 离线走默认
  }
  return { ok: true, found: false, paths: [] };
}

// ---- notifyArchiveDone（尽力而为，失败静默 {ok:false}） ----
async function handleNotifyArchiveDone(payload) {
  try {
    const r = await bridgeFetch('/api/archive/done', {
      method: 'POST', body: { dir_name: String((payload && payload.dirName) || '') }, timeoutMs: 8000,
    });
    return { ok: !!(r.httpOk && r.data && r.data.ok) };
  } catch (_) {
    return { ok: false };
  }
}

// ---- startArchive：取目标 tab → content 采集 → 建 offscreen → 下发 archive ----
async function resolveTargetTab(tabId) {
  if (tabId) {
    try {
      const t = await chrome.tabs.get(tabId);
      if (t) return t;
    } catch (_) {}
  }
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return (tabs && tabs[0]) || null;
}
async function handleStartArchive(payload, sendResponse) {
  let tab = null;
  try {
    tab = await resolveTargetTab(payload && payload.tabId);
  } catch (_) {
    tab = null;
  }
  if (!tab || !tab.id) {
    sendResponse({ ok: false, msg: '请先打开 Civitai 模型页' });
    return;
  }
  let collected = null;
  try {
    // content 侧 answer() 回传完整信封 {__cft,to,type,payload}，解包 payload
    const env = await chrome.tabs.sendMessage(tab.id, { __cft: true, to: 'content', type: 'collectPage', payload: {} });
    collected = (env && env.payload) ? env.payload : env;
  } catch (_) {
    collected = null;
  }
  if (!collected || !collected.modelId) {
    // 三种情形分开说，否则「已装扩展但页面早于安装」也会被同一句「请先打开模型页」误导
    let msg = '请先打开 Civitai 模型页';
    if (collected) msg = '未能从页面识别出模型 ID，请刷新该页面后重试';
    else if (CftTabs.modelLink(String(tab.url || ''))) msg = '当前模型页还未接入助手，请刷新该页面后重试';
    sendResponse({ ok: false, msg });
    return;
  }
  try {
    await ensureOffscreen();
  } catch (e) {
    bgLog('error', 'offscreen 创建失败', e);
    sendResponse({ ok: false, msg: '离屏文档创建失败' });
    return;
  }
  // 等 offscreen 的真实应答再回话（契约 17）：忙时它回 {ok:false,msg:'归档任务进行中'}，
  // 必须原样转发给页面 —— 旧实现一律先回「归档已开始」，重复点击后页面假忙 45s 才被看门狗解套。
  let resp = null;
  try {
    resp = await chrome.runtime.sendMessage({
      __cft: true, to: 'offscreen', type: 'archive',
      // pageUrl 与单图链路同一条硬约束（契约 §2.1）：offscreen 靠它定站点、决定能不能借这个 tab。
      // content 报空时用 tab.url 兜底 —— bg 手里就有这个 tab，留空只会把登录态取数降级成匿名直连。
      payload: { ...collected, tabId: tab.id, pageUrl: String(collected.pageUrl || tab.url || '') },
    });
  } catch (e) {
    bgLog('error', 'archive 下发离屏失败', e);
    sendResponse({ ok: false, msg: '归档启动失败：' + String((e && e.message) || e) });
    return;
  }
  const r = (resp && typeof resp === 'object') ? resp : {};
  if (r.ok) sendResponse({ ok: true, msg: r.msg || '归档已开始' });
  // kind 透传（契约 19 分级）：offscreen 忙时应答带 kind:'cancel' → content 中性收尾；
  // 上面两处 bg 自身异常（离屏文档创建失败/归档启动失败）不带 kind → content 缺省走红错。
  else sendResponse({ ok: false, kind: r.kind || '', msg: r.msg || '归档未开始' });
}

// ---- archiveBatch：批量归档（契约 8.3）。collectPage 成功用 {modelId,modelVersionId,aboutText}；
// 失败/超时/页面已关 → CftTabs.modelLink(url) 解析 {id,version} 兜底，aboutText 置空。 ----
async function collectBatchRow(tabId) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const timer = setTimeout(() => done(null), ARCHIVE_BATCH_COLLECT_MS);
    chrome.tabs.sendMessage(tabId, { __cft: true, to: 'content', type: 'collectPage', payload: {} })
      .then((env) => { clearTimeout(timer); done((env && env.payload) ? env.payload : env); })
      .catch(() => { clearTimeout(timer); done(null); });
  });
}
function parseBatchRowByUrl(url) {
  const link = CftTabs.modelLink(String(url || ''));
  if (!link) return null;
  return { modelId: link.id, modelVersionId: link.version || '', aboutText: '' };
}
async function handleArchiveBatchStart(payload) {
  const rows = (payload && Array.isArray(payload.rows)) ? payload.rows : [];
  if (!rows.length || rows.length > ARCHIVE_BATCH_MAX_ROWS) {
    return { ok: false, msg: '请勾选 1–' + ARCHIVE_BATCH_MAX_ROWS + ' 个模型页' };
  }
  const items = [];
  let skipped = 0;
  for (const row of rows) {
    const tabId = row && row.tabId;
    const url = row && row.url;
    if (!tabId || !url) { skipped++; continue; }
    let collected = null;
    try { collected = await collectBatchRow(tabId); } catch (_) { collected = null; }
    let modelId = collected && collected.modelId;
    let modelVersionId = collected ? String(collected.modelVersionId || '') : '';
    let aboutText = collected ? String(collected.aboutText || '') : '';
    if (!modelId) {
      const fb = parseBatchRowByUrl(url);
      if (!fb) { skipped++; continue; }
      modelId = fb.modelId; modelVersionId = fb.modelVersionId; aboutText = '';
    }
    items.push({ tabId, url, modelId, modelVersionId, pageUrl: url, aboutText });
  }
  if (!items.length) return { ok: false, msg: '未能从勾选页面解析出有效模型页', skipped };
  try {
    await ensureOffscreen();
  } catch (e) {
    bgLog('error', 'offscreen 创建失败', e);
    return { ok: false, msg: '离屏文档创建失败', skipped };
  }
  const jobId = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  let resp = null;
  try {
    resp = await chrome.runtime.sendMessage({
      __cft: true, to: 'offscreen', type: 'archiveBatch', payload: { jobId, items },
    });
  } catch (e) {
    bgLog('error', 'archiveBatch 下发离屏失败', e);
    return { ok: false, msg: '归档批启动失败: ' + String((e && e.message) || e), skipped };
  }
  const r = (resp && typeof resp === 'object') ? resp : {};
  if (r.ok && r.started) {
    // 归档进度用全局徽章；逐标签状态徽章会盖住它，先收起，批结束再从缓存补回
    _statusBatchRunning = true;
    void clearStatusBadges();
    badge('0/' + items.length, '#1a73e8'); // 初始 badge 0/N，蓝色
  }
  return { ok: true, jobId, total: items.length, skipped, ...r };
}
// status/cancel 纯转发 offscreen，响应原样透传（契约 8.1/8.3）
async function forwardBatchControl(type, payload) {
  let resp = null;
  try {
    resp = await chrome.runtime.sendMessage({ __cft: true, to: 'offscreen', type, payload: payload || {} });
  } catch (e) {
    return { ok: false, msg: '转发离屏失败: ' + String((e && e.message) || e) };
  }
  if (type === 'archiveBatchStatus' && resp && resp.running === false && _statusBatchRunning) {
    _statusBatchRunning = false;
    scheduleStatusBadges(250);
  }
  return (resp && typeof resp === 'object') ? resp : { ok: true };
}
function handleArchiveBatchStatus(payload) { return forwardBatchControl('archiveBatchStatus', payload); }
function handleArchiveBatchCancel(payload) { return forwardBatchControl('archiveBatchCancel', payload); }
// offscreen 进度 badge：批结束发空文本，同时把背景色清回默认
function handleArchiveBadge(payload) {
  const text = String((payload && payload.text) || '');
  chrome.action.setBadgeText({ text }).catch(() => {});
  if (!text) {
    // 清回真实默认色（契约 19）：Chrome 的默认徽章底色是主题色，不是固定值——渲染层
    // （icon_with_badge_image_source.cc）只在 alpha=0 时回落 kColorExtensionIconBadgeBackgroundDefault，
    // 所以这里必须给全透明色而不是把 #d93025 硬写回去（那会把工具栏徽章钉成红色）。
    chrome.action.setBadgeBackgroundColor({ color: [0, 0, 0, 0] }).catch(() => {});
    if (_statusBatchRunning) {
      _statusBatchRunning = false;
      scheduleStatusBadges(250);       // 归档结束：把逐标签下载状态徽章补回来
    }
  }
  return { ok: true };
}

// ---- saveSingleImage：ensureOffscreen 后原样重发给 offscreen，再把应答 relay 回 content ----
// 说明：B 侧 offscreen 可能直接应答 content 的原消息；此处 relay 保证即使它只应答
// 转发消息，content 也能拿到结果（重复 sendResponse 会被浏览器忽略，无害）。
// pageUrl 是单图链路的硬约束（契约 §2.1）：offscreen 靠它判站点、决定借哪个标签页发数据请求。
// content 应当自带发起文档的 URL；缺失时用 sender.tab.url 兜底（bg 拿得到），绝不留空 ——
// 空 pageUrl 会让 offscreen 把一个站点未知的 tab 当候选借出去，跨站请求被记成"带登录态"。
function forwardSaveSingleImage(payload, sender, sendResponse) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const tab = (sender && sender.tab) || null;
  const tabId = p.tabId || (tab && tab.id) || 0;
  const pageUrl = String(p.pageUrl || (tab && tab.url) || '');
  ensureOffscreen().then(() => chrome.runtime.sendMessage({
    __cft: true, to: 'offscreen', type: 'saveSingleImage', payload: { ...p, tabId, pageUrl },
  })).then((r) => {
    try {
      sendResponse(r && typeof r === 'object' ? r : { ok: true });
    } catch (_) {}
  }).catch((e) => {
    bgLog('error', 'saveSingleImage 转发失败', e);
    try {
      sendResponse({ ok: false, msg: '图片转存失败: ' + String((e && e.message) || e) });
    } catch (_) {}
  });
}

// ---- 参考图库徽章（content/image-badge.js 的「📚 存为参考图」）：bg 只做 bridgeFetch 转发 ----
// 与 saveSingleImage 的区别：下载与落盘全在桌面端做（/api/reference/*，契约见冻结契约·参考图库 v1），
// 不经 offscreen、不借标签页通道。pageUrl 沿用单图链路的兜底规则：发起文档自己报的优先、
// sender.tab.url 补齐、都拿不到就留空 —— 绝不编造。
async function handleSaveReferenceImage(payload, sender) {
  const p = (payload && typeof payload === 'object') ? payload : {};
  const tab = (sender && sender.tab) || null;
  const body = {
    imageId: String(p.imageId == null ? '' : p.imageId),
    originalUrl: String(p.originalUrl || ''),
    ext: String(p.ext || ''),
    pageUrl: String(p.pageUrl || (tab && tab.url) || ''),
  };
  try {
    // 桌面端要拉元数据 + 下载原图（失败为 too_large 时还会降档重试），给足 120s；
    // sendBg 无宿主超时（同 SW_WRITE_TIMEOUT 的考量），慢盘大图不该被扩展侧掐死。
    const r = await bridgeFetch('/api/reference/save', { method: 'POST', body, timeoutMs: 120000 });
    const d = (r && r.data) || {};
    if (r.httpOk && d.ok) {
      return { ok: true, already: !!d.already, path: String(d.path || ''),
               collection: String(d.collection || ''), hasMeta: !!d.hasMeta, reason: String(d.reason || '') };
    }
    // 404 = 旧桌面端没有 /api/reference/* 端点：单独分流成「版本过旧」文案（契约 18），
    // 不然用户看到的是裸 HTTP 状态码，猜不到要去升级软件。
    if (r.status === 404) return { ok: false, tooOld: true, msg: '桌面端版本过旧，请升级后重试' };
    return { ok: false, msg: String(d.msg || d.reason || ('HTTP ' + ((r && r.status) || 0))) };
  } catch (_) {
    // 桥连不上/超时：content 只弹一次「桌面端未响应」，失败原因落在徽章 tooltip，不反复刷错
    return { ok: false, unreachable: true, msg: '桌面端未响应' };
  }
}

// savedImageDone 代发（契约 19）：offscreen 没有 chrome.tabs（直调必抛），单图保存完成后的
// 多标签页徽章同步由 bg 代查代发；URL 白名单与 offscreen 旧实现逐字一致，无监听器的 tab 静默忽略。
async function handleBroadcastSavedImage(payload) {
  const imageId = String((payload && payload.imageId) || '');
  if (!/^\d+$/.test(imageId)) return { ok: false, msg: '无效的 imageId' };
  let tabs = [];
  try {
    tabs = await chrome.tabs.query({ url: [
      'https://civitai.com/images/*', 'https://www.civitai.com/images/*',
      'https://civitai.red/images/*', 'https://www.civitai.red/images/*',
      'https://civitai.com/posts/*', 'https://www.civitai.com/posts/*',
      'https://civitai.red/posts/*', 'https://www.civitai.red/posts/*',
    ] });
  } catch (e) {
    bgLog('warn', 'savedImageDone 查询标签页失败', e);
    return { ok: false, msg: '查询标签页失败' };
  }
  let sent = 0;
  for (const t of tabs || []) {
    if (!t || t.id == null) continue;
    try {
      await chrome.tabs.sendMessage(t.id,
        { __cft: true, to: 'content', type: 'savedImageDone', payload: { ok: true, imageId } });
      sent += 1;
    } catch (_) { /* 无监听器则静默 */ }
  }
  return { ok: true, sent };
}

// 预点亮查询：ok:true 时带 saved/collection；桌面端不在或端点缺失一律 {ok:false, unreachable}，
// content 侧对失败静默（自动预检进冷却），绝不弹提示。
async function handleCheckReferenceImage(payload) {
  const id = String((payload && payload.imageId) || '');
  try {
    const r = await bridgeFetch('/api/reference/check?imageId=' + encodeURIComponent(id), { timeoutMs: 6000 });
    const d = (r && r.data) || {};
    if (r.httpOk && d.ok) {
      return { ok: true, saved: !!d.saved, collection: String(d.collection || '') };
    }
    // 404 = 旧桌面端没有参考图端点（契约 18）：与 save 同一句「版本过旧」；content 侧对预检
    // 失败仍静默冷却，但会回滚重排（image-badge.js），桌面端升级后徽章自动点亮。
    if (r.status === 404) return { ok: false, unreachable: true, tooOld: true, msg: '桌面端版本过旧，请升级后重试' };
    return { ok: false, unreachable: true, msg: String(d.msg || d.reason || '') };
  } catch (_) {
    return { ok: false, unreachable: true, msg: '桌面端未响应' };
  }
}

// ---- onMessage 总线：归档信封 {__cft:true,to:'bg'} + 上游批量 cft-batch-*，互不覆盖 ----
async function openExtensionSidePanel(sender) {
  try {
    if (ext.sidePanel && typeof ext.sidePanel.open === 'function') {
      const windowId = sender && sender.tab ? sender.tab.windowId : null;
      if (!Number.isFinite(windowId)) return { ok: false, msg: '找不到当前窗口' };
      await ext.sidePanel.open({ windowId });
      return { ok: true };
    }
    if (ext.sidebarAction && typeof ext.sidebarAction.open === 'function') {
      await ext.sidebarAction.open();
      return { ok: true };
    }
    return { ok: false, msg: '当前浏览器不支持侧栏 API' };
  } catch (e) {
    return { ok: false, msg: String((e && e.message) || e) };
  }
}

ext.runtime.onMessage.addListener((msg, sender, respond) => {
  if (!msg) return false;
  // 归档助手信封
  if (msg.__cft === true && msg.to === 'bg') {
    const type = msg.type;
    const payload = msg.payload || {};
    (async () => {
      switch (type) {
        case 'startArchive':
          await handleStartArchive(payload, respond);
          break;
        case 'getArchiveConfig':
          respond(await handleGetArchiveConfig());
          break;
        case 'invalidateArchiveConfig': // 用户在 CFT 改了归档目录后由 UI 侧调用，立刻重探活
          invalidateArchiveConfigCache(String((payload && payload.reason) || '调用方要求失效'));
          respond({ ok: true });
          break;
        case 'syncExtState': // 弹层/侧栏要立刻看桌面权威值时点一次；force=true 跳过限流
          respond(await syncExtStateWithDesktop(!!(payload && payload.force)));
          break;
        case 'appendExtHistory': // 归档记录上收桌面端；unsupported 时调用方退回旧的磁盘镜像
          respond(await handleAppendExtHistory(payload));
          break;
        case 'writeFile':
          respond(await handleWriteFile(payload));
          break;
        case 'recordMediaLedger':
          respond(await handleRecordMediaLedger(payload));
          break;
        case 'sendModelToSoftware':
          respond(await handleSendModelToSoftware(payload));
          break;
        case 'checkLibrary':
          respond(await handleCheckLibrary(payload));
          break;
        case 'sendContent': {
          // offscreen 文档没有 chrome.tabs，content 消息统一由这里代发（见 archive-worker.sendContent）
          const tabId = Number(payload && payload.tabId);
          if (!Number.isFinite(tabId)) { respond({ ok: false, msg: '无效的标签页' }); break; }
          try {
            respond(await chrome.tabs.sendMessage(tabId, {
              __cft: true, to: 'content',
              type: (payload && payload.type) || '', payload: (payload && payload.payload) || {},
            }));
          } catch (e) {
            respond({ ok: false, msg: String((e && e.message) || e) });
          }
          break;
        }
        case 'log':
          // offscreen 无 chrome.storage，日志由这里落到扩展存储（诊断用）
          bgLog((payload && payload.lvl) || 'info',
                '[offscreen] ' + String((payload && payload.msg) || ''),
                (payload && payload.err) || undefined);
          respond({ ok: true });
          break;
        case 'notifyArchiveDone':
          respond(await handleNotifyArchiveDone(payload));
          break;
        case 'saveSingleImage':
          forwardSaveSingleImage(payload, sender, respond);
          break;
        case 'broadcastSavedImage': // 单图保存完成的徽章同步：offscreen 无 chrome.tabs，bg 代查代发
          respond(sender && sender.id === ext.runtime.id
            ? await handleBroadcastSavedImage(payload)
            : { ok: false, msg: '拒绝来源不明的广播请求' });
          break;
        case 'saveReferenceImage': // 参考图徽章：桌面端落盘 + sqlite 登记（/api/reference/save）
          respond(await handleSaveReferenceImage(payload, sender));
          break;
        case 'checkReferenceImage': // 参考图徽章预点亮：这张图是否已在参考图库
          respond(await handleCheckReferenceImage(payload));
          break;
        case 'archiveBatchStart':
          respond(await handleArchiveBatchStart(payload));
          break;
        case 'archiveBatchStatus':
          respond(await handleArchiveBatchStatus(payload));
          break;
        case 'archiveBatchCancel':
          respond(await handleArchiveBatchCancel(payload));
          break;
        case 'archiveBadge':
          respond(handleArchiveBadge(payload));
          break;
        case 'modelStatusQuery':
          respond(await handleModelStatusQuery(payload, sender));
          break;
        case 'openSidePanel':
          respond(await openExtensionSidePanel(sender));
          break;
        case 'modelStatusCache':
          respond(await handleModelStatusCache(payload));
          break;
        case 'queueHudQuery':
          respond(sender && sender.id === ext.runtime.id
            ? await handleQueueHudQuery(payload)
            : { ok: false, offline: true, msg: '拒绝来源不明的队列查询', tasks: [], counts: {} });
          break;
        case 'openCft':
          respond(sender && sender.id === ext.runtime.id
            ? await handleOpenCft()
            : { ok: false, msg: '拒绝来源不明的打开请求' });
          break;
        case 'extDiagnostics':
          respond(sender && sender.id === ext.runtime.id
            ? await handleExtDiagnostics()
            : { ok: false, msg: '拒绝来源不明的诊断请求' });
          break;
        case 'modelTrialSet':
          respond(sender && sender.id === ext.runtime.id
            ? await handleModelTrialSet(payload)
            : { ok: false, msg: '拒绝来源不明的试跑标记请求' });
          break;
        case 'checkModelUpdates':
          respond(sender && sender.id === ext.runtime.id
            ? await handleCheckModelUpdates(payload)
            : { ok: false, msg: '拒绝来源不明的检查请求' });
          break;
        case 'modelUpdateState':
          respond(sender && sender.id === ext.runtime.id
            ? await handleModelUpdateState()
            : { ok: false, msg: '拒绝来源不明的查询' });
          break;
        case 'pageDependencies':
          respond(sender && sender.id === ext.runtime.id
            ? await handlePageDependencies(payload)
            : { ok: false, msg: '拒绝来源不明的依赖请求' });
          break;
        case 'pageDependenciesBatch':
          respond(sender && sender.id === ext.runtime.id
            ? await handlePageDependenciesBatch(payload)
            : { ok: false, msg: '拒绝来源不明的批量依赖请求' });
          break;
        case 'dependencyResolve':
          respond(sender && sender.id === ext.runtime.id
            ? await handleDependencyResolve(payload)
            : { ok: false, msg: '拒绝来源不明的依赖请求' });
          break;
        case 'dependencySend':
          respond(sender && sender.id === ext.runtime.id
            ? await handleDependencySend(payload)
            : { ok: false, msg: '拒绝来源不明的依赖交接' });
          break;
        case 'revealPath':
          respond(sender && sender.id === ext.runtime.id
            ? await handleRevealPath(payload)
            : { ok: false, msg: '拒绝来源不明的打开请求' });
          break;
        case 'contentError': {
          // 内容脚本用 guard.js 上报的页面侧异常：落到扩展日志，弹层/诊断可查
          const err = payload || {};
          const where = String(err.module || 'page') + (err.path ? ' @' + String(err.path) : '');
          bgLog('warn', '[page] ' + where + ': ' + String(err.message || ''),
            err.stack || undefined);
          respond({ ok: true });
          break;
        }
        case 'notifyTaskDone':
          respond(sender && sender.id === ext.runtime.id
            ? await notifyTaskDone(payload)
            : { ok: false, msg: '拒绝来源不明的通知请求' });
          break;
        case 'finalizeGet':
          respond(await handleFinalizeGet());
          break;
        case 'finalizeSet':
          respond(sender && sender.id === ext.runtime.id
            ? await handleFinalizeSet(payload)
            : { ok: false, msg: '拒绝来源不明的自动收尾设置' });
          break;
        case 'collectStart':
          respond(sender && sender.id === ext.runtime.id
            ? await handleCollectStart()
            : { ok: false, msg: '拒绝来源不明的收集请求' });
          break;
        case 'collectStatus':
          respond(await handleCollectStatus());
          break;
        case 'collectCancel':
          respond(sender && sender.id === ext.runtime.id
            ? await handleCollectCancel()
            : { ok: false, msg: '拒绝来源不明的收集请求' });
          break;
        case 'collectFinish':
          respond(sender && sender.id === ext.runtime.id
            ? await handleCollectFinish()
            : { ok: false, msg: '拒绝来源不明的收集请求' });
          break;
        default:
          respond({ ok: false, msg: '未知消息类型: ' + type });
      }
    })().catch((e) => {
      bgLog('error', 'bg 消息处理异常: ' + type, e);
      try {
        respond({ ok: false, msg: String((e && e.message) || e) });
      } catch (_) {}
    });
    return true;
  }
  // 上游 v1.3.0 批量提交消息
  if (sender.id === ext.runtime.id && ['cft-batch-start', 'cft-batch-status', 'cft-batch-clear'].includes(msg.type)) {
    (async () => {
      await ready;
      if (msg.type === 'cft-batch-clear') {
        if (starting || job?.running) return { ok: false, msg: '提交中不能清除记录' };
        job = null; await save(); badge('', '#0a84ff');
        return { ok: true, job };
      }
      return msg.type === 'cft-batch-start' ? start(msg.urls) : { ok: true, job };
    })()
      .then(respond, () => respond({ ok: false, msg: '扩展状态读取失败，请重新加载扩展' }));
    return true;
  }
  return false;
});