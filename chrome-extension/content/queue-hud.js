// CFT content/queue-hud.js —— C 站页面常驻下载队列 HUD。
// 只读展示 CFT 队列摘要（文件名/进度）；轮询在隐藏标签页完全停止，多个标签由后台 1.5s 合并缓存。
(function () {
  'use strict';
  if (window.__cftQueueHudInjected) return;
  window.__cftQueueHudInjected = true;

  var HUD_ID = 'cft-queue-hud';
  var COLLAPSE_KEY = 'cftQueueHudCollapsedV1';
  var POLL_ACTIVE_MS = 4000;
  var POLL_IDLE_MS = 20000;
  var POLL_OFFLINE_MS = 15000;
  var STATUS_TEXT = { pending: '排队', downloading: '下载中', retrying: '重试中', paused: '已暂停' };

  var root = null;
  var head = null;
  var dot = null;
  var titleEl = null;
  var metaEl = null;
  var bodyEl = null;
  var listEl = null;
  var footEl = null;
  var noteEl = null;
  var openBtn = null;
  var refreshBtn = null;
  var timer = 0;
  var inFlight = false;
  var collapsed = true;
  var lastData = null;
  var lastAt = 0;
  var armed = false;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function fmtSize(bytes) {
    var n = Number(bytes) || 0;
    if (n <= 0) return '';
    if (n >= 1073741824) return (n / 1073741824).toFixed(1) + ' GB';
    return Math.round(n / 1048576) + ' MB';
  }

  function clock(ts) {
    try {
      var d = new Date(ts);
      var hh = String(d.getHours()).padStart(2, '0');
      var mm = String(d.getMinutes()).padStart(2, '0');
      var ss = String(d.getSeconds()).padStart(2, '0');
      return hh + ':' + mm + ':' + ss;
    } catch (_) { return ''; }
  }

  function saveCollapsed() {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        var o = {}; o[COLLAPSE_KEY] = collapsed === true;
        chrome.storage.local.set(o, function () { try { void chrome.runtime.lastError; } catch (_) {} });
      }
    } catch (_) {}
  }

  function loadCollapsed(cb) {
    try {
      if (typeof chrome === 'undefined' || !chrome.storage || !chrome.storage.local) { cb(true); return; }
      chrome.storage.local.get(COLLAPSE_KEY, function (raw) {
        try { void chrome.runtime.lastError; } catch (_) {}
        cb(!(raw && raw[COLLAPSE_KEY] === false));
      });
    } catch (_) { cb(true); }
  }

  function sendBg(type, payload) {
    return new Promise(function (resolve) {
      var done = false;
      var t = setTimeout(function () { if (!done) { done = true; resolve(null); } }, 6000);
      try {
        if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.sendMessage) {
          clearTimeout(t); resolve(null); return;
        }
        chrome.runtime.sendMessage({ __cft: true, to: 'bg', type: type, payload: payload || {} }, function (r) {
          if (done) return;
          done = true; clearTimeout(t);
          try { void chrome.runtime.lastError; } catch (_) {}
          resolve(r || null);
        });
      } catch (_) { if (!done) { done = true; clearTimeout(t); resolve(null); } }
    });
  }

  function ensureDom() {
    if (root && root.isConnected) return root;
    if (!document.body) return null;
    root = document.getElementById(HUD_ID);
    if (!root) {
      root = el('section', 'cft-queue-hud');
      root.id = HUD_ID;
      root.setAttribute('role', 'complementary');
      root.setAttribute('aria-label', 'CFT 下载队列');
      head = el('button', 'cft-hud-head');
      head.type = 'button';
      head.setAttribute('aria-expanded', 'false');
      head.title = 'CivitaiFreeTool 下载队列（点击展开/收起）';
      dot = el('span', 'cft-hud-dot');
      dot.setAttribute('aria-hidden', 'true');
      titleEl = el('span', 'cft-hud-title', 'CFT 队列…');
      metaEl = el('span', 'cft-hud-meta', '');
      head.appendChild(dot); head.appendChild(titleEl); head.appendChild(metaEl);
      head.addEventListener('click', function () {
        collapsed = !collapsed;
        saveCollapsed();
        render();
        if (!collapsed) void refresh(false);
        schedule();
      });
      bodyEl = el('div', 'cft-hud-body');
      listEl = el('div', 'cft-hud-list');
      footEl = el('div', 'cft-hud-foot');
      noteEl = el('div', 'cft-hud-note');
      var actions = el('div', 'cft-hud-actions');
      openBtn = el('button', 'cft-hud-open', '打开 CFT');
      openBtn.type = 'button';
      openBtn.addEventListener('click', function () {
        void sendBg('openCft', {}).then(function (r) {
          if (!r || r.ok !== true) {
            noteEl.textContent = (r && r.msg) ? ('打开失败：' + r.msg) : 'CFT 未响应，请先启动桌面端';
            noteEl.hidden = false;
          }
        });
      });
      refreshBtn = el('button', 'cft-hud-refresh', '刷新');
      refreshBtn.type = 'button';
      refreshBtn.addEventListener('click', function () { void refresh(true); });
      actions.appendChild(openBtn); actions.appendChild(refreshBtn);
      bodyEl.appendChild(actions);
      bodyEl.appendChild(listEl);
      bodyEl.appendChild(footEl);
      bodyEl.appendChild(noteEl);
      root.appendChild(head);
      root.appendChild(bodyEl);
      document.body.appendChild(root);
    } else {
      // 复用已存在节点（重复注入/页面重建）
      head = root.querySelector('.cft-hud-head');
      dot = root.querySelector('.cft-hud-dot');
      titleEl = root.querySelector('.cft-hud-title');
      metaEl = root.querySelector('.cft-hud-meta');
      bodyEl = root.querySelector('.cft-hud-body');
      listEl = root.querySelector('.cft-hud-list');
      footEl = root.querySelector('.cft-hud-foot');
      noteEl = root.querySelector('.cft-hud-note');
      openBtn = root.querySelector('.cft-hud-open');
      refreshBtn = root.querySelector('.cft-hud-refresh');
    }
    return root;
  }

  function activeCount(data) {
    var counts = (data && data.counts) || {};
    return (counts.pending || 0) + (counts.downloading || 0) + (counts.retrying || 0) + (counts.paused || 0);
  }

  function headSummary(data) {
    if (!data || data.ok !== true) return { cls: 'offline', text: 'CFT 离线', meta: '未连接' };
    var counts = data.counts || {};
    var tasks = Array.isArray(data.tasks) ? data.tasks : [];
    var active = activeCount(data);
    if (active > 0) {
      var dl = tasks.filter(function (t) { return t && t.status === 'downloading'; });
      var pct = '';
      if (dl.length) {
        var sum = 0;
        dl.forEach(function (t) { sum += Number(t.progress) || 0; });
        pct = ' · ' + Math.round(sum / dl.length) + '%';
      }
      return { cls: 'active', text: 'CFT 下载中 ' + active + pct, meta: dl.length && dl[0].speed ? (fmtSize(dl[0].speed) + '/s') : '' };
    }
    if ((counts.error || 0) > 0) return { cls: 'warn', text: 'CFT 队列空闲', meta: '失败 ' + counts.error };
    return { cls: 'idle', text: 'CFT 队列空闲', meta: '0 活动' };
  }

  function render() {
    ensureDom();
    if (!root) return;
    root.classList.toggle('collapsed', collapsed === true);
    var sum = headSummary(lastData);
    root.dataset.state = sum.cls;
    dot.className = 'cft-hud-dot ' + sum.cls;
    titleEl.textContent = sum.text;
    metaEl.textContent = sum.meta;
    head.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    bodyEl.hidden = collapsed === true;
    if (collapsed) return;

    var data = lastData;
    var tasks = (data && data.ok === true && Array.isArray(data.tasks)) ? data.tasks : [];
    listEl.replaceChildren();
    if (!data) {
      listEl.appendChild(el('div', 'cft-hud-empty', '正在查询 CFT 队列…'));
    } else if (data.ok !== true) {
      listEl.appendChild(el('div', 'cft-hud-empty', '未连接 CFT（' + (data.error || '桌面端未运行') + '）。启动桌面端后会自动恢复。'));
    } else if (!tasks.length) {
      listEl.appendChild(el('div', 'cft-hud-empty', '当前没有排队或下载中的任务。'));
    } else {
      tasks.slice(0, 6).forEach(function (t) {
        var row = el('div', 'cft-hud-task');
        row.dataset.taskId = t.id || '';
        var top = el('div', 'cft-hud-task-top');
        var name = el('span', 'cft-hud-file', t.filename || '下载任务');
        name.title = t.filename || '下载任务';
        var st = el('span', 'cft-hud-state', STATUS_TEXT[t.status] || t.status || '');
        top.appendChild(name); top.appendChild(st);
        row.appendChild(top);
        var bar = el('div', 'cft-hud-bar');
        var fill = el('span', 'cft-hud-fill');
        var pct = Math.max(0, Math.min(100, Math.round(Number(t.progress) || 0)));
        fill.style.width = pct + '%';
        bar.appendChild(fill);
        row.appendChild(bar);
        var detail = [];
        if (t.status === 'downloading') {
          detail.push(pct + '%');
          if (t.downloaded && t.total) detail.push(fmtSize(t.downloaded) + ' / ' + fmtSize(t.total));
          if (t.speed) detail.push(fmtSize(t.speed) + '/s');
        } else if (t.status === 'error' && t.error) {
          detail.push(t.error);
        } else {
          detail.push(STATUS_TEXT[t.status] || t.status || '');
        }
        var meta = el('div', 'cft-hud-task-meta', detail.join(' · '));
        row.appendChild(meta);
        if (t.status === 'downloading' || t.status === 'paused') row.setAttribute('aria-label', (t.filename || '下载任务') + ' ' + (STATUS_TEXT[t.status] || ''));
        listEl.appendChild(row);
      });
      if (tasks.length > 6) listEl.appendChild(el('div', 'cft-hud-empty', '还有 ' + (tasks.length - 6) + ' 个任务未显示'));
    }
    var c = (data && data.counts) || {};
    footEl.textContent = data && data.ok === true
      ? ('排队 ' + (c.pending || 0) + ' · 下载 ' + (c.downloading || 0) + ' · 暂停 ' + (c.paused || 0)
        + ' · 失败 ' + (c.error || 0) + ' · 最近完成 ' + (c.done || 0) + (lastAt ? ' · 更新 ' + clock(lastAt) : ''))
      : '';
    if (data && data.ok === true) {
      noteEl.hidden = true;
      noteEl.textContent = '';
    }
  }

  function clearTimer() {
    if (timer) { clearTimeout(timer); timer = 0; }
  }

  function schedule() {
    clearTimer();
    if (!armed || document.hidden) return;
    var delay = POLL_IDLE_MS;
    if (lastData && lastData.ok !== true) delay = POLL_OFFLINE_MS;
    else if (activeCount(lastData) > 0 || !collapsed) delay = POLL_ACTIVE_MS;
    timer = setTimeout(function () {
      timer = 0;
      void refresh(false);
    }, delay);
  }

  async function refresh(force) {
    if (inFlight) return;
    if (document.hidden) return;
    inFlight = true;
    try {
      var r = await sendBg('queueHudQuery', force ? { force: true } : {});
      lastAt = Date.now();
      lastData = r && typeof r === 'object' ? r : { ok: false, offline: true, error: '扩展后台未响应', tasks: [], counts: {} };
      render();
    } finally {
      inFlight = false;
      schedule();
    }
  }

  function arm() {
    if (armed) return;
    armed = true;
    if (document.hidden) return;
    ensureDom();
    render();
    void refresh(false);
  }

  function disarm() {
    armed = false;
    clearTimer();
  }

  function init() {
    loadCollapsed(function (isCollapsed) {
      collapsed = isCollapsed !== false;
      // 后台/隐藏标签页不建 DOM、不轮询；切到前台由 visibilitychange 补挂
      if (document.hidden) return;
      ensureDom();
      render();
      arm();
    });
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) { disarm(); return; }
      arm();
      if (Date.now() - lastAt > 2000) void refresh(false);
    });
    window.addEventListener('focus', function () {
      if (!document.hidden && Date.now() - lastAt > 3000) void refresh(false);
    });
    window.addEventListener('pagehide', disarm);
    window.addEventListener('pageshow', function () { if (!document.hidden) arm(); });
    window.__cftQueueHudReady = true;
  }

  if (document.body) init();
  else {
    try { document.addEventListener('DOMContentLoaded', init, { once: true }); } catch (_) { init(); }
  }
})();