// 页面脚本自检 + 错误上报：放在每个内容脚本列表的最前面。
// 为什么需要：内容脚本被静默杀掉/某个文件解析失败时（例如重复注入撞顶层 const），
// 页面看起来正常，只有浏览器扩展错误页里才有线索。guard 在隔离世界里最早注册错误监听，
// 并回答弹层的 pageHealth 探针，让「脚本没生效」变成可见、可操作的状态。
// 约束：顶层只允许 IIFE（注入文件重复求值必须幂等），不读页面正文、不上报 URL 之外的站点数据。
(function () {
  'use strict';

  if (window.__cftGuardInstalled) return;
  window.__cftGuardInstalled = true;

  var MAX_ERRORS = 20;
  var REPORT_MIN_MS = 60 * 1000; // 同一模块同一条错误 1 分钟最多报一次
  var errors = [];
  var lastReport = {};

  function manifestVersion() {
    try { return String(chrome.runtime.getManifest().version || ''); } catch (_) { return ''; }
  }

  // 个人主页模型列表：/user/<名字> 与 /user/<名字>/models；排除 /user/account 等站点保留路径
  var USER_RESERVED_SEGMENT = /^(?:account|settings|history|transactions|memberships|notifications|security|apps|rewards|referrals)$/i;
  function isUserProfilePath(p) {
    var m = /^\/user\/([^/]+)(?:\/models)?\/?$/.exec(String(p || ''));
    if (!m) return false;
    var name = m[1];
    try { name = decodeURIComponent(name); } catch (_) { /* 保留原样 */ }
    return !USER_RESERVED_SEGMENT.test(name);
  }

  function pageKind() {
    var p = String((window.location && window.location.pathname) || '');
    if (/^\/(search\/)?models\/?$/.test(p) || isUserProfilePath(p)) return 'list';
    if (/^\/models\/[1-9]\d*/.test(p)) return 'model';
    if (/^\/images\//.test(p)) return 'images';
    if (/^\/posts\//.test(p)) return 'posts';
    return 'other';
  }

  function moduleOf(source) {
    var s = String(source || '');
    var i = s.lastIndexOf('/');
    return i >= 0 ? s.slice(i + 1) : (s || 'page');
  }

  function clean(text, max) {
    return String(text || '').replace(/\s+/g, ' ').trim().slice(0, max || 300);
  }

  function report(entry) {
    var stamp = Date.now();
    var sig = (entry.module || '') + '|' + entry.kind + '|' + entry.message;
    if (lastReport[sig] && stamp - lastReport[sig] < REPORT_MIN_MS) return;
    lastReport[sig] = stamp;
    try {
      chrome.runtime.sendMessage({ __cft: true, to: 'bg', type: 'contentError', payload: entry },
        function () { try { void chrome.runtime.lastError; } catch (_) {} });
    } catch (_) { /* 扩展上下文失效时只留内存 */ }
  }

  function record(entry) {
    try {
      entry.at = Date.now();
      entry.kind = entry.kind || 'error';
      entry.message = clean(entry.message, 400);
      entry.stack = clean(entry.stack, 1200) || undefined;
      entry.module = clean(entry.module || moduleOf(entry.source), 80);
      entry.path = pageKind() + ':' + clean((window.location && window.location.pathname) || '', 120);
      errors.unshift(entry);
      if (errors.length > MAX_ERRORS) errors.length = MAX_ERRORS;
      report(entry);
    } catch (_) { /* 忽略 */ }
  }

  try {
    window.addEventListener('error', function (event) {
      if (!event) return;
      var target = event.target;
      // 资源加载失败（img/script）不是脚本异常，别把每张坏图都算成页面脚本错误
      if (target && target !== window && target.tagName) return;
      record({
        kind: 'error',
        message: event.message || (event.error && event.error.message) || 'script error',
        source: event.filename || '',
        line: event.lineno || 0,
        column: event.colno || 0,
        stack: (event.error && event.error.stack) || '',
      });
    }, true);
    window.addEventListener('unhandledrejection', function (event) {
      var reason = event && event.reason;
      record({
        kind: 'unhandledrejection',
        message: (reason && (reason.message || reason.stack)) || String(reason || 'unhandled rejection'),
        stack: (reason && reason.stack) || '',
      });
    });
  } catch (_) { /* 忽略 */ }

  function has(fn) {
    try { return typeof fn === 'function'; } catch (_) { return false; }
  }

  function health() {
    var CFT = globalThis.CFT || {};
    var kind = pageKind();
    return {
      ok: true,
      version: manifestVersion(),
      kind: kind,
      path: String((window.location && window.location.pathname) || ''),
      ready: {
        util: !!(CFT.util && has(CFT.util.formatDateTime)),
        log: !!(CFT.log && has(CFT.log.log)),
        modelStatus: !!(CFT.modelStatus && has(CFT.modelStatus.labelOf)),
        modelPage: window.__cftModelPageReady === true,
        listStatus: window.__cftListStatusReady === true,
        imageBadge: window.__cftImageBadgeReady === true,
        queueHud: window.__cftQueueHudReady === true,
      },
      site: (function () {
        try { return typeof window.__cftListHealth === 'function' ? window.__cftListHealth() : null; }
        catch (_) { return null; }
      })(),
      errors: errors.slice(0, 5),
    };
  }

  try {
    chrome.runtime.onMessage.addListener(function (msg, sender, respond) {
      if (!msg || msg.__cft !== true || msg.to !== 'content' || msg.type !== 'pageHealth') return;
      try { respond(health()); } catch (_) { /* 忽略 */ }
      return false;
    });
  } catch (_) { /* 忽略 */ }
})();
