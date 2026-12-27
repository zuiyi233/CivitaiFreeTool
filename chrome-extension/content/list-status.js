'use strict';
/* CFT content/list-status.js —— C 站列表页 / 图片页 / 帖子页的模型链接状态徽章。
 *
 * 只做一件事：找到页面里的 /models/<id> 链接，在所属卡片右上角贴一枚
 * ✓ 已下载 / ↑ 有更新 / … 下载中 / ◐ 其他版本 / ↓ 未下载。
 * 数据只来自扩展状态缓存与本机桥；unknown 不显示，避免“还没查”被看成结论。
 * 不读网页正文、不点按钮、不改站点数据；样式见 content.css 的 .cft-list-status。
 */
(function () {
  var MS = (typeof globalThis !== 'undefined' && globalThis.CFT && globalThis.CFT.modelStatus) || null;
  var LOG = (typeof globalThis !== 'undefined' && globalThis.CFT && globalThis.CFT.log) || null;
  var CACHE_KEY = MS ? MS.CACHE_KEY : 'cftModelStatusV1';
  var BADGE_CLASS = 'cft-list-status';
  var MAX_QUERY = 200;
  var SCAN_DEBOUNCE_MS = 300;
  var ROUTE_CHECK_MS = 1000;
  var ROUTE_SLOW_MS = 3000;       // 非目标页只做低频路径探测，多个模型详情页同时开着时不空转
  var VIEWPORT_AUDIT_MS = 400;    // 滚动停下后若 IO 没回报，再用几何位置补一次视口闸门
  var VIEW_MARGIN = '320px 0px';
  var VIEW_MARGIN_PX = 320;
  var QUERY_REPEAT_MS = 15000;
  var QUERY_NEW_KEYS_MS = 1200;
  var OFFLINE_RETRY_BASE_MS = 10000;
  var OFFLINE_RETRY_MAX_MS = 60000;
  var SCAN_MIN_GAP_MS = 700;      // 两次扫描的最小间隔：滚动/懒加载再密也不超过约 1.4 次/秒
  var IO_TRUST_FRAMES = 1;        // IO 至少回调过一次后，observed 且不在 nearCards 的卡片直接视为视口外
  var SCAN_SLOW_MS = 120;         // 单次扫描同步段超过这个时长就记一条诊断日志（30s 最多一条）
  var PERF_LOG_GAP_MS = 30000;
  var FILTERS = [
    { key: 'all', label: '全部' },
    { key: 'not_downloaded', label: '未下载' },
    { key: 'downloaded', label: '已下载' },
    { key: 'update_available', label: '有更新' },
    { key: 'other_version', label: '其他版本' },
    { key: 'today', label: '今日下载' },
    { key: 'trial_pending', label: '待测' }
  ];
  var FILTER_BAR_ID = 'cft-selection-bar';
  var FILTER_HIDDEN_CLASS = 'cft-filtered-out';
  var PICK_CLASS = 'cft-pick';
  var BASKET_STORE_PREFIX = 'cft-model-pick-v1:';
  var selectionFilter = 'all';
  var ioSeen = false;      // IntersectionObserver 是否至少回调过一次（信任 nearCards 的前提）
  var lastIoAt = 0;        // 最近一次 IO 回调时间：滚动后 400ms 内 IO 已回报就不再强制读几何
  var auditTimer = 0;      // 视口几何兜底审计
  var selectionBar = null;
  var sendingBatch = false;    // 本页未下载批量提交进行中
  var sendingBasket = false;   // 选择篮提交进行中
  var refreshingStatus = false; // 手动重查进行中
  var barNoteTimer = 0;
  var lastAnchors = [], lastEntries = {};
  var selectedBasket = new Map();
  var basketLoadedFor = '';
  var quickPanel = null, quickAnchor = null, quickState = null;
  var lastScanHealth = { at: 0, anchors: 0, cards: 0, badges: 0, knownNear: 0, status: 'none', kind: '' };

  function uniqueCards(anchors) {
    var cards = new Map();
    for (var i = 0; i < anchors.length; i++) {
      var card = anchors[i] && anchors[i].card;
      if (!card) continue;
      if (!cards.has(card)) cards.set(card, anchors[i].info);
    }
    return cards;
  }

  function infoForCard(card, anchors) {
    var first = null, versioned = null;
    for (var i = 0; i < anchors.length; i++) {
      var a = anchors[i];
      if (!a || !a.info) continue;
      if (a.card !== card && !(card && card.contains && card.contains(a.anchor))) continue;
      if (!first) first = a.info;
      if (String(a.info.key).indexOf('version:') === 0) { versioned = a.info; break; }
    }
    return versioned || first;
  }

  function basketKeyOf(info) {
    if (!info) return '';
    return 'm:' + String(info.modelId || '') + '|v:' + String(info.versionId || '');
  }

  function entryForBasketItem(item, entries) {
    if (!item) return null;
    var map = entries || lastEntries || {};
    return map[item.infoKey] || (item.versionId && map['version:' + item.versionId])
      || (item.modelId && map['model:' + item.modelId]) || null;
  }

  function refreshBasketEntries(entries) {
    if (!selectedBasket || !selectedBasket.size) return;
    selectedBasket.forEach(function (item) {
      var e = entryForBasketItem(item, entries);
      if (!e) return;
      item.state = e.state || item.state || '';
      if (e.local) {
        if (e.local.model_name) item.title = e.local.model_name;
        if (e.local.size) item.size = Number(e.local.size) || 0;
        if (e.local.model_type) item.type = e.local.model_type;
        if (e.local.path) item.path = e.local.path;
      }
    });
  }

  function basketStorage() {
    try { return sessionStorage; } catch (_) { return null; }
  }

  function loadBasket() {
    var p = pathname();
    if (basketLoadedFor === p) return;
    basketLoadedFor = p;
    selectedBasket = new Map();
    var store = basketStorage();
    if (!store) return;
    try {
      var raw = JSON.parse(store.getItem(BASKET_STORE_PREFIX + p) || '[]');
      if (Array.isArray(raw)) {
        for (var i = 0; i < raw.length && selectedBasket.size < 500; i++) {
          var it = raw[i];
          if (!it || !it.key || !it.url) continue;
          selectedBasket.set(String(it.key), {
            key: String(it.key), infoKey: String(it.infoKey || ''), url: String(it.url),
            modelId: String(it.modelId || ''), versionId: String(it.versionId || ''),
            title: String(it.title || '').slice(0, 160), state: String(it.state || ''),
            size: Number(it.size) || 0, type: String(it.type || ''), path: String(it.path || ''),
          });
        }
      }
    } catch (_) { /* 存储坏了就当空篮子 */ }
  }

  function saveBasket() {
    var store = basketStorage();
    if (!store) return;
    try {
      var rows = [];
      selectedBasket.forEach(function (it) { rows.push(it); });
      if (!rows.length) store.removeItem(BASKET_STORE_PREFIX + pathname());
      else store.setItem(BASKET_STORE_PREFIX + pathname(), JSON.stringify(rows.slice(0, 500)));
    } catch (_) { /* 忽略 */ }
  }

  function selectionCounts(anchors, entries) {
    // 每个已知状态单独计数：只有真没查到（无条目 / state=unknown）才算 unknown。
    // 搜索页链接带 modelVersionId → 按版本键查询，本机装的是别的版本时返回 other_version，
    // 这是确定结论，不能再混进 unknown 里被提示成“状态未知”。
    var counts = { all: 0, not_downloaded: 0, downloaded: 0, update_available: 0, other_version: 0,
      downloading: 0, paid_permanent: 0, early_access: 0, today: 0, trial_pending: 0, unknown: 0 };
    var cards = uniqueCards(anchors);
    var now = Date.now();
    cards.forEach(function (info) {
      counts.all++;
      var entry = info ? entries[info.key] : null;
      var state = entry && entry.state;
      if (state && state !== 'unknown' && Object.prototype.hasOwnProperty.call(counts, state)) counts[state]++;
      else counts.unknown++;
      if (entry && MS && MS.trialFlagsOf) {
        var flags = MS.trialFlagsOf(entry, { now: now });
        if (flags.today) counts.today++;
        if (flags.pending) counts.trial_pending++;
      }
    });
    return counts;
  }

  function cardMatchesFilter(entry, filter, now) {
    if (filter === 'all') return true;
    if (!entry || !entry.state) return false;
    if (filter === 'today' || filter === 'trial_pending') {
      if (!MS || !MS.trialFlagsOf) return false;
      var flags = MS.trialFlagsOf(entry, { now: now || Date.now() });
      return filter === 'today' ? flags.today : flags.pending;
    }
    return entry.state === filter;
  }

  function renderSelectionBar(anchors, entries) {
    if (!selectionBar || !selectionBar.isConnected) return;
    var counts = selectionCounts(anchors || [], entries || {});
    var buttons = selectionBar.querySelectorAll('[data-cft-filter]');
    for (var i = 0; i < buttons.length; i++) {
      var button = buttons[i];
      var key = button.getAttribute('data-cft-filter');
      var count = button.querySelector('.cft-filter-count');
      var n = counts[key] || 0;
      if (count && count.textContent !== String(n)) count.textContent = String(n);
      button.classList.toggle('active', key === selectionFilter);
      button.setAttribute('aria-pressed', key === selectionFilter ? 'true' : 'false');
    }
    // 底栏没有单独按钮的确定状态（下载中 / 付费未解锁 / EA 未解锁）：不进 unknown，只在提示里报数
    var extraBits = [];
    if (counts.downloading) extraBits.push('下载中 ' + counts.downloading);
    if (counts.paid_permanent) extraBits.push('付费未解锁 ' + counts.paid_permanent);
    if (counts.early_access) extraBits.push('EA 未解锁 ' + counts.early_access);
    var extraTip = extraBits.length ? '；未计入筛选：' + extraBits.join('、') : '';
    selectionBar.title = lastQueryOffline
      ? 'CFT 未连接：仅显示离线缓存里的已知状态，未缓存卡片暂不贴徽章；正在自动重连'
      : counts.unknown
        ? '有 ' + counts.unknown + ' 个模型状态未知，不计入筛选；滚动到附近会继续查询' + extraTip
        : '按本机 CFT 的下载状态筛选当前模型列表；右侧可重查本页、发送未下载或提交所选' + extraTip;
    var offlineBtn = selectionBar.querySelector('[data-cft-offline]');
    if (offlineBtn) {
      offlineBtn.hidden = !lastQueryOffline;
      offlineBtn.title = 'CFT 未连接，只显示上次缓存的状态；点此立即重试（桌面端打开后也会自动恢复）';
    }
    var refreshBtn = selectionBar.querySelector('[data-cft-refresh]');
    if (refreshBtn) {
      refreshBtn.disabled = refreshingStatus || !(anchors || []).length;
      refreshBtn.textContent = refreshingStatus ? '查询中…' : '重查';
      refreshBtn.setAttribute('aria-busy', refreshingStatus ? 'true' : 'false');
    }
    var sendBtn = selectionBar.querySelector('[data-cft-send]');
    if (sendBtn) {
      var sendCount = counts.not_downloaded || 0;
      sendBtn.hidden = sendCount === 0;
      sendBtn.disabled = sendingBatch || sendCount === 0;
      sendBtn.textContent = sendingBatch ? '提交中…' : '发送未下载 (' + sendCount + ')';
      sendBtn.setAttribute('aria-busy', sendingBatch ? 'true' : 'false');
    }
    var basketSend = selectionBar.querySelector('[data-cft-basket-send]');
    var basketClear = selectionBar.querySelector('[data-cft-basket-clear]');
    var picked = selectedBasket ? selectedBasket.size : 0;
    if (basketSend) {
      basketSend.hidden = picked === 0;
      basketSend.disabled = sendingBasket || picked === 0;
      basketSend.textContent = sendingBasket ? '提交所选中…' : '提交所选 (' + picked + ')';
      basketSend.setAttribute('aria-busy', sendingBasket ? 'true' : 'false');
    }
    if (basketClear) basketClear.hidden = picked === 0;
    selectionBar.dataset.selected = String(picked);
    var healthBtn = selectionBar.querySelector('[data-cft-health]');
    if (healthBtn) {
      var bad = lastScanHealth && (lastScanHealth.status === 'drift' || lastScanHealth.status === 'no-badges');
      healthBtn.hidden = !bad;
      healthBtn.title = bad ? (lastScanHealth.hint || '站点卡片结构可能已改版，点击复制诊断信息') : '';
    }
  }

  function setBarNote(text) {
    var note = selectionBar && selectionBar.querySelector('.cft-bar-note');
    if (!note) return;
    note.textContent = text || '';
    note.hidden = !text;
    if (barNoteTimer) { clearTimeout(barNoteTimer); barNoteTimer = 0; }
    if (text) barNoteTimer = setTimeout(function () { setBarNote(''); }, 6000);
  }

  function uniqueAnchorInfos(anchors, stateFilter) {
    var out = [], seen = {};
    for (var i = 0; i < (anchors || []).length; i++) {
      var a = anchors[i];
      if (!a || !a.info) continue;
      var e = lastEntries[a.info.key];
      if (!e) continue;
      if (stateFilter && e.state !== stateFilter) continue;
      if (seen[a.info.key]) continue;
      seen[a.info.key] = 1;
      out.push(a.info);
    }
    return out;
  }

  function refreshPageStatus() {
    if (refreshingStatus || !lastAnchors.length) return;
    var infos = uniqueAnchorInfos(lastAnchors, null);
    if (!infos.length) { setBarNote('本页还没有可查询的模型'); return; }
    var capped = infos.slice(0, 400);
    var chunks = [];
    for (var i = 0; i < capped.length; i += MAX_QUERY) chunks.push(capped.slice(i, i + MAX_QUERY));
    refreshingStatus = true;
    renderSelectionBar(lastAnchors, lastEntries);
    setBarNote('正在重查 ' + capped.length + ' 个模型…');
    (async function () {
      var offline = false, done = 0;
      for (var c = 0; c < chunks.length; c++) {
        var result = await bgQuery(chunks[c].map(function (info) {
          return { key: info.key, modelId: info.modelId, versionId: info.versionId, url: info.url };
        }), { refresh: true });
        if (!result || result.ok !== true) { offline = true; break; }
        if (result.offline) offline = true;
        if (result.byKey) {
          for (var k in result.byKey) if (result.byKey[k]) lastEntries[k] = result.byKey[k];
        }
        done += chunks[c].length;
        if (offline) break;
      }
      try {
        applyEntries(lastAnchors, lastEntries);
        applySelectionFilter(lastAnchors, lastEntries);
      } catch (e) { warn('refresh apply failed', e); }
      refreshingStatus = false;
      lastQueryOffline = offline;
      if (offline) {
        offlineRetryCount += 1;
        scheduleQueryRetry(Math.min(OFFLINE_RETRY_MAX_MS, OFFLINE_RETRY_BASE_MS * Math.pow(2, Math.min(4, offlineRetryCount - 1))));
      } else {
        offlineRetryCount = 0;
      }
      renderSelectionBar(lastAnchors, lastEntries);
      var extra = infos.length > capped.length
        ? '（本页共 ' + infos.length + ' 个，先查前 ' + capped.length + ' 个）' : '';
      setBarNote(offline ? '重查未完成：CFT 未连接，将自动重试' : ('已重查 ' + done + ' 个模型' + extra));
    })();
  }

  function sendNotDownloaded() {
    if (sendingBatch) return;
    var infos = uniqueAnchorInfos(lastAnchors, 'not_downloaded');
    if (!infos.length) { setBarNote('本页没有确认“未下载”的模型'); return; }
    var urls = infos.slice(0, 500).map(function (info) { return info.url; });
    sendingBatch = true;
    renderSelectionBar(lastAnchors, lastEntries);
    setBarNote('正在提交 ' + urls.length + ' 个到 CFT…');
    try {
      chrome.runtime.sendMessage({ type: 'cft-batch-start', urls: urls }, function (r) {
        sendingBatch = false;
        try { void chrome.runtime.lastError; } catch (_) {}
        renderSelectionBar(lastAnchors, lastEntries);
        if (r && r.ok === true) {
          var extra = infos.length > urls.length ? '（共 ' + infos.length + ' 个，先提交 ' + urls.length + ' 个）' : '';
          setBarNote('已提交 ' + urls.length + ' 个到 CFT' + extra);
        } else {
          setBarNote('提交失败：' + ((r && r.msg) || '扩展未响应'));
        }
      });
    } catch (e) {
      sendingBatch = false;
      renderSelectionBar(lastAnchors, lastEntries);
      setBarNote('提交失败：扩展上下文已失效，请刷新页面');
      warn('send not downloaded failed', e);
    }
  }

  function sendUrlsToCft(urls, cb) {
    try {
      if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.sendMessage) {
        cb(false, '扩展上下文不可用，请刷新页面');
        return;
      }
      chrome.runtime.sendMessage({ type: 'cft-batch-start', urls: urls }, function (r) {
        try { void chrome.runtime.lastError; } catch (_) {}
        cb(!!(r && r.ok === true), (r && r.msg) || '扩展未响应');
      });
    } catch (e) {
      cb(false, '扩展上下文已失效，请刷新页面');
    }
  }

  function submitBasket() {
    if (sendingBasket) return;
    var items = [];
    selectedBasket.forEach(function (it) { items.push(it); });
    if (!items.length) { setBarNote('还没有勾选要提交的模型'); return; }
    var urls = items.slice(0, 500).map(function (it) { return it.url; });
    sendingBasket = true;
    renderSelectionBar(lastAnchors, lastEntries);
    setBarNote('正在提交所选 ' + urls.length + ' 个到 CFT…');
    sendUrlsToCft(urls, function (ok, msg) {
      sendingBasket = false;
      if (ok) {
        selectedBasket.clear();
        saveBasket();
        syncPickButtons();
        renderSelectionBar(lastAnchors, lastEntries);
        setBarNote('已提交所选 ' + urls.length + ' 个到 CFT');
      } else {
        renderSelectionBar(lastAnchors, lastEntries);
        setBarNote('提交失败：' + msg);
      }
    });
  }

  function basketItemState(item) {
    var e = entryForBasketItem(item, lastEntries);
    return (e && e.state) || item.state || '';
  }

  function cardTitleOf(card) {
    try {
      var node = card && card.querySelector && card.querySelector('h1,h2,h3,h4,[data-testid*="title"],a[href*="/models/"]');
      var text = String((node && node.textContent) || '').replace(/\s+/g, ' ').trim();
      // 搜索模型页（/search/models）与个人主页模型列表的封面链接只有 aria-label 没有文本，直接读它，别退到整卡文本（含统计数字）
      if (!text && node && node.getAttribute) text = String(node.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
      if (!text) text = String((card && card.textContent) || '').replace(/\s+/g, ' ').trim();
      return text.slice(0, 120);
    } catch (_) { return ''; }
  }

  function toggleBasketForInfo(card, info) {
    if (!info) return;
    var key = basketKeyOf(info);
    if (!key) return;
    if (selectedBasket.has(key)) {
      selectedBasket.delete(key);
    } else {
      if (selectedBasket.size >= 500) { setBarNote('最多勾选 500 个模型'); return; }
      var entry = lastEntries[info.key] || null;
      var local = entry && entry.local;
      selectedBasket.set(key, {
        key: key, infoKey: info.key, url: info.url,
        modelId: String(info.modelId || ''), versionId: String(info.versionId || ''),
        title: (local && local.model_name) || cardTitleOf(card) || ('模型 ' + info.modelId),
        state: (entry && entry.state) || '', size: Number(local && local.size) || 0,
        type: (local && local.model_type) || '', path: (local && local.path) || '',
      });
    }
    saveBasket();
    syncPickButtons();
    renderSelectionBar(lastAnchors, lastEntries);
  }

  function syncPickButtons() {
    try {
      var nodes = document.querySelectorAll('.' + PICK_CLASS);
      for (var i = 0; i < nodes.length; i++) updatePickButton(nodes[i]);
    } catch (_) { /* 忽略 */ }
  }

  function updatePickButton(btn) {
    if (!btn) return;
    var info = btn.__cftInfo;
    var key = basketKeyOf(info);
    var picked = !!(key && selectedBasket.has(key));
    btn.classList.toggle('selected', picked);
    btn.setAttribute('aria-pressed', picked ? 'true' : 'false');
    btn.textContent = picked ? '✓' : '';
    var tip = picked ? '取消选择此模型' : '选择此模型（加入批量提交篮子）';
    btn.title = tip;
    btn.setAttribute('aria-label', tip + (info && info.modelId ? '：模型 ' + info.modelId : ''));
  }

  function ensurePickButton(card, info) {
    if (!card || !info) return null;
    ensureCardPosition(card);
    var btn = null;
    try { btn = card.querySelector('.' + PICK_CLASS); } catch (_) {}
    if (!btn) {
      btn = document.createElement('button');
      btn.type = 'button';
      btn.className = PICK_CLASS;
      btn.setAttribute('data-cft-pick', '1');
      btn.addEventListener('click', function (ev) {
        try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {}
        toggleBasketForInfo(btn.__cftCard, btn.__cftInfo);
      });
      card.appendChild(btn);
    }
    btn.__cftCard = card;
    btn.__cftInfo = info;
    updatePickButton(btn);
    return btn;
  }

  function ensurePickButtons(anchors) {
    if (pageKind(pathname()) !== 'list') { clearPicks(); return; }
    loadBasket();
    var cards = uniqueCards(anchors || []);
    cards.forEach(function (info, card) {
      var primary = infoForCard(card, anchors) || info;
      ensurePickButton(card, primary);
    });
  }

  function clearPicks() {
    try {
      var nodes = document.querySelectorAll('.' + PICK_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var card = nodes[i].__cftCard || nodes[i].parentElement;
        try { nodes[i].remove(); } catch (_) {}
        if (card) clearCardPosition(card);
      }
    } catch (_) {}
  }

  function openBasketConfirm() {
    closeBasketConfirm();
    var items = [];
    selectedBasket.forEach(function (it) { items.push(it); });
    if (!items.length) return;
    refreshBasketEntries(lastEntries);
    var byState = { downloaded: 0, not_downloaded: 0, update_available: 0, other_version: 0, downloading: 0, unknown: 0 };
    var knownBytes = 0, typeCounts = {};
    for (var i = 0; i < items.length; i++) {
      var e = entryForBasketItem(items[i], lastEntries);
      var st = (e && e.state) || items[i].state || 'unknown';
      if (Object.prototype.hasOwnProperty.call(byState, st)) byState[st]++; else byState.unknown++;
      if (e && e.local && e.local.size) knownBytes += Number(e.local.size) || 0;
      var t = (e && e.local && e.local.model_type) || items[i].type;
      if (t) typeCounts[t] = (typeCounts[t] || 0) + 1;
    }
    var overlay = document.createElement('div');
    overlay.id = 'cft-basket-confirm';
    overlay.className = 'cft-confirm-overlay';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', '确认提交所选模型');
    var box = document.createElement('div');
    box.className = 'cft-confirm-box';
    var title = document.createElement('h3');
    title.className = 'cft-confirm-title';
    title.textContent = '确认提交所选模型';
    box.appendChild(title);
    var summary = document.createElement('p');
    summary.className = 'cft-confirm-summary';
    var parts = ['已选 ' + items.length + ' 个模型'];
    var stateLabels = { not_downloaded: '未下载', downloaded: '已下载', update_available: '有更新', other_version: '其他版本', downloading: '下载中', unknown: '未知' };
    var stateBits = [];
    Object.keys(byState).forEach(function (k) { if (byState[k]) stateBits.push(stateLabels[k] + ' ' + byState[k]); });
    if (stateBits.length) parts.push(stateBits.join(' / '));
    if (knownBytes > 0) parts.push('本地已有 ' + fmtSizeShort(knownBytes));
    summary.textContent = parts.join(' · ');
    box.appendChild(summary);
    var types = Object.keys(typeCounts);
    if (types.length) {
      var tp = document.createElement('p');
      tp.className = 'cft-confirm-meta';
      tp.textContent = '类型：' + types.slice(0, 6).map(function (k) { return k + ' ×' + typeCounts[k]; }).join('，');
      box.appendChild(tp);
    }
    var list = document.createElement('ul');
    list.className = 'cft-confirm-list';
    items.slice(0, 8).forEach(function (it) {
      var li = document.createElement('li');
      var state = basketItemState(it);
      li.textContent = (it.title || it.url) + ' · ' + (stateLabels[state] || '状态未知');
      li.title = it.url;
      list.appendChild(li);
    });
    box.appendChild(list);
    if (items.length > 8) {
      var more = document.createElement('p');
      more.className = 'cft-confirm-meta';
      more.textContent = '…… 还有 ' + (items.length - 8) + ' 个';
      box.appendChild(more);
    }
    var note = document.createElement('p');
    note.className = 'cft-confirm-note';
    note.textContent = '确认后只把链接提交给 CFT 下载队列，不会自动删除或移动本地文件。';
    box.appendChild(note);
    var actions = document.createElement('div');
    actions.className = 'cft-confirm-actions';
    var cancel = document.createElement('button');
    cancel.type = 'button'; cancel.className = 'cft-confirm-cancel'; cancel.textContent = '取消';
    cancel.addEventListener('click', function (ev) { ev.stopPropagation(); closeBasketConfirm(); });
    var ok = document.createElement('button');
    ok.type = 'button'; ok.className = 'cft-confirm-ok'; ok.setAttribute('data-cft-basket-confirm', '1');
    ok.textContent = '确认提交 ' + Math.min(items.length, 500) + ' 个';
    ok.addEventListener('click', function (ev) { ev.stopPropagation(); closeBasketConfirm(); submitBasket(); });
    actions.appendChild(cancel); actions.appendChild(ok);
    box.appendChild(actions);
    overlay.appendChild(box);
    overlay.addEventListener('click', function (ev) { if (ev.target === overlay) closeBasketConfirm(); });
    document.body.appendChild(overlay);
    try { ok.focus(); } catch (_) {}
    document.addEventListener('keydown', onBasketConfirmKey, true);
  }

  function onBasketConfirmKey(ev) {
    if (ev && ev.key === 'Escape') { try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {} closeBasketConfirm(); }
  }

  function closeBasketConfirm() {
    var old = document.getElementById('cft-basket-confirm');
    if (old) { try { old.remove(); } catch (_) {} }
    try { document.removeEventListener('keydown', onBasketConfirmKey, true); } catch (_) {}
  }

  function fmtSizeShort(n) {
    var v = Number(n) || 0;
    if (!v) return '-';
    var u = ['B', 'KB', 'MB', 'GB', 'TB'], i = 0;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : v) + ' ' + u[i];
  }

  function fmtLocalTime(sec) {
    var n = Number(sec) || 0;
    if (!n) return '未知';
    var d = new Date(n > 1e12 ? n : n * 1000);
    if (isNaN(d.getTime())) return '未知';
    var p = function (x) { return String(x).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text);
    } catch (_) {}
    try {
      var ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
      return Promise.resolve();
    } catch (_) { return Promise.reject(new Error('copy failed')); }
  }

  function siteHealth() {
    var active = lastScanHealth || {};
    return Object.assign({ ok: true, selected: selectedBasket ? selectedBasket.size : 0,
      filters: selectionFilter }, active);
  }

  function siteDiagText() {
    var h = siteHealth();
    var ver = '';
    try { ver = chrome.runtime.getManifest().version || ''; } catch (_) {}
    var lines = [
      'CFT 扩展诊断',
      '扩展版本: ' + (ver || '?'),
      '页面: ' + pathname() + '（' + (pageKind(pathname()) || 'other') + '）',
      '适配状态: ' + (h.status || 'unknown'),
      '模型链接: ' + (h.anchors || 0) + '，卡片: ' + (h.cards || 0) + '，已挂徽章: ' + (h.badges || 0),
      '已选篮子: ' + (h.selected || 0) + '，筛选: ' + (h.filters || 'all'),
    ];
    if (document.hidden) lines.push('页面可见性: 隐藏');
    return lines.join('\n');
  }

  function updateSiteHealth(anchors, entries, nearKeys) {
    try {
      var cards = uniqueCards(anchors);
      var badges = document.querySelectorAll('.' + BADGE_CLASS).length;
      var knownNear = 0, knownAny = 0;
      var keys = {};
      for (var k in entries) if (entries[k] && entries[k].state && entries[k].state !== 'unknown') keys[k] = 1;
      for (var nk in nearKeys) if (keys[nk]) knownNear++;
      for (var ek in keys) knownAny++;
      var status = 'ok';
      var hint = '';
      if (!anchors.length) status = 'none';
      else if (pageKind(pathname()) === 'list' && anchors.length >= 4 && cards.size <= 1) {
        status = 'drift';
        hint = '页面有 ' + anchors.length + ' 个模型链接，但只识别出 ' + cards.size + ' 张卡片，站点结构可能已改版；点击复制诊断信息。';
      } else if (pageKind(pathname()) === 'list' && knownNear > 0 && badges === 0) {
        status = 'no-badges';
        hint = '附近有 ' + knownNear + ' 个已知状态模型，但卡片上没有挂出徽章，站点结构可能已改版；点击复制诊断信息。';
      }
      lastScanHealth = { at: Date.now(), anchors: anchors.length, cards: cards.size, badges: badges,
        knownNear: knownNear, knownAny: knownAny, status: status, hint: hint, kind: pageKind(pathname()) };
      if (selectionBar && selectionBar.isConnected) {
        var hb = selectionBar.querySelector('[data-cft-health]');
        if (hb) {
          var bad = status === 'drift' || status === 'no-badges';
          hb.hidden = !bad;
          hb.title = bad ? hint : '';
        }
      }
    } catch (e) { warn('updateSiteHealth failed', e); }
  }

  function copySiteDiagnostics() {
    var text = siteDiagText();
    return copyText(text).then(function () {
      setBarNote('已复制站点诊断信息');
    }).catch(function () {
      setBarNote('复制失败：' + text.replace(/\s+/g, ' ').slice(0, 120));
    });
  }

  // ---------- 卡片快捷操作面板（点击徽章弹出；不悬停触发、不读布局直到点击） ----------
  function closeQuickPanel() {
    if (quickAnchor) { try { quickAnchor.setAttribute('aria-expanded', 'false'); } catch (_) {} }
    if (quickPanel) { try { quickPanel.remove(); } catch (_) {} }
    quickPanel = null;
    quickAnchor = null;
    quickState = null;
    try { document.removeEventListener('click', onQuickOutside, true); document.removeEventListener('keydown', onQuickKey, true); } catch (_) {}
  }

  function onQuickOutside(ev) {
    if (!quickPanel) return;
    var t = ev && ev.target;
    if (quickPanel.contains(t)) return;
    if (quickAnchor && quickAnchor.isConnected && quickAnchor.contains && quickAnchor.contains(t)) return;
    closeQuickPanel();
  }

  function onQuickKey(ev) {
    if (ev && ev.key === 'Escape') { try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {} closeQuickPanel(); }
  }

  function quickButton(text, cls, handler, disabled, title) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'cft-qp-btn ' + (cls || ''); b.textContent = text;
    b.disabled = !!disabled;
    if (title) b.title = title;
    b.addEventListener('click', function (ev) {
      try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {}
      handler(b);
    });
    return b;
  }

  function setQuickMsg(text, isErr) {
    if (!quickPanel) return;
    var m = quickPanel.querySelector('.cft-qp-msg');
    if (!m) return;
    m.textContent = text || '';
    m.classList.toggle('err', !!isErr);
  }

  function applyTrialResponse(r, path) {
    if (!r || r.ok !== true) return false;
    var entries = r.entries && typeof r.entries === 'object' ? r.entries : null;
    if (entries) {
      for (var k in entries) if (entries[k]) lastEntries[k] = entries[k];
    }
    var done = r.done === true, markedAt = Number(r.marked_at) || 0, now = Date.now();
    if (MS && MS.updateTrialInCache && quickState && quickState.key) {
      var tmp = MS.updateTrialInCache({ version: 1, entries: { [quickState.key]: lastEntries[quickState.key] || quickState.entry } },
        path, done, markedAt, now);
      if (tmp && tmp.cache && tmp.cache.entries[quickState.key]) lastEntries[quickState.key] = tmp.cache.entries[quickState.key];
    }
    if (cachePromise && MS && MS.updateTrialInCache) {
      cachePromise = cachePromise.then(function (c) {
        try { return c ? MS.updateTrialInCache(c, path, done, markedAt, now).cache : c; } catch (_) { return c; }
      });
    }
    if (quickState) quickState.entry = lastEntries[quickState.key] || quickState.entry;
    if (quickState) quickState.card && (quickState.card.__cftListBadge && (quickState.card.__cftListBadge.__cftEntry = lastEntries[quickState.key] || quickState.entry));
    if (lastAnchors.length) {
      applyEntries(lastAnchors, lastEntries);
      applySelectionFilter(lastAnchors, lastEntries);
    }
    return true;
  }

  function renderQuickPanel() {
    if (!quickState || !quickAnchor) return;
    var st = quickState;
    var entry = lastEntries[st.key] || st.entry || null;
    if (!entry) { closeQuickPanel(); return; }
    var lab = MS && MS.labelOf ? MS.labelOf(entry, { offline: !!(entry && entry.offline) }) : { badge: '', short: '', text: '', title: '' };
    var local = entry.local && typeof entry.local === 'object' ? entry.local : null;
    var flags = MS && MS.trialFlagsOf ? MS.trialFlagsOf(entry, { now: Date.now() }) : { today: false, done: false, pending: false };
    if (quickPanel) { try { quickPanel.remove(); } catch (_) {} }
    quickPanel = document.createElement('div');
    quickPanel.id = 'cft-quick-panel';
    quickPanel.className = 'cft-quick-panel';
    quickPanel.setAttribute('role', 'dialog');
    quickPanel.setAttribute('aria-label', '模型快捷操作');
    var head = document.createElement('div');
    head.className = 'cft-qp-head';
    var title = document.createElement('strong');
    title.textContent = (local && local.model_name) || cardTitleOf(st.card) || ('模型 ' + (st.modelId || ''));
    title.title = title.textContent;
    var closeBtn = document.createElement('button');
    closeBtn.type = 'button'; closeBtn.className = 'cft-qp-close'; closeBtn.textContent = '×';
    closeBtn.setAttribute('aria-label', '关闭快捷操作');
    closeBtn.addEventListener('click', function (ev) { ev.stopPropagation(); closeQuickPanel(); });
    head.appendChild(title); head.appendChild(closeBtn);
    quickPanel.appendChild(head);

    var statusRow = document.createElement('div');
    statusRow.className = 'cft-qp-status';
    var stateBadge = document.createElement('span');
    stateBadge.className = 'cft-qp-state dl-' + (entry.state || 'unknown');
    stateBadge.textContent = (lab.badge ? lab.badge + ' ' : '') + (lab.short || lab.text || '状态未知');
    statusRow.appendChild(stateBadge);
    if (flags.today) { var ft = document.createElement('span'); ft.className = 'cft-qp-flag today'; ft.textContent = '今日下载'; statusRow.appendChild(ft); }
    if (flags.done) { var fd = document.createElement('span'); fd.className = 'cft-qp-flag done'; fd.textContent = '已测'; statusRow.appendChild(fd); }
    else if (flags.pending) { var fp = document.createElement('span'); fp.className = 'cft-qp-flag pending'; fp.textContent = '待测'; statusRow.appendChild(fp); }
    quickPanel.appendChild(statusRow);

    var meta = document.createElement('div');
    meta.className = 'cft-qp-meta';
    var lines = [];
    if (local) {
      var ver = [local.version_name || '', local.model_type || '', local.base_model || ''].filter(Boolean).join(' · ');
      if (ver) lines.push('版本：' + ver);
      if (local.size) lines.push('文件：' + fmtSizeShort(local.size));
      var dl = Number(entry.downloaded_at || local.downloaded_at) || 0;
      if (dl > 0) lines.push('下载时间：' + fmtLocalTime(dl) + (entry.downloaded_src === 'history' || local.downloaded_src === 'history' ? '（历史记录）' : ''));
      if (local.path) lines.push('本地：' + local.path);
      lines.push('试跑：' + (flags.done ? '已测' : flags.pending ? '待测' : '未标记'));
    } else if (entry.update && entry.update.latest_name) {
      lines.push('最新版本：' + entry.update.latest_name);
    } else {
      lines.push('本机还没有这个模型的下载记录');
    }
    for (var i = 0; i < lines.length; i++) {
      var row = document.createElement('div');
      row.className = 'cft-qp-meta-row' + (lines[i].indexOf('本地：') === 0 ? ' path' : '');
      row.textContent = lines[i];
      if (lines[i].indexOf('本地：') === 0) row.title = lines[i].slice(3);
      meta.appendChild(row);
    }
    quickPanel.appendChild(meta);

    var actions = document.createElement('div');
    actions.className = 'cft-qp-actions';
    var words = local && Array.isArray(local.trained_words) ? local.trained_words.filter(Boolean) : [];
    if (local && local.path) {
      actions.appendChild(quickButton('打开目录', '', function () {
        try {
          chrome.runtime.sendMessage({ __cft: true, to: 'bg', type: 'revealPath', payload: { path: local.path } }, function (r) {
            try { void chrome.runtime.lastError; } catch (_) {}
            setQuickMsg(r && r.ok === true ? '已打开所在目录' : ('打开失败：' + ((r && r.msg) || 'CFT 未响应')), !(r && r.ok === true));
          });
        } catch (_) { setQuickMsg('打开失败：扩展上下文不可用', true); }
      }, false, '在资源管理器里打开这个模型所在目录'));
    }
    if (words.length) {
      actions.appendChild(quickButton('复制触发词', '', function () {
        copyText(words.join(', ')).then(function () { setQuickMsg('已复制 ' + words.length + ' 个触发词'); })
          .catch(function () { setQuickMsg('复制失败，请手动复制', true); });
      }, false, words.join(', ')));
    }
    var latestUrl = '';
    if (entry.update && entry.update.latest_url) latestUrl = entry.update.latest_url;
    if (entry.state === 'update_available' && latestUrl) {
      actions.appendChild(quickButton('下载新版', 'primary', function (btn) {
        btn.disabled = true;
        setQuickMsg('正在提交新版…');
        sendUrlsToCft([latestUrl], function (ok, msg) {
          btn.disabled = false;
          setQuickMsg(ok ? '已提交新版到 CFT' : ('提交失败：' + msg), !ok);
        });
      }, false, '把最新版本提交到 CFT 下载队列'));
    }
    if (local && local.path) {
      var trialLabel = flags.done ? '改回待测' : '标记已测';
      actions.appendChild(quickButton(trialLabel, flags.done ? '' : 'primary', function (btn) {
        btn.disabled = true;
        try {
          chrome.runtime.sendMessage({ __cft: true, to: 'bg', type: 'modelTrialSet',
            payload: { path: local.path, done: !flags.done } }, function (r) {
            try { void chrome.runtime.lastError; } catch (_) {}
            btn.disabled = false;
            if (r && r.ok === true) {
              applyTrialResponse(r, local.path);
              renderQuickPanel();
              setQuickMsg(r.done ? '已标记为已测' : '已改回待测');
              setBarNote(r.done ? '已标记为已测' : '已改回待测');
            } else {
              setQuickMsg('保存失败：' + ((r && r.msg) || '扩展未响应'), true);
            }
          });
        } catch (_) { btn.disabled = false; setQuickMsg('保存失败：扩展上下文不可用', true); }
      }, false, flags.done ? '改回待测状态' : '标记为已测（不再出现在待测筛选）'));
    }
    if (!actions.children.length) {
      var empty = document.createElement('div'); empty.className = 'cft-qp-meta-row'; empty.textContent = '暂无可执行的本地操作';
      actions.appendChild(empty);
    }
    quickPanel.appendChild(actions);
    var msg = document.createElement('div');
    msg.className = 'cft-qp-msg'; msg.setAttribute('role', 'status');
    quickPanel.appendChild(msg);
    document.body.appendChild(quickPanel);
    // 定位：锚点下方/上方，限制在视口内
    try {
      var ar = quickAnchor.getBoundingClientRect();
      var vw = window.innerWidth || document.documentElement.clientWidth || 1000;
      var vh = window.innerHeight || document.documentElement.clientHeight || 700;
      var pw = quickPanel.offsetWidth || 300, ph = quickPanel.offsetHeight || 240;
      var left = Math.max(8, Math.min(ar.left, vw - pw - 8));
      var top = ar.bottom + 8;
      if (top + ph > vh - 8) top = Math.max(8, ar.top - ph - 8);
      quickPanel.style.left = left + 'px';
      quickPanel.style.top = top + 'px';
    } catch (_) {}
  }

  function openQuickPanel(card, entry, key, modelId, anchorEl) {
    closeQuickPanel();
    quickState = { card: card, entry: entry, key: key, modelId: modelId, anchor: anchorEl };
    quickAnchor = anchorEl;
    renderQuickPanel();
    try {
      if (anchorEl) { anchorEl.setAttribute('aria-expanded', 'true'); }
      document.addEventListener('click', onQuickOutside, true);
      document.addEventListener('keydown', onQuickKey, true);
    } catch (_) {}
  }

  function ensureCardPosition(card) {
    try {
      if (card && getComputedStyle(card).position === 'static') {
        card.style.position = 'relative';
        card.dataset.cftListPos = '1';
      }
    } catch (_) {}
  }

  function applySelectionFilter(anchors, entries) {
    var cards = uniqueCards(anchors || []);
    var now = Date.now();
    cards.forEach(function (info, card) {
      var entry = info ? entries[info.key] : null;
      var show = cardMatchesFilter(entry, selectionFilter, now);
      if (card.classList.contains(FILTER_HIDDEN_CLASS) === show) {
        card.classList.toggle(FILTER_HIDDEN_CLASS, !show);
      }
    });
    renderSelectionBar(anchors || [], entries || {});
  }

  function ensureSelectionBar() {
    if (pageKind(pathname()) !== 'list') return null;
    if (selectionBar && selectionBar.isConnected) return selectionBar;
    try {
      selectionBar = document.createElement('div');
      selectionBar.id = FILTER_BAR_ID;
      selectionBar.setAttribute('role', 'toolbar');
      selectionBar.setAttribute('aria-label', '按下载状态筛选模型');
      for (var i = 0; i < FILTERS.length; i++) {
        (function (def) {
          var button = document.createElement('button');
          button.type = 'button';
          button.setAttribute('data-cft-filter', def.key);
          button.setAttribute('aria-pressed', def.key === selectionFilter ? 'true' : 'false');
          button.textContent = def.label;
          var count = document.createElement('span');
          count.className = 'cft-filter-count';
          count.textContent = '0';
          button.appendChild(count);
          button.addEventListener('click', function () {
            selectionFilter = def.key;
            applySelectionFilter(lastAnchors, lastEntries);
            scheduleScan();
          });
          selectionBar.appendChild(button);
        })(FILTERS[i]);
      }
      var sep = document.createElement('span');
      sep.className = 'cft-bar-sep';
      sep.setAttribute('aria-hidden', 'true');
      selectionBar.appendChild(sep);

      var refreshBtn = document.createElement('button');
      refreshBtn.type = 'button';
      refreshBtn.className = 'cft-bar-refresh';
      refreshBtn.setAttribute('data-cft-refresh', '1');
      refreshBtn.title = '忽略缓存，重新查询本页模型在本机的下载状态';
      refreshBtn.textContent = '重查';
      refreshBtn.addEventListener('click', function () { refreshPageStatus(); });
      selectionBar.appendChild(refreshBtn);

      var offlineBtn = document.createElement('span');
      offlineBtn.className = 'cft-bar-offline';
      offlineBtn.setAttribute('data-cft-offline', '1');
      offlineBtn.setAttribute('role', 'button');
      offlineBtn.setAttribute('tabindex', '0');
      offlineBtn.textContent = 'CFT 未连接 · 离线缓存';
      offlineBtn.hidden = true;
      offlineBtn.addEventListener('click', function () { refreshPageStatus(); });
      offlineBtn.addEventListener('keydown', function (ev) {
        if (ev && (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar')) {
          try { ev.preventDefault(); } catch (_) {}
          refreshPageStatus();
        }
      });
      selectionBar.appendChild(offlineBtn);

      var sendBtn = document.createElement('button');
      sendBtn.type = 'button';
      sendBtn.className = 'cft-bar-send';
      sendBtn.setAttribute('data-cft-send', '1');
      sendBtn.title = '把本页“未下载”的模型一次提交给 CFT（按当前列表缓存判断，可能不是最新）';
      sendBtn.textContent = '发送未下载';
      sendBtn.hidden = true;
      sendBtn.addEventListener('click', function () { sendNotDownloaded(); });
      selectionBar.appendChild(sendBtn);

      var basketSend = document.createElement('button');
      basketSend.type = 'button';
      basketSend.className = 'cft-bar-send cft-bar-basket-send';
      basketSend.setAttribute('data-cft-basket-send', '1');
      basketSend.title = '提交卡片左上角勾选的模型（提交前会展示确认预检）';
      basketSend.textContent = '提交所选';
      basketSend.hidden = true;
      basketSend.addEventListener('click', function () { openBasketConfirm(); });
      selectionBar.appendChild(basketSend);

      var basketClear = document.createElement('button');
      basketClear.type = 'button';
      basketClear.className = 'cft-bar-refresh cft-bar-basket-clear';
      basketClear.setAttribute('data-cft-basket-clear', '1');
      basketClear.title = '清空已勾选的模型';
      basketClear.textContent = '清空';
      basketClear.hidden = true;
      basketClear.addEventListener('click', function () {
        selectedBasket.clear(); saveBasket(); syncPickButtons();
        renderSelectionBar(lastAnchors, lastEntries); setBarNote('已清空所选');
      });
      selectionBar.appendChild(basketClear);

      var healthBtn = document.createElement('button');
      healthBtn.type = 'button';
      healthBtn.className = 'cft-bar-health';
      healthBtn.setAttribute('data-cft-health', '1');
      healthBtn.textContent = '适配异常 · 复制诊断';
      healthBtn.hidden = true;
      healthBtn.addEventListener('click', function () { void copySiteDiagnostics(); });
      selectionBar.appendChild(healthBtn);

      var note = document.createElement('span');
      note.className = 'cft-bar-note';
      note.setAttribute('role', 'status');
      note.setAttribute('aria-live', 'polite');
      note.hidden = true;
      selectionBar.appendChild(note);

      document.body.appendChild(selectionBar);
      renderSelectionBar(lastAnchors, lastEntries);
    } catch (e) { warn('selection bar failed', e); selectionBar = null; }
    return selectionBar;
  }

  function removeSelectionBar() {
    closeBasketConfirm();
    closeQuickPanel();
    clearPicks();
    if (selectionBar && selectionBar.isConnected) {
      try { selectionBar.remove(); } catch (_) {}
    }
    selectionBar = null;
    selectionFilter = 'all';
    lastAnchors = [];
    lastEntries = {};
  }

  function clearFilterMarks() {
    try {
      var cards = document.querySelectorAll('.' + FILTER_HIDDEN_CLASS);
      for (var i = 0; i < cards.length; i++) cards[i].classList.remove(FILTER_HIDDEN_CLASS);
    } catch (_) {}
  }

  var observer = null, scanTimer = 0, routeTimer = 0, armed = false, querying = false, handledPath = '';
  var lastQueryAt = 0, lastQuerySig = '', queryRetryTimer = 0, queryRetryAt = 0;
  var lastQueryOffline = false, offlineRetryCount = 0;
  var lastScanAt = 0;
  var lastPerfLogAt = 0;
  var cardObserver = null, observedCards = null, nearCards = null;
  var cachePromise = null;

  function warn() {
    try { console.warn.apply(console, ['[cft:list-status]'].concat([].slice.call(arguments))); } catch (_) {}
  }

  function pathname() {
    try { return String(location.pathname || ''); } catch (_) { return ''; }
  }

  // 列表页已包含搜索模型页（/search/models）与个人主页模型列表（/user/<名字>、/user/<名字>/models）；
  // 搜索关键词、筛选与排序都写在查询串里，
  // 路由签名要把 search 一起带上，切换筛选/搜索词后即使卡片节点被复用也会重扫。
  function routeKey() {
    try { return String(location.pathname || '') + String(location.search || ''); } catch (_) { return ''; }
  }

  // 个人主页模型列表：/user/<名字>（作者链接落点，默认展示模型卡片）与 /user/<名字>/models 同构；
  // 排除站点自己的账号/设置等保留路径（/user/account 等不是用户主页）。
  var USER_RESERVED_SEGMENT = /^(?:account|settings|history|transactions|memberships|notifications|security|apps|rewards|referrals)$/i;
  function isUserProfilePath(p) {
    var m = /^\/user\/([^/]+)(?:\/models)?\/?$/.exec(String(p || ''));
    if (!m) return false;
    var name = m[1];
    try { name = decodeURIComponent(name); } catch (_) { /* 保留原样 */ }
    return !USER_RESERVED_SEGMENT.test(name);
  }

  function pageKind(path) {
    var p = String(path || '');
    if (p === '/models' || p === '/models/' || /^\/search\/models\/?$/.test(p) || isUserProfilePath(p)) return 'list';
    if (/^\/images\/\d+/.test(p) || /^\/posts\/\d+/.test(p)) return 'media';
    return '';
  }

  function isTarget() { return !!pageKind(pathname()); }

  // 同站模型链接 → {modelId,versionId,key,url}；只认 C 站两站，忽略下载链接与站外。
  function parseModelLink(raw) {
    try {
      var u = new URL(String(raw || ''), location.origin);
      if (!/^https?:$/.test(u.protocol)) return null;
      if (!/^(www\.)?civitai\.(red|com)$/i.test(u.hostname) || u.port) return null;
      var m = u.pathname.match(/^\/models\/(\d+)(?:\/|$)/);
      if (!m) return null;
      var vid = u.searchParams.get('modelVersionId') || '';
      if (vid && !/^[1-9]\d*$/.test(vid)) return null;
      var key = (vid ? 'version:' + vid : 'model:' + m[1]);
      return { modelId: m[1], versionId: vid, key: key, url: u.href };
    } catch (_) { return null; }
  }

  var cardCache = new WeakMap();
  function modelAnchorCountIn(node) {
    try { return node ? node.querySelectorAll('a[href*="/models/"]').length : 0; } catch (_) { return 0; }
  }

  // 单张卡片的模型链接通常 <=4（封面+标题，个别多版本）；超过说明爬到列表容器了，不能当卡片。
  function isCardSized(node) {
    if (!node || node === document.body || node === document.documentElement) return false;
    var count = modelAnchorCountIn(node);
    return count >= 1 && count <= 4;
  }

  function cardOf(anchor) {
    var cached = cardCache.get(anchor);
    if (cached !== undefined) {
      // React 重渲染可能换了父卡：缓存的卡必须仍然在位且包着链接
      try {
        if (cached && cached.isConnected !== false && cached.contains(anchor)) return cached;
      } catch (_) { /* 重新识别 */ }
      try { cardCache.delete(anchor); } catch (_) { /* 忽略 */ }
    }
    var card = anchor.parentElement || anchor;
    try {
      // 当前 C 站：内容层 [data-card-hover] 的父级才是圆角卡片外框（含图片/标题/作者）。
      // 优先选能容纳本链接且链接数像单卡的那一层，避免把整页/列表容器当卡片。
      var hover = anchor.closest('[data-card-hover]');
      if (hover) {
        var frame = hover.parentElement;
        if (frame && isCardSized(frame)) card = frame;
        else if (isCardSized(hover)) card = hover;
      }
      if (card === anchor.parentElement || !isCardSized(card)) {
        var article = anchor.closest('article');
        if (article && isCardSized(article)) card = article;
      }
      if (!isCardSized(card)) {
        var known = anchor.closest('[class*="mantine-Card"], [data-testid*="card"], [class*="Card-root"]');
        if (known && isCardSized(known)) card = known;
      }
      if (!isCardSized(card)) {
        var el = anchor.parentElement, steps = 0;
        while (el && el !== document.body && el !== document.documentElement && steps < 8) {
          if (!isCardSized(el)) break;
          var hasMedia = false;
          try { hasMedia = !!el.querySelector('img,video,picture,canvas'); } catch (_) { hasMedia = false; }
          card = el;
          if (hasMedia) break;
          el = el.parentElement;
          steps++;
        }
      }
    } catch (_) { /* 回退到最近父节点 */ }
    try { cardCache.set(anchor, card); } catch (_) { /* 忽略 */ }
    return card;
  }

  // 卡片视口观察：只给视口附近的卡片贴徽章、查状态，长列表滚走的不留 DOM。
  function resetCardObserver() {
    if (cardObserver) { try { cardObserver.disconnect(); } catch (_) {} }
    cardObserver = null;
    observedCards = null;
    nearCards = null;
  }

  function ensureCardObserver() {
    if (cardObserver) return cardObserver;
    if (typeof IntersectionObserver !== 'function') return null;
    try {
      var obs = new IntersectionObserver(function (entries) {
        if (cardObserver !== obs) return;
        ioSeen = true;
        lastIoAt = Date.now();
        var changed = false;
        for (var i = 0; i < entries.length; i++) {
          var card = entries[i].target;
          if (!card || card.isConnected === false) continue;
          if (entries[i].isIntersecting) {
            if (!nearCards.has(card)) { nearCards.add(card); changed = true; }
          } else if (nearCards.delete(card)) {
            removeBadge(card);
          }
        }
        if (changed) scheduleScan();
      }, { rootMargin: VIEW_MARGIN });
      cardObserver = obs;
      observedCards = new WeakSet();
      nearCards = new WeakSet();
    } catch (e) { warn('card observer failed', e); resetCardObserver(); }
    return cardObserver;
  }

  function observeCard(card) {
    if (!card) return;
    var obs = ensureCardObserver();
    if (!obs || !observedCards || observedCards.has(card)) return;
    observedCards.add(card);
    try { obs.observe(card); } catch (_) { observedCards.delete(card); }
  }

  function observeCards(anchors) {
    for (var i = 0; i < anchors.length; i++) observeCard(anchors[i].card);
  }

  // IntersectionObserver 在 C 站的内滚动容器/虚拟列表里可能没有把首屏卡片
  // 标成 nearCards；用真实几何位置兜底，避免整页徽章被误判为"视口外"而全部跳过。
  function nearCard(card) {
    if (!card) return false;
    if (nearCards && nearCards.has(card)) return true;
    // IO 已经表态过的卡片（observed 但不在 nearCards）就是视口外：不再读几何，
    // 否则长列表每次扫描都要对每张卡强制布局一次，页数越多越卡。
    if (ioSeen && observedCards && observedCards.has(card)) return false;
    try {
      var r = card.getBoundingClientRect();
      var h = window.innerHeight || (document.documentElement && document.documentElement.clientHeight) || 0;
      return !!r && r.width > 0 && r.height > 0 && r.bottom >= -VIEW_MARGIN_PX && r.top <= h + VIEW_MARGIN_PX;
    } catch (_) { return false; }
  }

  // IO 正常时（lastIoAt 很新）不跑；只有滚动/可见切换后 IO 沉默超过 400ms 才兜底读一次几何，
  // 避免内滚动容器/虚拟列表/浏览器节流导致“IO 只回报一次后不再更新”的页面徽章卡死。
  function auditNearByGeometry() {
    if (!armed || document.hidden || !observedCards || !nearCards) return;
    var cards = [], seen = new Set();
    for (var i = 0; i < lastAnchors.length; i++) {
      var c = lastAnchors[i] && lastAnchors[i].card;
      if (c && !seen.has(c)) { seen.add(c); cards.push(c); }
    }
    if (!cards.length) return;
    var h = window.innerHeight || (document.documentElement && document.documentElement.clientHeight) || 0;
    var changed = false;
    for (var j = 0; j < cards.length; j++) {
      var card = cards[j];
      if (!card || card.isConnected === false) continue;
      var r = null;
      try { r = card.getBoundingClientRect(); } catch (_) { r = null; }
      var inside = !!r && r.width > 0 && r.height > 0
        && r.bottom >= -VIEW_MARGIN_PX && r.top <= h + VIEW_MARGIN_PX;
      if (inside) {
        if (!nearCards.has(card)) { nearCards.add(card); changed = true; }
      } else if (nearCards.delete(card)) {
        removeBadge(card);
        changed = true;
      }
    }
    if (changed) scheduleScan();
  }

  function scheduleViewportAudit() {
    if (!armed || document.hidden) return;
    if (auditTimer) clearTimeout(auditTimer);
    auditTimer = setTimeout(function () {
      auditTimer = 0;
      if (!armed || document.hidden) return;
      // IO 最近已经回报过，说明 nearCards 是新的，不做额外布局读取
      if (lastIoAt && Date.now() - lastIoAt < VIEWPORT_AUDIT_MS - 150) return;
      auditNearByGeometry();
    }, VIEWPORT_AUDIT_MS);
  }

  function loadCache() {
    if (!MS) return Promise.resolve(null);
    if (cachePromise) return cachePromise;
    cachePromise = storageGet(CACHE_KEY).then(function (raw) {
      return MS.sanitizeCache(raw);
    });
    return cachePromise;
  }

  // cache 已在 loadCache/onChanged 里 sanitize 过；这里直接查 key，避免 MS.getEntry
  // 对每个模型重复 sanitize 整张缓存（长列表里这一项会随卡片数线性放大）。
  function entryOf(cache, info) {
    try {
      var entries = cache && cache.entries;
      if (!entries || !info) return null;
      if (info.versionId && entries['version:' + info.versionId]) return entries['version:' + info.versionId];
      if (info.modelId && entries['model:' + info.modelId]) return entries['model:' + info.modelId];
    } catch (_) { /* 忽略 */ }
    return null;
  }

  function badgeOf(card, key) {
    try {
      if (!card) return null;
      var own = card.__cftListBadge;
      if (own && own.isConnected
        && (!key || !own.dataset.cftKey || own.dataset.cftKey === key)) return own;
      var nodes = card.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var nodeKey = nodes[i].dataset && nodes[i].dataset.cftKey;
        if (!nodeKey || nodeKey === key) return nodes[i];
      }
      return null;
    } catch (_) { return null; }
  }

  function removeBadge(card) {
    if (!card) return;
    try {
      var nodes = card.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        var owner = node.__cftOwnerCard || null;
        try { node.remove(); } catch (_) {}
        if (owner && owner.__cftListBadge === node) owner.__cftListBadge = null;
        if (owner) clearCardPosition(owner);
      }
    } catch (_) {}
    try {
      if (card.__cftListBadge) card.__cftListBadge = null;
      clearCardPosition(card);
    } catch (_) {}
  }

  // 卡片里的作者链接（/user/<name>）：徽章贴它右边，不盖站点自己的按钮。
  // 头像链接没有可读文本，优先取有文本的那个；取不到就退回右上角绝对定位。
  var authorCache = new WeakMap();
  function authorAnchorOf(card) {
    var cached = authorCache.get(card);
    var picked = null, bestTop = -Infinity, fallback = null, readable = 0;
    try {
      var links = card.querySelectorAll('a[href^="/user/"]');
      for (var i = 0; i < links.length; i++) {
        var text = String(links[i].textContent || '').trim();
        if (!text) continue;
        readable++;
        if (!fallback) fallback = links[i];
      }
      if (cached && cached.link && cached.link.isConnected && cached.count === readable) {
        return cached.link;
      }
      for (var j = 0; j < links.length; j++) {
        var t = String(links[j].textContent || '').trim();
        if (!t) continue;
        var r = null;
        try { r = links[j].getBoundingClientRect(); } catch (_) { r = null; }
        if (!r || !r.width || !r.height) continue;
        // 取最靠下的一条：卡片底部才是作者行，顶部同类链接多是悬停遮罩里的头像/名字。
        if (r.top >= bestTop) { picked = links[j]; bestTop = r.top; }
      }
    } catch (_) { /* 忽略 */ }
    if (!picked) picked = fallback;
    try { authorCache.set(card, { link: picked, count: readable }); } catch (_) { /* 忽略 */ }
    return picked;
  }

  function clearCardPosition(card) {
    try {
      if (card && card.querySelector && card.querySelector('.' + PICK_CLASS)) return;
      if (card && card.dataset && card.dataset.cftListPos === '1') {
        card.style.position = '';
        delete card.dataset.cftListPos;
      }
    } catch (_) { /* 忽略 */ }
  }

  // 内联徽章是否真的可见：作者行可能被站点隐藏/裁切（overflow hidden、hover 才显示、
  // 卡片很窄放不下等），看不到就改走卡片自身的绝对定位兜底，避免“徽章插了但看不见”。
  function inlineBadgeVisible(card, author, b) {
    try {
      if (!author || !author.isConnected || !b || !b.isConnected) return false;
      var ar = author.getBoundingClientRect();
      if (!ar || ar.width < 4 || ar.height < 4) return false;
      var br = b.getBoundingClientRect();
      if (!br || br.width < 8 || br.height < 8) return false;
      var cr = card.getBoundingClientRect ? card.getBoundingClientRect() : null;
      if (cr && cr.width > 0 && cr.height > 0) {
        if (br.right > cr.right + 2 || br.left < cr.left - 2
          || br.bottom > cr.bottom + 2 || br.top < cr.top - 2) return false;
      }
      var p = author;
      while (p && p.nodeType === 1 && p !== document.body && p !== document.documentElement) {
        var cs = null;
        try { cs = getComputedStyle(p); } catch (_) { cs = null; }
        if (cs) {
          if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse'
            || parseFloat(cs.opacity) === 0) return false;
          if (p !== author && /(hidden|clip|auto|scroll)/.test(
            String(cs.overflow || '') + ' ' + String(cs.overflowX || '') + ' ' + String(cs.overflowY || ''))) {
            var pr = p.getBoundingClientRect();
            if (br.right > pr.right + 2 || br.left < pr.left - 2
              || br.bottom > pr.bottom + 2 || br.top < pr.top - 2) return false;
          }
        }
        if (p === card) break;
        p = p.parentElement;
      }
      return true;
    } catch (_) { return false; }
  }

  function placeInlineBadge(card, b, author) {
    if (b.__cftInlineOkAuthor === author && b.parentElement === author.parentElement
      && b.previousElementSibling === author) return true;
    // 同一作者链接已判定不可见：不要再反复插进去做无效布局
    if (b.__cftInlineBlockedAuthor === author) return false;
    clearCardPosition(card);
    try { b.classList.add('inline'); } catch (_) {}
    if (b.parentElement !== author.parentElement || b.previousElementSibling !== author) {
      try { author.insertAdjacentElement('afterend', b); }
      catch (_) { try { author.parentNode.appendChild(b); } catch (__) { return false; } }
    }
    if (inlineBadgeVisible(card, author, b)) {
      b.__cftInlineOkAuthor = author;
      b.__cftInlineBlockedAuthor = null;
      return true;
    }
    b.__cftInlineBlockedAuthor = author;
    b.__cftInlineOkAuthor = null;
    try { b.classList.remove('inline'); } catch (_) {}
    try { b.remove(); } catch (_) {}
    return false;
  }

  // 返回 true = 内联档（在作者名旁），false = 绝对定位兜底。
  function placeBadge(card, b) {
    var author = authorAnchorOf(card);
    if (author && author.parentElement) {
      if (placeInlineBadge(card, b, author)) return true;
    } else {
      b.__cftInlineOkAuthor = null;
      b.__cftInlineBlockedAuthor = null;
    }
    if (b.parentElement !== card) card.appendChild(b);
    try {
      if (getComputedStyle(card).position === 'static') {
        card.style.position = 'relative';
        card.dataset.cftListPos = '1';
      }
    } catch (_) { /* 忽略 */ }
    return false;
  }

  function render(card, entry, key, modelId) {
    if (!card || !MS) return;
    if (!nearCard(card)) { removeBadge(card); return; }
    var lab = MS.labelOf(entry, { offline: !!(entry && entry.offline) });
    // unknown 不贴：还没查到不是结论；缓存里明确未知时也不占卡片位置
    if (!entry || !lab || lab.state === 'unknown') { removeBadge(card); return; }
    var b = badgeOf(card, key);
    if (!b) {
      b = document.createElement('span');
      b.className = BADGE_CLASS;
      b.dataset.cftListStatus = '1';
      b.setAttribute('role', 'button');
      b.setAttribute('tabindex', '0');
      b.setAttribute('aria-haspopup', 'dialog');
      b.setAttribute('aria-expanded', 'false');
      b.addEventListener('click', function (ev) {
        try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {}
        if (b.__cftEntry) openQuickPanel(b.__cftCard, b.__cftEntry, b.__cftKey, b.__cftModelId, b);
      });
      b.addEventListener('keydown', function (ev) {
        if (!ev) return;
        if (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar') {
          try { ev.preventDefault(); ev.stopPropagation(); } catch (_) {}
          if (b.__cftEntry) openQuickPanel(b.__cftCard, b.__cftEntry, b.__cftKey, b.__cftModelId, b);
        }
      });
      card.__cftListBadge = b;
    }
    b.__cftOwnerCard = card;
    b.__cftEntry = entry;
    b.__cftKey = key;
    b.__cftModelId = modelId;
    b.__cftCard = card;
    if (key) b.dataset.cftKey = key;
    if (modelId) b.dataset.cftModelId = modelId;
    // 先填文本与基础样式再做可见性判定：新徽章宽高为 0 会被误判成“放不下”而永远退回绝对定位
    var flags = MS.trialFlagsOf ? MS.trialFlagsOf(entry, { now: Date.now() }) : null;
    var flagParts = [];
    if (flags && flags.today) flagParts.push('今日');
    if (flags && flags.done) flagParts.push('已测');
    else if (flags && flags.pending) flagParts.push('待测');
    var flagText = flagParts.join('·');
    var text = lab.badge + ' ' + lab.short;
    if (!b.__cftText) {
      b.textContent = '';
      b.__cftText = document.createTextNode('');
      b.appendChild(b.__cftText);
      b.__cftFlag = document.createElement('span');
      b.__cftFlag.className = 'cft-ms-flag';
      b.appendChild(b.__cftFlag);
    }
    if (b.__cftText.nodeValue !== text) b.__cftText.nodeValue = text;
    b.__cftFlag.textContent = flagText;
    b.__cftFlag.hidden = !flagText;
    b.__cftFlag.className = 'cft-ms-flag' + (flagText === '今日' ? ' just-today' : flagText.indexOf('待测') >= 0 ? ' pending' : flagText.indexOf('已测') >= 0 ? ' done' : '');
    var baseTitle = lab.title || lab.text || '';
    var extraTip = '点击查看快捷操作';
    b.title = baseTitle ? baseTitle + '\n' + extraTip : extraTip;
    b.setAttribute('aria-label', text + (flagText ? ' ' + flagText : '') + '，' + extraTip);
    b.className = BADGE_CLASS + ' clickable dl-' + lab.state + (lab.offline ? ' offline' : '');
    var inline = placeBadge(card, b);
    var nextClass = BADGE_CLASS + ' clickable' + (inline ? ' inline' : '') + ' dl-' + lab.state
      + (lab.offline ? ' offline' : '');
    if (b.className !== nextClass) b.className = nextClass;
    if (quickPanel && quickState && quickState.card === card && quickState.key === key) {
      quickState.entry = entry;
    }
  }

  function collectAnchors() {
    var out = [];
    try {
      var anchors = document.querySelectorAll('a[href*="/models/"]');
      for (var i = 0; i < anchors.length; i++) {
        var info = parseModelLink(anchors[i].getAttribute('href'));
        if (!info) continue;
        out.push({ anchor: anchors[i], info: info, card: cardOf(anchors[i]) });
      }
    } catch (e) { warn('collectAnchors failed', e); }
    return out;
  }

  function clearAll() {
    try {
      var nodes = document.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        var owner = node.__cftOwnerCard || node.parentElement;
        try { node.remove(); } catch (_) {}
        if (owner) {
          if (owner.__cftListBadge === node) owner.__cftListBadge = null;
          clearCardPosition(owner);
        }
      }
    } catch (_) {}
  }

  // 同一张卡片里常有两个模型链接（封面、标题），它们最近的卡片容器可能不是同一个；
  // 按 key 归组后优先挂到能同时容下本组链接的外层卡片，一张可视卡片只留一枚徽章。
  function cardElementsOf(items) {
    var out = [];
    for (var i = 0; i < items.length; i++) {
      var card = items[i].card;
      if (card && out.indexOf(card) < 0) out.push(card);
    }
    return out;
  }

  function modelAnchorCount(card) {
    try { return card.querySelectorAll('a[href*="/models/"]').length; } catch (_) { return 0; }
  }

  function pickCoveringCard(items) {
    var cards = cardElementsOf(items);
    var best = null;
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      if (card === document.body || card === document.documentElement) continue;
      var covers = true;
      for (var j = 0; j < items.length; j++) {
        if (!card.contains(items[j].anchor)) { covers = false; break; }
      }
      if (!covers) continue;
      // 同时容得下时取外层：内层通常只是封面/标题的小容器
      if (!best || card.contains(best)) best = card;
    }
    // 容器里的模型链接远多于本组，说明它是列表容器而不是一张卡，不能往这里贴
    if (best && modelAnchorCount(best) > items.length + 4) return null;
    return best;
  }

  // 卡片里是否还挂着某个模型的链接：用来分辨“同一张卡真的列了两个模型”和“卡片节点被站点复用给了新模型”
  function hostHasModel(host, modelId) {
    try {
      var links = host.querySelectorAll('a[href*="/models/"]');
      for (var i = 0; i < links.length; i++) {
        var info = parseModelLink(links[i].getAttribute('href'));
        if (info && String(info.modelId) === String(modelId)) return true;
      }
    } catch (_) { /* 忽略 */ }
    return false;
  }

  function dropExtraBadges(host, keep, modelId) {
    try {
      var nodes = host.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        if (node === keep) continue;
        var nodeModel = node.dataset && node.dataset.cftModelId;
        // 同一张卡片上的另一个模型（不同 modelId）不动；同一模型的 version/model 两种 key 只留一枚。
        // 但卡片节点被 React 复用给新模型时（筛选/排序/搜索词变化只改 href），旧徽章的主人已不在卡里，必须清掉。
        if (nodeModel && modelId && nodeModel !== modelId && hostHasModel(host, nodeModel)) continue;
        var owner = node.__cftOwnerCard || null;
        try { node.remove(); } catch (_) {}
        if (owner) {
          if (owner.__cftListBadge === node) owner.__cftListBadge = null;
          clearCardPosition(owner);
        }
      }
    } catch (_) { /* 忽略 */ }
  }

  // 站点把卡片节点复用给另一模型（筛选/排序/搜索词变化只改 href）时，旧徽章的主人已经不在卡里：
  // 新模型暂时没有状态（离线/未缓存→不走 render）也要先把陈旧徽章摘掉，避免张冠李戴。
  function sweepStaleBadges() {
    try {
      var nodes = document.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        var owner = node.__cftOwnerCard || node.parentElement;
        var modelId = node.dataset && node.dataset.cftModelId;
        if (!owner || !modelId) continue;
        if (hostHasModel(owner, modelId)) continue;
        try { node.remove(); } catch (_) {}
        if (owner.__cftListBadge === node) owner.__cftListBadge = null;
        if (node.__cftOwnerCard) clearCardPosition(node.__cftOwnerCard);
      }
    } catch (_) { /* 忽略 */ }
  }

  function applyEntries(anchors, entries) {
    sweepStaleBadges();
    var groups = {};
    for (var i = 0; i < anchors.length; i++) {
      var a = anchors[i];
      var e = entries && entries[a.info.key];
      if (!e) continue;
      var g = groups[a.info.key];
      if (!g) {
        g = groups[a.info.key] = { key: a.info.key, entry: e, items: [],
          modelId: a.info.modelId, versionKey: String(a.info.key).indexOf('version:') === 0 };
      }
      g.items.push(a);
    }
    var hosts = new Map();
    var loose = [];
    for (var key in groups) {
      var group = groups[key];
      var host = pickCoveringCard(group.items);
      if (!host) { loose.push(group); continue; }
      var prev = hosts.get(host);
      // 同一张卡片上封面链接带版本、标题链接不带版本：优先用版本 key，状态更具体
      if (!prev || (group.versionKey && !prev.versionKey)) hosts.set(host, group);
    }
    hosts.forEach(function (group, host) {
      render(host, group.entry, group.key, group.modelId);
      dropExtraBadges(host, host.__cftListBadge, group.modelId);
    });
    for (var n = 0; n < loose.length; n++) {
      var looseGroup = loose[n];
      // 同一模型出现在两张互不相容的卡片里：各自保留一枚
      var cards = cardElementsOf(looseGroup.items);
      for (var c = 0; c < cards.length; c++) {
        render(cards[c], looseGroup.entry, looseGroup.key, looseGroup.modelId);
        dropExtraBadges(cards[c], cards[c].__cftListBadge, looseGroup.modelId);
      }
    }
  }

  function storageGet(key) {
    return new Promise(function (resolve) {
      try {
        if (typeof chrome === 'undefined' || !chrome.storage || !chrome.storage.local) { resolve(null); return; }
        chrome.storage.local.get(key, function (raw) {
          try { void chrome.runtime.lastError; } catch (_) {}
          resolve(raw && raw[key] ? raw[key] : null);
        });
      } catch (_) { resolve(null); }
    });
  }

  function bgQuery(items, opts) {
    var o = opts || {};
    return new Promise(function (resolve) {
      var done = false;
      var timer = setTimeout(function () { if (!done) { done = true; resolve(null); } }, 8000);
      try {
        if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.sendMessage) {
          clearTimeout(timer); resolve(null); return;
        }
        chrome.runtime.sendMessage({
          __cft: true, to: 'bg', type: 'modelStatusQuery',
          // badge:false —— 列表页没有单一模型身份，不能把某个模型状态写到工具栏徽章
          payload: { items: items, refresh: o.refresh || 'auto', badge: false },
        }, function (r) {
          if (done) return;
          done = true; clearTimeout(timer);
          try { void chrome.runtime.lastError; } catch (_) {}
          resolve(r || null);
        });
      } catch (_) {
        if (!done) { done = true; clearTimeout(timer); resolve(null); }
      }
    });
  }

  function nowMs() {
    try {
      return (typeof performance !== 'undefined' && performance.now)
        ? performance.now() : Date.now();
    } catch (_) { return Date.now(); }
  }

  // 主线程同步段的耗时（不含缓存/桥等待）：长列表卡不卡就看这一段。
  function noteScanCost(started, anchorCount, nearCount) {
    var ms = nowMs() - started;
    if (ms < SCAN_SLOW_MS || !LOG) return;
    var now = Date.now();
    if (now - lastPerfLogAt < PERF_LOG_GAP_MS) return;
    lastPerfLogAt = now;
    try {
      LOG.log('warn', 'list-status', '长列表扫描偏慢', null,
        { ms: Math.round(ms), anchors: anchorCount, near: nearCount });
    } catch (_) { /* 日志失败不影响页面 */ }
  }

  async function scan() {
    if (!isTarget()) { clearAll(); return; }
    if (document.hidden) return;          // 后台标签页不做 DOM 扫描；切到前台由 visibilitychange 补
    var anchors = collectAnchors();
    if (!anchors.length) {
      if (pageKind(pathname()) === 'list') {
        lastAnchors = []; lastEntries = {};
        updateSiteHealth([], {}, {});
        renderSelectionBar([], {});
      }
      return;
    }
    ensureSelectionBar();
    ensurePickButtons(anchors);
    observeCards(anchors);
    var cache = await loadCache();
    var scanStarted = nowMs();
    var now = Date.now();
    var entries = {}, unique = {}, nearKeys = {}, missing = [];
    // 状态条只读取已有缓存做整页计数；远离视口的卡片不查询、不贴徽章。
    for (var i = 0; i < anchors.length; i++) {
      var key = anchors[i].info.key;
      if (!entries[key]) {
        var e = MS ? entryOf(cache, anchors[i].info) : null;
        entries[key] = e || null;
      }
      if (!unique[key]) unique[key] = anchors[i].info;
      if (nearCard(anchors[i].card)) nearKeys[key] = true;
    }
    for (var nearKey in nearKeys) {
      if (!unique[nearKey]) continue;
      if (MS && MS.isStale(entries[nearKey], now)) missing.push(unique[nearKey]);
    }
    lastAnchors = anchors;
    lastEntries = entries;
    refreshBasketEntries(entries);
    applyEntries(anchors, entries);
    applySelectionFilter(anchors, entries);
    updateSiteHealth(anchors, entries, nearKeys);
    noteScanCost(scanStarted, anchors.length, Object.keys(nearKeys).length);
    if (!missing.length || querying || document.hidden) return;
    var requested = missing.slice(0, MAX_QUERY).map(function (m) {
      return { key: m.key, modelId: m.modelId, versionId: m.versionId, url: m.url };
    });
    var sig = requested.map(function (m) { return m.key; }).join('|');
    var wait = sig === lastQuerySig ? QUERY_REPEAT_MS : QUERY_NEW_KEYS_MS;
    var elapsed = Date.now() - lastQueryAt;
    if (elapsed < wait) { scheduleQueryRetry(wait - elapsed); return; }
    lastQueryAt = Date.now();
    lastQuerySig = sig;
    querying = true;
    try {
      var result = await bgQuery(requested);
      var offlineNow = !result || result.ok !== true || result.offline === true;
      lastQueryOffline = offlineNow;
      if (result && result.byKey) {
        for (var k in result.byKey) if (result.byKey[k]) entries[k] = result.byKey[k];
        if (offlineNow) {
          // 本批查询确认桌面端离线：页面上所有缓存结论都不是新鲜事实，统一标 offline（虚线）
          for (var ek in entries) {
            if (entries[ek] && !entries[ek].offline) entries[ek] = Object.assign({}, entries[ek], { offline: true });
          }
        }
        lastEntries = entries;
        refreshBasketEntries(entries);
        applyEntries(anchors, entries);
        applySelectionFilter(anchors, entries);
        updateSiteHealth(anchors, entries, nearKeys);
      }
      if (offlineNow) {
        // 桌面端没开/刚重启：缓存过的继续显示离线徽章；没缓存过的下一次自动重查，
        // 用户打开 CFT 后无需手动刷新页面就能补上徽章。
        offlineRetryCount += 1;
        scheduleQueryRetry(Math.min(OFFLINE_RETRY_MAX_MS,
          OFFLINE_RETRY_BASE_MS * Math.pow(2, Math.min(4, offlineRetryCount - 1))));
        renderSelectionBar(anchors, entries);
      } else {
        offlineRetryCount = 0;
        renderSelectionBar(anchors, entries);
      }
    } catch (e) { warn('status query failed', e); }
    finally { querying = false; }
  }

  function scheduleQueryRetry(ms) {
    var at = Date.now() + Math.max(0, ms);
    if (queryRetryTimer) {
      if (queryRetryAt <= at) return; // 已有更早的唤醒：不要被同一批的 15s 冷却推后
      clearTimeout(queryRetryTimer);
    }
    queryRetryAt = at;
    queryRetryTimer = setTimeout(function () {
      queryRetryTimer = 0;
      queryRetryAt = 0;
      scheduleScan();
    }, Math.max(0, ms));
  }

  function scheduleScan() {
    if (scanTimer) return;
    var wait = Math.max(SCAN_DEBOUNCE_MS, lastScanAt + SCAN_MIN_GAP_MS - Date.now());
    scanTimer = setTimeout(function () {
      scanTimer = 0;
      lastScanAt = Date.now();
      void scan();
    }, Math.max(0, wait));
  }

  function viewportChanged() {
    if (!armed) return;
    scheduleScan();
    scheduleViewportAudit();
  }

  // 懒加载图片会不断插入 <img>；这类变更不可能带出模型链接，排扫描只会让长列表越来越卡。
  var IGNORE_TAGS = { IMG: 1, SOURCE: 1, PICTURE: 1, STYLE: 1, SCRIPT: 1, LINK: 1,
                      VIDEO: 1, CANVAS: 1, SVG: 1, PATH: 1, BR: 1 };
  function relevantNode(node) {
    if (!node || node.nodeType !== 1) return false;
    var el = node;
    try {
      if (el.id === FILTER_BAR_ID || el.id === 'cft-quick-panel' || el.id === 'cft-basket-confirm') return false;
      if (el.classList && (el.classList.contains(BADGE_CLASS) || el.classList.contains(PICK_CLASS))) return false;
      var tag = String(el.tagName || '').toUpperCase();
      if (IGNORE_TAGS[tag]) return false;
      // 叶子节点（图片、占位块、文本容器）不可能含模型链接：直接判否，省掉 matches/querySelector
      if (el.childElementCount === 0 && tag !== 'A') return false;
      if (el.matches && el.matches('a[href*="/models/"]')) return true;
      if (el.querySelector && el.querySelector('a[href*="/models/"]')) return true;
    } catch (_) { /* 忽略 */ }
    return false;
  }

  function onMutations(records) {
    try {
      if (document.hidden) return;            // 后台页不排扫描，可见时 visibilitychange 会补一次
      for (var i = 0; i < records.length; i++) {
        var added = records[i].addedNodes;
        for (var j = 0; j < added.length; j++) {
          if (relevantNode(added[j])) { scheduleScan(); return; }
        }
      }
    } catch (e) { warn('onMutations failed', e); }
  }

  function arm() {
    if (armed || !isTarget()) return;
    armed = true;
    ensureCardObserver();
    try {
      observer = new MutationObserver(onMutations);
      observer.observe(document.body, { childList: true, subtree: true });
    } catch (e) { warn('observe failed', e); }
    try {
      document.addEventListener('scroll', viewportChanged, { capture: true, passive: true });
      window.addEventListener('resize', viewportChanged, { passive: true });
    } catch (_) {}
    scheduleScan();
  }

  function disarm() {
    armed = false;
    if (observer) { try { observer.disconnect(); } catch (_) {} observer = null; }
    try {
      document.removeEventListener('scroll', viewportChanged, true);
      window.removeEventListener('resize', viewportChanged);
    } catch (_) {}
    if (auditTimer) { try { clearTimeout(auditTimer); } catch (_) {} auditTimer = 0; }
    clearFilterMarks();
    removeSelectionBar();
    clearAll();
    resetCardObserver();
    if (queryRetryTimer) { clearTimeout(queryRetryTimer); queryRetryTimer = 0; queryRetryAt = 0; }
    lastQueryAt = 0;
    lastQuerySig = '';
    lastQueryOffline = false;
    offlineRetryCount = 0;
    ioSeen = false;
    lastIoAt = 0;
  }

  function routeCheck() {
    var key = routeKey();
    if (key === handledPath) return;
    handledPath = key;
    if (!isTarget()) disarm();
    else if (armed) scheduleScan();   // 列表页之间/搜索筛选切换：复用同一套观察者，只补一轮扫描
    else arm();
    scheduleRouteTimer();
  }

  // 隐藏标签页不跑路径定时器；目标页 1s，非目标页 3s 慢速兜底。
  // 正常 SPA 切换还会被 popstate / Navigation API 立即触发，不必每秒轮询。
  function scheduleRouteTimer() {
    if (routeTimer) return;
    if (document.hidden) return;
    var wait = isTarget() ? ROUTE_CHECK_MS : ROUTE_SLOW_MS;
    routeTimer = setTimeout(function () {
      routeTimer = 0;
      routeCheck();
      scheduleRouteTimer();
    }, wait);
    try { if (routeTimer && routeTimer.unref) routeTimer.unref(); } catch (_) {}
  }

  function stopRouteTimer() {
    if (!routeTimer) return;
    try { clearTimeout(routeTimer); } catch (_) {}
    routeTimer = 0;
  }

  function onRouteEvent() {
    routeCheck();
    scheduleRouteTimer();
  }

  function listSummary() {
    var counts = selectionCounts(lastAnchors, lastEntries || {});
    var urls = [], seen = {};
    for (var i = 0; i < lastAnchors.length; i++) {
      var a = lastAnchors[i];
      var e = a && a.info ? lastEntries[a.info.key] : null;
      if (!e || e.state !== 'not_downloaded') continue;
      if (seen[a.info.key]) continue;
      seen[a.info.key] = 1;
      urls.push(a.info.url);
    }
    return { ok: true, path: pathname(), total: uniqueCards(lastAnchors).size,
      counts: counts, notDownloaded: urls.slice(0, 500),
      today: counts.today || 0, trialPending: counts.trial_pending || 0,
      selected: selectedBasket ? selectedBasket.size : 0,
      offline: lastQueryOffline,
      health: siteHealth() };
  }

  function init() {
    try {
      handledPath = routeKey();
      if (isTarget()) arm();
      try {
        if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.onChanged) {
          chrome.storage.onChanged.addListener(function (changes, area) {
            if (area !== 'local' || !changes || !changes[CACHE_KEY]) return;
            // 缓存始终同步到内存（隐藏标签页切回前台时可直接用最新值），只跳过 DOM 扫描与排队
            cachePromise = MS ? Promise.resolve(MS.sanitizeCache(changes[CACHE_KEY].newValue)) : null;
            if (!isTarget() || document.hidden) return;
            scheduleScan();
          });
        }
      } catch (_) {}
      try {
        document.addEventListener('visibilitychange', function () {
          if (document.hidden) {
            stopRouteTimer();
            if (auditTimer) { try { clearTimeout(auditTimer); } catch (_) {} auditTimer = 0; }
            return;
          }
          onRouteEvent();
          if (armed) {
            scheduleScan();
            scheduleViewportAudit();
          }
        });
      } catch (_) {}
      try { window.addEventListener('popstate', onRouteEvent, { passive: true }); } catch (_) {}
      try {
        if (typeof navigation !== 'undefined' && navigation && navigation.addEventListener) {
          navigation.addEventListener('currententrychange', onRouteEvent);
          navigation.addEventListener('navigatesuccess', onRouteEvent);
        }
      } catch (_) {}
      try {
        if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage) {
          chrome.runtime.onMessage.addListener(function (msg, sender, respond) {
            if (!msg || msg.__cft !== true || msg.to !== 'content' || msg.type !== 'listSummary') return;
            try { respond(listSummary()); } catch (_) {}
            return false;
          });
        }
      } catch (_) {}
      scheduleRouteTimer();
      try { window.__cftListHealth = siteHealth; } catch (_) {}
      window.__cftListStatusReady = true;
    } catch (e) { warn('init failed', e); }
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { parseModelLink: parseModelLink, pageKind: pageKind };
  } else {
    // 与 model-page.js 同一理由：重注入不该再开一套定时器与观察者
    if (window.__cftListStatusInjected) { /* 已注入过，跳过 */ }
    else { window.__cftListStatusInjected = true; init(); }
  }
})();
