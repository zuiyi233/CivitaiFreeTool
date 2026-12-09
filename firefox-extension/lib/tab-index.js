/* CftTabIndex — 只读的「已打开 C 站模型页」索引载荷。
 * 纯逻辑：不碰 DOM、不读页面正文/Cookie/API Key，只使用 tabs 的 title/url/id。
 * 依赖先加载 tabs-common.js（CftTabs.modelLink / candidates / cleanTitle）。
 * 契约见 docs/browser-tabs-bridge.md；URL 与标题在桥侧还会再校验一次。
 */
(function (root) {
  const MAX_ROWS = 2000;
  const MAX_CLOSE_IDS = 500;
  const CLOSE_RESULT_MAX = 200;
  const CIVITAI_RE = /^(www\.)?civitai\.(com|red)$/i;
  const CDN_RE = /^(image|delivery|media)\.civitai\.(com|red)$/i;
  const EXT_VERSION_RE = /^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$/;
  const PROTOCOL = 2;
  const FEATURES = ['media', 'media_ledger', 'close', 'close_queue', 'audit', 'sessions', 'reopen', 'safety'];

  function isCivitaiPage(raw) {
    try {
      const u = new URL(raw);
      if (!['http:', 'https:'].includes(u.protocol) || u.port || u.username || u.password) return false;
      return CIVITAI_RE.test(u.hostname) || CDN_RE.test(u.hostname);
    } catch (_) {
      return false;
    }
  }

  /** 关闭标签页时用的站点判定：比 isCivitaiPage 更窄 —— 不认 CDN 子域，只认 civitai.com / civitai.red（含 www）。 */
  function isCivitaiSite(raw) {
    try {
      const u = new URL(raw);
      if (!['http:', 'https:'].includes(u.protocol) || u.port || u.username || u.password) return false;
      return CIVITAI_RE.test(u.hostname);
    } catch (_) {
      return false;
    }
  }

  /* 关闭/重开指令只认「正整数指令号 + 白名单 tabId」；形状不对就当没收到，绝不部分执行。 */
  function parseCloseCommand(data) {
    const reopen = !!(data && data.tab_reopen && typeof data.tab_reopen === 'object');
    const cmd = reopen ? data.tab_reopen : (data && data.tab_close);
    if (!cmd || typeof cmd !== 'object') return null;
    const id = Number(cmd.id);
    if (!Number.isInteger(id) || id <= 0) return null;
    const seen = new Set();
    const tabIds = [];
    const rows = [];
    if (reopen) {
      const rawRows = Array.isArray(cmd.rows) ? cmd.rows : [];
      for (const item of rawRows) {
        if (!item || typeof item !== 'object') continue;
        const tabId = Number(item.tabId);
        if (!Number.isInteger(tabId) || tabId <= 0) continue;
        const url = String(item.url || '').slice(0, 1000);
        if (!isCivitaiSite(url)) continue;
        if (seen.has(tabId)) continue;
        seen.add(tabId);
        tabIds.push(tabId);
        rows.push({ tabId, url, title: String(item.title || '').slice(0, 300),
          windowId: Number(item.windowId) || 0 });
        if (tabIds.length >= MAX_CLOSE_IDS) break;
      }
    } else {
      const raw = Array.isArray(cmd.tab_ids) ? cmd.tab_ids : [];
      for (const value of raw) {
        if (!Number.isInteger(value) || value <= 0 || seen.has(value)) continue;
        seen.add(value);
        tabIds.push(value);
        if (tabIds.length >= MAX_CLOSE_IDS) break;
      }
    }
    if (!tabIds.length) return null;
    return { id, tabIds, rows, kind: reopen ? 'reopen' : 'close', force: cmd.force === true };
  }

  /* 回执只带 tabId 与原因常量，不回传标题/URL：桥不需要，也不该多存一份页面信息。 */
  function sanitizeCommandResult(result) {
    if (!result || typeof result !== 'object') return null;
    const id = Number(result.id);
    if (!Number.isInteger(id) || id <= 0) return null;
    const plain = (list) => (Array.isArray(list) ? list : []).slice(0, CLOSE_RESULT_MAX)
      .filter((v) => Number.isInteger(v) && v > 0);
    const paired = (list) => (Array.isArray(list) ? list : []).slice(0, CLOSE_RESULT_MAX)
      .map((item) => {
        const tabId = item && Number.isInteger(item.tabId) && item.tabId > 0 ? item.tabId : null;
        if (tabId === null) return null;
        return { tabId, reason: String((item && item.reason) || '').slice(0, 40) };
      })
      .filter(Boolean);
    return { id, closed: plain(result.closed), skipped: paired(result.skipped),
      failed: paired(result.failed), opened: plain(result.opened) };
  }

  function buildPayload(tabs, opts) {
    const list = Array.isArray(tabs) ? tabs : [];
    const byTab = new Map();
    for (const tab of list) {
      if (tab && typeof tab.id === 'number') byTab.set(tab.id, tab);
    }
    const rows = root.CftTabs && typeof root.CftTabs.candidates === 'function'
      ? root.CftTabs.candidates(list) : [];
    const items = [];
    for (const row of rows) {
      if (items.length >= MAX_ROWS) break;
      const tab = byTab.get(row.tabId) || {};
      items.push({
        tabId: row.tabId,
        tabIds: Array.isArray(row.tabIds) && row.tabIds.length ? row.tabIds : [row.tabId],
        windowId: row.windowId,
        title: row.title,
        url: row.url,
        modelId: row.id,
        versionId: row.version || '',
        active: !!tab.active,
        pinned: !!tab.pinned,
        audible: !!tab.audible,
        discarded: !!tab.discarded,
        copies: row.copies || 1,
      });
    }
    // 图片/帖子页单独成表：不混进模型行，旧桌面端忽略 media 也不会把图片当模型。
    const mediaRows = root.CftTabs && typeof root.CftTabs.mediaCandidates === 'function'
      ? root.CftTabs.mediaCandidates(list) : [];
    const media = [];
    for (const row of mediaRows) {
      if (media.length >= MAX_ROWS) break;
      const tab = byTab.get(row.tabId) || {};
      media.push({
        tabId: row.tabId,
        tabIds: Array.isArray(row.tabIds) && row.tabIds.length ? row.tabIds : [row.tabId],
        windowId: row.windowId,
        title: row.title,
        url: row.url,
        kind: row.kind,
        imageId: row.kind === 'image' ? row.id : '',
        postId: row.kind === 'post' ? row.id : '',
        active: !!tab.active,
        pinned: !!tab.pinned,
        audible: !!tab.audible,
        discarded: !!tab.discarded,
        copies: row.copies || 1,
      });
    }
    const windowIds = new Set();
    let civitai = 0, discarded = 0;
    for (const tab of list) {
      if (!tab) continue;
      if (typeof tab.windowId === 'number') windowIds.add(tab.windowId);
      if (isCivitaiPage(tab.url)) civitai++;
      if (tab.discarded) discarded++;
    }
    return {
      v: 1,
      protocol: PROTOCOL,
      features: FEATURES.slice(),
      source: (opts && opts.source) || 'chrome-extension',
      ext_version: (() => {
        const value = String((opts && opts.extVersion) || '').slice(0, 32);
        return EXT_VERSION_RE.test(value) ? value : '';
      })(),
      at: Date.now(),
      counts: {
        tabs: list.length,
        civitai,
        models: rows.length,
        media: media.length,
        images: mediaRows.filter((row) => row.kind === 'image').length,
        posts: mediaRows.filter((row) => row.kind === 'post').length,
        windows: windowIds.size,
        discarded,
      },
      tabs: items,
      media,
      ...(opts && opts.commandResult
        ? (() => {
          const cleaned = sanitizeCommandResult(opts.commandResult);
          return cleaned ? { command_result: cleaned } : {};
        })()
        : {}),
    };
  }

  root.CftTabIndex = {
    buildPayload, isCivitaiPage, isCivitaiSite, parseCloseCommand, sanitizeCommandResult,
    MAX_ROWS, MAX_CLOSE_IDS,
  };
})(globalThis);
