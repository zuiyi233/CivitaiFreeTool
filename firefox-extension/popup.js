const ext = typeof browser !== 'undefined' ? browser : chrome;
const $ = id => document.getElementById(id);
const SIDE = globalThis.__CFT_SIDE_PANEL__ === true;
if (SIDE) document.body.classList.add('side-panel');
// tabs-common.js 以 <script> 先于本文件加载，全局为 CftTabs；文件缺失时兜底成空对象，别让整窗白屏
const CT = globalThis.CftTabs || {};
// 依赖顺序 tabs-common → lib/tabrows.js → lib/enrich.js（与 chrome 版同一份文件、同一份契约，
// 见 lib/enrich.test.cjs 顶部）。这两个模块是纯逻辑/纯取数，缺任一个都只该让"筛选"或"补全"降级，
// 不该让列表消失。
const ROWS = globalThis.CftRows || {};
const ENRICH = (globalThis.CFT && globalThis.CFT.enrich) || {};
const MS = (globalThis.CFT && globalThis.CFT.modelStatus) || null;
const PD = globalThis.CftPageDeps || {};
const BRIDGE = 'http://127.0.0.1:47531';
const TASK_KEY = 'cftExtTasks';   // 「下载任务」的跟踪快照：必须过 storage，小窗关掉再开还在
const FILTER_KEY = 'cftExtFiltersV1';   // 只持久化筛选/排序，不持久化搜索词
const FILTER_IDS = ['fType', 'fBase', 'fState', 'fSub', 'fDl', 'sort'];
const HISTORY_KEY = 'cftPageHistoryV1';   // 页面级历史：只看过哪些模型页，与下载历史无关
let tabs = [], rows = [], selected = new Set(), seenKeys = new Set(), firstRows = true, active = null, job = null, online = false, busy = false, refreshSerial = 0;
let currentPage = null, currentTitle = '';
let depState = { loading: false, checked: false, sending: false, sent: false,
  refs: [], items: [], warnings: [], status: '', selected: new Set(), libraryReady: true };
let depBatchState = { active: false, loading: false, sending: false, sent: false,
  data: null, refs: [], items: [], warnings: [], status: '', selected: new Set() };
let built = { rows: [], others: [], summary: null }, enrichSummary = null, enriching = false;
let taskState = { at: 0, items: [] };
let viewMode = 'current';
let savedFilters = null;
let pageHistory = [], historyLoading = false, checkingUpdates = false;
// 下载状态（Firefox 无 content script：只在弹层显示，不再给标签页设徽章）
let dlMeta = { loaded: false, at: 0, offline: false, error: '', library: null, updates: null };
let dlRefreshing = false, dlQueued = null, dlRetry = 0, lastTaskTerminalSig = '';
// 连接探测结论：缓存没到期时不会再问桥，但桥已经连不上就得把「这是上次缓存」说出来
let statusHealthOffline = false;
// cftState.reason: connecting | ok | offline | not-cft | too-old —— 三种「不在线」要给用户不同动作
let cftState = {ok:false, reason:'connecting', version:''};
let bridgeFeatures = null;
const blockedSet = j => new Set([...(j?.completedKeys || []),...(j?.items || []).filter(r => ['sent','sending','waiting','uncertain'].includes(r.status)).map(r => r.key)]);
const blocked = () => blockedSet(job);
const STATUS_TEXT = {waiting:'等待提交',sending:'正在提交',sent:'已提交',failed:'未提交',uncertain:'待核对'};
// 桌面桥缺 Key 应答：webui.requires_civitai_key → {ok:false, requires_api_key:true, msg:'请先在设置 → 目录与账号填写并保存 Civitai API Key'}。
// bg 的 post() 目前只透传 msg（requires_api_key 字段被丢掉），所以文案匹配是当前主路径，字段判定是前向兼容。
const needsApiKey = r => !!(r && (r.requiresApiKey === true || r.requires_api_key === true || (typeof r.msg === 'string' && /api\s*key/i.test(r.msg) && /(请先|填写|设置|保存)/.test(r.msg))));
const jobNeedsKey = () => !!job && (job.items || []).some(needsApiKey);
// Firefox 版没有归档通道（不注入网页、没有 offscreen 页面），提示里不能像 Chrome 版那样
// 说「离线也能归档」——那句在这儿是假的。
const OFFLINE_HINT = '未连接 CFT：请打开桌面版 CivitaiFreeTool，打开后这里会自动重连（也可以点上方「刷新」）。扩展只做"把链接交给软件"，没连接时发不出去，也不会假装已发送。';
const KEY_HINT = '已连接 CFT，但软件里还没保存 Civitai API Key：请在 CFT「设置 → 目录与账号」填写并保存后再发送。';
const KEY_ROW = '需要 API Key · 请在 CFT「设置 → 目录与账号」填写并保存 Civitai API Key';

// ---- storage 助手：storage 缺失/写失败都不能让界面崩（发送本身不依赖它） ----
// 走 ext（Firefox 里是 browser.*，一定返 Promise）；lib/enrich.js 自己那层缓存走 chrome.* 命名空间，
// 读不到时它会退回"无缓存"继续跑，界面在下面用 persisted===false 如实说明。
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

function updateButtons() {
  const lock = busy || !!job?.running;
  const cur = $('sendCurrent'), batch = $('sendBatch');
  cur.disabled = lock || !online || !active || blocked().has(active.key);
  const count = rows.filter(r => selected.has(r.key) && !blocked().has(r.key)).length;
  batch.disabled = lock || !online || !count;
  batch.textContent = `发送选中 ${count} 项到 CFT`;
  $('selectionCount').textContent = `已选 ${count} / ${rows.length}`;
  const updatePicked = MS ? rows.filter(r => selected.has(r.key) && r.dl && r.dl.update
    && r.dl.update.has_update && r.dl.update.latest_url) : [];
  const updateBar = $('updateBar'), updateBtn = $('btnSendUpdates');
  if (updateBar) updateBar.hidden = !updatePicked.length;
  if (updateBtn) {
    updateBtn.disabled = lock || !online || !updatePicked.length;
    updateBtn.textContent = `⬆ 下载选中项的新版（${updatePicked.length}）`;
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
function currentDlFilter() { return $('fDl') ? $('fDl').value : ''; }
function visibleRows() {
  const f = currentFilters();
  let list = typeof ROWS.applyFilters === 'function' ? ROWS.applyFilters(allRows(), f) : allRows().filter(r => !f.q || (r.title + ' ' + r.url).toLowerCase().includes(f.q.toLowerCase()));
  // 「是否可提交」不在 CftRows 的词表里（它是 tabrows+enrich 两段的结论），在这里补；缺省按可提交对待，
  // 否则联网还没回来时会整列表被"仅可提交"筛空 —— 那正是"看起来没数据"的旧毛病。
  const sub = $('fSub') ? $('fSub').value : '';
  if (sub === 'yes') list = list.filter(r => r.submittable !== false);
  else if (sub === 'no') list = list.filter(r => r.submittable === false);
  const dl = currentDlFilter();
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
// lib 的缓存层自己走 chrome.storage.local。Firefox 的 chrome.* 命名空间在不返回 Promise 的构建里
// 会让这层静默失效（读不到、写不进），表现就是"每次开小窗都重新联网"。这里不猜浏览器行为，直接问 lib：
// 这一轮明明取到了新数据、缓存里却一条都没有 —— 那缓存就是没生效，得说出来，否则用户只能感到莫名的慢。
let cacheNote = '';
async function checkCacheLive(result) {
  cacheNote = '';
  if (typeof ENRICH.readCache !== 'function' || !result || !result.summary) return;
  if (!(Number(result.summary.ready) || 0)) return;   // 一条新数据都没取到，判不出缓存有没有生效
  try {
    const cache = await ENRICH.readCache();
    if (cache && (Number(cache.count) || 0) === 0) cacheNote = '扩展缓存本轮没生效（每次打开小窗都要重新联网补全）';
  } catch (_) { /* 问不到就不说：这条只是补充说明，不该影响列表 */ }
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
  // 补全结果写不进扩展存储时（storage 不可用/配额满），缓存等于没有：每次开小窗都要重新联网。
  // 这条必须说出来，否则用户看到的是"明明有缓存却每次都慢"，而我们解释不了。
  if (enrichSummary && enrichSummary.persisted === false && en.textContent) {
    en.textContent += ' · 扩展缓存没能写进本机存储（每次打开都要重新联网补全）';
  } else if (cacheNote && en.textContent) en.textContent += ' · ' + cacheNote;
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
// 轮询路径用：数据真变了才重建列表，否则只刷新按钮态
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
// 侧栏当前页：本地版本 / 有更新 / 未下载 + 最近检查时间；未知不得说成未下载。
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
  // Firefox 版没有归档，所以"版本过旧/未打开"的建议里不许提归档降级（那句在这儿做不到）
  const advice = st.reason === 'ok' ? '发送可用；下载状态查询走软件本机接口'
    : st.reason === 'too-old' ? '请升级 CivitaiFreeTool：发送仍可用，但"发送到 CFT 之后"的状态查询需要新版本'
    : st.reason === 'not-cft' ? '本机 47531 端口被别的程序占用，或未启动 CFT：请关闭冲突程序并打开桌面版 CFT'
    : st.reason === 'connecting' ? '正在探测本机 CFT' : '请打开桌面版 CivitaiFreeTool；没打开时发送按钮保持禁用';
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
// ================= 同模型其他版本（展开 = 补成可勾选行；与 Chrome 版同一份逻辑） =================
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
// ---- 本机下载状态：Firefox 弹层直接问本机桥（无 content script / 无后台状态服务） ----
const DL_CACHE_KEY = MS ? MS.CACHE_KEY : 'cftModelStatusV1';
async function readDlCache() { return MS.sanitizeCache(await storeGet(DL_CACHE_KEY)); }
async function writeDlCache(cache) { return storeSet(DL_CACHE_KEY, cache); }
async function fetchStatus(items) {
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 7000);
  try {
    const r = await fetch(BRIDGE + '/api/model/status', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        items: items.map(i => ({
          model_id: i.modelId, version_id: i.versionId, url: i.url,
          ...(Array.isArray(i.hashes) && i.hashes.length ? { hashes: i.hashes } : {}),
        })),
        include_updates: true,
      }),
      signal: ctrl.signal,
    });
    const data = await r.json().catch(() => null);
    if (r.ok && data && data.ok) return MS.normalizeResponse(data, { items });
    if (r.status === 404) {
      return MS.offlineResponse(items, {
        offline: false,
        error: '桌面端版本过旧，不支持下载状态查询（需 CFT 2.7.0 及以上）',
        reason: '桌面端版本过旧，不支持下载状态查询（需 CFT 2.7.0 及以上）',
      });
    }
    return MS.offlineResponse(items, { error: (data && (data.msg || data.error)) || ('HTTP ' + r.status) });
  } catch (_) {
    return MS.offlineResponse(items, { error: '未连接 CFT' });
  } finally { clearTimeout(timer); }
}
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
    const cache = await readDlCache();
    const now = Date.now();
    const force = o.force === true;
    const need = !o.cacheOnly && (force || items.some(it => MS.isStale(MS.getEntry(cache, it.modelId, it.versionId), now)));
    let result = need ? await fetchStatus(items) : statusFromCache(items, cache, now);
    if (need) {
      const merged = MS.mergeCache(cache, result, { items, now });
      await writeDlCache(merged.cache);
      if (result.ok === false) {
        const items2 = items.map(req => merged.cache.entries[MS.keyOf(req.modelId, req.versionId) || req.key]
          || MS.getEntry(merged.cache, req.modelId, req.versionId) || result.byKey[req.key]).filter(Boolean);
        const byKey2 = {};
        for (const e of items2) byKey2[e.key] = e;
        result = Object.assign({}, result, { items: items2, byKey: byKey2 });
      }
    }
    if (typeof MS.applyToRows === 'function') MS.applyToRows(allRows(), result);
    dlMeta = {
      loaded: true, at: result.cacheAt || Date.now(), offline: !!result.offline,
      error: result.error || (result.offline ? 'CFT 未连接，显示上次缓存' : ''),
      library: result.library || null, updates: result.updates || null,
    };
    const scanPending = !o.cacheOnly && result.library
      && (result.library.scanning === true || result.library.ready === false);
    if (!scanPending) dlRetry = 0;
    else if (dlRetry < 3) { dlRetry++; setTimeout(() => refreshStatuses({}), 2500); }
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
  }
}
// ---- 一键检查更新：直接问本机桥的既有 mm_check_updates ----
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
    const r = await rpc('mm_check_updates', [false, paths]);
    if (!r.ok) { $('feedback').textContent = needsApiKey({ msg: r.error }) ? KEY_HINT : (r.error || '检查更新启动失败'); return; }
    const started = r.result || {};
    if (started.started !== true) { $('feedback').textContent = started.msg || '没有可检查的模型'; return; }
    for (let i = 0; i < 150; i++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      const st = await rpc('get_mm_update_state', []);
      if (!st.ok) { $('feedback').textContent = '查询检查进度失败：' + (st.error || 'CFT 未应答'); return; }
      const s = st.result || {};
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
// ---- 页面级历史：与下载历史无关，只存本机扩展存储 ----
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
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 6000);
  try {
    const r = await fetch(BRIDGE + '/api/reveal', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }), signal: ctrl.signal,
    });
    const d = await r.json().catch(() => ({}));
    if (r.status === 404) return { ok: false, msg: '桌面端版本过旧，不支持打开目录（需 CFT 2.7.0 及以上）' };
    if (r.status === 503) return { ok: false, msg: (d && d.msg) || '桌面端打开目录服务未就绪，请升级 CFT' };
    return { ok: !!(r.ok && d.ok), msg: (d && d.msg) || '', path: (d && d.path) || '' };
  } catch (_) { return { ok: false, msg: 'CFT 未连接，无法打开目录' }; }
  finally { clearTimeout(timer); }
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
    refreshStatuses({ cacheOnly: true });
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
    if (!result) { render(); return; }
    if (typeof ENRICH.applyToRows === 'function') { ENRICH.applyToRows(built.rows, result); ENRICH.applyToRows(built.others || [], result); }
    enrichSummary = result.summary || null;
    await checkCacheLive(result);
    if(serial!==refreshSerial)return;
    syncFilterOptions(); render();
    refreshStatuses({});
  }catch(_){$('feedback').textContent='读取标签页失败，请重新加载扩展';enriching=false;}
}
const LIBRARY_RENDER_LIMIT = 100;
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
let libState = { loaded: false, loading: false, rows: [], error: '', query: '', type: '', sort: 'recent', limit: LIBRARY_RENDER_LIMIT, detail: null, virtual: null, rowHeight: LIBRARY_ROW_HEIGHT };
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
  const query = libState.query.trim().toLowerCase();
  const rows = libState.rows.filter(row => libraryMatches(row, query, libState.type));
  if (libState.sort === 'name') rows.sort((a, b) => libraryTitleOf(a).localeCompare(libraryTitleOf(b), 'zh-CN'));
  else if (libState.sort === 'size') rows.sort((a, b) => (Number(b.size) || 0) - (Number(a.size) || 0));
  else rows.sort((a, b) => (Number(b.mtime) || 0) - (Number(a.mtime) || 0));
  return rows;
}
function syncLibraryTypes() {
  const select = $('libraryType');
  if (!select) return;
  const previous = libState.type;
  const types = Array.from(new Set(libState.rows.map(libraryTypeOf).filter(Boolean))).sort((a, b) => a.localeCompare(b));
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
  const candidates = libraryFiltered();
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
    const visible = libraryFiltered();
    const shown = visible.slice(0, libState.limit);
    if (libState.limit < visible.length && list.scrollTop + list.clientHeight >= list.scrollHeight - 80) {
      const top = list.scrollTop;
      libState.limit += LIBRARY_RENDER_LIMIT;
      renderLibrary();
      list.scrollTop = top;
      return;
    }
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
  if (count) { count.textContent = String(libState.rows.length); count.hidden = !libState.rows.length; }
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
    if (summary) summary.textContent = 'CFT 的模型索引为空；先运行扫描或点「刷新」。';
    list.replaceChildren();
    if (empty) empty.hidden = false;
    const more = $('libraryMore'); if (more) more.hidden = true;
    return;
  }
  const visible = libraryFiltered();
  const shown = visible.slice(0, libState.limit);
  const sortName = { recent: '最近更新', name: '名称', size: '文件大小' }[libState.sort] || '最近更新';
  if (summary) {
    summary.textContent = `索引 ${libState.rows.length} 个模型 · 匹配 ${visible.length} 个` +
      (visible.length > shown.length ? ` · 显示前 ${shown.length}` : '') + ` · 按${sortName}排序`;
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
    more.hidden = visible.length <= shown.length;
    more.textContent = visible.length > shown.length ? `加载更多（还有 ${visible.length - shown.length} 个）` : '加载更多';
  }
  measureLibraryRows(list);
  loadLibraryCovers(rendered);
  if (libState.detail) {
    const still = visible.some(row => row.path === libState.detail.path);
    if (!still) closeLibraryDetail();
  }
}
async function loadLibrary(force) {
  if (libState.loading) return;
  if (force) {
    advisorSerial++;
    const advisorResults = $('libraryAdvisorResults');
    if (advisorResults) advisorResults.replaceChildren();
    const advisorStatus = $('libraryAdvisorStatus');
    if (advisorStatus) advisorStatus.textContent = '资源库已刷新；重新描述用途即可选型。';
  }
  if (libState.loaded && !force) { syncLibraryTypes(); syncLibraryControls(); renderLibrary(); return; }
  libState.loading = true;
  libState.error = '';
  renderLibrary();
  try {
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
    libState.limit = LIBRARY_RENDER_LIMIT;
    libState.loaded = true;
    resetLibraryScroll();
    syncLibraryTypes();
    syncLibraryControls();
  } catch (error) {
    libState.error = '资源库读取失败：' + String((error && error.message) || error);
  } finally {
    libState.loading = false;
    renderLibrary();
  }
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
  panel.hidden = false;
  text.textContent = '正在请求 CFT 的 AI 模型摘要…';
  if (status) status.textContent = '来源：本机 CFT 的 cft_describe_model 工具 · 只读 · 不上传模型文件';
  if (button) button.disabled = true;
  try {
    const response = await automationTool('cft_describe_model', { path, limit_images: 2, include_prompts: true });
    if (!response.ok) { text.textContent = response.error; return; }
    const blocks = Array.isArray(response.data.content)
      ? response.data.content.filter(block => block && block.type === 'text' && block.text).map(block => String(block.text))
      : [];
    text.textContent = libraryAiTextOf(response.data.data, blocks);
    if (status) status.textContent = '来源：本机 CFT 的 cft_describe_model 工具 · 只读 · 不上传模型文件';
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
function setMode(next) {
  viewMode = ['current', 'batch', 'tasks', 'library'].includes(next) ? next : 'current';
  if ($('currentPanel')) $('currentPanel').hidden = viewMode !== 'current';
  if ($('batchPanel')) $('batchPanel').hidden = viewMode !== 'batch';
  if ($('taskPanel')) $('taskPanel').hidden = !taskPanelVisible();
  if ($('libraryPanel')) $('libraryPanel').hidden = viewMode !== 'library';
  if (viewMode === 'tasks') {
    const empty = $('taskEmpty'), clear = $('clearTasks'), list = taskState.items || [];
    if (empty) empty.hidden = list.length > 0;
    if (clear) clear.hidden = !list.length;
    loadTaskQueueStats();
  }
  if (viewMode === 'library') loadLibrary();
  for (const [id, on] of [['modeBatch', viewMode === 'batch'], ['modeCurrent', viewMode === 'current'], ['modeTasks', viewMode === 'tasks'], ['modeLibrary', viewMode === 'library']]) {
    const el = $(id); if (!el) continue;
    el.classList.toggle('active', on); el.setAttribute('aria-pressed', String(on));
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
    $('feedback').textContent = keyless ? `${keyless} 项没提交是因为软件缺 API Key（不是提交失败）：请在 CFT「设置 → 目录与账号」填写并保存 Civitai API Key，再点「刷新」重新发送。` : '“已提交”仅表示 CFT 接收链接，下面的“发送到 CFT 之后”才是软件里的解析/下载状态。';
  }
}
function renderJob(next) {
  const sig = panelSignature(next), panelChanged = sig !== seenPanelSig;
  job = next; seenPanelSig = sig;
  if (panelChanged) renderResultsPanel();
  renderListIfChanged();
}
async function status() {try {const r=await ext.runtime.sendMessage({type:'cft-batch-status'});if(r.ok)renderJob(r.job);}catch(_) {}}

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
  if (!withVer.length) return byMid;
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
      task_id: (run && run.id) || '', text };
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
      open.title = '在文件管理器中打开 CFT 登记的落点（桌面端只接受已登记路径）';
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
        it.cft = { phase: 'library', terminal: true, text: '已在本机模型库里：' + path };
        continue;
      }
    }
    // 已经终态就别再被"这轮没查到"覆盖回等待态（CFT 完成任务后会把它移出活动列表）
    if (it.cft && it.cft.terminal && next.phase === 'waiting') continue;
    it.cft = next;
  }
  renderTasks();
  persistTasks();
  // 有任务刚落地（完成/失败/已在库里）→ 拉一次状态，让列表徽章跟着变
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

// 轮询调度集中在下面这组函数：小窗不可见（被切走/正在关闭）时全停，回来再续，别在后台空转。
// Firefox 版没有 offscreen 归档，所以这里只有 status/health/task 三个定时器；
// 提交本身仍由 background.js 跑，不靠 popup 存活。
let statusTimer = null, healthTimer = null, taskTimer = null, polling = false;
const HEALTH_RECHECK_MS = 5000; // 只在「未连接」时低频复探：用户打开 CFT 后指示会自动变绿，不用重开小窗
const TASK_POLL_MS = 2500;
function startTaskPolling() { if (!taskTimer && !document.hidden && tasksNeedPolling()) taskTimer = setInterval(pollTasks, TASK_POLL_MS); }
function stopTaskPolling() { if (taskTimer) { clearInterval(taskTimer); taskTimer = null; } }
function startPolling() {
  if (polling || document.hidden) return;
  polling = true;
  statusTimer = setInterval(status, 750);
  healthTimer = setInterval(() => { if (!online) health(); }, HEALTH_RECHECK_MS);
  if ((taskState.items || []).length) startTaskPolling();
}
function stopPolling() {
  polling = false;
  if (statusTimer) { clearInterval(statusTimer); statusTimer = null; }
  if (healthTimer) { clearInterval(healthTimer); healthTimer = null; }
  stopTaskPolling();
}

$('clearResults').onclick=async()=>{if(!confirm('清除扩展提交记录后，这些页面可再次发送。请先核对 CFT，避免重复任务；不会删除 CFT 中的下载记录。'))return;try{const r=await ext.runtime.sendMessage({type:'cft-batch-clear'});if(r.ok){renderJob(null);$('feedback').textContent='扩展提交记录已清除；CFT 中的任务未改动';}else $('feedback').textContent=r.msg;}catch(_){$('feedback').textContent='清除失败，请重试';}};
$('modeCurrent').onclick=()=>setMode('current');$('modeBatch').onclick=()=>setMode('batch');$('modeTasks')?.addEventListener('click',()=>setMode('tasks'));
$('modeLibrary')?.addEventListener('click',()=>setMode('library'));
$('libraryRefresh')?.addEventListener('click',()=>loadLibrary(true));
$('librarySearch')?.addEventListener('input',()=>{libState.query=$('librarySearch').value||'';libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();renderLibrary();});
$('libraryType')?.addEventListener('change',()=>{libState.type=$('libraryType').value||'';libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();saveLibraryFilters();renderLibrary();});
$('librarySort')?.addEventListener('change',()=>{libState.sort=$('librarySort').value||'recent';libState.limit=LIBRARY_RENDER_LIMIT;resetLibraryScroll();saveLibraryFilters();renderLibrary();});
$('libraryMore')?.addEventListener('click',()=>{libState.limit+=LIBRARY_RENDER_LIMIT;renderLibrary();});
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
const checkBtn = $('btnCheckUpdates');
if (checkBtn) checkBtn.onclick = checkUpdates;
const clearHistBtn = $('clearPageHistory');
if (clearHistBtn) clearHistBtn.onclick = clearPageHistory;
try {
  if (ext.storage && ext.storage.onChanged) {
    ext.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local' || !changes) return;
      if (changes[HISTORY_KEY] || (MS && changes[MS.CACHE_KEY])) refreshPageHistory();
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
document.addEventListener('DOMContentLoaded',async()=>{
  try {
    await loadTasks();   // 先恢复"发送到 CFT 之后"的跟踪，再读标签页：重开小窗也不能空屏
    const [tab]=await ext.tabs.query({active:true,currentWindow:true});
    currentTitle = String((tab && tab.title) || '');
    currentPage = PD.classify ? PD.classify(tab && tab.url) : null;
    active = CftTabs.modelLink(tab && tab.url);   // 依赖面板缺库时仍要能识别模型页
    if (active) {
      $('modelName').textContent = CftTabs.cleanTitle(tab.title);
      $('modelUrl').textContent = active.url;
    } else if (currentPage && (currentPage.kind === 'model' || currentPage.kind === 'image')) {
      $('modelName').textContent = currentPage.kind === 'image'
        ? ('Civitai 图片 #' + currentPage.imageId) : (PD.cleanTitle(tab.title) || ('Civitai 模型 #' + currentPage.modelId));
      $('modelUrl').textContent = currentPage.url;
      setMode('current');
    } else {
      $('modelName').textContent = '当前页面不是 C 站模型页';
      $('modelUrl').textContent = '可以切换到“批量标签页”，发送其它已打开的模型页。';
      setMode('batch');
    }
    renderDepPanel();
    await loadFilters();
    await status();await refresh();await health();
  }
  catch(e){console.error('CFT 扩展初始化失败', e);$('feedback').textContent='扩展初始化失败，请重新加载';}
  startPolling();
  if ((taskState.items || []).length) pollTasks();
});
// 小窗被切走/关闭就停止轮询：提交在 background 里继续跑，不靠 popup 定时器
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopPolling();
  else {
    startPolling(); status();
    if (!online) health();
    if ((taskState.items || []).length) { pollTasks(); startTaskPolling(); }
    if (Date.now() - dlMeta.at > 120000) refreshStatuses({});
  }
});
window.addEventListener('pagehide', stopPolling);
