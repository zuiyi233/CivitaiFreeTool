const ext = typeof browser !== 'undefined' ? browser : chrome;
const $ = id => document.getElementById(id);
// tabs-common.js 以 <script> 先于本文件加载，全局为 CftTabs；文件缺失时兜底成空对象，别让整窗白屏
const CT = globalThis.CftTabs || {};
// 依赖顺序 tabs-common → lib/tabrows.js → lib/enrich.js（见 lib/enrich.test.cjs 顶部契约）。
// 这两个模块是纯逻辑/纯取数，缺任一个都只该让"筛选"或"补全"降级，不该让列表消失。
const ROWS = globalThis.CftRows || {};
const ENRICH = (globalThis.CFT && globalThis.CFT.enrich) || {};
const MS = (globalThis.CFT && globalThis.CFT.modelStatus) || null;
const PD = globalThis.CftPageDeps || {};
const BRIDGE = 'http://127.0.0.1:47531';
const SIDE = globalThis.__CFT_SIDE_PANEL__ === true;
const TASK_KEY = 'cftExtTasks';   // 「下载任务」的跟踪快照：必须过 storage，小窗关掉再开还在
const FILTER_KEY = 'cftExtFiltersV1';   // 只持久化筛选/排序，不持久化搜索词
const FILTER_IDS = ['fType', 'fBase', 'fState', 'fSub', 'fDl', 'sort'];
const HISTORY_KEY = 'cftPageHistoryV1';   // 页面级历史：只看过哪些模型页，与下载历史无关
const COLLECT_KEY = 'cftCollectSession';   // 收集模式会话（bg 维护，popup 只读状态与发指令）
let tabs = [], rows = [], selected = new Set(), seenKeys = new Set(), firstRows = true, active = null, job = null, online = false, busy = false, refreshSerial = 0;
let currentPage = null, currentTitle = '', listPageTabId = null, diagTextCache = '';
let depState = { loading: false, checked: false, sending: false, sent: false,
  refs: [], items: [], warnings: [], status: '', selected: new Set(), libraryReady: true };
let depBatchState = { active: false, loading: false, sending: false, sent: false,
  data: null, refs: [], items: [], warnings: [], status: '', selected: new Set() };
let collectState = { active: false, started_at: 0, count: 0, items: [], busy: false, status: '', error: '' };
let built = { rows: [], others: [], summary: null }, enrichSummary = null, enriching = false;
let taskState = { at: 0, items: [] };
let viewMode = 'current';
let savedFilters = null;
let pageHistory = [], historyLoading = false, checkingUpdates = false;
// 下载状态：loaded=false 时“未知”筛选不生效、徽章不出现，避免把“还没查”画成“未下载”
let dlMeta = { loaded: false, at: 0, offline: false, error: '', library: null, updates: null };
let dlRefreshing = false, dlQueued = null, dlRetry = 0, lastTaskTerminalSig = '';
let mediaCleanupState = { rows: [], bridge: null, loading: false, status: '', poll: null };
// 连接探测结论：缓存没到期时不会再问桥，但桥已经连不上就得把「这是上次缓存」说出来
let statusHealthOffline = false;
// cftState.reason: connecting | ok | offline | not-cft | too-old —— 三种「不在线」要给用户不同动作
let cftState = {ok:false, reason:'connecting', version:''};
let bridgeFeatures = null;
const blockedSet = j => new Set([...(j?.completedKeys || []),...(j?.items || []).filter(r => ['sent','sending','waiting','uncertain'].includes(r.status)).map(r => r.key)]);
const blocked = () => blockedSet(job);
const getActiveTab = async () => (await ext.tabs.query({ active: true, currentWindow: true }))[0];
const STATUS_TEXT = {waiting:'等待提交',sending:'正在提交',sent:'已提交',failed:'未提交',uncertain:'待核对'};
// 桌面桥缺 Key 应答：webui.requires_civitai_key → {ok:false, requires_api_key:true, msg:'请先在设置 → 目录与账号填写并保存 Civitai API Key'}。
// bg 的 post() 目前只透传 msg（requires_api_key 字段被丢掉），所以文案匹配是当前主路径，字段判定是前向兼容。
const needsApiKey = r => !!(r && (r.requiresApiKey === true || r.requires_api_key === true || (typeof r.msg === 'string' && /api\s*key/i.test(r.msg) && /(请先|填写|设置|保存)/.test(r.msg))));
const jobNeedsKey = () => !!job && (job.items || []).some(needsApiKey);
const OFFLINE_HINT = '未连接 CFT：请打开桌面版 CivitaiFreeTool，打开后这里会自动重连（也可以点上方「刷新」）。「一键归档／批量归档」不依赖连接，离线会降级到浏览器下载目录，可照常使用。';
const KEY_HINT = '已连接 CFT，但软件里还没保存 Civitai API Key：请在 CFT「设置 → 目录与账号」填写并保存后再发送。归档功能不受影响，可以先归档。';
const KEY_ROW = '需要 API Key · 请在 CFT「设置 → 目录与账号」填写并保存 Civitai API Key';

// ---- storage 助手：chrome.storage 缺失/写失败都不能让界面崩（归档与发送本身不依赖它） ----
async function storeGet(key) {
  try {
    const s = ext.storage && ext.storage.local;
    if (!s || typeof s.get !== 'function') return null;
    const raw = await s.get(key);
    return raw ? raw[key] : null;
  } catch (_) { return null; }
}
async function storeSet(key, value) {
  try {
    const s = ext.storage && ext.storage.local;
    if (!s || typeof s.set !== 'function') return false;
    await s.set({ [key]: value });
    return true;
  } catch (_) { return false; }
}

// ---- 当前页依赖：只把 URL/ID/标题交给本机 CFT；不读页面正文或 Cookie ----
const depSendMessage = (type, payload) => ext.runtime.sendMessage({ __cft: true, to: 'bg', type, payload });
function depLabel(ref, item) {
  const m = item || {};
  return String(m.name || ref.name || (ref.modelVersionId ? '版本 #' + ref.modelVersionId : '模型 #' + (ref.modelId || '?')));
}
function depStateLabel(item) {
  const m = item || {};
  if (m.ambiguous) return { text: '本地多份', cls: 'warn' };
  if (m.local) return { text: '本地已有', cls: 'ok' };
  if (m.match === 'exact') return { text: '可精确补齐', cls: 'exact' };
  return { text: '需确认', cls: 'miss' };
}
function depMeta(ref, item) {
  const m = item || {};
  const parts = [];
  if (m.type || ref.type) parts.push(m.type || ref.type);
  if (m.model_id || ref.modelId) parts.push('模型 ' + (m.model_id || ref.modelId));
  if (m.version_id || ref.modelVersionId) parts.push('版本 ' + (m.version_id || ref.modelVersionId));
  if (m.base || ref.baseModel) parts.push(m.base || ref.baseModel);
  return parts.join(' · ');
}
function renderDepPanel() {
  const panel = $('depPanel'), list = $('depList'), status = $('depStatus'), send = $('depSend'), check = $('depCheck');
  if (!panel || !list) return;
  const supported = !!(currentPage && (currentPage.kind === 'model' || currentPage.kind === 'image') && PD.classify);
  panel.hidden = !supported;
  if (!supported) return;
  if (check) { check.disabled = depState.loading || depState.sending; check.textContent = depState.loading ? '检查中…' : '检查'; }
  if (send) {
    send.disabled = depState.loading || depState.sending || !online || !depState.selected.size;
    send.textContent = depState.sending ? '正在交给桌面端…' : ('在桌面端补齐' + (depState.selected.size ? '（' + depState.selected.size + '）' : ''));
    send.title = !online ? 'CFT 未连接：启动桌面版后再交给它；扩展不会直接下载'
      : depState.sent ? '已经交给桌面端；可在 CFT 依赖面板继续确认' : '只登记引用并打开桌面端依赖面板，不会直接下载';
  }
  if (status) status.textContent = depState.status || (depState.checked ? '' : '点「检查」读取当前页的模型引用；只读 URL 与模型/版本 ID。');
  if (!depState.checked) { list.replaceChildren(); return; }
  const rows = [];
  (depState.refs || []).forEach((ref, i) => {
    const item = (depState.items || [])[i] || {};
    const st = depStateLabel(item);
    const row = document.createElement('label');
    row.className = 'dep-row';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.dataset.depIndex = String(i);
    cb.checked = depState.selected.has(i);
    cb.disabled = !!(item.local && !item.ambiguous);
    const main = document.createElement('span');
    main.className = 'dep-main';
    const name = document.createElement('span');
    name.className = 'dep-name';
    name.textContent = depLabel(ref, item);
    const meta = document.createElement('span');
    meta.className = 'dep-meta';
    meta.textContent = [depMeta(ref, item), item.path || ''].filter(Boolean).join(' · ');
    const badge = document.createElement('span');
    badge.className = 'dep-badge ' + st.cls;
    badge.textContent = st.text;
    main.append(name, meta);
    row.append(cb, main, badge);
    rows.push(row);
  });
  if (!rows.length) {
    const p = document.createElement('p');
    p.className = 'muted';
    p.textContent = (depState.warnings || []).join('；') || '当前页没有可解析的模型引用。';
    rows.push(p);
  } else if ((depState.warnings || []).length) {
    const p = document.createElement('p');
    p.className = 'muted';
    p.textContent = depState.warnings.join('；');
    rows.push(p);
  }
  list.replaceChildren(...rows);
}
async function checkPageDependencies() {
  if (!currentPage || !PD.classify || depState.loading || depState.sending) return;
  depState = { loading: true, checked: false, sending: false, sent: false,
    refs: [], items: [], warnings: [], status: '正在读取当前页依赖…', selected: new Set(), libraryReady: true };
  renderDepPanel();
  try {
    const pageResp = await depSendMessage('pageDependencies', {
      url: currentPage.url, title: currentTitle, kind: currentPage.kind,
    });
    if (!pageResp || !pageResp.ok) {
      depState.loading = false; depState.checked = true;
      depState.status = (pageResp && pageResp.msg) || '当前页依赖读取失败';
      depState.warnings = (pageResp && pageResp.warnings) || [];
      renderDepPanel();
      return;
    }
    depState.refs = Array.isArray(pageResp.refs) ? pageResp.refs : [];
    depState.warnings = Array.isArray(pageResp.warnings) ? pageResp.warnings : [];
    if (!depState.refs.length) {
      depState.loading = false; depState.checked = true; depState.sent = false;
      depState.status = depState.warnings.join('；') || '当前页没有可解析的模型引用。';
      renderDepPanel();
      return;
    }
    if (online) {
      const resolved = await depSendMessage('dependencyResolve', { refs: depState.refs });
      if (resolved && resolved.ok) {
        depState.items = Array.isArray(resolved.items) ? resolved.items : [];
        depState.libraryReady = resolved.library_ready !== false;
        depState.items.forEach((item, i) => { if (!item.local || item.ambiguous) depState.selected.add(i); });
        depState.status = `共 ${depState.refs.length} 个引用；本地已有 ${depState.items.filter((x) => x.local && !x.ambiguous).length}，` +
          `待确认/缺失 ${depState.items.filter((x) => !(x.local && !x.ambiguous)).length}。`;
        if (!depState.libraryReady) depState.status += ' 模型库还没有扫描结果，本地状态可能不完整。';
      } else {
        depState.items = depState.refs.map(() => ({}));
        depState.selected = new Set(depState.refs.map((_, i) => i));
        depState.status = ((resolved && resolved.msg) || '本地状态查询失败') + '；仍可交给桌面端后在依赖面板核对。';
      }
    } else {
      depState.items = depState.refs.map(() => ({}));
      depState.selected = new Set(depState.refs.map((_, i) => i));
      depState.status = 'CFT 未连接，无法核对本地状态；启动桌面端后重新检查，或先把引用交给桌面端。';
    }
    depState.loading = false; depState.checked = true;
    renderDepPanel();
  } catch (e) {
    depState.loading = false; depState.checked = true;
    depState.status = '依赖读取失败：' + String((e && e.message) || e);
    renderDepPanel();
  }
}
async function sendPageDependencies() {
  if (!depState.refs.length || !depState.selected.size || depState.loading || depState.sending) return;
  if (!online) { depState.status = 'CFT 未连接：请先启动桌面版，扩展不会直接下载。'; renderDepPanel(); return; }
  const picked = depState.refs.filter((_, i) => depState.selected.has(i));
  depState.sending = true; depState.status = '正在把引用交给桌面端…';
  renderDepPanel();
  try {
    const pages = currentPage ? [{ url: currentPage.url, title: currentTitle }] : [];
    const r = await depSendMessage('dependencySend', { refs: picked, pages });
    depState.sending = false;
    if (r && r.ok) {
      depState.sent = true; depState.selected = new Set();
      depState.status = `已交给桌面端 ${Number(r.count || picked.length)} 个引用；依赖面板应在 CFT 中打开，仍由你确认版本与文件。`;
      if (Array.isArray(r.warnings) && r.warnings.length) depState.status += ' ' + r.warnings.join('；');
    } else {
      depState.status = (r && r.msg) || '交给桌面端失败';
    }
    renderDepPanel();
  } catch (e) {
    depState.sending = false;
    depState.status = '交给桌面端失败：' + String((e && e.message) || e);
    renderDepPanel();
  }
}

// ---- 批量依赖：多页收集 → 跨页去重 → 勾选后一次性交给桌面端（不在扩展里下载） ----
function renderDepBatchPanel() {
  const panel = $('depBatchPanel'), status = $('depBatchStatus'), pagesEl = $('depBatchPages');
  const list = $('depBatchList'), send = $('depBatchSend'), collect = $('depBatchCollect');
  if (!panel || !list) return;
  panel.hidden = !depBatchState.active;
  if (collect) {
    collect.disabled = depBatchState.loading || depBatchState.sending;
    collect.textContent = depBatchState.loading ? '正在收集…' : '⧉ 收集全部 C 站标签页依赖';
  }
  if (!depBatchState.active) return;
  if (status) status.textContent = depBatchState.status || '点上方按钮收集所有窗口里的 C 站模型页与图片页。';
  if (send) {
    send.disabled = depBatchState.loading || depBatchState.sending || !online || !depBatchState.selected.size;
    send.textContent = depBatchState.sending ? '正在交给桌面端…'
      : ('交给桌面端' + (depBatchState.selected.size ? '（' + depBatchState.selected.size + '）' : ''));
    send.title = !online ? 'CFT 未连接：启动桌面版后再交接；扩展不会直接下载'
      : '一次登记选中引用与来源页面；依赖面板仍由你确认版本与文件';
  }
  if (pagesEl) {
    const pages = (depBatchState.data && depBatchState.data.pages) || [];
    pagesEl.replaceChildren(...pages.map((page) => {
      const row = document.createElement('div');
      row.className = 'dep-batch-page';
      const name = document.createElement('span');
      name.className = 'dep-name';
      name.textContent = page.title || page.url || 'C站页面';
      const meta = document.createElement('span');
      meta.className = 'dep-meta';
      meta.textContent = (page.kind === 'image' ? '图片页' : '模型页') + ' · ' +
        (Array.isArray(page.refs) ? page.refs.length : 0) + ' 个引用' +
        ((page.warnings || []).length ? ' · ' + page.warnings.join('；') : '');
      row.append(name, meta);
      return row;
    }));
  }
  const rows = [];
  (depBatchState.refs || []).slice(0, 200).forEach((ref, i) => {
    const item = (depBatchState.items || [])[i] || {};
    const st = depStateLabel(item);
    const row = document.createElement('label');
    row.className = 'dep-row';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.dataset.depBatchIndex = String(i);
    cb.checked = depBatchState.selected.has(i);
    cb.disabled = !!(item.local && !item.ambiguous);
    const main = document.createElement('span');
    main.className = 'dep-main';
    const name = document.createElement('span');
    name.className = 'dep-name';
    name.textContent = depLabel(ref, item);
    const meta = document.createElement('span');
    meta.className = 'dep-meta';
    meta.textContent = [depMeta(ref, item), item.path || ''].filter(Boolean).join(' · ');
    const badge = document.createElement('span');
    badge.className = 'dep-badge ' + st.cls;
    badge.textContent = st.text;
    main.append(name, meta);
    row.append(cb, main, badge);
    rows.push(row);
  });
  if (!rows.length) {
    const p = document.createElement('p');
    p.className = 'muted';
    p.textContent = depBatchState.loading ? '正在读取各页依赖…'
      : ((depBatchState.warnings || []).join('；') || '没有收集到模型引用。');
    rows.push(p);
  }
  list.replaceChildren(...rows);
}
async function collectAllPageDependencies() {
  if (depBatchState.loading || depBatchState.sending) return;
  depBatchState = { active: true, loading: true, sending: false, sent: false,
    data: null, refs: [], items: [], warnings: [], status: '正在读取所有 C 站标签页…', selected: new Set() };
  renderDepBatchPanel();
  try {
    const pageResp = await depSendMessage('pageDependenciesBatch', {});
    if (!pageResp || !pageResp.ok) {
      depBatchState.loading = false;
      depBatchState.status = (pageResp && pageResp.msg) || '批量依赖读取失败';
      depBatchState.warnings = (pageResp && pageResp.warnings) || [];
      renderDepBatchPanel();
      return;
    }
    depBatchState.data = pageResp;
    depBatchState.refs = Array.isArray(pageResp.refs) ? pageResp.refs : [];
    depBatchState.warnings = Array.isArray(pageResp.warnings) ? pageResp.warnings : [];
    if (!depBatchState.refs.length) {
      depBatchState.loading = false;
      depBatchState.status = depBatchState.warnings.join('；') || '这些页面没有可解析的模型引用。';
      renderDepBatchPanel();
      return;
    }
    if (online) {
      const resolved = await depSendMessage('dependencyResolve', { refs: depBatchState.refs });
      if (resolved && resolved.ok) {
        depBatchState.items = Array.isArray(resolved.items) ? resolved.items : [];
        depBatchState.items.forEach((item, i) => { if (!item.local || item.ambiguous) depBatchState.selected.add(i); });
        const local = depBatchState.items.filter((x) => x.local && !x.ambiguous).length;
        depBatchState.status = `来自 ${((pageResp.pages || []).length)} 个页面，去重后 ${depBatchState.refs.length} 个引用；` +
          `本地已有 ${local}，待确认/缺失 ${depBatchState.refs.length - local}。`;
      } else {
        depBatchState.items = depBatchState.refs.map(() => ({}));
        depBatchState.selected = new Set(depBatchState.refs.map((_, i) => i));
        depBatchState.status = ((resolved && resolved.msg) || '本地状态查询失败') + '；仍可交给桌面端后在依赖面板核对。';
      }
    } else {
      depBatchState.items = depBatchState.refs.map(() => ({}));
      depBatchState.selected = new Set(depBatchState.refs.map((_, i) => i));
      depBatchState.status = `来自 ${((pageResp.pages || []).length)} 个页面，去重后 ${depBatchState.refs.length} 个引用；CFT 未连接，启动桌面端后再核对本地状态或交接。`;
    }
    depBatchState.loading = false;
    renderDepBatchPanel();
  } catch (e) {
    depBatchState.loading = false;
    depBatchState.status = '批量依赖读取失败：' + String((e && e.message) || e);
    renderDepBatchPanel();
  }
}
async function sendBatchPageDependencies() {
  if (!depBatchState.refs.length || !depBatchState.selected.size || depBatchState.loading || depBatchState.sending) return;
  if (!online) { depBatchState.status = 'CFT 未连接：请先启动桌面版，扩展不会直接下载。'; renderDepBatchPanel(); return; }
  const picked = depBatchState.refs.filter((_, i) => depBatchState.selected.has(i));
  const pages = ((depBatchState.data && depBatchState.data.pages) || [])
    .map((p) => ({ url: p.url, title: p.title }));
  depBatchState.sending = true; depBatchState.status = '正在把批量引用交给桌面端…';
  renderDepBatchPanel();
  try {
    const r = await depSendMessage('dependencySend', { refs: picked, pages });
    depBatchState.sending = false;
    if (r && r.ok) {
      depBatchState.sent = true; depBatchState.selected = new Set();
      depBatchState.status = `已交给桌面端 ${Number(r.count || picked.length)} 个引用` +
        (pages.length ? `（来自 ${pages.length} 个页面）` : '') +
        '；依赖面板应在 CFT 中打开，仍由你确认版本与文件。';
      if (Array.isArray(r.warnings) && r.warnings.length) depBatchState.status += ' ' + r.warnings.join('；');
    } else {
      depBatchState.status = (r && r.msg) || '交给桌面端失败';
    }
    renderDepBatchPanel();
  } catch (e) {
    depBatchState.sending = false;
    depBatchState.status = '交给桌面端失败：' + String((e && e.message) || e);
    renderDepBatchPanel();
  }
}

function renderCollectPanel() {
  const status = $('collectStatus'), start = $('collectStart'), finish = $('collectFinish'),
    cancel = $('collectCancel'), listEl = $('collectList'), hint = $('collectHint');
  if (!status) return;
  const c = collectState;
  const busy = c.busy;
  if (start) { start.disabled = busy || c.active; start.textContent = c.active ? '收集中…' : '开始收集'; }
  if (finish) {
    finish.disabled = busy || !c.active || !c.count;
    finish.textContent = busy ? '正在提交…' : ('完成收集并提交' + (c.count ? '（' + c.count + '）' : ''));
  }
  if (cancel) cancel.disabled = busy || !c.active;
  if (hint) hint.hidden = c.active;
  if (c.error) status.textContent = c.error;
  else if (c.active) {
    const t = c.started_at ? new Date(c.started_at).toLocaleTimeString('zh-CN', { hour12: false }) : '';
    status.textContent = '收集中' + (t ? '（' + t + ' 开始）' : '') + ' · 已收集 ' + c.count + ' 个模型标签页';
  } else status.textContent = c.status || '未开始';
  if (!listEl) return;
  listEl.hidden = !c.active || !c.items.length;
  if (listEl.hidden) return;
  listEl.replaceChildren();
  for (const item of c.items.slice(0, 50)) {
    const row = document.createElement('div');
    row.className = 'collect-row';
    const name = document.createElement('span');
    name.className = 'collect-name';
    name.textContent = item.title || ('模型 #' + item.modelId);
    const meta = document.createElement('span');
    meta.className = 'collect-meta';
    meta.textContent = '#' + item.modelId;
    row.append(name, meta);
    listEl.append(row);
  }
  if (c.items.length > 50) {
    const more = document.createElement('p');
    more.className = 'muted';
    more.textContent = '还有 ' + (c.items.length - 50) + ' 个未列出';
    listEl.append(more);
  }
}
async function refreshCollectStatus() {
  try {
    const r = await depSendMessage('collectStatus', {});
    if (r && r.ok) {
      collectState.active = r.active === true;
      collectState.started_at = Number(r.started_at) || 0;
      collectState.count = Number(r.count) || 0;
      collectState.items = Array.isArray(r.items) ? r.items : [];
    }
  } catch (_) {}
  renderCollectPanel();
}
async function collectStart() {
  if (collectState.busy || collectState.active) return;
  collectState.busy = true; collectState.error = ''; renderCollectPanel();
  try {
    const r = await depSendMessage('collectStart', {});
    collectState.busy = false;
    if (!r || !r.ok) {
      collectState.error = '开始收集失败：' + ((r && r.msg) || '扩展后台无响应');
      renderCollectPanel();
      return;
    }
    collectState.active = true; collectState.started_at = Number(r.started_at) || 0;
    collectState.count = Number(r.count) || 0; collectState.items = Array.isArray(r.items) ? r.items : [];
    collectState.status = '';
  } catch (e) {
    collectState.busy = false; collectState.error = '开始收集失败：' + String((e && e.message) || e);
  }
  renderCollectPanel();
}
async function collectCancel() {
  if (collectState.busy || !collectState.active) return;
  collectState.busy = true; collectState.error = ''; renderCollectPanel();
  try {
    const r = await depSendMessage('collectCancel', {});
    collectState.busy = false;
    if (!r || !r.ok) {
      collectState.error = '取消收集失败：' + ((r && r.msg) || '扩展后台无响应');
      renderCollectPanel();
      return;
    }
    collectState.active = false; collectState.count = 0; collectState.items = []; collectState.started_at = 0;
    collectState.status = '已取消收集，未提交任何标签页';
  } catch (e) {
    collectState.busy = false; collectState.error = '取消收集失败：' + String((e && e.message) || e);
  }
  renderCollectPanel();
}
async function collectFinish() {
  if (collectState.busy || !collectState.active) return;
  if (!online) { collectState.error = 'CFT 未连接：请先启动桌面版，扩展不会直接下载。'; renderCollectPanel(); return; }
  collectState.busy = true; collectState.error = ''; renderCollectPanel();
  try {
    const r = await depSendMessage('collectFinish', {});
    collectState.busy = false;
    if (!r || !r.ok) {
      collectState.error = '提交失败：' + ((r && r.msg) || '扩展后台无响应');
      renderCollectPanel();
      return;
    }
    collectState.active = false; collectState.count = 0; collectState.items = []; collectState.started_at = 0;
    collectState.status = '已提交 ' + (Number(r.count) || 0) + ' 个模型标签页：' +
      (r.msg || ('入队 ' + (Number(r.added) || 0) + '，跳过 ' + (Number(r.skipped) || 0) + '，失败 ' + (Number(r.failed) || 0)));
  } catch (e) {
    collectState.busy = false; collectState.error = '提交失败：' + String((e && e.message) || e);
  }
  renderCollectPanel();
}

function updateButtons() {
  const lock = busy || !!job?.running;
  const cur = $('sendCurrent'), batch = $('sendBatch');
  cur.disabled = lock || !online || !active || blocked().has(active.key);
  const count = rows.filter(r => selected.has(r.key) && !blocked().has(r.key)).length;
  batch.disabled = lock || !online || !count;
  batch.textContent = `发送选中 ${count} 项到 CFT`;
  $('selectionCount').textContent = `已选 ${count} / ${rows.length}`;
  // 一键归档：不依赖 CFT 在线，只要有当前模型页即可；批量归档同样不依赖在线（离线走浏览器下载降级）
  $('btnArchive').disabled = lock || !active;
  $('btnArchiveBatch').disabled = lock || !count;
  $('btnArchiveBatch').textContent = `批量归档选中 ${count} 页`;
  // 有更新才展示「下载新版」：只发更新记录里的 latest URL，普通发送不会自动换版本
  const updatePicked = MS ? rows.filter(r => selected.has(r.key) && r.dl && r.dl.update
    && r.dl.update.has_update && r.dl.update.latest_url) : [];
  const updateBar = $('updateBar'), updateBtn = $('btnSendUpdates');
  if (updateBar) updateBar.hidden = !updatePicked.length;
  if (updateBtn) {
    updateBtn.disabled = lock || !online || !updatePicked.length;
    updateBtn.textContent = `下载选中项的新版（${updatePicked.length}）`;
    updateBtn.title = online
      ? '只发送这些模型最新版本的下载页（最新版换底模时沿用 CFT 的判定，仍以记录里的版本为准）'
      : OFFLINE_HINT;
  }
  const selectNot = $('selectUndownloaded');
  if (selectNot) {
    selectNot.disabled = lock || !MS || !dlMeta.loaded
      || !rows.some(r => MS.categoryOf(r.dl) === 'not');
  }
  const diagnosisBtn = $('taskDiagnosis');
  if (diagnosisBtn) diagnosisBtn.disabled = !online;
  const mediaCleanupAuto = $('mediaCleanupAuto');
  if (mediaCleanupAuto) mediaCleanupAuto.onchange = saveMediaCleanupPolicy;
  const mediaCleanupRefresh = $('mediaCleanupRefresh');
  if (mediaCleanupRefresh) mediaCleanupRefresh.onclick = refreshMediaCleanup;
  const mediaCleanupPreview = $('mediaCleanupPreview');
  if (mediaCleanupPreview) mediaCleanupPreview.onclick = previewMediaCleanup;
  const mediaCleanupGo = $('mediaCleanupGo');
  if (mediaCleanupGo) mediaCleanupGo.onclick = runMediaCleanup;
  const mediaCleanupReopen = $('mediaCleanupReopen');
  if (mediaCleanupReopen) mediaCleanupReopen.onclick = reopenMediaCleanup;
  const checkBtn = $('btnCheckUpdates');
  if (checkBtn) {
    checkBtn.disabled = lock || checkingUpdates || !MS || !dlMeta.loaded || !online
      || !localPathsForUpdateCheck().length;
    checkBtn.title = !online ? OFFLINE_HINT
      : checkingUpdates ? '正在检查更新，请稍候…'
      : !dlMeta.loaded ? '下载状态还在查询，请稍候'
      : !localPathsForUpdateCheck().length ? '当前列表没有模型库命中的本地模型；需要用 CFT 模型库扫描到这些文件后才能检查'
      : '对本机模型库命中的模型批量检查 C 站更新（需要 CFT 里已保存 API Key；不会自动下载）';
  }
  // 按钮被禁用时要说清「为什么」和「怎么办」；缺 Key 是提示态，不做成红色失败
  const needsKey = online && jobNeedsKey();
  const hint = !online ? OFFLINE_HINT : needsKey ? KEY_HINT : '';
  cur.title = batch.title = lock ? '上一批正在提交，请稍候' : hint;
  // #sendHint 在 popup.html 里；元素缺失时只跳过提示，别把整窗按钮逻辑带崩
  const el = $('sendHint');
  if (el) { el.textContent = hint; el.hidden = !hint; el.classList.toggle('warn', !online && !!hint); }
  if (typeof renderDepPanel === 'function') renderDepPanel();
  if (typeof renderDepBatchPanel === 'function') renderDepBatchPanel();
}

// ---- 筛选/排序：全部交给 CftRows（纯函数），popup 只负责把控件值翻译成 filters ----
function currentFilters() {
  const f = {};
  const q = $('search') ? $('search').value.trim() : '';
  if (q) f.q = q;
  const t = $('fType') ? $('fType').value : '';
  if (t) f.types = [t];
  const b = $('fBase') ? $('fBase').value : '';
  if (b) f.baseModels = [b];
  const s = $('fState') ? $('fState').value : '';
  if (s) f.states = [s];
  return f;
}
// 下载状态筛选在本地做（数据来自本机 CFT，不属于 enrich 的补全状态）
function currentDlFilter() {
  return $('fDl') ? $('fDl').value : '';
}
function visibleRows() {
  const f = currentFilters();
  let list = typeof ROWS.applyFilters === 'function' ? ROWS.applyFilters(allRows(), f) : allRows().filter(r => !f.q || (r.title + ' ' + r.url).toLowerCase().includes(f.q.toLowerCase()));
  // 「是否可提交」不在 CftRows 的词表里（它是 tabrows+enrich 两段的结论），在这里补；缺省按可提交对待，
  // 否则联网还没回来时会整列表被"仅可提交"筛空 —— 那正是"看起来没数据"的旧毛病。
  const sub = $('fSub') ? $('fSub').value : '';
  if (sub === 'yes') list = list.filter(r => r.submittable !== false);
  else if (sub === 'no') list = list.filter(r => r.submittable === false);
  const dl = currentDlFilter();
  // 状态还没查回来时不做下载筛选，否则一打开弹层选择“已下载”就会把列表筛空
  if (dl && dlMeta.loaded && MS) list = list.filter(r => MS.categoryOf(r.dl) === dl);
  return typeof ROWS.sortRows === 'function' ? ROWS.sortRows(list, $('sort') ? $('sort').value : 'tab') : list;
}
// 列表 DOM 只取决于：可见行集合 + 筛选/排序控件 + 被占用（blocked）的 key + 是否有批次在跑。
// 轮询期间逐项 status 变化（waiting→sending→sent）不改变这个集合，所以用它做签名，避免每秒重建 500 行。
function listSignature() {
  const f = currentFilters();
  return [job?.running ? 1 : 0, [...blocked()].sort().join(','),
    visibleRows().map(r => r.key + ':' + (r.state || '') + ':' + (r.meta ? 1 : 0) + ':'
      + (r.dl ? r.dl.state + (r.dl.offline ? 'o' : '') : '')).join(','),
    f.q || '', f.types || '', f.baseModels || '', f.states || '', ($('fSub') || {}).value || '',
    ($('sort') || {}).value || '', currentDlFilter(), dlMeta.loaded ? 1 : 0].join('#');
}
let seenListSig = '';

const MB = n => { const v = Number(n); return Number.isFinite(v) ? (Math.round(v / 104857.6) / 10) : null; };
const PCT = n => { const v = Number(n); return Number.isFinite(v) ? Math.max(0, Math.min(100, Math.round(v))) : 0; };
const CLOCK = ts => { try { return new Date(ts).toLocaleTimeString(); } catch (_) { return ''; } };

// 行尾那枚小徽章：三种"取不到数据"必须各说各话，绝不可塌成"没有数据"
function rowBadge(row) {
  const st = String(row.state || ''), en = String(row.enriched || '');
  if (st === 'needs-login') return { text: '需登录态', cls: 'needs-login' };
  if (st === 'rate-limited') return { text: '限流退避', cls: 'rate-limited' };
  if (st === 'missing') return { text: '本站不存在', cls: 'missing' };
  if (st === 'error') return { text: '取数失败', cls: 'error' };
  if (en === 'stale' || (row.meta && row.meta.staleUsed)) return { text: '旧缓存数据', cls: 'stale' };
  if (st === 'skipped') return { text: '未取数', cls: 'skipped' };
  if (st === 'loading' || !row.state) return { text: '待补全', cls: 'loading' };
  return null;
}
// 本机下载状态徽章：与补全状态分开两枚，避免“本站 404”和“已下载”互相覆盖
function rowDlBadge(row) {
  if (!MS || !dlMeta.loaded) return null;
  const entry = row.dl || { state: 'unknown', reason: '还没有这个模型的状态缓存' };
  const lab = MS.labelOf(entry, { offline: dlMeta.offline || statusHealthOffline });
  return { state: lab.state, text: lab.badge + ' ' + lab.short, title: lab.title };
}
function rowMetaText(row) {
  const m = row.meta || {};
  const bits = ['ID ' + row.id];
  if (row.version) bits.push('版本 ' + row.version);
  if (m.versionName) bits.push('版本名 ' + m.versionName);
  const dl = row.dl;
  if (dl && ['downloaded', 'update_available', 'other_version'].includes(dl.state) && dl.local) {
    const lv = dl.local.version_name || (dl.local.version_id ? '版本 ' + dl.local.version_id : '');
    if (lv) bits.push('本地 ' + lv);
  }
  if (dl && dl.update && dl.update.has_update) {
    const latest = dl.update.latest_name || dl.update.latest_version;
    if (latest) bits.push('最新 ' + latest);
  }
  if (dl && dl.state === 'downloading' && dl.download && dl.download.status === 'pending') bits.push('已提交待解析');
  if (m.type) bits.push(m.type);
  if (m.baseModel) bits.push(m.baseModel);
  if (m.totalMB != null) bits.push(m.totalMB + ' MB');
  else if (m.fileCount != null) bits.push(m.fileCount + ' 个文件');
  if (row.synthetic) bits.push('同模型其他版本');
  else if (siblingCount(row)) {
    const hidden = Number(m.siblingHidden) || 0;
    bits.push('其他版本 ' + (Array.isArray(m.siblings) ? m.siblings.length : 0)
      + (hidden ? '（另有 ' + hidden + ' 个详情未缓存）' : ''));
  }
  if (m.downloadCount != null) bits.push('下载 ' + m.downloadCount);
  if (row.copies > 1) bits.push('合并 ' + row.copies + ' 个标签');
  if (row.submittable === false) bits.push('不可提交');
  if (blocked().has(row.key)) bits.push('查看下方提交结果');
  return bits.join(' · ');
}
// enrich 的 reason 是给"人看真因"写的，整段很长；行内只放第一句（去掉 ISO 时间戳），
// 完整原因留在 title 里 —— 否则一行 reason 能把整列表挤走。
function shortReason(s) {
  const head = String(s || '').split(/[；\n]/)[0] || '';
  const clean = head.replace(/\s*到\s*20\d\d-\d\d-\d\dT[\d:.]+Z?/g, '').trim();
  return clean.length > 72 ? clean.slice(0, 72) + '…' : clean;
}
function render() {
  const list = $('tabList'), blockedKeys = blocked(); list.replaceChildren();
  const shown = visibleRows();
  for (const row of shown) {
    const label = document.createElement('label'); label.className = 'tab-row' + (row.submittable === false ? ' nosub' : '');
    const input = document.createElement('input'); input.type = 'checkbox'; input.dataset.key = row.key; input.checked = selected.has(row.key) && !blockedKeys.has(row.key); input.disabled = blockedKeys.has(row.key) || !!job?.running;
    input.addEventListener('change', () => {if(input.checked)selected.add(row.key);else selected.delete(row.key);seenKeys.add(row.key);syncSelection();});
    label.append(input);
    // 缩略图来自公开 API 的 image.civitai.com（enrich 已把 original 改写成 width=256）；
    // 取不到就把图摘掉，只留文字行 —— 留个空盒子会让人以为数据没加载出来
    if (row.meta && row.meta.thumb) {
      const img = document.createElement('img'); img.className = 'thumb'; img.alt = ''; img.loading = 'lazy'; img.src = row.meta.thumb;
      img.addEventListener('error', () => img.remove());
      label.append(img);
    }
    const text = document.createElement('span'), name = document.createElement('strong'), meta = document.createElement('small');
    name.textContent = (row.meta && row.meta.name) || row.title || ('ID ' + row.id);
    const badge = rowBadge(row);
    if (badge) { const b = document.createElement('span'); b.className = 'row-state ' + badge.cls; b.textContent = badge.text; name.append(b); }
    const dlBadge = rowDlBadge(row);
    if (dlBadge) {
      const b = document.createElement('span');
      b.className = 'dl-state dl-' + dlBadge.state;
      b.textContent = dlBadge.text;
      b.title = dlBadge.title;
      name.append(b);
    }
    meta.textContent = rowMetaText(row);
    const why = shortReason(row.enrichReason);
    if (why) meta.textContent += ' · ' + why;
    label.title = row.url + (row.enrichReason ? '\n' + row.enrichReason : '');
    text.append(name, meta); label.append(text);
    // 「其他版本」展开钮：整模型一起下的入口。它装在 <label> 里，点它绝不能顺手改掉勾选
    const sibs = siblingCount(row);
    if (sibs && !row.synthetic) {
      const t = document.createElement('button');
      t.type = 'button'; t.className = 'row-sib-toggle';
      const open = sibExpanded.has(row.key);
      t.textContent = open ? '收起其他版本' : ('展开其他版本（' + sibs + '）');
      t.title = '把同一个 C 站模型的其余版本补成可勾选的行；勾选后点「发送选中到 CFT」整模型一起提交';
      t.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); toggleSiblings(row.key); });
      text.append(t);
    }
    if (row.synthetic) label.classList.add('sib-row');
    list.append(label);
  }
  if (!shown.length) {
    const p = document.createElement('p'); p.className = 'empty';
    p.textContent = rows.length
      ? `当前筛选下没有匹配的模型页（列表里共 ${rows.length} 行，换一下类型/底模/补全状态或清空搜索）`
      : '没有打开的 C 站模型页：下面那行列出了各标签页被筛掉的原因和数量';
    list.append(p);
  }
  renderSummaries(shown.length);
  updateCurrentMeta();
  updateFilterSummary();
  seenListSig = listSignature();
  syncSelection();
}
// 两行汇总互补：第一行说"筛选掉了什么、筛掉多少"，第二行说"补全为什么没成功"
function renderSummaries(shownCount) {
  const summaryEl = $('tabSummary');
  if (typeof ROWS.summaryText === 'function' && built.summary) {
    const base = ROWS.summaryText(built.summary);
    summaryEl.textContent = rows.length
      ? `${base} · 列表里 ${rows.length} 行，当前筛选显示 ${shownCount} 行`
      : `${base} · 没有可提交的模型页`;
  } else {
    summaryEl.textContent = `${rows.length} 个不同模型 / 版本；只读取模型页标题和链接，不读取网页内容。`;
  }
  renderDlSummary();
  const en = $('enrichSummary');
  if (!en) return;
  if (typeof ENRICH.summaryText !== 'function') { en.textContent = '信息补全模块未加载（lib/enrich.js 缺失），列表仍可用，只有标题和 ID。'; }
  else if (enrichSummary) en.textContent = ENRICH.summaryText(enrichSummary);
  else en.textContent = enriching ? '正在联网补全模型信息…（列表已按标题先显示，未补全的行标「待补全」）' : '';
  // 限流退避必须单独说清"这轮不再打站点"，否则用户会以为是我们卡住了
  const note = $('rateNote');
  if (note) {
    const retryAt = Number(enrichSummary && enrichSummary.retryAt) || 0;
    const sites = enrichSummary && enrichSummary.blockedUntil ? Object.keys(enrichSummary.blockedUntil) : [];
    if (retryAt && sites.length) {
      note.hidden = false;
      note.textContent = `站点 ${sites.join('、')} 触发限流，本轮不再请求（退避到 ${CLOCK(retryAt)}）。到时点「刷新」即可，列表里的旧数据仍照常显示。`;
    } else note.hidden = true;
  }
}
function renderDlSummary() {
  const el = $('dlSummary');
  if (!el) return;
  if (!MS) { el.textContent = '下载状态模块未加载（lib/model-status.js 缺失），列表与发送仍可用。'; return; }
  if (!dlMeta.loaded) { el.textContent = '正在查询本机下载状态…（先读缓存，再问 CFT）'; return; }
  const entries = rows.map(r => r.dl || { state: 'unknown', reason: '还没有这个模型的状态缓存' });
  const s = MS.summaryOf(entries, { cacheAt: dlMeta.at, offline: dlMeta.offline || statusHealthOffline });
  let text = s.text || '下载状态：没有可显示的模型';
  if (dlMeta.error) text += ' · ' + dlMeta.error;
  el.textContent = text;
}
// 轮询路径用：数据真变了才重建列表，否则只刷新按钮态
function renderListIfChanged() { if (listSignature() !== seenListSig) render(); else syncSelection(); }
function activeFilterCount() {
  const ids = ['fType', 'fBase', 'fState', 'fSub', 'fDl'];
  let count = ids.filter(id => $(id) && $(id).value).length;
  if ($('sort') && $('sort').value && $('sort').value !== 'tab') count++;
  return count;
}
function applyFilterSelect(id, value) {
  const el = $(id);
  if (!el) return;
  const wanted = String(value == null ? (id === 'sort' ? 'tab' : '') : value);
  const options = Array.from(el.options || []);
  el.value = options.some(option => option.value === wanted) ? wanted : (id === 'sort' ? 'tab' : '');
}
function readFilterValues() {
  const values = {};
  for (const id of FILTER_IDS) values[id] = $(id) ? $(id).value : '';
  return values;
}
function saveFilters() {
  savedFilters = readFilterValues();
  storeSet(FILTER_KEY, { version: 1, savedAt: Date.now(), values: savedFilters });
}
async function loadFilters() {
  try {
    const saved = await storeGet(FILTER_KEY);
    if (saved && saved.version === 1 && saved.values && typeof saved.values === 'object') savedFilters = { ...saved.values };
  } catch (_) { savedFilters = null; }
  for (const id of ['fState', 'fSub', 'fDl', 'sort']) applyFilterSelect(id, savedFilters && savedFilters[id]);
  updateFilterSummary();
}
function updateFilterSummary() {
  const el = $('filterState');
  if (!el) return;
  const count = activeFilterCount();
  el.textContent = count ? '已启用 ' + count + ' 项' : '全部';
  el.classList.toggle('active', count > 0);
  const clear = $('clearFilters');
  if (clear) clear.disabled = count === 0;
}
function syncSelection() {
  const enabled = visibleRows().filter(r => !blocked().has(r.key)), count=enabled.filter(r=>selected.has(r.key)).length;
  $('selectAll').checked = enabled.length > 0 && count===enabled.length;$('selectAll').indeterminate=count>0&&count<enabled.length;$('selectAll').disabled=!enabled.length||!!job?.running;
  updateButtons();
}
// 筛选项是从富化结果里长出来的：没富化时只有"全部"，补全回来后自动出现类型/底模
function syncFilterOptions() {
  for (const [id, pick] of [['fType', r => (r.meta || {}).type], ['fBase', r => (r.meta || {}).baseModel]]) {
    const el = $(id); if (!el) continue;
    const values = [...new Set(rows.map(pick).filter(v => v != null && v !== '').map(String))].sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'));
    const keep = el.value;
    el.replaceChildren();
    const all = document.createElement('option'); all.value = '';
    all.textContent = id === 'fType' ? '全部类型' : '全部底模';
    el.append(all);
    for (const v of values) { const o = document.createElement('option'); o.value = v; o.textContent = v; el.append(o); }
    const wanted = savedFilters && typeof savedFilters[id] === 'string' ? savedFilters[id] : keep;
    el.value = values.indexOf(wanted) >= 0 ? wanted : '';
    el.disabled = !values.length;
  }
}
function updateCurrentMeta() {
  if (!active || !$('modelUrl')) return;
  const row = rows.find(r => r.key === active.key);
  if (!row) return;
  const m = row.meta || {};
  const bits = [row.url];
  if (m.type) bits.push(m.type);
  if (m.baseModel) bits.push(m.baseModel);
  if (m.totalMB != null) bits.push(m.totalMB + ' MB');
  if (MS && row.dl && dlMeta.loaded) bits.push(MS.labelOf(row.dl).text);
  if (!row.meta) bits.push('信息待联网补全');
  $('modelUrl').textContent = bits.join(' · ');
  if (SIDE) renderSideLocal(row);
}
// 侧栏当前页：把「本地版本 / 有更新 / 未下载」三态与最近检查时间放在固定一行。
// 未知与离线必须说成未知：缓存过期时 MS.labelOf 会标「离线」，不能落成“未下载”。
function renderSideLocal(row) {
  const el = $('sideLocal');
  if (!el) return;
  el.hidden = false;
  const dl = row && row.dl;
  if (!MS) { el.textContent = '本机状态：模块未加载'; el.dataset.state = 'unknown'; return; }
  if (!dlMeta.loaded) { el.textContent = '本机状态：查询中…'; el.dataset.state = 'unknown'; return; }
  if (!dl) { el.textContent = '本机状态：未知（这次没有查到）'; el.dataset.state = 'unknown'; return; }
  const offline = !!(dlMeta.offline || statusHealthOffline);
  const lab = MS.labelOf(dl, { offline });
  const parts = ['本机 · ' + lab.text];
  if (offline) parts.push('CFT 未连接，显示缓存');
  const at = Number(dl.checkedAt || dlMeta.at) || 0;
  parts.push(at ? '检查于 ' + CLOCK(at) : '尚未检查');
  el.textContent = parts.join(' · ');
  el.title = lab.title;
  el.dataset.state = lab.state;
}
// 连接指示只认真正的 CFT：CftTabs.cftHealth 校验 ok + app 标识 + 最低版本，别把端口上的别的服务当成本机软件
function showConnection() {
  const el = $('connection'), st = cftState, v = st.version ? 'v' + st.version : '';
  const min = CT.MIN_CFT_BRIDGE_VERSION || '';
  const text = st.reason === 'ok' ? `CFT 已连接${v ? ' · ' + v : ''}`
    : st.reason === 'too-old' ? `CFT 版本过旧${v ? ' · ' + v : ''}${min ? `（需 ≥ v${min}）` : ''}`
    : st.reason === 'not-cft' ? `127.0.0.1:47531 上是别的服务${v ? ' · ' + v : ''}`
    : st.reason === 'connecting' ? '连接中…' : '未检测到 CFT';
  const advice = st.reason === 'ok' ? '发送与归档均可用'
    : st.reason === 'too-old' ? '请升级 CivitaiFreeTool：发送仍可用，但归档写入软件目录的通道需要新版本，旧版会降级到浏览器下载目录'
    : st.reason === 'not-cft' ? '本机 47531 端口被别的程序占用，或未启动 CFT：请关闭冲突程序并打开桌面版 CFT'
    : st.reason === 'connecting' ? '正在探测本机 CFT' : '请打开桌面版 CivitaiFreeTool；没打开时归档功能仍可用（浏览器下载降级）';
  el.textContent = text; el.title = advice;
  el.classList.toggle('connected', st.reason === 'ok');
  el.classList.toggle('warn', st.reason === 'too-old' || st.reason === 'not-cft');
}
async function health() {
  const c = new AbortController(), timer = setTimeout(() => c.abort(), 2500);
  let st = {ok: false, reason: 'offline', version: ''};
  let json = null;
  try {
    const r = await fetch(BRIDGE + '/api/health', {signal: c.signal});
    json = r.ok ? await r.json().catch(() => null) : null;
    st = typeof CT.cftHealth === 'function' ? CT.cftHealth(json, CT.MIN_CFT_BRIDGE_VERSION)
      : (json && json.ok === true ? {ok: true, reason: 'ok', version: String(json.version || '')} : {ok: false, reason: 'offline', version: ''});
  } catch (_) { st = {ok: false, reason: 'offline', version: ''}; }
  finally { clearTimeout(timer); }
  // too-old 依然是真 CFT，/api/download 可用 → 允许发送；not-cft / offline 一律视为未连接
  const wasOnline = online;
  online = st.reason === 'ok' || st.reason === 'too-old';
  statusHealthOffline = !online;
  try {
    bridgeFeatures = json && json.bridge && Array.isArray(json.bridge.features)
      ? new Set(json.bridge.features) : null;
  } catch (_) { bridgeFeatures = null; }
  cftState = st;
  showConnection(); updateButtons(); renderTasks(); renderDlSummary(); refreshAssetHealthButton();
  if (online && !wasOnline) pollTasks();
}
function assetAuditSupported() {
  return !bridgeFeatures || bridgeFeatures.has('asset_audit');
}
function refreshAssetHealthButton() {
  const button = $('assetHealthBtn');
  if (!button) return;
  const supported = assetAuditSupported();
  button.disabled = !online || !supported;
  button.title = !supported
    ? '当前 CFT 不支持资产体检；需要 2.13.6 及以上'
    : '只读汇总本机资产：缺失、失败、存在未校验、同 SHA256 重复；不删除/移动文件';
}
async function checkAssetHealth() {
  const button = $('assetHealthBtn'), out = $('assetHealthSummary');
  if (!button || !out || button.disabled) return;
  button.disabled = true;
  out.hidden = false;
  out.textContent = '正在读取资产体检…';
  try {
    const result = await rpc('asset_audit', [1], 20000);
    if (!result.ok || !result.result || result.result.ok === false) {
      const reason = result.error || (result.result && result.result.msg) || '需要 CFT 2.13.6+';
      out.textContent = '资产体检不可用：' + reason;
      return;
    }
    const data = result.result;
    const summary = data.summary || {};
    const counts = summary.counts || {};
    const duplicates = data.duplicates || {};
    out.textContent = [
      '资产 ' + (summary.total || 0),
      '已校验 ' + (summary.verified || 0),
      '存在未校验 ' + (counts.present_unverified || 0),
      '缺失 ' + (counts.missing || 0),
      '失败 ' + (counts.failed || 0),
      '重复 ' + (duplicates.count || 0),
    ].join(' · ');
    out.title = '问题项 ' + (data.problem_total || 0) + '；只读，不会删除或移动文件';
  } catch (error) {
    out.textContent = '资产体检失败：' + String((error && error.message) || error);
  } finally {
    button.disabled = false;
  }
}

// 刷新保留用户的勾选决定：已决定过（选中或取消）的 key 原样保留，新出现的页默认选中，已关闭的页丢弃
function applyRows(next) {
  rows = next;
  const present = new Set(rows.map(r => r.key));
  if (firstRows) { selected = new Set(present); firstRows = false; }  // 首次加载：全选，与旧行为一致
  else {
    const kept = new Set();
    for (const k of selected) if (present.has(k)) kept.add(k);          // 丢弃已关闭标签页
    for (const r of rows) if (!seenKeys.has(r.key)) kept.add(r.key);     // 新页面默认选中
    selected = kept;
  }
  for (const r of rows) seenKeys.add(r.key);
  if (seenKeys.size > 4000) seenKeys = new Set(present);                 // 长期开关标签页的兜底上限
}
function buildRows(list) {
  // tabrows 缺失（脚本没加载成功）时退回 tabs-common 的旧口径，列表照常可用，只是没有汇总
  if (typeof ROWS.build === 'function') return ROWS.build(list);
  return { rows: typeof CT.candidates === 'function' ? CT.candidates(list) : [], others: [], summary: null };
}
// ================= 同模型其他版本（展开 = 补成可勾选行） =================
// 一个 C 站模型可以挂几十个版本（不同底模 / 不同风格），但行只按打开的标签页生成：
// 用户想看全、想整模型一起下，过去只能一个个开标签页。展开后其余版本变成**同一种行**
// ——同一个 key 口径、同一套勾选/发送/本机状态徽章，不另开一条提交链路。
const sibExpanded = new Set();
const sibCache = new Map();          // parentKey -> Map(rowKey -> row)，行对象要稳定，否则 dl 状态每帧丢
function siblingSite(row) {
  try { return new URL(row.url).hostname; } catch (_) { return 'civitai.com'; }
}
function buildSiblingRows(parent) {
  const m = parent.meta || {};
  const out = [], cache = sibCache.get(parent.key) || new Map();
  const realKeys = new Set(rows.map(r => r.key));
  for (const v of (Array.isArray(m.siblings) ? m.siblings : [])) {
    const vid = String((v && v.versionId) || '');
    if (!vid) continue;
    const key = 'version:' + vid + ':file:choose';
    if (realKeys.has(key)) continue;                       // 已经有真标签页行，不重复列一遍
    let row = cache.get(key);
    if (!row || row.srcName !== v.versionName || row.srcMB !== (v.totalMB == null ? null : v.totalMB)) {
      row = {
        key, tabId: null, synthetic: true, parentKey: parent.key, copies: 1,
        srcName: v.versionName, srcMB: (v.totalMB == null ? null : v.totalMB),
        // 与 tabs-common.modelLink 生成真行时同一形状的 URL：桌面端按 modelVersionId 精确处理这一个版本
        url: 'https://' + siblingSite(parent) + '/models/' + parent.id + '?modelVersionId=' + vid,
        id: String(parent.id || ''), version: vid, submittable: true,
        // 分类字段沿用父行：筛选/排序/汇总都按「模型详情页」对待，别让合成行掉出词表
        kind: 'model', section: 'model', civitai: true, detail: true,
        host: siblingSite(parent), windowId: parent.windowId,
        state: parent.state, enriched: parent.enriched,
        title: (m.name || parent.title || ('ID ' + parent.id)) + ' · ' + (v.versionName || ('版本 ' + vid)),
        meta: { name: m.name || parent.title, type: m.type, versionName: v.versionName,
                baseModel: v.baseModel, fileCount: v.fileCount || 0,
                totalMB: (v.totalMB == null ? null : v.totalMB) },
      };
      cache.set(key, row);
    }
    out.push(row);
  }
  sibCache.set(parent.key, cache);
  return out;
}
function allRows() {
  if (!sibExpanded.size) return rows;
  const out = [];
  for (const r of rows) { out.push(r); if (sibExpanded.has(r.key)) for (const s of buildSiblingRows(r)) out.push(s); }
  return out;
}
function siblingCount(row) {
  const m = row.meta || {};
  return (Array.isArray(m.siblings) ? m.siblings.length : 0) + (Number(m.siblingHidden) || 0);
}
function toggleSiblings(key) {
  if (sibExpanded.has(key)) sibExpanded.delete(key); else sibExpanded.add(key);
  render();
}
// 首屏 → 缓存 → 联网三段：慢网络时先出标题（state=loading 的行留在列表里），补全回来再刷元数据
async function runEnrich(items, openTabIds, network) {
  if (typeof ENRICH.enrich !== 'function' || !items.length) return null;
  const options = { openTabIds };
  if (network) options.onProgress = (p) => {
    // 渐进反馈只在联网阶段做：一次文本更新，不重建列表，免得边取数边抖动
    if (enriching) {
      const el = $('enrichSummary');
      if (el && p && p.planned) el.textContent = `联网补全中 ${p.done}/${p.planned}（成功 ${p.ok}、失败 ${p.failed}）…`;
    }
  };
  try {
    const result = await (network ? ENRICH.enrich(items, options) : ENRICH.peek(items, options));
    return result || null;
  } catch (_) { return null; }   // 契约：enrich 不抛错；真抛了也只是没元数据，行必须还在
}
// ---- 本机下载状态：popup 只负责批量问 bg；缓存/离线/徽章都在 background ----
function bgStatusQuery(payload, timeoutMs) {
  let req;
  try {
    req = ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'modelStatusQuery', payload });
  } catch (e) {
    return Promise.resolve({ ok: false, error: String((e && e.message) || e) });
  }
  const p = Promise.resolve(req).catch(e => ({ ok: false, error: String((e && e.message) || e) }));
  return Promise.race([
    p,
    new Promise(resolve => setTimeout(() => resolve({ ok: false, error: '扩展后台无响应' }), timeoutMs || 8000)),
  ]);
}
async function refreshStatuses(opts) {
  const o = opts || {};
  if (!MS || typeof MS.buildItems !== 'function') return;
  const items = MS.buildItems(allRows());
  if (!items.length) {
    dlMeta = { loaded: true, at: Date.now(), offline: false, error: '', library: null, updates: null };
    renderDlSummary(); updateButtons();
    return;
  }
  if (dlRefreshing) { dlQueued = o; return; }
  dlRefreshing = true;
  try {
    const r = await bgStatusQuery({ items, refresh: o.cacheOnly ? false : (o.force ? true : 'auto') });
    if (r && r.ok === true) {
      if (typeof MS.applyToRows === 'function') MS.applyToRows(allRows(), r);
      dlMeta = {
        loaded: true, at: r.cacheAt || Date.now(), offline: !!r.offline,
        error: r.error || (r.offline ? 'CFT 未连接，显示上次缓存' : ''),
        library: r.library || null, updates: r.updates || null,
      };
      const scanPending = !o.cacheOnly && r.library && (r.library.scanning === true || r.library.ready === false);
      if (!scanPending) dlRetry = 0;
      else if (dlRetry < 3) {
        dlRetry++;
        setTimeout(() => refreshStatuses({}), 2500);   // 首次扫描可能几秒：有界重试，不无限轮询
      }
    } else {
      if (r && r.items && typeof MS.applyToRows === 'function') MS.applyToRows(allRows(), r);
      dlMeta = Object.assign({}, dlMeta, {
        loaded: true, offline: !!(r && r.offline),
        error: (r && (r.error || r.msg)) || '状态查询失败（CFT 未应答）',
      });
    }
    renderListIfChanged();
    renderDlSummary();
    updateButtons();
  } catch (e) {
    dlMeta = Object.assign({}, dlMeta, { loaded: true, error: '状态查询失败：' + String((e && e.message) || e) });
    renderListIfChanged(); renderDlSummary(); updateButtons();
  } finally {
    dlRefreshing = false;
    if (dlQueued) { const q = dlQueued; dlQueued = null; setTimeout(() => refreshStatuses(q), 0); }
    refreshPageHistory();
    void refreshStatusStrip();
  }
}
// ---- 一键检查更新：只动桌面端既有 mm_check_updates，不自动下载 ----
function localPathsForUpdateCheck() {
  const out = [];
  for (const r of rows) {
    const d = r.dl || {};
    const list = Array.isArray(d.localVersions) ? d.localVersions : [];
    for (const v of list) {
      if (v && v.source === 'library' && v.exists !== false && v.path) out.push(String(v.path));
    }
    if (d.local && d.local.source === 'library' && d.local.exists !== false && d.local.path) {
      out.push(String(d.local.path));
    }
  }
  return [...new Set(out)].slice(0, 50);
}
async function checkUpdates() {
  if (checkingUpdates) return;
  if (!MS || !dlMeta.loaded) { $('feedback').textContent = '下载状态还在查询，请稍候再检查更新'; return; }
  if (!online) { $('feedback').textContent = OFFLINE_HINT; return; }
  const paths = localPathsForUpdateCheck();
  if (!paths.length) {
    $('feedback').textContent = '当前列表没有模型库命中的本地模型：先在 CFT 里扫描模型库，状态里出现“本地”路径后才能检查更新';
    return;
  }
  checkingUpdates = true; updateButtons();
  $('feedback').textContent = `正在检查 ${paths.length} 个本地模型的更新…（需要联网与 Civitai API Key，请稍候）`;
  try {
    const r = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'checkModelUpdates', payload: { paths } });
    if (!r || !r.ok) { $('feedback').textContent = needsApiKey(r) ? KEY_HINT : ((r && r.msg) || '检查更新启动失败'); return; }
    if (!r.started) { $('feedback').textContent = r.msg || '没有可检查的模型'; return; }
    for (let i = 0; i < 150; i++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      const st = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'modelUpdateState', payload: {} });
      if (!st || !st.ok) { $('feedback').textContent = '查询检查进度失败：' + ((st && st.msg) || '扩展后台无响应'); return; }
      const s = st.state || {};
      const done = Number(s.done) || 0, total = Number(s.total) || 0;
      $('feedback').textContent = `检查更新 ${done}/${total}…` + (s.msg ? ' ' + s.msg : '');
      if (!s.running) {
        $('feedback').textContent = s.msg || `检查完成：${Number(s.newer) || 0} 个模型有更新`;
        await refreshStatuses({ force: true });
        return;
      }
    }
    $('feedback').textContent = '检查更新仍在进行，可关闭小窗；完成后重开即可看到结果';
  } catch (e) {
    $('feedback').textContent = '检查更新失败：' + String((e && e.message) || e);
  } finally {
    checkingUpdates = false;
    updateButtons();
  }
}
// ---- 页面级历史：只看过哪些模型页；与下载历史完全独立 ----
async function refreshPageHistory() {
  if (!MS || historyLoading) return;
  historyLoading = true;
  try {
    const [raw, cacheRaw] = await Promise.all([storeGet(HISTORY_KEY), storeGet(MS.CACHE_KEY)]);
    const cache = MS.sanitizeCache(cacheRaw);
    const items = raw && raw.items && typeof raw.items === 'object' ? Object.values(raw.items) : [];
    const live = new Map();
    for (const r of rows) live.set(MS.keyOf(r.id, r.version) || r.key, r.dl || null);
    const list = [];
    for (const it of items) {
      if (!it || !it.key || !it.url) continue;
      const entry = live.get(it.key) || MS.getEntry(cache, it.modelId, it.versionId) || null;
      const cat = MS.categoryOf(entry);
      // 已下载/有更新/下载中不需要再提醒；其他版本与未知仍值得看
      if (cat === 'downloaded' || cat === 'update' || cat === 'downloading') continue;
      list.push(Object.assign({}, it, { entry }));
    }
    list.sort((a, b) => (Number(b.lastAt) || 0) - (Number(a.lastAt) || 0));
    pageHistory = list.slice(0, 50);
    renderPageHistory();
  } catch (_) {
    pageHistory = [];
    renderPageHistory();
  } finally { historyLoading = false; }
}
function renderPageHistory() {
  const panel = $('pageHistoryPanel'), list = $('pageHistoryList'), count = $('pageHistoryCount');
  if (!panel || !list) return;
  panel.hidden = !pageHistory.length;
  if (!pageHistory.length) { list.replaceChildren(); if (count) count.textContent = ''; return; }
  if (count) count.textContent = `（${pageHistory.length}）`;
  list.replaceChildren();
  for (const it of pageHistory) {
    const row = document.createElement('div'); row.className = 'hist-item';
    const a = document.createElement('a'); a.href = it.url; a.target = '_blank'; a.rel = 'noopener';
    a.textContent = it.title || ('ID ' + (it.modelId || ''));
    const meta = document.createElement('span'); meta.className = 'hist-meta';
    const lab = it.entry && MS ? MS.labelOf(it.entry) : null;
    meta.textContent = (lab ? lab.label : '状态未知') + (it.lastAt ? ' · ' + CLOCK(it.lastAt) : '');
    if (it.versionId) a.title = it.url;
    row.append(a, meta); list.append(row);
  }
}
async function clearPageHistory() {
  if (!confirm('清除扩展里的页面访问历史？只删除“看过哪些模型页”的记录，不会删除下载历史或模型文件。')) return;
  await storeSet(HISTORY_KEY, { version: 1, savedAt: 0, items: {} });
  pageHistory = [];
  renderPageHistory();
  $('feedback').textContent = '页面历史已清除；下载历史与模型文件未改动';
}
async function revealPath(path) {
  try {
    const r = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'revealPath', payload: { path } });
    return r || { ok: false, msg: '扩展后台无响应' };
  } catch (e) { return { ok: false, msg: String((e && e.message) || e) }; }
}
function notifyTerminal(item, cft) {
  try {
    const p = ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'notifyTaskDone', payload: {
      key: item.key, phase: cft.phase, name: item.name || '', task_id: cft.task_id || '',
      filename: cft.filename || '', dest_dir: cft.dest_dir || '',
      modelId: item.modelId || '', versionId: item.versionId || '', url: item.url || '',
    } });
    if (p && typeof p.catch === 'function') p.catch(() => {});
  } catch (_) { /* 通知失败不影响任务跟踪 */ }
}
async function refresh() {
  const serial=++refreshSerial;
  try {
    const queried=await ext.tabs.query($('scope').value==='current'?{currentWindow:true}:{});
    if(serial!==refreshSerial)return;
    tabs=queried;
    built = buildRows(queried);
    applyRows(built.rows);
    render();
    refreshStatuses({ cacheOnly: true });   // 先画缓存，不阻塞列表
    refreshPageHistory();
    const openTabIds = queried.map(t => t && t.id).filter(id => typeof id === 'number');
    const items = (built.rows || []).concat(built.others || []);
    // 先只读缓存（0 请求、不写库）：重开小窗时绝大多数行立刻就有元数据
    const peeked = await runEnrich(items, openTabIds, false);
    if(serial!==refreshSerial)return;
    if (peeked) {
      if (typeof ENRICH.applyToRows === 'function') { ENRICH.applyToRows(built.rows, peeked); ENRICH.applyToRows(built.others || [], peeked); }
      enrichSummary = peeked.summary || null;
      syncFilterOptions(); render();
    }
    if (typeof ENRICH.enrich !== 'function' || !items.length) { refreshStatuses({}); return; }
    enriching = true; render();
    const result = await runEnrich(items, openTabIds, true);
    if(serial!==refreshSerial){enriching=false;return;}
    enriching = false;
    if (!result) { render(); refreshStatuses({}); return; }
    if (typeof ENRICH.applyToRows === 'function') { ENRICH.applyToRows(built.rows, result); ENRICH.applyToRows(built.others || [], result); }
    enrichSummary = result.summary || null;
    syncFilterOptions(); render();
    refreshStatuses({});   // 版本 ID/类型补全后再刷新一次状态（auto：缓存新鲜则零请求）
    void refreshStatusStrip();
  }catch(_){$('feedback').textContent='读取标签页失败，请重新加载扩展';enriching=false;}
}
const LIBRARY_RENDER_LIMIT = 100;
const LIBRARY_PAGE_SIZE = 80;
const LIBRARY_VIRTUAL_THRESHOLD = 150;
const LIBRARY_VIRTUAL_WINDOW = 40;
const LIBRARY_VIRTUAL_BUFFER = 8;
const LIBRARY_ROW_HEIGHT = 74;
const LIBRARY_COVER_BATCH = 36;
const LIBRARY_COVER_SIZE = 96;
const LIBRARY_COVER_CACHE_MAX = 240;
const LIBRARY_FILTER_KEY = 'cftExtLibraryFiltersV1';
const ADVISOR_TOP = 5;
const ADVISOR_COMPARE = 3;
const ADVISOR_TIMEOUT_MS = 8000;
const ADVISOR_CONCEPTS = [
  { label: '人像/角色', match: ['人像', '人物', '角色', '肖像', 'portrait', 'character'], terms: ['portrait', 'character', '人物', '角色', '人像', 'face'] },
  { label: '写实/摄影', match: ['写实', '真人', '摄影', '照片', 'realistic', 'photo', 'photoreal'], terms: ['realistic', 'photo', '摄影', '写实', 'real'] },
  { label: '二次元/动漫', match: ['二次元', '动漫', '漫画', 'anime', 'manga', 'illustration'], terms: ['anime', 'manga', 'illustration', '动漫', '二次元', '漫画'] },
  { label: '风景/场景', match: ['风景', '场景', '背景', 'landscape', 'scene', 'background'], terms: ['landscape', 'scene', 'background', '风景', '场景', '背景'] },
  { label: '视频/动态', match: ['视频', '动态', 'i2v', 't2v', 'video', 'wan'], terms: ['video', 'i2v', 't2v', 'wan', '视频', '动态'] },
  { label: '服装/穿搭', match: ['服装', '穿搭', '衣服', 'outfit', 'clothing', 'fashion'], terms: ['outfit', 'clothing', 'fashion', '服装', '穿搭'] },
  { label: '机甲/科幻', match: ['机甲', '科幻', '机器人', 'mecha', 'sci-fi', 'robot'], terms: ['mecha', 'sci-fi', 'robot', '机甲', '科幻', '机器人'] },
  { label: '动物/生物', match: ['动物', '宠物', '生物', 'animal', 'creature'], terms: ['animal', 'creature', '动物', '宠物'] }
];
const ADVISOR_BASES = [
  { label: 'SDXL', match: ['sdxl', 'sd xl', 'sd-xl'], terms: ['sdxl', 'sd xl', 'sd-xl'] },
  { label: 'SD 1.5', match: ['sd1.5', 'sd 1.5', 'sd15'], terms: ['sd1.5', 'sd 1.5', 'sd15'] },
  { label: 'Flux', match: ['flux'], terms: ['flux'] },
  { label: 'Pony', match: ['pony'], terms: ['pony'] },
  { label: 'Illustrious', match: ['illustrious'], terms: ['illustrious'] },
  { label: 'Wan', match: ['wan', '万相'], terms: ['wan', 'i2v', 't2v'] },
  { label: 'MiniMax H3', match: ['minimax', 'h3'], terms: ['minimax', 'h3'] },
  { label: 'Hunyuan', match: ['hunyuan', '混元'], terms: ['hunyuan', '混元'] }
];
const ADVISOR_TYPES = [
  { label: 'LoRA', key: 'lora', match: ['lora', '萝拉'] },
  { label: 'Checkpoint', key: 'checkpoint', match: ['checkpoint', 'ckpt', '大模型', '主模型'] }
];
const ADVISOR_STOP_WORDS = new Set(['模型', '推荐', '适合', '帮我', '想要', '想做', '一个', '用于', '可以', '比较', '一些', '风格', '效果', '最好', '需要', '找', '选', '的', '了', '和', '或', '与', '在', '是', '有', '用', '做', '我', '要', '想', '请', '给']);
let advisorSerial = 0;
let libState = { loaded: false, loading: false, loadingMore: false, rows: [], total: 0, types: [], paged: false, hasMore: false, fullRows: null, error: '', query: '', type: '', sort: 'recent', limit: LIBRARY_RENDER_LIMIT, detail: null, virtual: null, rowHeight: LIBRARY_ROW_HEIGHT };
let libraryScrollFrame = 0;
let libCoverCache = new Map();
let libCoverLoading = new Set();
let libCoverNodes = new Map();
const libraryTypeOf = row => String((row && (row.type_filter || row.type)) || '未知');
const libraryTitleOf = row => String((row && (row.civitai_name || row.name || row.path)) || '未命名模型');
function loadLibraryFilters() {
  try {
    const raw = localStorage.getItem(LIBRARY_FILTER_KEY);
    const saved = raw ? JSON.parse(raw) : null;
    if (saved && typeof saved === 'object') {
      if (['recent', 'name', 'size'].includes(saved.sort)) libState.sort = saved.sort;
      if (typeof saved.type === 'string') libState.type = saved.type;
    }
  } catch (_) {}
}
function saveLibraryFilters() {
  try { localStorage.setItem(LIBRARY_FILTER_KEY, JSON.stringify({ type: libState.type, sort: libState.sort })); } catch (_) {}
}
loadLibraryFilters();
function librarySizeOf(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  return Math.max(1, Math.round(n / 1024)) + ' KB';
}
function libraryMatches(row, query, type) {
  if (type && libraryTypeOf(row) !== type) return false;
  if (!query) return true;
  const words = Array.isArray(row.trainedWords) ? row.trainedWords.join(' ') : '';
  return [row.name, row.civitai_name, row.path, row.base, row.author, words, libraryTypeOf(row)]
    .filter(Boolean).join(' ').toLowerCase().includes(query);
}
function libraryFiltered() {
  // 分页模式：服务端已经按搜索/类型/排序筛好，直接返回已加载页；旧桌面端退回客户端筛选。
  if (libState.paged) return libState.rows.slice();
  const query = libState.query.trim().toLowerCase();
  const rows = libState.rows.filter(row => libraryMatches(row, query, libState.type));
  if (libState.sort === 'name') rows.sort((a, b) => libraryTitleOf(a).localeCompare(libraryTitleOf(b), 'zh-CN'));
  else if (libState.sort === 'size') rows.sort((a, b) => (Number(b.size) || 0) - (Number(a.size) || 0));
  else rows.sort((a, b) => (Number(b.mtime) || 0) - (Number(a.mtime) || 0));
  return rows;
}
function libraryTotalCount() {
  return libState.paged ? (Number(libState.total) || libState.rows.length) : libState.rows.length;
}
function debounce(fn, wait) {
  let timer = 0;
  return function () {
    const args = arguments;
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(null, args), wait || 250);
  };
}
function syncLibraryTypes() {
  const select = $('libraryType');
  if (!select) return;
  const previous = libState.type;
  const types = libState.paged && libState.types.length
    ? libState.types.slice()
    : Array.from(new Set(libState.rows.map(libraryTypeOf).filter(Boolean))).sort((a, b) => a.localeCompare(b));
  select.replaceChildren();
  const all = document.createElement('option');
  all.value = ''; all.textContent = '全部类型'; select.append(all);
  for (const type of types) {
    const option = document.createElement('option');
    option.value = type; option.textContent = type; select.append(option);
  }
  if (!types.includes(previous)) libState.type = '';
  select.value = libState.type;
}
function syncLibraryControls() {
  const sort = $('librarySort');
  if (sort) sort.value = libState.sort;
  const more = $('libraryMore');
  if (more) more.hidden = true;
}
function libraryCoverSrc(value) {
  const text = String(value || '');
  if (!text || text === '__missing__') return '';
  return text.startsWith('data:') ? text : 'data:image/jpeg;base64,' + text;
}
function registerLibraryCover(path, image) {
  if (!path || !image) return;
  if (!libCoverNodes.has(path)) libCoverNodes.set(path, []);
  libCoverNodes.get(path).push(image);
}
function updateLibraryCover(path) {
  const value = libCoverCache.get(path);
  const images = libCoverNodes.get(path) || [];
  for (const image of images) {
    if (value && value !== '__missing__') {
      image.src = libraryCoverSrc(value);
      image.hidden = false;
      image.classList.remove('lib-thumb-missing');
    } else if (value === '__missing__') {
      image.hidden = true;
      image.classList.add('lib-thumb-missing');
    }
  }
}
function libraryDetailThumb(row) {
  const box = $('libraryDetailThumb');
  if (!box) return;
  box.replaceChildren();
  const value = row ? libCoverCache.get(row.path) : '';
  if (value && value !== '__missing__') {
    const image = document.createElement('img');
    image.alt = '';
    image.src = libraryCoverSrc(value);
    box.append(image);
    return;
  }
  const placeholder = document.createElement('span');
  placeholder.textContent = 'CFT';
  box.append(placeholder);
}
function closeLibraryDetail() {
  libState.detail = null;
  const panel = $('libraryDetail');
  if (panel) panel.hidden = true;
}
function openLibraryDetail(row) {
  const panel = $('libraryDetail');
  if (!panel || !row) return;
  libState.detail = row;
  panel.hidden = false;
  const title = $('libraryDetailTitle');
  if (title) title.textContent = libraryTitleOf(row);
  const meta = $('libraryDetailMeta');
  if (meta) {
    meta.textContent = [libraryTypeOf(row), row.base ? '底模 ' + row.base : '', librarySizeOf(row.size), row.ver ? '版本 ' + row.ver : '', row.author ? '作者 ' + row.author : '']
      .filter(Boolean).join(' · ');
  }
  const path = $('libraryDetailPath');
  if (path) path.textContent = String(row.path || '');
  const words = Array.isArray(row.trainedWords) ? row.trainedWords.filter(Boolean) : [];
  const wordsEl = $('libraryDetailWords');
  if (wordsEl) wordsEl.textContent = words.length ? '触发词：' + words.join(', ') : '这个模型没有记录触发词。';
  const copy = $('libraryDetailCopy');
  if (copy) copy.disabled = !words.length;
  const status = $('libraryDetailStatus');
  if (status) status.textContent = '';
  libraryDetailThumb(row);
  if (!libCoverCache.has(row.path)) loadLibraryCovers([row]).then(() => { if (libState.detail === row) libraryDetailThumb(row); });
  panel.scrollIntoView({ block: 'nearest' });
}
async function copyLibraryWords() {
  const row = libState.detail;
  const words = row && Array.isArray(row.trainedWords) ? row.trainedWords.filter(Boolean) : [];
  const status = $('libraryDetailStatus');
  if (!words.length) return;
  const text = words.join(', ');
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(text);
    else throw new Error('clipboard unavailable');
    if (status) status.textContent = '已复制 ' + words.length + ' 个触发词。';
  } catch (_) {
    try {
      const area = document.createElement('textarea');
      area.value = text; document.body.appendChild(area); area.select(); document.execCommand('copy'); area.remove();
      if (status) status.textContent = '已复制 ' + words.length + ' 个触发词。';
    } catch (__) {
      if (status) status.textContent = '复制失败，请手动选择触发词。';
    }
  }
}
function advisorNormalize(value) {
  return String(value || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').replace(/\s+/g, ' ').trim();
}
function advisorTerms(query) {
  const terms = new Set();
  for (const token of advisorNormalize(query).split(' ')) {
    if (!token || ADVISOR_STOP_WORDS.has(token)) continue;
    if (token.length < 2 && !/[\u3400-\u9fff]/.test(token)) continue;
    terms.add(token);
    if (/[\u3400-\u9fff]/.test(token) && token.length > 2) {
      for (let i = 0; i < token.length - 1; i++) terms.add(token.slice(i, i + 2));
    }
  }
  return Array.from(terms);
}
function advisorRowText(row) {
  const words = Array.isArray(row.trainedWords) ? row.trainedWords.join(' ') : '';
  return advisorNormalize([row.name, row.civitai_name, row.type, row.type_filter, row.base, row.author, words].filter(Boolean).join(' '));
}
function advisorPushReason(list, reason) {
  if (reason && !list.includes(reason) && list.length < 3) list.push(reason);
}
function advisorRank(query, rows) {
  const q = advisorNormalize(query);
  const terms = advisorTerms(q);
  const wantsSmall = /低显存|小显存|轻量|low\s*vram|small|fast/.test(q);
  if (!q || (!terms.length && !wantsSmall)) return [];
  const ranked = [];
  for (const row of rows || []) {
    const text = advisorRowText(row);
    const reasons = [];
    let score = 0;
    for (const term of terms) {
      if (text.includes(term)) {
        score += 2;
        advisorPushReason(reasons, '匹配「' + term + '」');
      }
    }
    for (const concept of ADVISOR_CONCEPTS) {
      if (!concept.match.some(word => q.includes(word))) continue;
      if (concept.terms.some(word => text.includes(advisorNormalize(word)))) {
        score += 3;
        advisorPushReason(reasons, concept.label);
      }
    }
    const base = advisorNormalize(row.base || '');
    for (const alias of ADVISOR_BASES) {
      if (!alias.match.some(word => q.includes(word))) continue;
      if (alias.terms.some(word => base.includes(advisorNormalize(word)))) {
        score += 6;
        advisorPushReason(reasons, '底模 ' + alias.label);
      }
    }
    const type = advisorNormalize([row.type, row.type_filter].filter(Boolean).join(' '));
    for (const alias of ADVISOR_TYPES) {
      if (!alias.match.some(word => q.includes(word))) continue;
      if (type.includes(alias.key)) {
        score += 5;
        advisorPushReason(reasons, '类型 ' + alias.label);
      }
    }
    const size = Number(row.size) || 0;
    if (wantsSmall && size) {
      if (size < 2 * 1024 * 1024 * 1024) { score += 3; advisorPushReason(reasons, '文件 < 2 GB'); }
      else if (size < 6 * 1024 * 1024 * 1024) { score += 1; advisorPushReason(reasons, '文件 < 6 GB'); }
    }
    if (!score) continue;
    const bonus = (Array.isArray(row.trainedWords) && row.trainedWords.length ? 2 : 0) +
      (row.url ? 1 : 0) + (row.ver ? 1 : 0);
    ranked.push({ row, score, reasons, bonus });
  }
  ranked.sort((a, b) => b.score - a.score || b.bonus - a.bonus ||
    (Number(b.row.mtime) || 0) - (Number(a.row.mtime) || 0));
  return ranked.slice(0, ADVISOR_TOP);
}
async function advisorDescribe(item) {
  try {
    const response = await automationTool('cft_describe_model', {
      path: item.row.path, limit_images: 0, include_prompts: false
    }, ADVISOR_TIMEOUT_MS);
    if (!response.ok) return { ok: false, error: response.error || '本机工具未应答' };
    const data = response.data && response.data.data && typeof response.data.data === 'object' ? response.data.data : {};
    return {
      ok: true,
      baseFamily: String(data.base_model_family || ''),
      triggerWords: Array.isArray(data.trigger_words) ? data.trigger_words.filter(Boolean).slice(0, 20) : []
    };
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}
function advisorItemElement(item, index) {
  const row = item.row;
  const el = document.createElement('div');
  el.className = 'advisor-item';
  el.dataset.path = String(row.path || '');
  const head = document.createElement('div');
  head.className = 'advisor-head';
  const rank = document.createElement('strong');
  rank.textContent = index === 0 ? '首选' : String(index + 1) + '.';
  const title = document.createElement('span');
  title.className = 'advisor-title';
  title.textContent = libraryTitleOf(row);
  const score = document.createElement('span');
  score.className = 'advisor-score';
  score.textContent = '匹配分 ' + item.score;
  head.append(rank, title, score);
  const why = document.createElement('p');
  why.className = 'advisor-why';
  why.textContent = item.reasons.length ? '理由：' + item.reasons.join(' · ') : '按本地索引排序';
  const facts = document.createElement('p');
  facts.className = 'advisor-facts';
  const enriched = item.enriched && item.enriched.ok ? item.enriched : null;
  const bits = [libraryTypeOf(row), row.base ? '底模 ' + row.base : '',
    enriched && enriched.baseFamily && enriched.baseFamily !== advisorNormalize(row.base || '') ? '家族 ' + enriched.baseFamily : '',
    librarySizeOf(row.size)].filter(Boolean);
  facts.textContent = bits.join(' · ');
  const words = enriched && enriched.triggerWords.length ? enriched.triggerWords
    : (Array.isArray(row.trainedWords) ? row.trainedWords.filter(Boolean) : []);
  const wordsLine = document.createElement('p');
  wordsLine.className = 'advisor-words';
  wordsLine.textContent = words.length ? '触发词：' + words.slice(0, 6).join(', ') : '这个模型没有记录触发词。';
  const actions = document.createElement('div');
  actions.className = 'advisor-actions';
  const details = document.createElement('button');
  details.type = 'button'; details.className = 'quiet lib-action'; details.textContent = '详情';
  details.addEventListener('click', () => openLibraryDetail(row));
  const ai = document.createElement('button');
  ai.type = 'button'; ai.className = 'quiet lib-action'; ai.textContent = 'AI 摘要';
  ai.title = '调用本机 CFT 的 cft_describe_model 工具，生成只读模型摘要；不上传模型文件';
  ai.addEventListener('click', () => showLibraryAi(row.path, ai));
  actions.append(details, ai);
  el.append(head, why, facts, wordsLine, actions);
  return el;
}
async function runLibraryAdvisor() {
  const input = $('libraryAdvisorQuery'), run = $('libraryAdvisorRun');
  const status = $('libraryAdvisorStatus'), list = $('libraryAdvisorResults');
  if (!input || !status || !list) return;
  const serial = ++advisorSerial;
  const rankStartedAt = Date.now();
  const query = input.value.trim();
  if (!query) {
    status.textContent = '先输入用途、风格、底模或类型，例如「写实人像 SDXL」。';
    input.focus();
    return;
  }
  if (!libState.rows.length) {
    status.textContent = libState.loading ? '资源库还在读取，稍后再试。' : '资源库没有可比较的模型；先点「刷新」读取 CFT 索引。';
    return;
  }
  let candidates = libraryFiltered();
  if (libState.paged && libState.total > libState.rows.length) {
    status.textContent = '正在读取完整本机索引以选型…';
    const full = await fullLibraryRows();
    if (full) {
      const q = libState.query.trim().toLowerCase();
      candidates = full.filter(row => libraryMatches(row, q, libState.type));
    }
  }
  if (!candidates.length) {
    list.replaceChildren();
    status.textContent = '当前筛选下没有模型可比；先清空搜索或类型筛选。';
    return;
  }
  const ranked = advisorRank(query, candidates);
  if (!ranked.length) {
    list.replaceChildren();
    status.textContent = '当前索引没有明显匹配。换个更具体的用途词，或清空筛选浏览全部模型。';
    return;
  }
  const compareCount = Math.min(ADVISOR_COMPARE, ranked.length);
  if (run) run.disabled = true;
  list.replaceChildren(...ranked.map((item, index) => advisorItemElement(item, index)));
  status.textContent = '本机索引命中 ' + ranked.length + ' 个候选；正在用 cft_describe_model 对比前 ' + compareCount + ' 个…';
  try {
    const results = await Promise.all(ranked.slice(0, compareCount).map(async (item) => {
      const enriched = await advisorDescribe(item);
      if (serial === advisorSerial) item.enriched = enriched;
      return enriched;
    }));
    if (serial !== advisorSerial) return;
    list.replaceChildren(...ranked.map((item, index) => advisorItemElement(item, index)));
    const okCount = results.filter(result => result && result.ok).length;
    const failed = results.length - okCount;
    const toolText = failed === 0
      ? '已用本机 cft_describe_model 对比前 ' + compareCount + ' 个'
      : okCount === 0
        ? '本机工具未应答，当前排序只基于本地索引'
        : '本机工具对比成功 ' + okCount + ' 个，' + failed + ' 个未应答';
    status.textContent = '首选 ' + libraryTitleOf(ranked[0].row) + '；' + toolText +
      ' · 用时 ' + ((Date.now() - rankStartedAt) / 1000).toFixed(1) + 's' +
      ' · 只读，不上传模型文件、不调用外部 LLM、不产生 API 费用。';
  } finally {
    if (run && serial === advisorSerial) run.disabled = false;
  }
}

function libraryRowElement(row) {
  const item = document.createElement('div'); item.className = 'lib-item'; item.dataset.path = String(row.path || '');
  const thumb = document.createElement('div'); thumb.className = 'lib-thumb';
  const cover = document.createElement('img');
  cover.alt = ''; cover.loading = 'lazy'; cover.dataset.coverPath = String(row.path || '');
  const cachedCover = libCoverCache.get(row.path);
  if (cachedCover && cachedCover !== '__missing__') {
    cover.src = libraryCoverSrc(cachedCover);
  } else if (cachedCover === '__missing__') {
    cover.hidden = true; cover.classList.add('lib-thumb-missing');
  }
  registerLibraryCover(row.path, cover);
  thumb.append(cover);
  const main = document.createElement('div'); main.className = 'lib-main';
  const title = document.createElement('strong'); title.textContent = libraryTitleOf(row);
  const meta = document.createElement('small');
  meta.textContent = [libraryTypeOf(row), row.base ? '底模 ' + row.base : '', librarySizeOf(row.size), row.ver ? '版本 ' + row.ver : '']
    .filter(Boolean).join(' · ');
  const path = document.createElement('small'); path.className = 'lib-path'; path.textContent = String(row.path || ''); path.title = path.textContent;
  main.append(title, meta, path);
  const words = Array.isArray(row.trainedWords) ? row.trainedWords.filter(Boolean).slice(0, 4) : [];
  if (words.length) {
    const line = document.createElement('small'); line.className = 'lib-words';
    line.textContent = '触发词：' + words.join(', ');
    line.title = row.trainedWords.join(', ');
    main.append(line);
  }
  const actions = document.createElement('div'); actions.className = 'lib-actions';
  const ai = document.createElement('button'); ai.type = 'button'; ai.className = 'quiet lib-action'; ai.dataset.libAction = 'ai'; ai.textContent = 'AI 摘要';
  ai.title = '调用本机 CFT 的 cft_describe_model 工具，生成只读模型摘要；不上传模型文件';
  ai.addEventListener('click', () => showLibraryAi(row.path, ai));
  actions.append(ai);
  const details = document.createElement('button'); details.type = 'button'; details.className = 'quiet lib-action'; details.dataset.libAction = 'details'; details.textContent = '详情';
  details.title = '查看封面、触发词和本地路径';
  details.addEventListener('click', () => openLibraryDetail(row));
  actions.append(details);
  const folder = document.createElement('button'); folder.type = 'button'; folder.className = 'quiet lib-action'; folder.dataset.libAction = 'folder'; folder.textContent = '打开目录';
  folder.title = '在文件管理器中定位这个本地模型；桌面端只接受已登记路径';
  folder.addEventListener('click', async () => {
    folder.disabled = true;
    const result = await revealPath(row.path);
    $('feedback').textContent = result.ok ? '已在文件管理器中打开：' + (result.path || row.path) : (result.msg || '打开目录失败');
    folder.disabled = false;
  });
  actions.append(folder);
  if (row.url && /^https:\/\//i.test(String(row.url))) {
    const site = document.createElement('button'); site.type = 'button'; site.className = 'quiet lib-action'; site.dataset.libAction = 'site'; site.textContent = 'C 站';
    site.title = '在新标签页打开这个模型的 C 站页面';
    site.addEventListener('click', async () => {
      try { await ext.tabs.create({ url: String(row.url) }); }
      catch (error) { $('feedback').textContent = '打开 C 站失败：' + String((error && error.message) || error); }
    });
    actions.append(site);
  }
  item.append(thumb, main, actions);
  return item;
}
async function loadLibraryCovers(rows) {
  const paths = (Array.isArray(rows) ? rows : [])
    .map(row => row && row.path)
    .filter(path => path && !libCoverCache.has(path) && !libCoverLoading.has(path));
  for (let offset = 0; offset < paths.length; offset += LIBRARY_COVER_BATCH) {
    const batch = paths.slice(offset, offset + LIBRARY_COVER_BATCH);
    if (!batch.length) continue;
    batch.forEach(path => libCoverLoading.add(path));
    try {
      const response = await rpc('get_covers', [batch, LIBRARY_COVER_SIZE], 20000);
      if (response.ok) {
        let payload = response.result;
        if (typeof payload === 'string') { try { payload = JSON.parse(payload); } catch (_) { payload = null; } }
        if (payload && typeof payload === 'object') {
          for (const path of batch) {
            libCoverCache.set(path, payload[path] ? String(payload[path]) : '__missing__');
            while (libCoverCache.size > LIBRARY_COVER_CACHE_MAX) libCoverCache.delete(libCoverCache.keys().next().value);
            updateLibraryCover(path);
          }
        }
      }
    } catch (_) {
    } finally {
      batch.forEach(path => libCoverLoading.delete(path));
    }
  }
}
function libraryVirtualRange(list, rows) {
  const height = Math.max(24, libState.rowHeight || LIBRARY_ROW_HEIGHT);
  const rawStart = Math.floor((list ? list.scrollTop : 0) / height) - LIBRARY_VIRTUAL_BUFFER;
  const start = Math.max(0, Math.min(rawStart, Math.max(0, rows.length - LIBRARY_VIRTUAL_WINDOW)));
  const end = Math.min(rows.length, start + LIBRARY_VIRTUAL_WINDOW + LIBRARY_VIRTUAL_BUFFER * 2);
  return { start, end, height };
}
function librarySpacer(height) {
  const node = document.createElement('div');
  node.className = 'lib-spacer';
  node.style.height = Math.max(0, Math.round(height)) + 'px';
  return node;
}
function measureLibraryRows(list) {
  const nodes = list ? Array.from(list.querySelectorAll('.lib-item')) : [];
  if (!nodes.length) return;
  const avg = nodes.reduce((sum, node) => sum + node.getBoundingClientRect().height, 0) / nodes.length;
  if (Number.isFinite(avg) && avg > 20 && Math.abs(avg - libState.rowHeight) > 2) libState.rowHeight = avg;
}
function resetLibraryScroll() {
  const list = $('libraryList');
  if (list) list.scrollTop = 0;
  libState.rowHeight = LIBRARY_ROW_HEIGHT;
  libState.virtual = null;
}
function scheduleLibraryScrollRender() {
  if (libraryScrollFrame) return;
  libraryScrollFrame = requestAnimationFrame(() => {
    libraryScrollFrame = 0;
    const list = $('libraryList');
    if (!list) return;
    const nearBottom = list.scrollTop + list.clientHeight >= list.scrollHeight - 80;
    if (libState.paged) {
      if (nearBottom && libState.hasMore && !libState.loadingMore) { void loadLibraryPage(false); return; }
    } else {
      const visible = libraryFiltered();
      if (libState.limit < visible.length && nearBottom) {
        const top = list.scrollTop;
        libState.limit += LIBRARY_RENDER_LIMIT;
        renderLibrary();
        list.scrollTop = top;
        return;
      }
    }
    const shown = libState.paged ? libraryFiltered() : libraryFiltered().slice(0, libState.limit);
    if (shown.length <= LIBRARY_VIRTUAL_THRESHOLD) return;
    const next = libraryVirtualRange(list, shown);
    if (libState.virtual && next.start === libState.virtual.start && next.end === libState.virtual.end) return;
    const top = list.scrollTop;
    renderLibrary();
    list.scrollTop = top;
  });
}
function renderLibrary() {
  const list = $('libraryList'), summary = $('librarySummary'), empty = $('libraryEmpty'), count = $('libraryCount');
  if (!list) return;
  libCoverNodes = new Map();
  const total = libraryTotalCount();
  if (count) { count.textContent = String(total); count.hidden = !total; }
  if (libState.loading) {
    if (summary) summary.textContent = '正在读取 CFT 的本地模型索引…';
    if (!libState.rows.length) list.replaceChildren();
    if (empty) empty.hidden = true;
    const more = $('libraryMore'); if (more) more.hidden = true;
    return;
  }
  if (libState.error) {
    if (summary) summary.textContent = libState.error;
    if (!libState.rows.length) list.replaceChildren();
    if (empty) empty.hidden = true;
    const more = $('libraryMore'); if (more) more.hidden = true;
    return;
  }
  if (!libState.rows.length) {
    if (summary) summary.textContent = (libState.query || libState.type)
      ? '没有匹配的本地模型。可清空搜索或类型筛选。'
      : 'CFT 的模型索引为空；先运行扫描或点「刷新」。';
    list.replaceChildren();
    if (empty) empty.hidden = !!(libState.query || libState.type);
    const more = $('libraryMore'); if (more) more.hidden = true;
    return;
  }
  const visible = libraryFiltered();
  const shown = libState.paged ? visible : visible.slice(0, libState.limit);
  if (summary) {
    if (libState.paged) {
      summary.textContent = `索引 ${total} 个模型 · 已加载 ${libState.rows.length} 个`
        + (libState.hasMore ? ' · 继续下滑或点「加载更多」' : '')
        + (libState.loadingMore ? ' · 正在加载…' : '');
    } else {
      const sortName = { recent: '最近更新', name: '名称', size: '文件大小' }[libState.sort] || '最近更新';
      summary.textContent = `索引 ${libState.rows.length} 个模型 · 匹配 ${visible.length} 个` +
        (visible.length > shown.length ? ` · 显示前 ${shown.length}` : '') + ` · 按${sortName}排序`;
    }
  }
  let rendered = shown;
  if (shown.length > LIBRARY_VIRTUAL_THRESHOLD) {
    const range = libraryVirtualRange(list, shown);
    rendered = shown.slice(range.start, range.end);
    libState.virtual = range;
    list.replaceChildren(librarySpacer(range.start * range.height),
      ...rendered.map(libraryRowElement), librarySpacer((shown.length - range.end) * range.height));
  } else {
    libState.virtual = null;
    list.replaceChildren(...shown.map(libraryRowElement));
  }
  if (empty) empty.hidden = visible.length > 0;
  const more = $('libraryMore');
  if (more) {
    if (libState.paged) {
      more.hidden = !libState.hasMore;
      more.textContent = libState.hasMore ? `加载更多（还有 ${total - libState.rows.length} 个）` : '加载更多';
    } else {
      more.hidden = visible.length <= shown.length;
      more.textContent = visible.length > shown.length ? `加载更多（还有 ${visible.length - shown.length} 个）` : '加载更多';
    }
  }
  measureLibraryRows(list);
  loadLibraryCovers(rendered);
  if (libState.detail) {
    const still = visible.some(row => row.path === libState.detail.path);
    if (!still) closeLibraryDetail();
  }
}
async function loadLibraryPage(reset) {
  if (libState.loadingMore) return false;
  if (!reset && !libState.hasMore) return true;
  const offset = reset ? 0 : libState.rows.length;
  if (reset) { libState.loading = true; libState.error = ''; renderLibrary(); }
  else { libState.loadingMore = true; renderLibrary(); }
  try {
    const response = await rpc('get_scan_library_page',
      [offset, LIBRARY_PAGE_SIZE, libState.query, libState.type, libState.sort], 20000);
    const payload = response && response.ok ? response.result : null;
    if (!payload || typeof payload !== 'object' || !Array.isArray(payload.rows)) return false;
    const incoming = payload.rows.filter(row => row && row.path);
    if (reset) libState.rows = incoming;
    else {
      const seen = new Set(libState.rows.map(row => row.path));
      for (const row of incoming) {
        if (seen.has(row.path)) continue;
        seen.add(row.path);
        libState.rows.push(row);
      }
    }
    libState.paged = true;
    libState.total = Number(payload.total) || libState.rows.length;
    libState.types = Array.isArray(payload.types) ? payload.types : libState.types;
    libState.hasMore = libState.rows.length < libState.total;
    libState.loaded = true;
    if (reset) resetLibraryScroll();
    syncLibraryTypes();
    syncLibraryControls();
    return true;
  } catch (error) {
    if (reset) libState.error = '资源库读取失败：' + String((error && error.message) || error);
    return false;
  } finally {
    libState.loading = false;
    libState.loadingMore = false;
    renderLibrary();
  }
}

async function loadLibraryLegacy() {
  libState.paged = false;
  libState.fullRows = null;
  const response = await rpc('get_scan_rows', [], 20000);
  if (!response.ok) {
    libState.error = '资源库读取失败：' + (response.error || 'CFT 未应答') + '；可稍后点「刷新」重试。';
    return;
  }
  let payload = response.result;
  if (typeof payload === 'string') {
    try { payload = JSON.parse(payload); }
    catch (_) { throw new Error('CFT 返回的模型索引不是有效 JSON'); }
  }
  if (payload && !Array.isArray(payload) && Array.isArray(payload.rows)) payload = payload.rows;
  if (!Array.isArray(payload)) throw new Error('CFT 返回的模型索引格式异常');
  libState.rows = payload.filter(row => row && row.path);
  libState.total = libState.rows.length;
  libState.hasMore = false;
  libState.limit = LIBRARY_RENDER_LIMIT;
  libState.loaded = true;
  resetLibraryScroll();
  syncLibraryTypes();
  syncLibraryControls();
}

async function loadLibrary(force) {
  if (libState.loading) return;
  if (force) {
    advisorSerial++;
    libState.fullRows = null;
    const advisorResults = $('libraryAdvisorResults');
    if (advisorResults) advisorResults.replaceChildren();
    const advisorStatus = $('libraryAdvisorStatus');
    if (advisorStatus) advisorStatus.textContent = '资源库已刷新；重新描述用途即可选型。';
  }
  if (libState.loaded && !force) { syncLibraryTypes(); syncLibraryControls(); renderLibrary(); return; }
  libState.loading = true;
  libState.error = '';
  libState.rows = [];
  libState.paged = false;
  libState.hasMore = false;
  libState.total = 0;
  renderLibrary();
  try {
    const paged = await loadLibraryPage(true);
    if (!paged && !libState.error) await loadLibraryLegacy();
  } catch (error) {
    libState.error = '资源库读取失败：' + String((error && error.message) || error);
  } finally {
    libState.loading = false;
    renderLibrary();
  }
}

async function fullLibraryRows() {
  if (libState.fullRows) return libState.fullRows;
  const response = await rpc('get_scan_rows', [], 20000);
  let payload = response && response.ok ? response.result : null;
  if (typeof payload === 'string') {
    try { payload = JSON.parse(payload); } catch (_) { payload = null; }
  }
  if (payload && !Array.isArray(payload) && Array.isArray(payload.rows)) payload = payload.rows;
  if (!Array.isArray(payload)) return null;
  libState.fullRows = payload.filter(row => row && row.path);
  return libState.fullRows;
}

async function automationTool(name, args, timeoutMs) {
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), timeoutMs || 20000);
  try {
    const response = await fetch(BRIDGE + '/api/automation/tool', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, arguments: args || {} }), signal: ctrl.signal,
    });
    if (!response.ok) return { ok: false, error: 'CFT 返回 HTTP ' + response.status };
    const data = await response.json().catch(() => null);
    if (!data || typeof data !== 'object') return { ok: false, error: 'CFT 应答格式异常' };
    if (data.ok === false) return { ok: false, error: String(data.error || data.msg || '工具执行失败') };
    return { ok: true, data };
  } catch (_) {
    return { ok: false, error: 'AI 摘要请求失败：CFT 未应答' };
  } finally { clearTimeout(timer); }
}
function libraryAiTextOf(data, blocks) {
  const content = (blocks || []).join('\n');
  const lines = content.split('\n').filter(line => !/^#\d+\s+(?:[A-Za-z]:[\\/]|file:\/\/|\/)/i.test(line.trim()));
  if (lines.some(line => line.trim())) return lines.join('\n').trim();
  const info = data && typeof data === 'object' ? data : {};
  const summary = [];
  if (info.model) summary.push('模型: ' + info.model);
  const kind = [info.type, info.base_model ? '底模: ' + info.base_model : ''].filter(Boolean).join(' · ');
  if (kind) summary.push('类型: ' + kind);
  if (Array.isArray(info.trigger_words) && info.trigger_words.length) summary.push('触发词: ' + info.trigger_words.join(', '));
  return summary.length ? summary.join('\n') : '工具已完成，但没有返回文本摘要。';
}
async function showLibraryAi(path, button) {
  const panel = $('libraryAiPanel'), text = $('libraryAiText'), status = $('libraryAiStatus');
  if (!panel || !text || !path) return;
  const startedAt = Date.now();
  const elapsedText = () => ' · 用时 ' + ((Date.now() - startedAt) / 1000).toFixed(1) + 's';
  panel.hidden = false;
  text.textContent = '正在请求 CFT 的 AI 模型摘要…';
  if (status) status.textContent = '来源：本机 CFT 的 cft_describe_model 工具 · 只读 · 不上传模型文件';
  if (button) button.disabled = true;
  try {
    const response = await automationTool('cft_describe_model', { path, limit_images: 2, include_prompts: true });
    if (!response.ok) {
      text.textContent = response.error;
      if (status) status.textContent = 'AI 摘要未完成' + elapsedText() + ' · 来源：本机 CFT 的 cft_describe_model 工具';
      return;
    }
    const blocks = Array.isArray(response.data.content)
      ? response.data.content.filter(block => block && block.type === 'text' && block.text).map(block => String(block.text))
      : [];
    text.textContent = libraryAiTextOf(response.data.data, blocks);
    if (status) status.textContent = '来源：本机 CFT 的 cft_describe_model 工具 · 只读 · 不上传模型文件' + elapsedText();
    panel.scrollIntoView({ block: 'nearest' });
  } catch (error) {
    text.textContent = 'AI 摘要失败：' + String((error && error.message) || error);
  } finally {
    if (button && button.isConnected) button.disabled = false;
  }
}
function taskPanelVisible() {
  return viewMode === 'tasks' || (viewMode !== 'library' && (taskState.items || []).length > 0);
}
const VIEW_MODE_KEY = 'cftExtViewMode';
function rememberedViewMode() {
  try {
    const saved = localStorage.getItem(VIEW_MODE_KEY);
    if (['batch', 'tasks', 'library'].includes(saved)) return saved;
  } catch (_) {}
  return 'batch';
}
function setMode(next, opts) {
  viewMode = ['current', 'batch', 'tasks', 'library'].includes(next) ? next : 'current';
  if (!opts || opts.persist !== false) {
    try { localStorage.setItem(VIEW_MODE_KEY, viewMode); } catch (_) {}
  }
  if ($('currentPanel')) $('currentPanel').hidden = viewMode !== 'current';
  if ($('batchPanel')) $('batchPanel').hidden = viewMode !== 'batch';
  if ($('taskPanel')) $('taskPanel').hidden = !taskPanelVisible();
  if ($('libraryPanel')) $('libraryPanel').hidden = viewMode !== 'library';
  if ($('mediaCleanupPanel')) $('mediaCleanupPanel').hidden = viewMode === 'library' || !(mediaCleanupState.rows || []).length;
  if (viewMode === 'tasks') {
    const empty = $('taskEmpty'), clear = $('clearTasks'), list = taskState.items || [];
    if (empty) empty.hidden = list.length > 0;
    if (clear) clear.hidden = !list.length;
    loadTaskQueueStats();
  }
  if (viewMode === 'library') loadLibrary();
  if (viewMode === 'batch') void refreshCollectStatus();
  for (const [id, on] of [['modeBatch', viewMode === 'batch'], ['modeCurrent', viewMode === 'current'], ['modeTasks', viewMode === 'tasks'], ['modeLibrary', viewMode === 'library']]) {
    const el = $(id); if (!el) continue;
    el.classList.toggle('active', on); el.setAttribute('aria-pressed', String(on));
  }
}
// 归档助手 2.0：设置区读取归档通道（带缓存，失败显示降级）—— 异步显示，不阻塞批量 UI
async function loadArchiveStatus() {
  const el = $('archiveStatus');
  try {
    const arch = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'getArchiveConfig', payload: {} });
    if (arch && arch.channel === 'software' && arch.archiveRoot) el.textContent = `归档通道（软件）：${arch.archiveRoot}`;
    else if (arch && arch.softwareOnline) el.textContent = '归档通道：软件在线但未设根目录，走浏览器下载目录（降级）';
    else el.textContent = '归档通道：浏览器下载目录（降级，软件未在线）';
  } catch (_) {
    el.textContent = '归档通道读取失败，本次走浏览器下载目录（降级）';
  }
  el.hidden = false;
}
// 一键归档：bg 接管采集+下发 offscreen；真实进度由页面内按钮展示，popup 只内联提示并 1s 后自动关闭
async function startArchive() {
  const btn = $('btnArchive'), note = $('archiveNote');
  btn.disabled = true;
  try {
    const tab = await getActiveTab();
    const r = await ext.runtime.sendMessage({
      __cft: true, to: 'bg', type: 'startArchive', payload: { tabId: tab && tab.id },
    });
    if (r && r.ok) {
      note.textContent = '归档已在页面内进行，请查看页面右下角按钮进度';
      note.hidden = false;
      if (!SIDE) setTimeout(() => window.close(), 1000);
    } else {
      note.textContent = (r && r.msg) || '归档启动失败';
      note.hidden = false;
      updateButtons();
    }
  } catch (e) {
    note.textContent = '归档启动失败，请重试';
    note.hidden = false;
    updateButtons();
  }
}
// 结果面板签名：job id + 是否在跑 + 每项状态。只有面板内容真变了才重建它的 DOM
function panelSignature(j) {
  if (!j) return '';
  const items = j.items || [];
  return [j.id ?? '', j.running ? 1: 0, items.length, items.map(r => (r.key || r.id || '') + ':' + r.status).join('|')].join('#');
}
let seenPanelSig = '';
function renderResultsPanel() {
  $('results').hidden = !job; $('clearResults').hidden = !job; $('clearResults').disabled = !!job?.running;
  if (!job) return;
  const items = job.items || [];
  const sent = items.filter(r=>r.status==='sent').length, uncertain = items.filter(r=>r.status==='uncertain').length, keyless = items.filter(needsApiKey).length;
  $('resultSummary').textContent = `${job.running?'正在提交':'提交结果'}：已提交 ${sent}/${items.length}` + (uncertain?` · ${uncertain} 项待核对`:'') + (keyless?` · ${keyless} 项缺 API Key`:'');
  $('resultList').replaceChildren();
  for (const r of items) {
    const p = document.createElement('p');
    const noKey = needsApiKey(r);
    p.className = 'result ' + (noKey ? 'needskey' : r.status);
    p.textContent = `ID ${r.id}：` + (noKey ? KEY_ROW : `${STATUS_TEXT[r.status] || r.status} · ${r.msg || ''}`);
    $('resultList').append(p);
  }
  if (!job.running) {
    $('results').open = true;
    $('feedback').textContent = keyless ? `${keyless} 项没提交是因为软件缺 API Key（不是提交失败）：请在 CFT「设置 → 目录与账号」填写并保存 Civitai API Key，再点「刷新」重新发送。归档不受影响。` : '“已提交”仅表示 CFT 接收链接，下面的“发送到 CFT 之后”才是软件里的解析/下载状态。';
  }
}
function renderJob(next) {
  const sig = panelSignature(next), panelChanged = sig !== seenPanelSig;
  job = next; seenPanelSig = sig;
  if (panelChanged) renderResultsPanel();
  renderListIfChanged();
}
async function status() {try {const r=await ext.runtime.sendMessage({type:'cft-batch-status'});if(r&&r.ok)renderJob(r.job);}catch(_) {}}

// ===== 发送到 CFT 之后：读 CFT 自己的解析/下载状态（复用桥已有的 /api/rpc 反射，不新增端点） =====
const CFT_ST = { pending: '排队中', downloading: '下载中', retrying: '重试中', done: '已完成', paused: '已暂停', error: '失败', canceled: '已取消' };
const TERMINAL = new Set(['done', 'failed', 'library']);
const MID_RE = /\/models\/([1-9]\d*)/i;
const modelIdOf = u => { const m = MID_RE.exec(String(u || '')); return m ? m[1] : ''; };
const versionIdOfUrl = u => {
  const s = String(u || '');
  const m = /[?&]modelVersionId=([1-9]\d*)/i.exec(s) || /\/api\/download\/models\/([1-9]\d*)/i.exec(s);
  return m ? m[1] : '';
};
// get_tasks 的版本字段是后来加的；旧桌面端没有时返回空，调用方据此退回“按模型 ID”的旧口径
const taskVersionId = t => {
  const direct = String((t && (t.version_id || t.versionId)) || '');
  if (/^[1-9]\d*$/.test(direct)) return direct;
  return versionIdOfUrl(t && t.url);
};
const sameTarget = (a, b) => {
  const x = String(a || ''), y = String(b || '');
  if (!x || !y) return false;
  if (x === y) return true;
  const vx = versionIdOfUrl(x), vy = versionIdOfUrl(y);
  if (vx && vy && vx !== vy) return false;
  const mx = modelIdOf(x), my = modelIdOf(y);
  return !!mx && mx === my;
};
// 只发送用户勾选过的链接；这里记的是"发出去了哪些"，用于之后问 CFT 下得怎么样
function recordSubmission(items, sourceRows) {
  const list = (items || []).filter(Boolean);
  if (!list.length) return;
  const now = Date.now();
  const byKey = new Map((taskState.items || []).map(it => [it.key, it]));
  const byMid = new Map();
  for (const r of (sourceRows || [])) {
    const mid = String(r.id || r.modelId || '');
    if (mid) byMid.set(mid, r);
  }
  for (const raw of list) {
    // 「下载新版」发的是 version:<最新版>，在 rows 里找不到同 key；按模型 ID 回退到来源行取名/标题
    // 先查 allRows()：展开出来的「其他版本」行不在 rows 里，按 key 直查才不会错认成同模型的另一行
    const row = allRows().find(r => r.key === raw.key)
      || byMid.get(String(raw.id || modelIdOf(raw.url) || '')) || {};
    const key = raw.key || row.key || raw.url;
    const url = raw.url || row.url || '';
    // 离线记录用 URL 当 key，重新提交后后台回的是 model:<id>/其他 key；按目标 URL 认领旧行，
    // 否则会在队列里留下一条永远不消失的“待确认”，同时再长出一条新记录。
    const prev = byKey.get(key) || [...byKey.values()].find(it => it.url && sameTarget(it.url, url));
    const finalKey = prev && prev.key ? prev.key : key;
    const versionId = String(raw.version || row.version || row.enrichVersionId || (row.meta && row.meta.versionId) || '');
    byKey.set(finalKey, {
      key: finalKey, url, modelId: String(raw.id || row.id || modelIdOf(raw.url || '') || ''),
      versionId, name: (row.meta && row.meta.name) || raw.title || row.title || ('ID ' + (raw.id || '')),
      sent: raw.status === 'sent', pending: raw.status !== 'sent', msg: raw.msg || '',
      status: raw.status || '', offline: raw.status === 'offline' || raw.offline === true,
      // 已经跑完的结论只在“这次没提交成功”时保留；重新提交成功必须清空，否则新任务落地不会通知
      cft: prev && prev.cft && TERMINAL.has(prev.cft.phase) && raw.status !== 'sent' ? prev.cft : null,
      checkedAt: 0,
    });
  }
  taskState = { at: now, items: [...byKey.values()].slice(-60) };
  renderTasks();
  persistTasks();
}
async function persistTasks() { await storeSet(TASK_KEY, taskState); }
async function loadTasks() {
  const saved = await storeGet(TASK_KEY);
  if (saved && Array.isArray(saved.items)) {
    taskState = { at: Number(saved.at) || 0, items: saved.items.filter(it => it && it.url).slice(-60) };
  }
  renderTasks();
}
async function clearTasks() {
  taskState = { at: 0, items: [] };
  await storeSet(TASK_KEY, taskState);
  renderTasks();
}
async function rpc(method, args, timeoutMs) {
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), timeoutMs || 6000);
  try {
    const r = await fetch(BRIDGE + '/api/rpc', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ method, args: args || [] }), signal: ctrl.signal,
    });
    if (!r.ok) return { ok: false, error: 'CFT 返回 HTTP ' + r.status };
    const json = await r.json().catch(() => null);
    if (!json || typeof json !== 'object') return { ok: false, error: 'CFT 应答格式异常' };
    if (json.error) return { ok: false, error: String(json.error) };
    return { ok: true, result: json.result };
  } catch (_) {
    return { ok: false, error: '查询失败：CFT 未应答（可能刚被关闭）' };
  } finally { clearTimeout(timer); }
}
function tasksOfItem(item, list) {
  const mid = String(item.modelId || '') || modelIdOf(item.url);
  if (!mid) return [];
  const byMid = (list || []).filter(t => t && t.url && modelIdOf(t.url) === mid);
  const vid = String(item.versionId || '');
  if (!vid) return byMid;
  const withVer = byMid.filter(t => taskVersionId(t));
  // 旧桌面端完全不返回版本：退回模型级（否则会把正在下载的任务显示成“还没入队”）
  if (!withVer.length) return byMid;
  // 新桌面端有版本：只认这个版本，避免把同模型的旧 done 任务当成这次下载完成
  return withVer.filter(t => taskVersionId(t) === vid);
}
function parseOfItem(item, state) {
  const items = (state && state.items) || [];
  const vid = String(item.versionId || '');
  for (let i = items.length - 1; i >= 0; i--) {
    const p = items[i];
    if (!sameTarget(p.url, item.url)) continue;
    const pv = versionIdOfUrl(p.url);
    if (vid && pv && pv !== vid) continue;
    return p;
  }
  return null;
}
// 一个提交项 → 现在到底到哪一步了。注意 CFT 的 _parse_state 只保留"最近一次解析"，
// 多链接提交时后面的会覆盖前面的，所以解析信息只在这条确实是最近一次时才当证据用。
function cftOfItem(item, list, state) {
  const mine = tasksOfItem(item, list);
  const p = parseOfItem(item, state);
  if (p && p.ok === false) {
    return { phase: 'failed', terminal: true, filename: '', dest_dir: '', task_id: '',
      text: 'CFT 解析后没有入队：' + (p.msg || '未知原因') + (p.paid ? '（付费/抢先体验，需要时在软件里选「仍要下载」）' : '') };
  }
  if (mine.length) {
    const fin = mine.filter(t => ['done', 'error', 'canceled'].includes(t.status));
    const live = mine.filter(t => !['done', 'error', 'canceled'].includes(t.status));
    const done = mine.filter(t => t.status === 'done');
    const head = mine.length > 1 ? `${mine.length} 个文件任务：` : '';
    const parts = [];
    if (done.length) parts.push(`已完成 ${done.length}`);
    if (live.length) parts.push(live.map(t => `${CFT_ST[t.status] || t.status}${t.status === 'downloading' ? ' ' + PCT(t.progress) + '%' : ''}`).join('、'));
    const err = mine.find(t => t.status === 'error');
    const bad = mine.filter(t => t.status === 'error').length;
    if (bad) parts.push(`失败 ${bad}`);
    const run = live[0] || done[0] || mine[0];
    let text = head + parts.join(' · ');
    if (run && run.status === 'downloading') {
      // speed / downloaded / total 都是字节口径（web/app.js 的 t.speed/1048576 同源），别再乘一次
      const a = MB(run.downloaded), b = MB(run.total);
      text += ` · ${a != null && b != null ? a + '/' + b + ' MB' : ''}${run.speed ? ' · ' + MB(run.speed) + ' MB/s' : ''}`;
    }
    if (mine.some(t => t.hash_mismatch)) text += ' · 注意：SHA256 校验不一致，去 CFT 里核对';
    if (err) text += ' · 失败原因：' + String(err.error || '').slice(0, 90);
    if (run) text += ` · 文件：${run.filename || ''}`;
    if (run && run.dest_dir) text += ` · 落盘：${run.dest_dir}`;
    else if (run) text += ' · 落盘目录在开始下载时才解析';
    const terminal = fin.length === mine.length && mine.length > 0;
    return { phase: terminal ? (done.length ? 'done' : 'failed') : 'downloading', terminal,
      filename: (run && run.filename) || '', dest_dir: (run && run.dest_dir) || '',
      status: (run && run.status) || '',
      task_id: (run && (run.task_id || run.id)) || '', text };
  }
  if (item.cft && item.cft.phase === 'library') return item.cft;
  if (p && p.ok) return { phase: 'queued', terminal: false, text: 'CFT 已解析并回报入队：' + (p.msg || '已加入队列'), waiting: true };
  return { phase: 'waiting', terminal: false, text: 'CFT 的下载队列里还没有这个模型的任务：可能仍在等文件选择（多文件版本要在软件里挑），或提交还没落到软件', waiting: true };
}
function renderTaskQueueStats(stats) {
  const el = $('taskQueueStats');
  if (!el) return;
  if (!stats || typeof stats !== 'object') { el.hidden = true; return; }
  const tune = stats.auto_tune || {};
  const active = Number(stats.active_downloads) || 0;
  const workers = Number(stats.download_workers) || 0;
  const connections = Number(stats.connections_active) || 0;
  const files = Number(stats.max_files) || 0;
  const perFile = Number(stats.connections_per_file) || 0;
  const auto = tune.enabled
    ? `自动调优 ${Number(tune.files) || 0} 文件 × ${Number(tune.connections) || 0} 连接`
    : '自动调优已关';
  el.textContent = `CFT 队列：活动下载 ${active} · 下载线程 ${workers} · 活跃连接 ${connections} · ${auto}` +
    (files ? ` · 上限 ${files} 文件 × ${perFile} 连接/文件` : '');
  el.hidden = false;
}
async function loadTaskQueueStats() {
  if (!online) { renderTaskQueueStats(null); return; }
  const response = await rpc('download_queue_stats', [], 10000);
  renderTaskQueueStats(response.ok ? response.result : null);
}
function summarizeTasks(list, queried, queryError) {
  const el = $('taskSummary'); if (!el) return;
  if (!list.length) { el.textContent = ''; return; }
  const count = phase => list.filter(it => (it.cft || {}).phase === phase).length;
  const head = `跟踪 ${list.length} 个提交：已完成 ${count('done')} · 下载中 ${count('downloading')} · 等待解析 ${count('waiting') + count('queued')} · 本地库已有 ${count('library')} · 失败 ${count('failed')}`;
  const when = queried ? `状态取自 ${CLOCK(queried)}` : '';
  const offline = !online ? '未连接 CFT，下面是上次查到的状态（不是"没有任务"）：' : queryError ? `问不到 CFT 的状态：${queryError}；下面是上次查到的结果。` : '';
  el.textContent = [offline + head, when].filter(Boolean).join(' · ');
}
let taskQueriedAt = 0, taskError = '';
async function taskAction(taskId, action) {
  const r = await rpc('download_task_action', [taskId, action, true]);
  if (r.ok && r.result && r.result.ok === false) return { ok: false, error: r.result.msg || '任务操作失败' };
  return r;
}
const HISTORY_PAGE_SIZE = 20;
let historyState = { page: 1, pages: 1, total: 0, rows: [], q: '', loading: false };
let historySearchTimer = null;
const HISTORY_STATUS_TEXT = { done: '已完成', error: '失败', canceled: '已取消' };
function historySizeOf(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(2) + ' GB';
  if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + ' MB';
  return Math.max(1, Math.round(bytes / 1024)) + ' KB';
}
function historyClock(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return '';
  try { return new Date(n * 1000).toLocaleString('zh-CN', { hour12: false }); } catch (_) { return ''; }
}
function taskBatchCandidates(action) {
  return (taskState.items || []).filter(it => {
    const cft = it && it.cft;
    if (!cft || !cft.task_id) return false;
    if (action === 'pause') return !cft.terminal && ['pending', 'downloading', 'retrying'].includes(cft.status);
    if (action === 'resume') return cft.status === 'paused';
    if (action === 'retry') return ['error', 'canceled'].includes(cft.status);
    return false;
  });
}
function updateTaskBatchButtons() {
  const pause = $('taskPauseAll'), resume = $('taskResumeAll'), retry = $('taskRetryFailed');
  if (pause) pause.disabled = !taskBatchCandidates('pause').length;
  if (resume) resume.disabled = !taskBatchCandidates('resume').length;
  if (retry) retry.disabled = !taskBatchCandidates('retry').length;
}
async function batchTaskAction(action) {
  const items = taskBatchCandidates(action);
  if (!items.length) return;
  const labels = { pause: '暂停', resume: '继续', retry: '重试' };
  const retry = action === 'retry';
  if (!retry && !confirm(`将${labels[action] || action} ${items.length} 个 CFT 任务。只影响这些任务，不删除文件或历史。继续吗？`)) return;
  $('feedback').textContent = retry
    ? `将逐项确认 ${items.length} 个失败任务；每次只重试你确认的那一项。`
    : `正在${labels[action] || action} ${items.length} 个任务…`;
  let done = 0, failed = 0, skipped = 0;
  for (const item of items) {
    if (retry) {
      const name = (item.cft && item.cft.filename) || item.name || ('ID ' + (item.modelId || ''));
      if (!confirm(`重试「${name}」？只会重试这一项，不删除旧任务或历史。`)) { skipped++; continue; }
    }
    const result = await taskAction(item.cft.task_id, action);
    if (result.ok && result.result && result.result.ok === false) failed++;
    else if (result.ok) done++;
    else failed++;
  }
  await pollTasks();
  $('feedback').textContent = `${labels[action] || action}完成：成功 ${done}，失败 ${failed}` +
    (skipped ? `，跳过 ${skipped}` : '') + '；只读状态未改动 CFT 历史。';
}
function trackedTaskForHistory(row) {
  const mid = modelIdOf(row && row.model_url) || String((row && (row.model_id || row.modelId)) || '');
  return (taskState.items || []).find(item => {
    if (!item) return false;
    if (row && row.model_url && sameTarget(item.url, row.model_url)) return true;
    return !!mid && String(item.modelId || '') === mid;
  }) || null;
}
function jumpToTrackedTask(item) {
  if (!item) return;
  const key = String(item.key || item.url || '');
  const nodes = Array.from(document.querySelectorAll('#taskList .task-item'));
  const target = nodes.find(node => node.dataset.key === key) ||
    nodes.find(node => item.modelId && String(item.modelId) && node.textContent.includes(String(item.modelId)));
  if (!target) {
    $('feedback').textContent = '这条下载记录对应的扩展跟踪项已不在任务列表；CFT 历史仍然可查。';
    return;
  }
  target.scrollIntoView({ block: 'center', behavior: 'smooth' });
  target.classList.add('task-jump-highlight');
  setTimeout(() => target.classList.remove('task-jump-highlight'), 1800);
}
function jumpToHistoryForTask(item, cft) {
  const panel = $('historyPanel');
  const search = $('historySearch');
  const q = String((cft && cft.filename) || (item && item.name) || (item && item.modelId) || '').trim();
  if (panel) panel.open = true;
  if (search) search.value = q;
  historyState.q = q;
  loadTaskHistory(true);
  if (panel) panel.scrollIntoView({ block: 'nearest' });
}
function historyRowElement(row) {
  const item = document.createElement('div');
  item.className = 'history-item';
  const main = document.createElement('div'); main.className = 'history-main';
  const title = document.createElement('strong');
  title.textContent = String(row.filename || row.modelName || row.id || '下载记录');
  title.title = title.textContent;
  const meta = document.createElement('small');
  meta.textContent = [HISTORY_STATUS_TEXT[row.status] || row.status || '未知状态', historySizeOf(row.total || row.downloaded), row.modelName || '', historyClock(row.finished_at)]
    .filter(Boolean).join(' · ');
  const path = document.createElement('small'); path.className = 'history-path';
  path.textContent = String(row.dest_dir || row.file_path || '');
  path.title = path.textContent;
  main.append(title, meta, path);
  const actions = document.createElement('div'); actions.className = 'history-actions';
  const folderPath = row.dest_dir || row.file_path;
  if (folderPath) {
    const folder = document.createElement('button'); folder.type = 'button'; folder.className = 'quiet'; folder.textContent = '打开目录';
    folder.addEventListener('click', async () => {
      folder.disabled = true;
      const result = await revealPath(folderPath);
      $('feedback').textContent = result.ok ? '已在文件管理器中打开：' + (result.path || folderPath) : (result.msg || '打开目录失败');
      folder.disabled = false;
    });
    actions.append(folder);
  }
  const tracked = trackedTaskForHistory(row);
  if (tracked) {
    const jump = document.createElement('button'); jump.type = 'button'; jump.className = 'quiet'; jump.textContent = '查看任务';
    jump.title = '回到扩展里这条下载的跟踪状态；只滚动定位，不重试、不改任务';
    jump.addEventListener('click', () => {
      const panel = $('historyPanel');
      if (panel) panel.open = false;
      jumpToTrackedTask(tracked);
    });
    actions.append(jump);
  }
  if (row.id && globalThis.CftEvidence) {
    const evidence = document.createElement('button'); evidence.type = 'button'; evidence.className = 'quiet'; evidence.textContent = '证据';
    evidence.title = '查看这条下载历史的作业账本、校验与资产状态（只读）';
    evidence.addEventListener('click', () => globalThis.CftEvidence.toggle(evidence, row.id, rpc, item));
    actions.append(evidence);
  }
  if (row.model_url && /^https:\/\//i.test(String(row.model_url))) {
    const site = document.createElement('button'); site.type = 'button'; site.className = 'quiet'; site.textContent = 'C 站';
    site.addEventListener('click', async () => {
      try { await ext.tabs.create({ url: String(row.model_url) }); }
      catch (error) { $('feedback').textContent = '打开 C 站失败：' + String((error && error.message) || error); }
    });
    actions.append(site);
  }
  item.append(main, actions);
  return item;
}
function renderTaskHistory() {
  const list = $('historyList'), summary = $('historySummary'), count = $('historyCount'), more = $('historyMore'), status = $('historyStatus');
  if (!list) return;
  if (count) { count.textContent = String(historyState.total || 0); count.hidden = !historyState.total; }
  if (summary) summary.textContent = historyState.total
    ? `共 ${historyState.total} 条 · 第 ${historyState.page}/${historyState.pages} 页 · 只读；删除记录和文件请到 CFT`
    : '没有匹配的下载历史。展开后读取 CFT 的下载历史；只读，不删除记录或文件。';
  list.replaceChildren(...historyState.rows.map(historyRowElement));
  if (more) more.hidden = historyState.page >= historyState.pages || !historyState.rows.length;
  if (status) status.textContent = historyState.loading ? '正在读取下载历史…' : '';
}
async function loadTaskHistory(reset) {
  if (historyState.loading) return;
  if (!online) { historyState.rows = []; historyState.total = 0; renderTaskHistory(); const status = $('historyStatus'); if (status) status.textContent = 'CFT 未连接，无法读取下载历史。'; return; }
  historyState.loading = true;
  if (reset) { historyState.page = 1; historyState.rows = []; historyState.total = 0; }
  renderTaskHistory();
  try {
    const response = await rpc('get_download_history', [historyState.page, HISTORY_PAGE_SIZE, historyState.q], 20000);
    if (!response.ok || !response.result || response.result.ok === false) {
      const status = $('historyStatus'); if (status) status.textContent = '下载历史读取失败：' + (response.error || (response.result && response.result.msg) || 'CFT 未应答');
      return;
    }
    const data = response.result;
    const rows = Array.isArray(data.items) ? data.items : [];
    historyState.rows = reset ? rows : historyState.rows.concat(rows);
    historyState.total = Number(data.total) || historyState.rows.length;
    historyState.page = Number(data.page) || historyState.page;
    historyState.pages = Number(data.pages) || 1;
    renderTaskHistory();
  } catch (error) {
    const status = $('historyStatus'); if (status) status.textContent = '下载历史读取失败：' + String((error && error.message) || error);
  } finally {
    historyState.loading = false;
    renderTaskHistory();
  }
}
function renderOfflineQueue() {
  const panel = $('offlineQueue'), box = $('offlineList'), count = $('offlineCount');
  if (!panel || !box) return;
  const pending = (taskState.items || []).filter(it => it && it.offline && !it.sent && it.url);
  panel.hidden = !pending.length;
  if (!pending.length) {
    box.replaceChildren();
    if (count) count.textContent = '';
    return;
  }
  if (count) count.textContent = pending.length + ' 项';
  box.replaceChildren();
  for (const it of pending) {
    const row = document.createElement('div');
    row.className = 'task-item offline';
    const grow = document.createElement('div'); grow.className = 'grow';
    const b = document.createElement('b'); b.textContent = it.name || ('ID ' + (it.modelId || ''));
    const small = document.createElement('small'); small.textContent = it.url || '';
    small.title = it.url || '';
    grow.append(b, small);
    const submit = document.createElement('button');
    submit.className = 'quiet'; submit.type = 'button'; submit.textContent = '确认提交';
    submit.title = online ? '把这一条链接交给 CFT；逐条确认，不会自动提交' : OFFLINE_HINT;
    submit.disabled = !online || busy || !!job?.running;
    submit.addEventListener('click', async () => {
      submit.disabled = true;
      $('feedback').textContent = '正在提交这一条…';
      await send([it.url], [], { skipConfirm: true });
      renderOfflineQueue();
    });
    row.append(grow, submit);
    box.append(row);
  }
}

let diagnosisLoading = false;
async function loadFailureDiagnosis() {
  const panel = $('diagnosisPanel'), summary = $('diagnosisSummary'), list = $('diagnosisList'), warnings = $('diagnosisWarnings');
  if (!panel || !summary || !list || diagnosisLoading) return;
  if (!online) {
    panel.hidden = false; summary.textContent = 'CFT 未连接，无法读取真实失败历史。';
    list.replaceChildren(); if (warnings) warnings.hidden = true;
    return;
  }
  diagnosisLoading = true;
  panel.hidden = false;
  summary.textContent = '正在读取失败历史…';
  list.replaceChildren();
  if (warnings) warnings.hidden = true;
  try {
    const result = await rpc('dl_failure_report', [100], 20000);
    if (!result.ok || !result.result || result.result.ok === false) {
      summary.textContent = '失败诊断不可用：' + (result.error || (result.result && result.result.msg) || '需要 CFT 2.13.6+');
      return;
    }
    const data = result.result;
    const failures = Array.isArray(data.failures) ? data.failures : [];
    const totals = data.totals || {};
    const labels = {};
    for (const failure of failures) labels[failure.category] = failure.label || failure.category;
    const shown = Math.min(failures.length, 5);
    summary.textContent = failures.length
      ? `最近失败 ${totals.failures || failures.length} 条 · 本次分析 ${totals.analyzed || failures.length} 条 · 展示前 ${shown} 条 · 只读`
      : '最近没有可归类的下载失败。';
    const chips = document.createElement('div');
    chips.className = 'diag-chips';
    const counts = data.summary || {};
    for (const [category, count] of Object.entries(counts).filter(([, value]) => Number(value) > 0).sort((a, b) => Number(b[1]) - Number(a[1]))) {
      const chip = document.createElement('span');
      chip.className = 'diag-chip ' + category;
      chip.textContent = (labels[category] || category) + ' ' + count;
      chips.append(chip);
    }
    if (chips.children.length) summary.append(chips);
    for (const failure of failures.slice(0, 5)) {
      const item = document.createElement('div');
      item.className = 'diag-item';
      const title = document.createElement('strong');
      title.textContent = (failure.label || failure.category || '未分类') + ' · ' + (failure.filename || failure.id || '');
      const error = document.createElement('small');
      error.textContent = failure.error || '（无错误文本）';
      const suggestion = document.createElement('p');
      suggestion.textContent = failure.suggestion || failure.cause || '';
      item.append(title, error, suggestion);
      list.append(item);
    }
    if (warnings) {
      const text = Array.isArray(data.warnings) ? data.warnings.filter(Boolean).join(' · ') : '';
      warnings.hidden = !text;
      warnings.textContent = text;
    }
  } catch (error) {
    summary.textContent = '失败诊断读取失败：' + String((error && error.message) || error);
  } finally {
    diagnosisLoading = false;
  }
}
function renderTasks() {
  const panel = $('taskPanel'), list = taskState.items || [];
  if (!panel) return;
  const count = $('taskCount');
  if (count) { count.textContent = String(list.length); count.hidden = !list.length; }
  const modeCount = $('modeTaskCount');
  if (modeCount) { modeCount.textContent = String(list.length); modeCount.hidden = !list.length; }
  const empty = $('taskEmpty');
  if (empty) empty.hidden = list.length > 0;
  const clear = $('clearTasks');
  if (clear) clear.hidden = !list.length;
  panel.hidden = !taskPanelVisible();
  updateTaskBatchButtons();
  renderOfflineQueue();
  if (!list.length) { $('taskList') && $('taskList').replaceChildren(); $('taskEvidence') && $('taskEvidence').replaceChildren(); summarizeTasks(list, 0, ''); return; }
  const box = $('taskList'); if (!box) return;
  box.replaceChildren();
  for (const it of list) {
    const cft = it.cft || { phase: 'unknown', text: '' };
    const div = document.createElement('div');
    div.className = 'task-item ' + (cft.phase || 'unknown');
    div.dataset.key = it.key || it.url;
    const dot = document.createElement('span'); dot.className = 'dot';
    const grow = document.createElement('div'); grow.className = 'grow';
    const b = document.createElement('b'); b.textContent = it.name || ('ID ' + (it.modelId || ''));
    const small = document.createElement('small');
    const line = [`扩展：${it.sent ? '已提交' : '未提交/待核对'}`, `CFT：${cft.text || '还没查到状态'}`];
    if (it.versionId) line.push(`版本 ${it.versionId}`);
    small.textContent = line.filter(Boolean).join(' · ');
    small.title = it.url || '';
    grow.append(b, small);
    const history = document.createElement('button');
    history.className = 'quiet'; history.type = 'button'; history.textContent = '历史';
    history.title = '在下载历史里搜索这条任务的文件名或模型名；只读，不删除记录';
    history.addEventListener('click', () => jumpToHistoryForTask(it, cft));
    grow.append(history);
    if (it.modelId && /^\d+$/.test(String(it.modelId))) {
      const openCft = document.createElement('button');
      openCft.className = 'quiet'; openCft.type = 'button'; openCft.textContent = '在 CFT 中打开';
      openCft.title = '打开本机 CFT 的模型页；只传模型/版本 ID，不把本机路径写进 URL';
      openCft.addEventListener('click', async () => {
        const q = new URLSearchParams({ modelId: String(it.modelId) });
        if (it.versionId && /^\d+$/.test(String(it.versionId))) q.set('versionId', String(it.versionId));
        try { await ext.tabs.create({ url: BRIDGE + '/#' + q.toString() }); }
        catch (e) { $('feedback').textContent = '打开 CFT 失败：' + String((e && e.message) || e); }
      });
      grow.append(openCft);
    }
    if (cft.task_id && /^[A-Za-z0-9_-]+$/.test(String(cft.task_id))) {
      const openTask = document.createElement('button');
      openTask.className = 'quiet'; openTask.type = 'button'; openTask.textContent = '查看 CFT 任务';
      openTask.title = '打开本机 CFT 并定位到这个下载任务；只传任务 ID';
      openTask.addEventListener('click', async () => {
        try { await ext.tabs.create({ url: BRIDGE + '/#task=' + encodeURIComponent(String(cft.task_id)) }); }
        catch (e) { $('feedback').textContent = '打开 CFT 失败：' + String((e && e.message) || e); }
      });
      grow.append(openTask);
      if (globalThis.CftEvidence) {
        const evidence = document.createElement('button');
        evidence.className = 'quiet'; evidence.type = 'button'; evidence.textContent = '证据';
        evidence.title = '查看这条下载的作业账本、校验与恢复时间线（只读；不会重试或改文件）';
        evidence.addEventListener('click', () => {
          globalThis.CftEvidence.toggle(evidence, cft.task_id, rpc, $('taskEvidence') || grow);
        });
        grow.append(evidence);
      }
    }
    if (cft.dest_dir) {
      const open = document.createElement('button');
      open.className = 'quiet'; open.type = 'button'; open.textContent = '打开目录';
      open.title = '在资源管理器中打开 CFT 登记的落点（桌面端只接受已登记路径）';
      open.addEventListener('click', async () => {
        open.disabled = true;
        const r = await revealPath(cft.dest_dir);
        $('feedback').textContent = r.ok ? '已在文件管理器中打开：' + (r.path || cft.dest_dir) : (r.msg || '打开目录失败');
        open.disabled = false;
      });
      grow.append(open);
    }
    if (it.url && (!it.sent || (cft.phase === 'failed' && !cft.task_id))) {
      const retry = document.createElement('button');
      retry.className = 'quiet'; retry.type = 'button'; retry.textContent = '重新提交';
      retry.title = cft.phase === 'failed'
        ? '这次解析没有入队；确认原因修正后可重新提交，不会自动发送'
        : '离线时只保存了链接，没有自动提交；回到 CFT 后由你确认再发一次';
      retry.addEventListener('click', async () => {
        retry.disabled = true;
        $('feedback').textContent = '正在重新提交…';
        await send([it.url], [], { skipConfirm: true });
        retry.disabled = false;
      });
      grow.append(retry);
    }
    if (cft.task_id) {
      const act = (label, action, title) => {
        const btn = document.createElement('button');
        btn.className = 'quiet'; btn.type = 'button'; btn.textContent = label; btn.title = title;
        btn.addEventListener('click', async () => {
          if (action === 'cancel' && !confirm('取消后 CFT 队列会移除该任务，历史记录保留。仍要取消吗？')) return;
          btn.disabled = true;
          const r = await taskAction(cft.task_id, action);
          const msg = r.ok ? (r.result && r.result.msg || action + ' 已提交') : (r.error || '任务操作失败');
          if (r.ok) await pollTasks();
          $('feedback').textContent = msg;
          btn.disabled = false;
        });
        grow.append(btn);
      };
      if (!cft.terminal && ['pending', 'downloading', 'retrying'].includes(cft.status)) {
        act('暂停', 'pause', '让 CFT 暂停这个下载（已写入的分片保留）');
        act('取消', 'cancel', '取消后 CFT 队列移除该任务，历史记录保留');
      } else if (cft.status === 'paused') {
        act('继续', 'resume', '从已下载的分片继续');
        act('取消', 'cancel', '取消后 CFT 队列移除该任务，历史记录保留');
      } else if (cft.status === 'error' || cft.status === 'canceled') {
        act('重试', 'retry', '按原 URL 重新生成下载任务，旧记录保留');
      }
    }
    div.append(dot, grow); box.append(div);
  }
  summarizeTasks(list, taskQueriedAt, taskError);
}
function applyCft(it, next) {
  const prev = it.cft;
  it.cft = next;
  // 终态只在“第一次看到”（或阶段变化）时通知；重开小窗恢复的旧终态不重复打扰
  if (next && next.terminal && (!prev || !prev.terminal || prev.phase !== next.phase)) notifyTerminal(it, next);
}
async function pollTasks() {
  const list = taskState.items || [];
  if (!list.length) return;
  if (!online) { renderTasks(); return; }
  const [tasksRes, parseRes, queueRes] = await Promise.all([
    rpc('get_tasks', []), rpc('get_parse_state', []), rpc('download_queue_stats', [], 10000),
  ]);
  if (!tasksRes.ok && !parseRes.ok) {
    taskError = (tasksRes.error || parseRes.error || '');
    renderTasks();
    return;
  }
  taskError = '';
  const taskList = Array.isArray(tasksRes.result) ? tasksRes.result : [];
  const parseState = (parseRes.ok && parseRes.result && typeof parseRes.result === 'object') ? parseRes.result : null;
  if (queueRes.ok) renderTaskQueueStats(queueRes.result);
  taskQueriedAt = Date.now();
  for (const it of list) {
    const next = cftOfItem(it, taskList, parseState);
    if (next.phase === 'waiting' && it.versionId && !it.checkedAt) {
      // 队列里没有、又拿到版本 ID：很可能是早就下过（或在别的目录里），问一次模型库
      const chk = await rpc('library_check', [it.versionId]);
      it.checkedAt = taskQueriedAt;
      if (chk.ok && chk.result && chk.result.found) {
        const path = (chk.result.paths || [])[0] || '';
        applyCft(it, { phase: 'library', terminal: true, filename: '', dest_dir: path,
          text: '已在本机模型库里：' + path });
        continue;
      }
    }
    // 已经终态就别再被"这轮没查到"覆盖回等待态（CFT 完成任务后会把它移出活动列表）
    if (it.cft && it.cft.terminal && next.phase === 'waiting') continue;
    applyCft(it, next);
  }
  renderTasks();
  persistTasks();
  // 有任务刚落地（完成/失败/已在库里）→ 拉一次状态，让列表徽章与页面胶囊跟着变
  const terminalSig = list.filter(it => it.cft && it.cft.terminal)
    .map(it => it.key + ':' + it.cft.phase).join('|');
  if (terminalSig && terminalSig !== lastTaskTerminalSig) {
    lastTaskTerminalSig = terminalSig;
    refreshStatuses({ force: true });
  }
  // 全部到终态就自己停表：轮询只在"还有事没落地"时才有意义，别让小窗开着也一直问
  if (!tasksNeedPolling()) stopTaskPolling();
}
const tasksNeedPolling = () => (taskState.items || []).some(it => !it.cft || !it.cft.terminal);

// ===== 批量归档：勾选页 → 模型文件立即批量入队 → 逐页图片/提示词归档 → 最后统一抓评论 =====
// 轮询调度集中在下面这组函数：小窗不可见（被切走/正在关闭）时全停，回来再续，别在后台空转
let archTimer = null, statusTimer = null, healthTimer = null, taskTimer = null, polling = false, archRunning = false;
const HEALTH_RECHECK_MS = 5000; // 只在「未连接」时低频复探：用户打开 CFT 后指示会自动变绿，不用重开小窗
const TASK_POLL_MS = 2500;
function startArchPolling() { if (!archTimer && !document.hidden) archTimer = setInterval(pollArchBatch, 1000); }
function stopArchPolling() { if (archTimer) { clearInterval(archTimer); archTimer = null; } }
function startTaskPolling() { if (!taskTimer && !document.hidden && tasksNeedPolling()) taskTimer = setInterval(pollTasks, TASK_POLL_MS); }
function stopTaskPolling() { if (taskTimer) { clearInterval(taskTimer); taskTimer = null; } }
function startPolling() {
  if (polling || document.hidden) return;
  polling = true;
  statusTimer = setInterval(status, 750);
  healthTimer = setInterval(() => { if (!online) health(); }, HEALTH_RECHECK_MS);
  if (archRunning) startArchPolling();
  if ((taskState.items || []).length) startTaskPolling();
}
function stopPolling() {
  polling = false;
  if (statusTimer) { clearInterval(statusTimer); statusTimer = null; }
  if (healthTimer) { clearInterval(healthTimer); healthTimer = null; }
  stopArchPolling(); stopTaskPolling();
}

const ARCH_PHASE_TEXT = { prepare: '阶段 1/3：解析模型并批量提交文件到 CFT 下载…', media: '阶段 2/3：逐页归档封面/配图/提示词…', comments: '阶段 3/3：统一抓取评论与评价…', done: '批量归档完成' };
// 批级 errors 的两种形状都要接住：字符串（旧）与 {modelId, modelVersionId, dirName, msg}（批量阶段收集）
function archErrorText(e) {
  if (e == null) return '';
  if (typeof e === 'object') return [e.dirName || e.modelId || '', e.msg || e.message || ''].filter(Boolean).join('：');
  return String(e);
}
function renderArchBatch(s) {
  const panel = $('archBatchPanel');
  // 拿不到状态、或拿到的是错误信封（{ok:false,msg} / {ok:true,started}）时，total 是 undefined：
  // 那种情况就是"当前没有批次"，面板必须收起。以前只判 total===0，于是这些回复会被渲染成
  // "共 undefined 页 · 完成 0 · 跳过(已归档) 0"，把一次通信故障显示成了用户的归档结果。
  const total = Number(s && s.total);
  if (!s || !Number.isFinite(total) || (!s.running && total === 0)) { panel.hidden = true; archRunning = !!(s && s.running); if (!archRunning) stopArchPolling(); return; }
  panel.hidden = false;
  $('archPhase').textContent = ARCH_PHASE_TEXT[s.phase] || s.phase || '';
  const results = s.results || [];
  const byStatus = st => results.filter(r => r.status === st).length;
  const done = results.filter(r => ['done', 'skip', 'failed', 'canceled'].includes(r.status)).length;
  const canceled = byStatus('canceled');
  // s.current 是 offscreen 的批量游标 {phase, index, total}，直接插值只会得到 [object Object]；
  // 按契约 17 改成「第 x/y 页」
  const cur = (s.current && Number.isFinite(Number(s.current.index)))
    ? ` · 第 ${Number(s.current.index)}/${Number(s.current.total) || total} 页` : '';
  $('archProgress').textContent = s.running
    ? `进度 ${done}/${total}` + cur
    : `共 ${total} 页：完成 ${byStatus('done')} · 跳过(已归档) ${s.skipped || 0}`
      + (canceled ? ` · 已取消 ${canceled}` : '') + ` · 失败 ${s.failed || 0}`;
  const auto = results.filter(r => r.autoChosenFile);
  $('archCounts').textContent = auto.length ? `多文件版本已自动选择主文件 ${auto.length} 页（其他精度可在 CFT 中单独下载）` : '';
  $('archAuto').replaceChildren();
  for (const r of auto.slice(0, 5)) {
    const p = document.createElement('p'); p.className = 'muted';
    p.textContent = `· ${r.destDir || r.dirName || r.url}：已自动选择 ${r.autoChosenFile}`;
    $('archAuto').append(p);
  }
  if (auto.length > 5) { const p=document.createElement('p');p.className='muted';p.textContent=`… 等 ${auto.length} 页`; $('archAuto').append(p); }
  // 失败行逐行 msg + 批级 errors（契约 19）：失败不能只剩一个总数，每页的真因（含写盘降级、
  // 评论/评价降级这类批级说明）都要能在这里看到。行数有界（各 8 行），完整内容留在元素 title 里。
  const errBox = $('archErrors');
  if (errBox) {
    errBox.replaceChildren();
    const failedRows = results.filter(r => r.status === 'failed');
    const batchErrors = Array.isArray(s.errors) ? s.errors : [];
    if (failedRows.length || batchErrors.length) {
      const head = document.createElement('p'); head.className = 'muted';
      head.textContent = `失败与异常（${failedRows.length} 页失败、${batchErrors.length} 条批级说明）：`;
      errBox.append(head);
      const addLine = (text, title) => {
        const p = document.createElement('p'); p.className = 'muted';
        p.textContent = '· ' + text;
        if (title && title !== text) p.title = title;
        errBox.append(p);
      };
      for (const r of failedRows.slice(0, 8)) {
        const where = r.destDir || r.dirName || r.url || r.modelId || '未知页';
        const why = r.msg || '失败（未附原因）';
        addLine(`${where}：${why}`, `${where}\n${why}`);
      }
      if (failedRows.length > 8) addLine(`… 还有 ${failedRows.length - 8} 页失败`);
      for (const e of batchErrors.slice(0, 8)) {
        const text = archErrorText(e);
        if (text) addLine(text, text);
      }
      if (batchErrors.length > 8) addLine(`… 还有 ${batchErrors.length - 8} 条批级说明`);
    }
  }
  $('btnArchCancel').hidden = !s.running;
  archRunning = !!s.running;
  if (s.running) startArchPolling();
  else if (archTimer) { stopArchPolling(); updateButtons(); }
}
async function pollArchBatch() {
  try {
    const s = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'archiveBatchStatus', payload: {} });
    if (s) renderArchBatch(s);
  } catch (_) { /* SW 瞬时不可达，下轮再取 */ }
}
async function startArchiveBatch() {
  const btn = $('btnArchiveBatch');
  // 局部名必须是 picked：写成 `const rows = rows.filter(...)` 会让右侧命中同名局部绑定的 TDZ，
  // 每次点击都抛 ReferenceError，按钮在禁用前就炸掉，用户看到的是「完全没反应」。
  const picked = rows.filter(r => selected.has(r.key)).map(r => ({ tabId: r.tabId, url: r.url, title: r.title }));
  if (!picked.length) { $('feedback').textContent = '请先在列表里勾选要批量归档的模型标签页'; updateButtons(); return; }
  btn.disabled = true; busy = true; updateButtons();
  $('feedback').textContent = `正在启动批量归档（${picked.length} 页）…`;
  try {
    const r = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'archiveBatchStart', payload: { rows: picked } });
    if (r && r.ok) {
      $('feedback').textContent = `批量归档已启动：${r.total} 页` + (r.skipped ? `（另有 ${r.skipped} 页不是有效模型页，已跳过）` : '') + '。可关闭小窗，后台继续。';
      // skipped 语义拆词（契约 19）：r.skipped 是「无法识别的页」（bg 解析失败，只在上面的反馈里说）；
      // 面板里的 skipped 是「已归档过而跳过」（offscreen 批量状态的 status:'skip'），两个词不能混——
      // 旧写法把前者塞进后者，启动瞬间面板会显示“跳过(已归档) N”。
      renderArchBatch({ running: true, phase: 'prepare', total: r.total, results: [], skipped: 0, failed: 0 });
      startArchPolling();
      pollArchBatch();
    } else {
      $('feedback').textContent = ((r && r.msg) || '批量归档启动失败') + '（可改用每页的「一键归档」）';
    }
  } catch (_) { $('feedback').textContent = '批量归档启动失败，请重试；离线时它会降级走浏览器下载目录，不是连接问题。'; }
  finally { busy = false; updateButtons(); } // archRunning 由 renderArchBatch 统一维护
}
$('btnArchiveBatch').onclick = startArchiveBatch;
$('btnArchCancel').onclick = async () => {
  try { await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'archiveBatchCancel', payload: {} }); $('feedback').textContent = '已请求取消；正在进行的页面完成后停止，已入队的模型文件不会撤回。'; }
  catch (_) { $('feedback').textContent = '取消请求失败，请重试'; }
};
$('btnArchive').onclick = startArchive;
$('clearResults').onclick=async()=>{if(!confirm('清除扩展提交记录后，这些页面可再次发送。请先核对 CFT，避免重复任务；不会删除 CFT 中的下载记录。'))return;try{const r=await ext.runtime.sendMessage({type:'cft-batch-clear'});if(r.ok){renderJob(null);$('feedback').textContent='扩展提交记录已清除；CFT 中的任务未改动';}else $('feedback').textContent=r.msg;}catch(_){$('feedback').textContent='清除失败，请重试';}};
$('modeCurrent').onclick=()=>setMode('current');$('modeBatch').onclick=()=>setMode('batch');$('modeTasks')?.addEventListener('click',()=>setMode('tasks'));
$('modeLibrary')?.addEventListener('click',()=>setMode('library'));
document.addEventListener('keydown',(event)=>{
  if(!event.altKey||event.ctrlKey||event.metaKey)return;
  const modes={1:'current',2:'batch',3:'tasks',4:'library'};
  const next=modes[event.key];
  if(!next)return;
  const tag=String((event.target&&event.target.tagName)||'').toLowerCase();
  if(tag==='input'||tag==='textarea'||tag==='select')return;
  event.preventDefault();
  setMode(next);
});
$('libraryRefresh')?.addEventListener('click',()=>loadLibrary(true));
$('librarySearch')?.addEventListener('input',debounce(()=>{
  libState.query=$('librarySearch').value||'';
  libState.fullRows=null;
  if(libState.paged){void loadLibraryPage(true);return;}
  libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();renderLibrary();
},250));
$('libraryType')?.addEventListener('change',()=>{
  libState.type=$('libraryType').value||'';
  libState.fullRows=null;
  if(libState.paged){saveLibraryFilters();void loadLibraryPage(true);return;}
  libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();saveLibraryFilters();renderLibrary();
});
$('librarySort')?.addEventListener('change',()=>{
  libState.sort=$('librarySort').value||'recent';
  libState.fullRows=null;
  if(libState.paged){saveLibraryFilters();void loadLibraryPage(true);return;}
  libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();saveLibraryFilters();renderLibrary();
});
$('libraryMore')?.addEventListener('click',()=>{
  if(libState.paged){void loadLibraryPage(false);return;}
  libState.limit+=LIBRARY_RENDER_LIMIT;renderLibrary();
});
$('libraryList')?.addEventListener('scroll',scheduleLibraryScrollRender,{passive:true});
$('libraryDetailClose')?.addEventListener('click',closeLibraryDetail);
$('libraryDetailCopy')?.addEventListener('click',copyLibraryWords);
$('libraryAdvisorRun')?.addEventListener('click',runLibraryAdvisor);
$('libraryAdvisorQuery')?.addEventListener('keydown',(event)=>{if(event.key==='Enter'){event.preventDefault();runLibraryAdvisor();}});
$('libraryAiClose')?.addEventListener('click',()=>{const panel=$('libraryAiPanel');if(panel)panel.hidden=true;});
if ($('depCheck')) $('depCheck').onclick = checkPageDependencies;
if ($('depSend')) $('depSend').onclick = sendPageDependencies;
if ($('depList')) $('depList').addEventListener('change', (e) => {
  const cb = e.target.closest('[data-dep-index]');
  if (!cb) return;
  const i = Number(cb.dataset.depIndex);
  if (!Number.isFinite(i)) return;
  if (cb.checked) depState.selected.add(i); else depState.selected.delete(i);
  depState.sent = false;
  renderDepPanel();
});
if ($('depBatchCollect')) $('depBatchCollect').onclick = collectAllPageDependencies;
if ($('collectStart')) $('collectStart').onclick = collectStart;
if ($('collectFinish')) $('collectFinish').onclick = collectFinish;
if ($('collectCancel')) $('collectCancel').onclick = collectCancel;
if ($('depBatchSend')) $('depBatchSend').onclick = sendBatchPageDependencies;
if ($('depBatchList')) $('depBatchList').addEventListener('change', (e) => {
  const cb = e.target.closest('[data-dep-batch-index]');
  if (!cb) return;
  const i = Number(cb.dataset.depBatchIndex);
  if (!Number.isFinite(i)) return;
  if (cb.checked) depBatchState.selected.add(i); else depBatchState.selected.delete(i);
  depBatchState.sent = false;
  renderDepBatchPanel();
});
$('scope').onchange=refresh;$('refresh').onclick=()=>{refresh();health();};$('search').oninput=render;
const onFilterChange = () => { saveFilters(); render(); };
for (const id of FILTER_IDS) { const el = $(id); if (el) el.onchange = onFilterChange; }
const clearFiltersBtn = $('clearFilters');
if (clearFiltersBtn) clearFiltersBtn.onclick = () => {
  for (const id of ['fType', 'fBase', 'fState', 'fSub', 'fDl']) { const el = $(id); if (el) el.value = ''; }
  if ($('sort')) $('sort').value = 'tab';
  saveFilters();
  render();
  $('feedback').textContent = '已清空筛选项与排序；搜索关键词保留，可在上方搜索框单独清除。';
};
const selectUndownloadedBtn = $('selectUndownloaded');
if (selectUndownloadedBtn) selectUndownloadedBtn.onclick = () => {
  if (!MS || !dlMeta.loaded) { $('feedback').textContent = '下载状态还在查询，请稍候再点「只选未下载」'; return; }
  selected = new Set(rows.filter(r => MS.categoryOf(r.dl) === 'not').map(r => r.key));
  render();
  $('feedback').textContent = `已勾选 ${selected.size} 个确认未下载的页面（状态未知的未改动）`;
};
const sendUpdatesBtn = $('btnSendUpdates');
if (sendUpdatesBtn) sendUpdatesBtn.onclick = () => {
  const picked = rows.filter(r => selected.has(r.key) && !blocked().has(r.key)
    && r.dl && r.dl.update && r.dl.update.has_update && r.dl.update.latest_url);
  if (!picked.length) { $('feedback').textContent = '选中项里没有可发送的新版'; return; }
  return send(picked.map(r => r.dl.update.latest_url), picked, { skipConfirm: true, update: true });
};
// 侧边栏：弹层里提供入口；侧栏页自身不显示这个按钮，归档成功后也不自动关闭
if (SIDE) {
  document.body.classList.add('side-panel');
  const b = $('openSidePanel'); if (b) b.hidden = true;
} else {
  const b = $('openSidePanel');
  if (b) {
    if (ext.sidePanel && typeof ext.sidePanel.open === 'function') {
      b.hidden = false;
      b.onclick = async () => {
        try {
          const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
          const windowId = tab && tab.windowId;
          if (!Number.isFinite(windowId)) throw new Error('找不到当前窗口');
          await ext.sidePanel.open({ windowId });
          window.close();
        } catch (e) { $('feedback').textContent = '侧边栏打开失败：' + String((e && e.message) || e); }
      };
    } else if (ext.sidebarAction && typeof ext.sidebarAction.open === 'function') {
      // Firefox：sidebar_action 需要用户手势打开；失败时保留弹层继续用。
      b.hidden = false;
      b.onclick = async () => {
        try { await ext.sidebarAction.open(); window.close(); }
        catch (e) { $('feedback').textContent = '侧栏打开失败：' + String((e && e.message) || e); }
      };
    } else b.hidden = true;
  }
}
const checkBtn = $('btnCheckUpdates');
if (checkBtn) checkBtn.onclick = checkUpdates;
const clearHistBtn = $('clearPageHistory');
if (clearHistBtn) clearHistBtn.onclick = clearPageHistory;
try {
  if (ext.storage && ext.storage.onChanged) {
    ext.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local' || !changes) return;
      if (changes[HISTORY_KEY] || (MS && changes[MS.CACHE_KEY])) refreshPageHistory();
      if (changes[COLLECT_KEY]) void refreshCollectStatus();
    });
  }
} catch (_) {}
const taskRefresh = $('taskRefresh');
$('assetHealthBtn')?.addEventListener('click', checkAssetHealth);
$('taskDiagnosis')?.addEventListener('click', loadFailureDiagnosis);
$('diagnosisClose')?.addEventListener('click', () => { const panel = $('diagnosisPanel'); if (panel) panel.hidden = true; });
$('taskPauseAll')?.addEventListener('click', () => batchTaskAction('pause'));
$('taskResumeAll')?.addEventListener('click', () => batchTaskAction('resume'));
$('taskRetryFailed')?.addEventListener('click', () => batchTaskAction('retry'));
const taskHistoryPanel = $('historyPanel');
if (taskHistoryPanel) {
  taskHistoryPanel.addEventListener('toggle', () => {
    if (taskHistoryPanel.open && !historyState.rows.length && !historyState.loading) loadTaskHistory(true);
  });
}
$('historyRefresh')?.addEventListener('click', () => loadTaskHistory(true));
$('historyMore')?.addEventListener('click', () => { if (historyState.page < historyState.pages) { historyState.page++; loadTaskHistory(false); } });
$('historySearch')?.addEventListener('input', () => {
  if (historySearchTimer) clearTimeout(historySearchTimer);
  historySearchTimer = setTimeout(() => {
    historySearchTimer = null;
    historyState.q = $('historySearch').value || '';
    loadTaskHistory(true);
  }, 350);
});
if (taskRefresh) taskRefresh.onclick = () => { taskState.items.forEach(it => { if (it.cft && !it.cft.terminal) it.cft = null; }); renderTasks(); loadTaskQueueStats(); pollTasks(); refreshStatuses({ force: true }); };
const clearTasksBtn = $('clearTasks');
if (clearTasksBtn) clearTasksBtn.onclick = async () => { await clearTasks(); stopTaskPolling(); $('feedback').textContent = '已清除扩展里的下载状态跟踪；CFT 中的任务与文件没有改动。'; };
$('selectAll').onchange=()=>{for(const r of visibleRows().filter(r=>!blocked().has(r.key))){if($('selectAll').checked)selected.add(r.key);else selected.delete(r.key);}render();};
const selectedRows = () => allRows().filter(r=>selected.has(r.key)&&!blocked().has(r.key));
$('sendCurrent').onclick=()=>{const row=rows.find(r=>active&&r.key===active.key);return send(active?[active.url]:[],row?[row]:[]);};
$('sendBatch').onclick=()=>{const picked=selectedRows();return send(picked.map(r=>r.url),picked);};
async function send(urls, pickedRows, opts) {
  const o = opts || {};
  if(busy||job?.running||!urls.length)return;
  // 已下载/有更新的页面必须让用户知道这次点下去会发生什么；绝不静默改 URL、绝不静默跳过
  if (!o.skipConfirm && MS && dlMeta.loaded && pickedRows && pickedRows.length) {
    const exact = pickedRows.filter(r => MS.categoryOf(r.dl) === 'downloaded');
    const upd = pickedRows.filter(r => MS.categoryOf(r.dl) === 'update');
    if (exact.length || upd.length) {
      const parts = [];
      if (exact.length) parts.push(`${exact.length} 项已下载，重发会再下载一遍同一版本`);
      if (upd.length) parts.push(`${upd.length} 项有更新，普通发送仍会下载页面里的旧版本`);
      const hint = upd.length ? '要更新请先取消，点「下载选中项的新版」。' : '';
      if (!confirm(`选中的页面里：${parts.join('；')}。${hint}\n仍要发送吗？`)) return;
    }
  }
  busy=true;updateButtons();$('feedback').textContent='正在提交…';
  try {const r=await ext.runtime.sendMessage({type:'cft-batch-start',urls});if(!r.ok){$('feedback').textContent=needsApiKey(r)?KEY_HINT:r.msg;
      recordSubmission(urls.map(u=>({url:u,status:'offline',msg:r.msg||''})),pickedRows);
      return;}renderJob(r.job);$('results').open=true;
    // 提交完立刻挂上跟踪：job.items 里就是"用户勾的那些 URL"，一条不多一条不少
    recordSubmission((r.job && r.job.items) || urls.map(u => ({ url: u, status: 'waiting' })), pickedRows);
    pollTasks(); startTaskPolling();
    setTimeout(() => refreshStatuses({ force: true }), 1200);}
  catch(_){recordSubmission(urls.map(u=>({url:u,status:'offline',msg:'未收到扩展确认'})),pickedRows);$('feedback').textContent='未收到扩展确认，链接已保留；核对后可点「重新提交」，不会自动发送。';}
  finally{busy=false;updateButtons();}
}
async function sendFinalizeBg(type, payload) {
  try {
    const r = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type, payload: payload || {} });
    return r || { ok: false, msg: '扩展后台无响应' };
  } catch (e) { return { ok: false, msg: String((e && e.message) || e) }; }
}
function finalizeClock(ts) {
  const n = Number(ts);
  if (!n) return '';
  try { return new Date(n).toLocaleTimeString('zh-CN', { hour12: false }); } catch (_) { return ''; }
}
function renderFinalizeStatus(res) {
  const el = $('finalizeStatus');
  if (!el) return;
  const prefs = (res && res.prefs) || {};
  const parts = [];
  if (prefs.enabled) {
    const grace = Number(prefs.graceMs);
    parts.push('已开启：' + (prefs.model !== false ? ('模型页完成后约 ' + Math.max(1, Math.round((Number.isFinite(grace) ? grace : 3000) / 1000)) + ' 秒关闭（跳过置顶/当前/发声/最后一页）') : '模型页不处理'));
    if (prefs.media !== false) {
      if (res && res.mediaSynced === false) parts.push('媒体页同步失败：' + (res.mediaMsg || 'CFT 未连接') + '（启动 CFT 后重开弹层会自动重试）');
      else if (res && res.mediaSynced === true) parts.push('媒体页：已开启 CFT 自动清理策略');
      else parts.push('媒体页：CFT 在线时自动同步清理策略');
    }
  } else {
    parts.push('已关闭：不会自动关闭任何标签页');
    if (res && res.mediaSynced === false) parts.push('媒体页恢复原策略失败：' + (res.mediaMsg || 'CFT 未连接') + '（启动 CFT 后重开弹层会自动重试）');
    else if (res && res.mediaRestorePending) parts.push('媒体页原策略待恢复（CFT 在线后重开弹层会自动重试）');
  }
  const last = res && res.last;
  if (last && last.at) {
    parts.push('最近收尾：关闭 ' + (Number(last.closed) || 0) + ' 个模型页'
      + (Number(last.skipped) ? '，跳过 ' + Number(last.skipped) + ' 个' : '')
      + (Number(last.failed) ? '，失败 ' + Number(last.failed) : '')
      + ' · ' + finalizeClock(last.at));
  }
  if (res && Number(res.pending) > 0) parts.push('等待收尾 ' + Number(res.pending) + ' 项');
  el.textContent = parts.join(' · ');
  el.hidden = !el.textContent;
}
async function loadFinalizePrefs(opts) {
  const box = $('finalizeAuto');
  if (!box) return;
  const r = await sendFinalizeBg('finalizeGet', {});
  if (!r || r.ok !== true) {
    const st = $('finalizeStatus');
    if (st) { st.textContent = '读取自动收尾设置失败：' + ((r && r.msg) || '扩展后台无响应'); st.hidden = false; }
    return;
  }
  box.checked = !!(r.prefs && r.prefs.enabled);
  renderFinalizeStatus(r);
  // 扩展设置开启时，弹层打开且桌面端在线就把媒体自动清理策略补齐（上次离线时可能没同步成功）
  if (!opts || opts.syncMedia !== false) {
    if (box.checked && r.prefs && r.prefs.media !== false && online) {
      const synced = await sendFinalizeBg('finalizeSet', { enabled: true, syncMedia: true });
      if (synced && synced.ok === true) renderFinalizeStatus(Object.assign({}, synced, { last: r.last, pending: r.pending }));
    } else if (!box.checked && r.mediaRestorePending && r.prefs && r.prefs.media !== false && online) {
      // 关闭时如果正好离线，桌面端媒体策略还保持在“开启”：重开弹层在线时补一次恢复
      const restored = await sendFinalizeBg('finalizeSet', { enabled: false, syncMedia: true });
      if (restored && restored.ok === true) {
        renderFinalizeStatus(Object.assign({}, restored, { last: r.last, pending: r.pending }));
      }
    }
  }
}
async function onFinalizeToggle() {
  const box = $('finalizeAuto');
  if (!box) return;
  const wanted = box.checked === true;
  box.disabled = true;
  const r = await sendFinalizeBg('finalizeSet', { enabled: wanted });
  box.disabled = false;
  if (!r || r.ok !== true) {
    box.checked = !wanted;
    const st = $('finalizeStatus');
    if (st) { st.textContent = '保存失败：' + ((r && r.msg) || '扩展后台无响应'); st.hidden = false; }
    return;
  }
  box.checked = !!(r.prefs && r.prefs.enabled);
  const g = await sendFinalizeBg('finalizeGet', {});
  renderFinalizeStatus(Object.assign({}, r, g && g.ok ? { last: g.last, pending: g.pending } : {}));
}
async function loadInterceptPref() {
  const box = $('interceptDownloads');
  if (!box) return;
  const cfgApi = globalThis.CFT && globalThis.CFT.config;
  if (!cfgApi) { box.disabled = true; return; }
  try {
    const cfg = await cfgApi.load();
    box.checked = cfg.interceptDownloads === true;
    box.disabled = false;
  } catch (_) {
    box.disabled = true;
  }
}
async function onInterceptToggle() {
  const box = $('interceptDownloads');
  if (!box) return;
  const cfgApi = globalThis.CFT && globalThis.CFT.config;
  if (!cfgApi) return;
  const wanted = box.checked === true;
  box.disabled = true;
  const status = $('interceptStatus');
  try {
    const cfg = await cfgApi.save({ interceptDownloads: wanted });
    box.checked = cfg.interceptDownloads === true;
    if (status) {
      status.textContent = wanted
        ? '已开启：浏览器下载会交给 CFT；CFT 未连接时自动恢复浏览器下载。'
        : '已关闭：浏览器下载保持原样。';
      status.hidden = false;
    }
    try {
      const r = await fetch(BRIDGE + '/api/ext/config', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ patch: { interceptDownloads: wanted } }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d && d.ok && d.config && typeof cfgApi.desktopApply === 'function') {
        await cfgApi.desktopApply(d.config);
      }
    } catch (_) { /* 离线时保留本地值，下次同步会推给桌面 */ }
  } catch (e) {
    box.checked = !wanted;
    if (status) { status.textContent = '保存失败：' + String((e && e.message) || e); status.hidden = false; }
  } finally {
    box.disabled = false;
  }
}
async function loadMediaCleanupPolicy() {
  const box = $('mediaCleanupAuto');
  if (!box) return;
  try {
    const r = await fetch(BRIDGE + '/api/ext/tabs/policy', { cache: 'no-store' });
    const d = await r.json();
    if (d && d.ok && d.policy) {
      box.checked = d.policy.auto_close === true;
      box.disabled = !online;
    } else {
      box.disabled = true;
    }
  } catch (_) { box.disabled = true; }
}

async function saveMediaCleanupPolicy() {
  const box = $('mediaCleanupAuto');
  if (!box) return;
  const status = $('mediaCleanupStatus');
  mediaCleanupState.status = '正在保存自动清理策略…';
  renderMediaCleanup();
  try {
    const r = await fetch(BRIDGE + '/api/ext/tabs/policy', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_close: box.checked }),
    });
    const d = await r.json();
    if (!d || d.ok === false) throw new Error((d && d.msg) || '保存失败');
    mediaCleanupState.status = box.checked
      ? '自动清理已开启：下载账本确认后会延迟入队，安全阀照常生效。'
      : '自动清理已关闭。';
  } catch (e) {
    box.checked = !box.checked;
    mediaCleanupState.status = '自动清理策略保存失败：' + String((e && e.message) || e);
  }
  renderMediaCleanup();
}

async function refreshMediaCleanup() {
  const panel = $('mediaCleanupPanel');
  if (!panel || mediaCleanupState.loading) return;
  mediaCleanupState.loading = true;
  try {
    const r = await fetch(BRIDGE + '/api/ext/tabs?limit=200&include_discarded=0', { cache: 'no-store' });
    const d = await r.json();
    mediaCleanupState.rows = Array.isArray(d.media) ? d.media : [];
    mediaCleanupState.bridge = d.bridge && typeof d.bridge === 'object' ? d.bridge : null;
    if (!mediaCleanupState.status) {
      mediaCleanupState.status = d.stale ? '标签页索引未刷新：等扩展下一次心跳后再试。' : '';
    }
  } catch (_) {
    mediaCleanupState.rows = [];
    mediaCleanupState.bridge = null;
    mediaCleanupState.status = '桌面端未连接：启动 CFT 后再刷新。';
  } finally {
    mediaCleanupState.loading = false;
    renderMediaCleanup();
  }
}

function renderMediaCleanup() {
  const panel = $('mediaCleanupPanel');
  if (!panel) return;
  const rows = mediaCleanupState.rows || [];
  const cleanable = rows.filter((row) => row && row.cleanable && !row.discarded);
  panel.hidden = viewMode === 'library' || !rows.length;
  const list = $('mediaCleanupList');
  if (list) {
    list.hidden = !rows.length;
    if (rows.length) renderMediaCleanupRows(list, rows);
  }
  if (!rows.length) return;
  const summary = $('mediaCleanupSummary');
  const status = $('mediaCleanupStatus');
  const preview = $('mediaCleanupPreview');
  const go = $('mediaCleanupGo');
  const supported = !!(mediaCleanupState.bridge && Array.isArray(mediaCleanupState.bridge.features)
    && mediaCleanupState.bridge.features.includes('media_ledger'));
  if (summary) {
    summary.textContent = '媒体页 ' + rows.length + '：可清理 ' + cleanable.length
      + '（已下载/已归档），未确认 ' + Math.max(0, rows.length - cleanable.length)
      + (supported ? '' : ' · 桌面端过旧，缺少清理能力');
  }
  if (status) {
    status.hidden = !mediaCleanupState.status;
    status.textContent = mediaCleanupState.status || '';
  }
  const auto = $('mediaCleanupAuto');
  if (auto) auto.disabled = !online || mediaCleanupState.loading;
  const reopen = $('mediaCleanupReopen');
  if (reopen) reopen.disabled = !online || mediaCleanupState.loading;
  for (const button of [preview, go]) if (button) button.disabled = !online || mediaCleanupState.loading || !cleanable.length;
}

// 每行一枚状态徽章：绿色=已下载/已归档（可清理），灰色=未下载/未知（不清理）。
// 徽章文案直接来自桥的账本事实，不在扩展里猜“大概下载过”。
function mediaCleanupBadge(row) {
  if (row.downloaded) return { text: '已下载', cls: 'dl-downloaded' };
  if (row.archived) return { text: '已归档', cls: 'dl-downloaded' };
  if (row.ledger_status === 'missing' || row.cleanable === false) return { text: '未下载', cls: 'dl-not_downloaded' };
  return { text: '未知', cls: 'dl-unknown' };
}

function renderMediaCleanupRows(list, rows) {
  list.replaceChildren();
  for (const row of rows) {
    if (!row || row.discarded) continue;
    const line = document.createElement('div');
    line.className = 'tab-row';
    const text = document.createElement('span');
    const name = document.createElement('strong');
    name.textContent = row.title || row.url || ('媒体 ' + (row.imageId || row.postId || ''));
    const badge = mediaCleanupBadge(row);
    const mark = document.createElement('span');
    mark.className = 'dl-state ' + badge.cls;
    mark.textContent = badge.text;
    name.append(mark);
    const meta = document.createElement('small');
    const kind = row.kind === 'video' ? '视频' : '图片';
    const copies = Array.isArray(row.tabIds) ? row.tabIds.length : (row.tabId ? 1 : 0);
    meta.textContent = kind + ' ' + (row.imageId || row.postId || '') + (copies > 1 ? ' · ' + copies + ' 个标签' : '');
    text.append(name, meta);
    line.append(text);
    line.title = row.url || '';
    list.append(line);
  }
}

async function reopenMediaCleanup() {
  if (!online) return;
  mediaCleanupState.status = '正在请求重开最近关闭的页面…';
  renderMediaCleanup();
  try {
    const r = await fetch(BRIDGE + '/api/ext/tabs/reopen', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ latest: true }),
    });
    const d = await r.json();
    if (!r.ok || d.ok === false) throw new Error((d && d.msg) || ('HTTP ' + r.status));
    mediaCleanupState.status = '已排队重开 ' + (d.queued || 1) + ' 个页面，浏览器下一次心跳执行。';
    renderMediaCleanup();
    setTimeout(refreshMediaCleanup, 2500);
  } catch (e) {
    mediaCleanupState.status = '重开失败：' + String((e && e.message) || e);
    renderMediaCleanup();
  }
}

async function mediaCleanupRequest(confirmClose) {
  const rows = (mediaCleanupState.rows || []).filter((row) => row && row.cleanable && !row.discarded);
  const ids = [];
  for (const row of rows) {
    const copyIds = Array.isArray(row.tabIds) && row.tabIds.length ? row.tabIds : [row.tabId];
    for (const id of copyIds) if (Number.isInteger(id) && id > 0 && !ids.includes(id)) ids.push(id);
  }
  if (!ids.length) return null;
  const body = { tab_ids: ids, confirm: confirmClose === true, require_downloaded: true,
    include_copies: true, label: '扩展弹层清理已下载媒体页' };
  const r = await fetch(BRIDGE + '/api/ext/tabs/cleanup', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  return r.json();
}

async function previewMediaCleanup() {
  if (!online) return;
  mediaCleanupState.status = '正在预览…';
  renderMediaCleanup();
  try {
    const d = await mediaCleanupRequest(false);
    if (!d || d.ok === false) throw new Error((d && d.msg) || '预览失败');
    const reasons = (d.refused || []).map((item) => item.reason).filter(Boolean);
    mediaCleanupState.status = '可关闭 ' + d.count + ' 个页面'
      + (reasons.length ? '；拒绝原因：' + Array.from(new Set(reasons)).join('、') : '')
      + '。确认后才会真正关闭。';
  } catch (e) {
    mediaCleanupState.status = '预览失败：' + String((e && e.message) || e);
  }
  renderMediaCleanup();
}

async function runMediaCleanup() {
  if (!online) return;
  const rows = (mediaCleanupState.rows || []).filter((row) => row && row.cleanable && !row.discarded);
  if (!rows.length) return;
  if (!confirm('将关闭 ' + rows.length + ' 个已下载/已归档媒体页；置顶、当前激活、正在播放或窗口最后一页会被安全阀跳过。继续吗？')) return;
  mediaCleanupState.status = '正在创建清理会话…';
  renderMediaCleanup();
  try {
    const d = await mediaCleanupRequest(true);
    if (!d || d.ok === false) throw new Error((d && d.msg) || '创建会话失败');
    const sid = d.session && d.session.id;
    mediaCleanupState.status = '已入队 ' + d.count + ' 个页面' + (sid ? '（会话 ' + sid + '）' : '') + '，等待浏览器执行…';
    renderMediaCleanup();
    if (sid) pollMediaCleanup(sid);
  } catch (e) {
    mediaCleanupState.status = '清理失败：' + String((e && e.message) || e);
    renderMediaCleanup();
  }
}

async function pollMediaCleanup(sessionId) {
  if (mediaCleanupState.poll) clearInterval(mediaCleanupState.poll);
  let tries = 0;
  mediaCleanupState.poll = setInterval(async () => {
    tries += 1;
    try {
      const r = await fetch(BRIDGE + '/api/ext/tabs/cleanup?session_id=' + encodeURIComponent(sessionId), { cache: 'no-store' });
      const d = await r.json();
      const session = d.session || {};
      if (session.total) {
        mediaCleanupState.status = '清理进度：' + (session.done || 0) + '/' + session.total
          + (session.state === 'done' ? '，已完成。' : '，浏览器下一次心跳继续。');
        renderMediaCleanup();
      }
      if (session.state === 'done' || tries >= 30) {
        clearInterval(mediaCleanupState.poll);
        mediaCleanupState.poll = null;
        await refreshMediaCleanup();
      }
    } catch (_) { /* 下一轮再试 */ }
  }, 2000);
}

const CFT_PAGE_URL_RE = /^https:\/\/(?:www\.)?civitai\.(?:com|red)\/(?:(?:models|search\/models|images|posts)(?:\/|$|\?|#)|user\/[^/?#]+(?:\/models)?(?:\/|$|\?|#))/;
const PAGE_MODULE_LABELS = { util: '基础工具', log: '日志', modelStatus: '状态库',
  modelPage: '模型页胶囊', listStatus: '列表徽章', imageBadge: '图片徽章' };

// 个人主页模型列表：/user/<名字>（作者链接落点）与 /user/<名字>/models；排除 /user/account 等站点保留路径
const USER_RESERVED_PATH_SEGMENT = /^(?:account|settings|history|transactions|memberships|notifications|security|apps|rewards|referrals)$/i;
function isUserProfilePath(path) {
  const m = /^\/user\/([^/]+)(?:\/models)?\/?$/.exec(String(path || ''));
  if (!m) return false;
  let name = m[1];
  try { name = decodeURIComponent(name); } catch (_) { /* 保留原样 */ }
  return !USER_RESERVED_PATH_SEGMENT.test(name);
}

// 模型列表页：/models、/search/models（站内搜索模型页）与个人主页模型列表共用同一套列表工作台。
function isListPath(path) {
  return /^\/models\/?$/.test(path) || /^\/search\/models\/?$/.test(path) || isUserProfilePath(path);
}

function pageKindOfPath(path) {
  const p = String(path || '');
  if (isListPath(p)) return 'list';
  if (/^\/models\/[1-9]\d*/.test(p)) return 'model';
  if (/^\/images\//.test(p)) return 'images';
  if (/^\/posts\//.test(p)) return 'posts';
  return 'other';
}

function requiredPageModules(kind) {
  if (kind === 'list') return ['util', 'log', 'modelStatus', 'listStatus'];
  if (kind === 'model') return ['util', 'log', 'modelStatus', 'modelPage'];
  if (kind === 'images' || kind === 'posts') return ['util', 'log', 'modelStatus', 'imageBadge', 'listStatus'];
  return [];
}

function pageHealthPing(tabId) {
  return new Promise((resolve) => {
    let done = false;
    const timer = setTimeout(() => { if (!done) { done = true; resolve(null); } }, 900);
    try {
      chrome.tabs.sendMessage(tabId, { __cft: true, to: 'content', type: 'pageHealth' }, (r) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        try { void chrome.runtime.lastError; } catch (_) {}
        resolve(r && r.ok === true ? r : null);
      });
    } catch (_) { done = true; clearTimeout(timer); resolve(null); }
  });
}

async function contentMessage(tabId, message, timeoutMs) {
  return new Promise((resolve) => {
    let done = false;
    const timer = setTimeout(() => { if (!done) { done = true; resolve(null); } }, timeoutMs || 900);
    try {
      chrome.tabs.sendMessage(tabId, Object.assign({ __cft: true, to: 'content' }, message), (r) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        try { void chrome.runtime.lastError; } catch (_) {}
        resolve(r || null);
      });
    } catch (_) { done = true; clearTimeout(timer); resolve(null); }
  });
}

function pageKindOfUrl(url) {
  try { return pageKindOfPath(new URL(String(url || '')).pathname); } catch (_) { return 'other'; }
}

async function refreshStatusStrip() {
  const strip = $('statusStrip'), text = $('statusStripText');
  if (!strip || !text) return;
  let tab = null;
  try { [tab] = await ext.tabs.query({ active: true, currentWindow: true }); } catch (_) {}
  if (!tab) { strip.hidden = true; return; }
  const url = String(tab.url || '');
  if (!CFT_PAGE_URL_RE.test(url) && /^(chrome|moz)-extension:/.test(url)) {
    // 小窗自己也可能是 active tab（自动化/调试时）：照样汇报已打开的 C 站标签页
    tab.id = null;
  }
  const kind = CFT_PAGE_URL_RE.test(url) ? pageKindOfUrl(url) : 'other';
  if (kind === 'list') {
    const summary = await contentMessage(tab.id, { type: 'listSummary' });
    if (summary && summary.ok === true) {
      const counts = summary.counts || {};
      const today = Number(summary.today != null ? summary.today : counts.today) || 0;
      const pending = Number(summary.trialPending != null ? summary.trialPending : counts.trial_pending) || 0;
      text.textContent = '本页 ' + (summary.total || 0) + ' 个模型'
        + (today ? ' · 今日下载 ' + today : '') + (pending ? ' · 待测 ' + pending : '')
        + ' · 未下载 ' + (counts.not_downloaded || 0)
        + ' · 已下载 ' + (counts.downloaded || 0) + (counts.update_available ? ' · 有更新 ' + counts.update_available : '')
        + (counts.other_version ? ' · 其他版本 ' + counts.other_version : '');
      strip.hidden = false;
      strip.title = '来自页面里的状态徽章；点页面底部工具条可重查、筛选今日下载/待测或提交所选';
      return;
    }
    text.textContent = '模型列表页 · 页面脚本未响应';
    strip.hidden = false;
    return;
  }
  if (kind === 'model') {
    const local = $('sideLocal');
    text.textContent = '模型页 · ' + (local && local.textContent ? local.textContent : '状态读取中');
    strip.hidden = false;
    return;
  }
  const listRows = (built.rows || []).concat(built.others || []);
  if (listRows.length && MS && typeof MS.categoryOf === 'function') {
    let not = 0, downloaded = 0, update = 0;
    for (const row of listRows) {
      const category = MS.categoryOf(row.dl);
      if (category === 'not') not++;
      else if (category === 'downloaded') downloaded++;
      else if (category === 'update') update++;
    }
    text.textContent = listRows.length + ' 个 C 站标签页 · 未下载 ' + not + ' · 已下载 ' + downloaded
      + (update ? ' · 有更新 ' + update : '');
    strip.hidden = false;
    strip.title = '来自已打开标签页与状态缓存；点「批量」查看明细';
    return;
  }
  strip.hidden = true;
}

async function refreshListPageBox() {
  const box = $('listPageBox'), total = $('listPageTotal'), countsEl = $('listPageCounts');
  const btn = $('listSendNotDownloaded');
  if (!box || !total || !countsEl || !btn) return;
  if (listPageTabId == null) return;
  const summary = await contentMessage(listPageTabId, { type: 'listSummary' }, 1500);
  if (!summary || summary.ok !== true) {
    total.textContent = '页面脚本未响应';
    countsEl.textContent = '刷新页面或重载扩展后再试';
    btn.disabled = true;
    return;
  }
  const counts = summary.counts || {};
  const today = Number(summary.today != null ? summary.today : counts.today) || 0;
  const pending = Number(summary.trialPending != null ? summary.trialPending : counts.trial_pending) || 0;
  total.textContent = (summary.total || 0) + ' 个模型' + (summary.selected ? ' · 已选 ' + summary.selected : '');
  countsEl.textContent = '今日下载 ' + today + ' · 待测 ' + pending
    + ' · 未下载 ' + (counts.not_downloaded || 0)
    + ' · 已下载 ' + (counts.downloaded || 0)
    + (counts.update_available ? ' · 有更新 ' + counts.update_available : '')
    + (counts.other_version ? ' · 其他版本 ' + counts.other_version : '')
    + (counts.unknown ? ' · 未知 ' + counts.unknown : '');
  btn.textContent = '发送未下载 (' + (counts.not_downloaded || 0) + ')';
  btn.disabled = !(counts.not_downloaded > 0);
  btn.dataset.urls = JSON.stringify(summary.notDownloaded || []);
}

function showListPageCard(tab) {
  const box = $('listPageBox');
  if (!box) return;
  listPageTabId = tab && Number.isFinite(Number(tab.id)) ? Number(tab.id) : null;
  if ($('modelName')) $('modelName').textContent = '模型列表页';
  if ($('modelUrl')) $('modelUrl').textContent = String(tab && tab.url || '');
  for (const id of ['sendCurrent', 'btnArchive', 'depPanel']) {
    const el = $(id);
    if (el) el.hidden = true;
  }
  box.hidden = false;
  setMode('current', { persist: false });
  void refreshListPageBox();
}

async function checkPageHealth() {
  const box = $('pageHealth'), text = $('pageHealthText');
  const btnPage = $('pageHealthReloadPage'), btnExt = $('pageHealthReloadExt');
  if (!box || !text) return;
  let tab = null;
  try { [tab] = await ext.tabs.query({ active: true, currentWindow: true }); } catch (_) {}
  if (!tab || !CFT_PAGE_URL_RE.test(String(tab.url || ''))) { box.hidden = true; return; }
  let kind = 'other';
  try { kind = pageKindOfPath(new URL(tab.url).pathname); } catch (_) {}
  if (!kind || kind === 'other') { box.hidden = true; return; }

  const health = await pageHealthPing(tab.id);
  let message = '';
  let lastError = '';
  if (!health) {
    message = '此页面的扩展脚本没有响应（可能刚重载过扩展）。刷新页面即可恢复。';
  } else {
    const ready = health.ready || {};
    const missing = requiredPageModules(health.kind || kind).filter((k) => ready[k] !== true);
    if (missing.length) {
      message = '此页面脚本未完全生效：缺少' + missing.map((k) => PAGE_MODULE_LABELS[k] || k).join('、')
        + '。刷新页面或重载扩展后恢复。';
    }
    if (Array.isArray(health.errors) && health.errors.length) {
      lastError = String((health.errors[0] && health.errors[0].message) || '');
    }
    const site = health.site;
    if (!message && site && (site.status === 'drift' || site.status === 'no-badges')) {
      message = site.hint || '站点卡片结构可能已改版：已识别到模型链接，但卡片徽章没有正常显示。';
      if (!lastError) lastError = '站点适配自检：' + site.status;
    }
  }
  if (!message) {
    box.hidden = true;
    box.title = lastError;
    return;
  }
  text.textContent = message;
  box.title = lastError;
  box.classList.add('warn');
  box.hidden = false;
  if (btnPage) btnPage.hidden = false;
  if (btnExt) btnExt.hidden = false;
}

function pathnameOfUrl(url) {
  try { return new URL(String(url || '')).pathname || ''; } catch (_) { return ''; }
}

function fmtDiagTime(ms) {
  const n = Number(ms) || 0;
  if (!n) return '-';
  try { return new Date(n).toLocaleString('zh-CN', { hour12: false }); } catch (_) { return String(n); }
}

async function buildDiagnostics() {
  let tab = null;
  try { [tab] = await ext.tabs.query({ active: true, currentWindow: true }); } catch (_) {}
  const onCft = !!(tab && CFT_PAGE_URL_RE.test(String(tab.url || '')));
  const health = onCft ? await pageHealthPing(tab.id) : null;
  let diag = null;
  try {
    diag = await ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'extDiagnostics' });
  } catch (_) { diag = null; }
  const lines = ['CFT 扩展诊断'];
  let manifestVersion = '';
  try { manifestVersion = (ext.runtime.getManifest() || {}).version || ''; } catch (_) {}
  lines.push('扩展版本: ' + ((diag && diag.version) || manifestVersion || '?'));
  if (!tab) lines.push('当前页面: 无活动标签页');
  else if (!onCft) lines.push('当前页面: 非 C 站页面（' + pageKindOfUrl(tab.url || '') + '）');
  else {
    lines.push('当前页面: ' + pageKindOfUrl(tab.url || '') + '（' + pathnameOfUrl(tab.url || '') + '）');
    if (!health) lines.push('页面脚本: 未响应（刷新页面或重载扩展）');
    else {
      lines.push('页面脚本: 已响应 · 脚本版本 ' + (health.version || '?') + ' · 类型 ' + (health.kind || '?'));
      const ready = health.ready || {};
      const readyNames = Object.keys(ready).filter((k) => ready[k] === true);
      lines.push('已就绪模块: ' + (readyNames.join(', ') || '无'));
      const site = health.site || null;
      if (site) {
        lines.push('站点适配自检: ' + (site.status || 'unknown')
          + ' · 链接 ' + (site.anchors || 0) + ' · 卡片 ' + (site.cards || 0)
          + ' · 徽章 ' + (site.badges || 0) + ' · 已选 ' + (site.selected || 0));
      } else {
        lines.push('站点适配自检: 未运行（非列表页或列表脚本未就绪）');
      }
      if (Array.isArray(health.errors) && health.errors.length) {
        const e0 = health.errors[0] || {};
        lines.push('页面脚本错误: ' + health.errors.length + ' 条 · ' + String(e0.message || '').slice(0, 80));
      }
    }
  }
  if (diag && diag.ok === true) {
    const c = diag.cache || {};
    lines.push('状态缓存: ' + (c.entries || 0) + ' 条 · 已下载 ' + (c.downloaded || 0)
      + ' · 今日 ' + (c.today || 0) + ' · 待测 ' + (c.pending || 0));
    const d = diag.diag || {};
    if (d.lastRefreshAt) {
      lines.push('最近状态心跳: ' + fmtDiagTime(d.lastRefreshAt) + ' · ' + (d.lastRefreshOk ? '成功' : '失败')
        + ' · 原因 ' + (d.lastRefreshReason || '-') + ' · 查询 ' + (d.lastRefreshQueried || 0)
        + ' · 标签 ' + (d.lastRefreshCount || 0));
    } else {
      lines.push('最近状态心跳: 尚未运行');
    }
  } else {
    lines.push('后台诊断: 无响应');
  }
  return { text: lines.join('\n'), health, diag, tab, onCft };
}

async function refreshDiagnostics() {
  const pre = $('extDiagText'), statusEl = $('extDiagStatus');
  if (!pre && !statusEl) return;
  try {
    const out = await buildDiagnostics();
    diagTextCache = out.text;
    if (pre) pre.textContent = out.text;
    if (statusEl) statusEl.textContent = '';
  } catch (e) {
    diagTextCache = 'CFT 扩展诊断\n生成诊断信息失败：' + (e && e.message ? e.message : e);
    if (pre) pre.textContent = diagTextCache;
  }
}

$('extDiagCopy')?.addEventListener('click', async () => {
  const statusEl = $('extDiagStatus');
  if (!diagTextCache) await refreshDiagnostics();
  const text = diagTextCache || '';
  if (!text) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(text);
    else {
      const ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
    }
    if (statusEl) statusEl.textContent = '已复制诊断信息（不含 Cookie / API Key / 页面正文）';
  } catch (_) {
    if (statusEl) statusEl.textContent = '复制失败，请打开诊断详情手动复制';
  }
});
$('extDiagPanel')?.addEventListener('toggle', () => {
  if ($('extDiagPanel') && $('extDiagPanel').open) void refreshDiagnostics();
});

$('pageHealthReloadPage')?.addEventListener('click', async () => {
  try {
    const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
    if (tab && Number.isFinite(Number(tab.id))) await ext.tabs.reload(tab.id);
  } catch (_) {}
  window.close();
});
$('pageHealthReloadExt')?.addEventListener('click', () => {
  try { ext.runtime.reload(); } catch (_) {}
  window.close();
});

$('listSendNotDownloaded')?.addEventListener('click', async () => {
  const btn = $('listSendNotDownloaded'), hint = $('sendHint');
  if (!btn) return;
  let urls = [];
  try { urls = JSON.parse(btn.dataset.urls || '[]'); } catch (_) {}
  if (!urls.length) return;
  btn.disabled = true;
  btn.textContent = '提交中…';
  try {
    const r = await ext.runtime.sendMessage({ type: 'cft-batch-start', urls });
    if (hint) {
      hint.hidden = false;
      hint.textContent = r && r.ok === true
        ? '已提交 ' + urls.length + ' 个未下载模型到 CFT；下载进度去「任务」看。'
        : '提交失败：' + ((r && r.msg) || '扩展未响应');
    }
  } catch (_) {
    if (hint) { hint.hidden = false; hint.textContent = '提交失败：扩展上下文已失效，请刷新页面'; }
  }
  void refreshListPageBox();
});
$('listRefreshSummary')?.addEventListener('click', () => { void refreshListPageBox(); });

document.addEventListener('DOMContentLoaded',async()=>{
  // 刚在浏览器里重新加载过扩展（默认浏览器被重置那种）时，打开小窗/侧栏是最自然的回血时机。
  // 不等它：桌面端在线时几十毫秒就回来，卡住也不能拖慢界面首屏。
  try {
    const p = ext.runtime.sendMessage({ __cft: true, to: 'bg', type: 'syncExtState', payload: { force: true } });
    if (p && typeof p.catch === 'function') p.catch(() => {});
  } catch (_) {}
  try {
    await loadTasks();   // 先恢复"发送到 CFT 之后"的跟踪，再读标签页：重开小窗也不能空屏
    const [tab]=await ext.tabs.query({active:true,currentWindow:true});
    currentTitle = String((tab && tab.title) || '');
    currentPage = PD.classify ? PD.classify(tab && tab.url) : null;
    active = CftTabs.modelLink(tab && tab.url);   // 依赖面板缺库时仍要能识别模型页
    if (active) {
      $('modelName').textContent = CftTabs.cleanTitle(tab.title);
      $('modelUrl').textContent = active.url;
    } else if (isListPath(pathnameOfUrl(tab.url))) {
      showListPageCard(tab);
    } else if (currentPage && (currentPage.kind === 'model' || currentPage.kind === 'image')) {
      $('modelName').textContent = currentPage.kind === 'image'
        ? ('Civitai 图片 #' + currentPage.imageId) : (PD.cleanTitle(tab.title) || ('Civitai 模型 #' + currentPage.modelId));
      $('modelUrl').textContent = currentPage.url;
      setMode('current');
    } else {
      $('modelName').textContent = '当前页面不是 C 站模型页';
      $('modelUrl').textContent = '可以切换到“批量标签页”，发送其它已打开的模型页。';
      setMode(rememberedViewMode(), { persist: false });
    }
    renderDepPanel();
    if(active)loadArchiveStatus();
    await loadFilters();
    await status();await refresh();await health();
    void checkPageHealth();
    void refreshStatusStrip();
    await refreshMediaCleanup();
    await loadMediaCleanupPolicy();
    await refreshCollectStatus();
    const finalizeAuto = $('finalizeAuto');
    if (finalizeAuto) finalizeAuto.onchange = onFinalizeToggle;
    await loadFinalizePrefs();
    const interceptBox = $('interceptDownloads');
    if (interceptBox) interceptBox.onchange = onInterceptToggle;
    await loadInterceptPref();
  }
  catch(e){console.error('CFT 扩展初始化失败', e);$('feedback').textContent='扩展初始化失败，请重新加载';}
  startPolling();
  pollArchBatch(); // 重开小窗时恢复正在进行的批量归档状态显示
  if ((taskState.items || []).length) pollTasks();
});
// 小窗被切走/关闭就停止轮询：批量任务在 bg+offscreen 里跑，不靠 popup 定时器
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopPolling();
  else {
    startPolling(); status(); void checkPageHealth(); void refreshStatusStrip(); void loadFinalizePrefs(); void loadInterceptPref();
    if (!online) health();
    pollArchBatch();
    if ((taskState.items || []).length) { pollTasks(); startTaskPolling(); }
    if (Date.now() - dlMeta.at > 120000) refreshStatuses({});
  }
});
window.addEventListener('pagehide', stopPolling);
