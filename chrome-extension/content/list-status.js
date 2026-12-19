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
  var SCAN_MIN_GAP_MS = 700;      // 两次扫描的最小间隔：滚动/懒加载再密也不超过约 1.4 次/秒
  var IO_TRUST_FRAMES = 1;        // IO 至少回调过一次后，observed 且不在 nearCards 的卡片直接视为视口外
  var SCAN_SLOW_MS = 120;         // 单次扫描同步段超过这个时长就记一条诊断日志（30s 最多一条）
  var PERF_LOG_GAP_MS = 30000;
  var FILTERS = [
    { key: 'all', label: '全部' },
    { key: 'not_downloaded', label: '未下载' },
    { key: 'downloaded', label: '已下载' },
    { key: 'update_available', label: '有更新' }
  ];
  var FILTER_BAR_ID = 'cft-selection-bar';
  var FILTER_HIDDEN_CLASS = 'cft-filtered-out';
  var selectionFilter = 'all';
  var ioSeen = false;      // IntersectionObserver 是否至少回调过一次（信任 nearCards 的前提）
  var lastIoAt = 0;        // 最近一次 IO 回调时间：滚动后 400ms 内 IO 已回报就不再强制读几何
  var auditTimer = 0;      // 视口几何兜底审计
  var selectionBar = null;
  var sendingBatch = false;    // 本页未下载批量提交进行中
  var refreshingStatus = false; // 手动重查进行中
  var barNoteTimer = 0;
  var lastAnchors = [], lastEntries = {};

  function uniqueCards(anchors) {
    var cards = new Map();
    for (var i = 0; i < anchors.length; i++) {
      var card = anchors[i] && anchors[i].card;
      if (!card) continue;
      if (!cards.has(card)) cards.set(card, anchors[i].info);
    }
    return cards;
  }

  function selectionCounts(anchors, entries) {
    var counts = { all: 0, not_downloaded: 0, downloaded: 0, update_available: 0, unknown: 0 };
    var cards = uniqueCards(anchors);
    cards.forEach(function (info) {
      counts.all++;
      var entry = info ? entries[info.key] : null;
      var state = entry && entry.state;
      if (state && Object.prototype.hasOwnProperty.call(counts, state)) counts[state]++;
      else counts.unknown++;
    });
    return counts;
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
    selectionBar.title = counts.unknown
      ? '有 ' + counts.unknown + ' 个模型状态未知，不计入筛选；滚动到附近会继续查询'
      : '按本机 CFT 的下载状态筛选当前模型列表；右侧可重查本页或发送未下载';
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
      renderSelectionBar(lastAnchors, lastEntries);
      var extra = infos.length > capped.length
        ? '（本页共 ' + infos.length + ' 个，先查前 ' + capped.length + ' 个）' : '';
      setBarNote(offline ? '重查未完成：CFT 未连接或未响应' : ('已重查 ' + done + ' 个模型' + extra));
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

  function applySelectionFilter(anchors, entries) {
    var cards = uniqueCards(anchors || []);
    cards.forEach(function (info, card) {
      var entry = info ? entries[info.key] : null;
      var state = entry && entry.state;
      var show = selectionFilter === 'all' || state === selectionFilter;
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

      var sendBtn = document.createElement('button');
      sendBtn.type = 'button';
      sendBtn.className = 'cft-bar-send';
      sendBtn.setAttribute('data-cft-send', '1');
      sendBtn.title = '把本页“未下载”的模型一次提交给 CFT（按当前列表缓存判断，可能不是最新）';
      sendBtn.textContent = '发送未下载';
      sendBtn.hidden = true;
      sendBtn.addEventListener('click', function () { sendNotDownloaded(); });
      selectionBar.appendChild(sendBtn);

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

  function pageKind(path) {
    var p = String(path || '');
    if (p === '/models' || p === '/models/') return 'list';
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
      card.__cftListBadge = b;
    }
    b.__cftOwnerCard = card;
    if (key) b.dataset.cftKey = key;
    if (modelId) b.dataset.cftModelId = modelId;
    // 先填文本与基础样式再做可见性判定：新徽章宽高为 0 会被误判成“放不下”而永远退回绝对定位
    var text = lab.badge + ' ' + lab.short;
    if (b.textContent !== text) b.textContent = text;
    b.title = lab.title || lab.text;
    b.className = BADGE_CLASS + ' dl-' + lab.state + (lab.offline ? ' offline' : '');
    var inline = placeBadge(card, b);
    var nextClass = BADGE_CLASS + (inline ? ' inline' : '') + ' dl-' + lab.state
      + (lab.offline ? ' offline' : '');
    if (b.className !== nextClass) b.className = nextClass;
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

  function dropExtraBadges(host, keep, modelId) {
    try {
      var nodes = host.querySelectorAll('.' + BADGE_CLASS);
      for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        if (node === keep) continue;
        var nodeModel = node.dataset && node.dataset.cftModelId;
        // 同一张卡片上的另一个模型（不同 modelId）不动；同一模型的 version/model 两种 key 只留一枚
        if (nodeModel && modelId && nodeModel !== modelId) continue;
        var owner = node.__cftOwnerCard || null;
        try { node.remove(); } catch (_) {}
        if (owner) {
          if (owner.__cftListBadge === node) owner.__cftListBadge = null;
          clearCardPosition(owner);
        }
      }
    } catch (_) { /* 忽略 */ }
  }

  function applyEntries(anchors, entries) {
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
    if (!anchors.length) return;
    ensureSelectionBar();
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
    applyEntries(anchors, entries);
    applySelectionFilter(anchors, entries);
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
      if (result && result.ok === true && result.byKey) {
        for (var k in result.byKey) if (result.byKey[k]) entries[k] = result.byKey[k];
        lastEntries = entries;
        applyEntries(anchors, entries);
        applySelectionFilter(anchors, entries);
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
      if (el.id === FILTER_BAR_ID) return false;
      if (el.classList && el.classList.contains(BADGE_CLASS)) return false;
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
    ioSeen = false;
    lastIoAt = 0;
  }

  function routeCheck() {
    var p = pathname();
    if (p === handledPath) return;
    handledPath = p;
    if (isTarget()) arm(); else disarm();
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
      counts: counts, notDownloaded: urls.slice(0, 500) };
  }

  function init() {
    try {
      handledPath = pathname();
      if (isTarget()) arm();
      try {
        if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.onChanged) {
          chrome.storage.onChanged.addListener(function (changes, area) {
            if (area !== 'local' || !changes || !changes[CACHE_KEY]) return;
            // 非目标页/隐藏标签页只更新内存缓存，不扫描 DOM、不排队
            if (!isTarget() || document.hidden) return;
            cachePromise = MS ? Promise.resolve(MS.sanitizeCache(changes[CACHE_KEY].newValue)) : null;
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
