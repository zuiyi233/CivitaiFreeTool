/* 应用状态自检、脱敏备份与恢复；恢复必须二次确认。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const list = (v) => Array.isArray(v) ? v : [];
  const tr = (key, fallback) => {
    const value = window.CFTI18n && typeof window.CFTI18n.t === "function"
      ? window.CFTI18n.t(key) : "";
    return value && value !== key ? value : (fallback || key);
  };
  const fmtBytes = (n) => {
    const value = Number(n || 0);
    if (!value) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = value;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : Math.round(v)) + " " + units[i];
  };
  const clock = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  };
  const clampNum = (value, fallback, lo, hi) => {
    const n = Math.round(Number(value));
    return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : fallback;
  };

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st._archiveListener) {
      try { window.removeEventListener("cft-archive-changed", st._archiveListener); } catch (_) { }
    }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function auditHtml(st) {
    const a = st.audit;
    if (st.auditError) return '<div class="appst-error">' + escText(st.auditError) + '</div>';
    if (!a) return '<div class="appst-note">正在读取状态文件…</div>';
    const s = a.summary || {};
    const db = a.sqlite || {};
    const rows = list(a.files).map((row) => {
      const good = row.valid === true;
      const bad = row.valid === false;
      const badge = bad ? '<span class="appst-badge bad">无效</span>'
        : (good ? '<span class="appst-badge ok">有效</span>' : '<span class="appst-badge dim">缺失</span>');
      const backup = row.backup_valid === true
        ? '<span class="appst-badge ok">.bak 可恢复</span>'
        : (row.backup_available ? '<span class="appst-badge bad">.bak 无效</span>' : "");
      return '<div class="appst-row"><span class="appst-name">' + escText(row.label || row.name) +
        '<small>' + escText(row.name) + '</small></span>' +
        '<span class="appst-dim">' + (row.exists ? fmtBytes(row.size) : "缺失") + "</span>" +
        badge + backup + "</div>";
    }).join("");
    return '<div class="appst-summary">' +
      '<span class="appst-stat ok">有效 <b>' + Number(s.ok || 0) + "</b></span>" +
      '<span class="appst-stat">缺失 <b>' + Number(s.missing || 0) + "</b></span>" +
      (Number(s.invalid || 0) ? '<span class="appst-stat bad">无效 <b>' + Number(s.invalid) + "</b></span>" : "") +
      (Number(s.recoverable || 0) ? '<span class="appst-stat warn">可恢复 <b>' + Number(s.recoverable) + "</b></span>" : "") +
      "</div>" +
      '<div class="appst-db">资源库：' +
        (db.exists ? ("完整性 " + escText(db.integrity || "unknown") + " · " +
          Number(db.items || 0) + " 条媒体 · " + Number(db.tags || 0) + " 个标签")
          : "尚未建立") + "</div>" +
      '<div class="appst-list">' + rows + "</div>" +
      (list(a.warnings).length ? '<div class="appst-warn">' + list(a.warnings).slice(0, 8).map(escText).join("<br/>") + "</div>" : "");
  }

  function previewHtml(st) {
    if (!st.preview) return "";
    const p = st.preview;
    const sel = st.restoreSel || new Set();
    const rows = list(p.files).map((row) => {
      const name = String(row.name || "");
      return '<label class="appst-row appst-check"><input type="checkbox" data-app-restore="' +
        escText(name) + '"' + (sel.has(name) ? " checked" : "") + '/><span class="appst-name">' +
        escText(row.label || row.name) + "<small>" + escText(row.name) + "</small></span>" +
        '<span class="appst-dim">' + fmtBytes(row.size) + "</span>" +
        '<span class="appst-dim">' + (row.current_exists ? "本机已有，将先备份" : "本机新增") +
        "</span></label>";
    }).join("");
    const redacted = list(p.redacted_keys);
    return '<div class="appst-preview"><strong>恢复预览</strong>' +
      '<div class="appst-dim">' + escText(p.zip || st.zip) + "</div>" +
      (redacted.length ? '<div class="appst-note">脱敏密钥：' + redacted.map(escText).join("、") +
        "；默认保留本机当前值。</div>" : "") +
      '<div class="appst-dim">已选 ' + sel.size + " / " + list(p.files).length +
        " 个文件；默认不恢复 user_config.json，避免覆盖本机设置。</div>" +
      '<div class="appst-list">' + rows + "</div>" +
      '<label class="appst-check"><input type="checkbox" data-app-keep' + (st.keepSecrets ? " checked" : "") +
        "/>保留本机当前 API Key / webhook 地址与密钥 / 代理凭据 / 百度翻译密钥</label>" +
      '<div class="appst-actions"><button class="btn" type="button" data-app-act="restore-all">全选</button>' +
        '<button class="btn" type="button" data-app-act="restore-none">清空</button>' +
        '<button class="btn btn-danger" type="button" data-app-act="restore-yes"'
        + (st.busy || !sel.size ? " disabled" : "") + ">确认恢复</button>" +
        '<button class="btn" type="button" data-app-act="restore-cancel">取消</button></div></div>';
  }

  function exportConfirmHtml(st) {
    if (!st.pendingExport) return "";
    return '<div class="appst-confirm" role="alert"><span>目标备份已存在，确认覆盖？</span>' +
      '<button class="btn btn-danger" type="button" data-app-act="export-yes">确认覆盖</button>' +
      '<button class="btn" type="button" data-app-act="export-cancel">取消</button></div>';
  }

  function storageHtml(st) {
    if (st.storageError) return '<div class="appst-error">' + escText(st.storageError) + "</div>";
    if (!st.storage) {
      return '<p class="appst-note">统计模型、媒体、缓存、应用状态与备份占用；只读，不删除、不移动。</p>' +
        '<div class="appst-actions"><button class="btn btn-primary" type="button" data-app-act="storage-run"' +
          (st.storageBusy ? " disabled" : "") + ">" + (st.storageBusy ? "正在统计…" : "生成报告") +
        "</button></div>";
    }
    const t = st.storage.totals || {};
    const s = st.storage.sections || {};
    const models = s.models || {}, media = s.media || {}, caches = s.caches || {};
    const state = s.state || {}, backups = s.backups || {};
    const unused = st.storage.unused || {};
    const card = (label, bytes, meta) => '<div class="appst-storage-card"><span>' + escText(label) +
      "</span><b>" + fmtBytes(bytes) + "</b>" + (meta ? '<span class="appst-dim">' + escText(meta) + "</span>" : "") + "</div>";
    const modelMeta = models.scanned
      ? Number(models.count || 0) + " 个文件" + (list(models.by_type).length
        ? " · " + list(models.by_type).slice(0, 2).map((x) => (x.type || "未知") + " " + fmtBytes(x.bytes)).join("、") : "")
      : "尚未扫描";
    const mediaMeta = media.available
      ? Number(media.count || 0) + " 条 · 缺失 " + Number((media.missing || {}).count || 0) + " 条"
      : "尚未建立";
    const cacheRows = list(caches.items).map((c) => '<div class="appst-row">' +
      '<span class="appst-name">' + escText(c.label || c.path) + "<small>" + escText(c.path) + "</small></span>" +
      '<span class="appst-dim">' + fmtBytes(c.bytes) + "</span>" +
      (c.truncated ? '<span class="appst-badge bad">已截断</span>' : "") + "</div>").join("");
    const largest = list(st.storage.largest).map((f) => '<div class="appst-row">' +
      '<span class="appst-name">' + escText(f.name || f.filename || f.path) + "<small>" + escText(f.path) + "</small></span>" +
      '<span class="appst-dim">' + fmtBytes(f.size) + "</span>" +
      '<span class="appst-badge dim">' + escText(f.kind || "") + "</span></div>").join("");
    const unusedLine = unused.available
      ? "未使用模型：" + Number(unused.count || 0) + " 个 · " + fmtBytes(unused.bytes) +
        (unused.reliable ? "" : "（结论不完整，仅作参考）")
      : "未使用模型：未计算";
    return '<div class="appst-storage-grid">' +
        card("总占用", t.bytes) +
        card("模型", t.models, modelMeta) +
        card("媒体", t.media, mediaMeta) +
        card("缓存", t.caches) +
        card("应用状态", t.state) +
        card("备份", t.backups, Number(backups.count || 0) + " 个") +
      "</div>" +
      '<div class="appst-dim">' + escText(unusedLine) + "</div>" +
      (list(unused.notes).length ? '<div class="appst-warn">' + list(unused.notes).map(escText).join("<br/>") + "</div>" : "") +
      '<div class="appst-dim">缓存明细</div><div class="appst-list">' +
        (cacheRows || '<div class="appst-dim">没有可统计的缓存目录。</div>') + "</div>" +
      (largest ? '<div class="appst-dim">最大文件（模型与媒体，前 20）</div><div class="appst-list">' + largest + "</div>" : "") +
      '<div class="appst-actions"><button class="btn" type="button" data-app-act="storage-run"' +
        (st.storageBusy ? " disabled" : "") + ">" + (st.storageBusy ? "正在统计…" : "重新统计") +
      '</button><button class="btn" type="button" data-app-act="storage-copy">复制 JSON</button></div>' +
      (list(st.storage.warnings).length
        ? '<div class="appst-warn">' + list(st.storage.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function cachePlanHtml(st) {
    if (st.cacheError) return '<div class="appst-error">' + escText(st.cacheError) + "</div>";
    const plan = st.cachePlan;
    const actions = '<div class="appst-actions"><button class="btn" type="button" data-app-act="cache-run"' +
      (st.cacheBusy ? " disabled" : "") + ">" + (plan ? "重新生成计划" : "生成回收计划") + "</button>" +
      (plan ? '<button class="btn btn-danger" type="button" data-app-act="cache-recycle"' +
        ((st.cacheBusy || !(st.cacheSel && st.cacheSel.size)) ? " disabled" : "") + ">移入回收站</button>" : "") +
      "</div>";
    if (!plan) {
      return '<p class="appst-note">只清理孤儿海报与无主 .images 目录；媒体原文件不会被删除。默认不勾选。</p>' + actions;
    }
    const o = plan.orphans || {};
    const posters = list(o.posters), images = list(o.images);
    const sel = st.cacheSel || new Set();
    const itemRow = (item, label) => {
      const path = String(item.path || "");
      return '<label class="appst-row appst-check"><input type="checkbox" data-app-cache="' + escText(path) +
        '"' + (sel.has(path) ? " checked" : "") + '/><span class="appst-name">' +
        escText(item.name || path) + "<small>" + escText(path) + "</small></span>" +
        '<span class="appst-dim">' + fmtBytes(item.size) + "</span>" +
        '<span class="appst-badge dim">' + escText(label) + "</span></label>";
    };
    const rows = posters.map((item) => itemRow(item, "孤儿海报")).join("") +
      images.map((item) => itemRow(item, "无主 .images")).join("");
    const chosen = posters.concat(images).filter((item) => sel.has(String(item.path || "")));
    const chosenBytes = chosen.reduce((sum, item) => sum + Number(item.size || 0), 0);
    const t = plan.totals || {};
    return '<p class="appst-note">只清理孤儿海报与无主 .images 目录；媒体原文件不会被删除。默认不勾选。</p>' +
      '<div class="appst-summary">' +
        '<span class="appst-stat">孤儿海报 <b>' + Number(t.posters || posters.length) + "</b></span>" +
        '<span class="appst-stat">无主目录 <b>' + Number(t.images || images.length) + "</b></span>" +
        '<span class="appst-stat warn">可释放 <b>' + fmtBytes(t.bytes || 0) + "</b></span>" +
      "</div>" +
      (list(plan.retained_missing).length
        ? '<div class="appst-dim">缺失行的海报暂保留 ' + list(plan.retained_missing).length +
          " 个（媒体行清理后再判定）</div>" : "") +
      '<div class="appst-list">' + (rows || '<div class="appst-dim">没有可回收的缓存项。</div>') + "</div>" +
      '<div class="appst-dim">已选 ' + chosen.length + " 项 · 预计释放 " + fmtBytes(chosenBytes) + "</div>" +
      actions +
      (((plan.coverage || {}).truncated) ? '<div class="appst-warn">扫描达到上限，计划可能不完整。</div>' : "") +
      (list(plan.warnings).length
        ? '<div class="appst-warn">' + list(plan.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  const missStatus = {
    relinkable: '<span class="appst-badge ok">可重连</span>',
    ambiguous: '<span class="appst-badge warn">歧义</span>',
    none: '<span class="appst-badge dim">无匹配</span>',
  };

  function locationsHtml(st) {
    if (st.locationsError) return '<div class="appst-error">' + escText(st.locationsError) + "</div>";
    const data = st.locations;
    const actions = '<div class="appst-actions"><button class="btn" type="button" data-app-act="loc-run"' +
      (st.locationsBusy ? " disabled" : "") + ">" + (st.locationsBusy ? "正在巡检…" : (data ? "重新巡检" : "巡检存储位置")) +
      "</button></div>";
    const note = '<p class="appst-note">只读检查模型、媒体、归档、恢复点、应用数据与 ComfyUI 目录：' +
      "是否存在、可写、符号链接、剩余空间与重复配置；不建目录、不写探针文件。</p>";
    if (!data) return note + actions;
    const items = list(data.items);
    const missing = items.filter((i) => !i.exists).length;
    const readonly = items.filter((i) => i.exists && i.writable === false).length;
    const unknown = items.filter((i) => i.free_bytes == null).length;
    const rowHtml = (item) => {
      const writable = !item.exists ? '<span class="appst-badge bad">缺失</span>'
        : item.writable === true ? '<span class="appst-badge ok">可写</span>'
          : item.writable === false ? '<span class="appst-badge warn">只读</span>'
            : '<span class="appst-badge dim">可写 unknown</span>';
      const space = item.free_bytes == null ? "剩余 unknown"
        : fmtBytes(item.free_bytes) + " / " + fmtBytes(item.total_bytes);
      const warn = list(item.warnings).length
        ? '<div class="appst-warn">' + list(item.warnings).map(escText).join("<br/>") + "</div>" : "";
      return '<div class="appst-row"><span class="appst-name">' + escText(item.label || item.key) +
        "<small>" + escText(item.path || "（空）") + "</small></span>" +
        '<span class="appst-dim">' + escText(item.volume || "未知卷") + " · " + space + "</span>" +
        (item.reparse ? '<span class="appst-badge warn">链接</span>' : "") + writable + "</div>" + warn;
    };
    const grouped = list(data.groups).map((g) => {
      const groupItems = items.filter((i) => i.group === g.group);
      if (!groupItems.length) return "";
      return '<div class="appst-dim">' + escText(g.label) + "</div>" +
        groupItems.map(rowHtml).join("");
    }).join("");
    const dup = list(data.duplicate_paths).map((d) =>
      '<div class="appst-warn">重复路径：' + escText(d.path) + "（" + list(d.path_keys).map(escText).join("、") + "）</div>").join("");
    const volume = list(data.same_volume).length
      ? '<div class="appst-dim">同一卷多个位置：' + list(data.same_volume).map((g) =>
        escText(g.volume) + "（" + list(g.path_keys).length + " 项）").join("、") + "</div>" : "";
    const unset = list(data.unconfigured).length
      ? '<div class="appst-dim">未设置：' + list(data.unconfigured).map(escText).join("、") + "</div>" : "";
    return note +
      '<div class="appst-summary">' +
        '<span class="appst-stat">位置 <b>' + items.length + "</b></span>" +
        '<span class="appst-stat bad">缺失 <b>' + missing + "</b></span>" +
        '<span class="appst-stat warn">只读 <b>' + readonly + "</b></span>" +
        '<span class="appst-stat">空间 unknown <b>' + unknown + "</b></span>" +
      "</div>" +
      '<div class="appst-list">' + (grouped || items.map(rowHtml).join("") || '<div class="appst-dim">没有配置任何存储位置。</div>') + "</div>" +
      dup + volume + unset + actions +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function missingHtml(st) {
    if (st.missingError) return '<div class="appst-error">' + escText(st.missingError) + "</div>";
    const plan = st.missingPlan;
    const sel = st.missingSel || new Set();
    const actions = '<div class="appst-actions">' +
      '<button class="btn" type="button" data-app-act="miss-run"' + (st.missingBusy ? " disabled" : "") +
      ">" + (st.missingBusy ? "正在生成…" : (plan ? "重新生成清单" : "生成缺失清单")) + "</button>" +
      (plan ? '<button class="btn" type="button" data-app-act="miss-relink"' +
        ((st.missingBusy || !sel.size) ? " disabled" : "") + ">重连选中</button>" +
        '<button class="btn btn-danger" type="button" data-app-act="miss-purge"' +
        ((st.missingBusy || !sel.size) ? " disabled" : "") + ">删除索引行</button>" : "") +
      "</div>";
    const note = '<p class="appst-note">列出被标记缺失的媒体行；重连按路径+体积+扩展名严格 1:1 ' +
      "复制收藏与标签并删除旧索引行；清理只删索引行，不碰文件与海报。默认不勾选。</p>";
    if (!plan) return note + actions;
    const items = list(plan.items);
    const stats = plan.stats || {};
    const rows = items.map((item) => {
      const id = String(item.id);
      const target = item.candidate ? " → " + String(item.candidate.path || "")
        : (list(item.candidates).length ? " · 候选 " + list(item.candidates).length + " 个"
          : " · 没有同路径同体积的在场行");
      return '<label class="appst-row appst-check"><input type="checkbox" data-app-miss="' + escText(id) + '"' +
        (sel.has(id) ? " checked" : "") + '/>' +
        '<span class="appst-name">' + escText(item.relpath || item.path) +
          "<small>" + escText(item.path) + escText(target) + "</small></span>" +
        '<span class="appst-dim">' + fmtBytes(item.size) + " · 标签 " + list(item.tags).length +
          " · " + escText(clock(item.missing_since)) + "</span>" +
        (missStatus[item.status] || '<span class="appst-badge dim">unknown</span>') +
        (item.starred ? '<span class="appst-badge dim">收藏</span>' : "") + "</label>";
    }).join("");
    return note +
      '<div class="appst-summary">' +
        '<span class="appst-stat">缺失 <b>' + Number(plan.total || items.length) + "</b></span>" +
        '<span class="appst-stat ok">可重连 <b>' + Number(stats.relinkable || 0) + "</b></span>" +
        '<span class="appst-stat warn">歧义 <b>' + Number(stats.ambiguous || 0) + "</b></span>" +
        '<span class="appst-stat">无匹配 <b>' + Number(stats.none || 0) + "</b></span>" +
      "</div>" +
      '<div class="appst-list">' + (rows || '<div class="appst-dim">没有缺失条目。</div>') + "</div>" +
      '<div class="appst-dim">已选 ' + sel.size + " 条</div>" + actions +
      (plan.truncated ? '<div class="appst-warn">清单已截断，只显示最近 ' + Number(plan.shown || items.length) +
        " 条；处理后重新生成可继续。</div>" : "") +
      (list(plan.warnings).length ? '<div class="appst-warn">' +
        list(plan.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function dbHtml(st) {
    if (st.dbError) return '<div class="appst-error">' + escText(st.dbError) + "</div>";
    const h = st.dbHealth;
    const actions = '<div class="appst-actions">' +
      '<button class="btn" type="button" data-app-act="db-run"' + (st.dbBusy ? " disabled" : "") +
      ">" + (st.dbBusy ? "正在检查…" : (h ? "重新检查" : "检查数据库")) + "</button>" +
      (h && h.exists ? '<button class="btn" type="button" data-app-act="db-deep"' +
        (st.dbBusy ? " disabled" : "") + ">深度完整性检查</button>" +
        '<button class="btn btn-danger" type="button" data-app-act="db-vacuum"' +
        (st.dbBusy ? " disabled" : "") + ">压缩数据库</button>" : "") +
      "</div>";
    const note = '<p class="appst-note">检查资源库 SQLite 的页数、空闲页、完整性并估算可回收空间；' +
      "压缩前会先在同目录创建快照，不修改条目内容、不碰媒体文件。</p>";
    if (!h) return note + actions;
    if (!h.exists) return note + '<div class="appst-dim">' + escText(h.msg || "资源库数据库尚未建立") + "</div>" + actions;
    const quick = h.quick_check === "ok" ? '<span class="appst-badge ok">quick_check 通过</span>'
      : h.quick_check === "failed" ? '<span class="appst-badge bad">quick_check 失败</span>'
        : '<span class="appst-badge dim">quick_check unknown</span>';
    const deep = h.deep
      ? (h.integrity === "ok" ? '<span class="appst-badge ok">深度完整性通过</span>'
        : h.integrity === "failed" ? '<span class="appst-badge bad">深度完整性失败</span>'
          : '<span class="appst-badge dim">深度检查 unknown</span>')
      : "";
    const snap = h.snapshot
      ? '<div class="appst-dim">最新快照：' + escText(h.snapshot.path) + "（" +
        fmtBytes(h.snapshot.size) + "）</div>"
      : '<div class="appst-dim">还没有压缩快照。</div>';
    const issues = list(h.quick_messages).concat(list(h.integrity_messages));
    return note +
      '<div class="appst-summary">' +
        '<span class="appst-stat">大小 <b>' + fmtBytes(h.size_bytes) + "</b></span>" +
        '<span class="appst-stat">页数 <b>' + Number(h.page_count || 0) + "</b></span>" +
        '<span class="appst-stat">空闲页 <b>' + Number(h.freelist_count || 0) + "</b></span>" +
        '<span class="appst-stat warn">可回收 <b>' + fmtBytes(h.reclaimable_bytes) + "</b></span>" +
      "</div>" +
      '<div class="appst-dim">' + escText(h.journal_mode || "unknown") + " · 页大小 " +
        Number(h.page_size || 0) + " 字节" + (h.wal_bytes ? " · WAL " + fmtBytes(h.wal_bytes) : "") +
      "</div>" +
      '<div class="appst-row">' + quick + deep + "</div>" +
      (h.deep && h.deep_timed_out ? '<div class="appst-warn">深度检查超时，结论为 unknown。</div>' : "") +
      (issues.length ? '<div class="appst-warn">' + issues.slice(0, 8).map(escText).join("<br/>") + "</div>" : "") +
      snap + actions;
  }

  function archiveHtml(st) {
    if (st.archiveError) return '<div class="appst-error">' + escText(st.archiveError) + "</div>";
    const ar = st.arch;
    if (!ar) return '<div class="appst-note">正在读取模型归档…</div>';
    const a = ar.archive || {};
    const items = list(ar.items);
    const t = ar.totals || {};
    const dir = st.arcDir || a.dir || ar.archive_dir || "";
    const rows = items.map((item) => '<div class="appst-row">' +
      '<span class="appst-name">' + escText(item.name) +
        '<small>' + escText(item.path) + "</small></span>" +
      '<span class="appst-dim">' + fmtBytes(item.size) + " · " + escText(clock(item.archived_at)) +
        " · " + (item.sha_state === "known" ? "SHA 已知" : "SHA unknown") + "</span>" +
      '<button class="btn" type="button" data-app-act="arc-restore" data-path="' +
        escText(item.path) + '"' + ((st.busy || !item.restorable) ? " disabled" : "") + ">" +
        (item.restorable ? "恢复" : "不可恢复") + "</button></div>" +
      (item.restorable || !item.reason ? "" :
        '<div class="appst-warn">' + escText(item.reason) + "</div>")).join("");
    return '<p class="appst-note">归档只移动模型权重与已知侧车，可随时恢复；不会删除文件。</p>' +
      '<div class="appst-dir"><span>目录：' + escText(dir || "未设置") + "</span>" +
        '<button class="btn" type="button" data-app-act="arc-pick"' + (st.busy ? " disabled" : "") +
        ">选择目录</button>" +
        '<button class="btn btn-primary" type="button" data-app-act="arc-save"' +
        (st.busy ? " disabled" : "") + ">保存</button></div>" +
      (a.valid ? "" : '<div class="appst-dim">' + escText(a.reason || "尚未设置归档目录") + "</div>") +
      '<div class="appst-dim">已归档 ' + Number(t.count || items.length) + " 个 · " +
        fmtBytes(t.bytes) + " · 可恢复 " + Number(t.restorable || 0) + "</div>" +
      '<div class="appst-actions"><button class="btn" type="button" data-app-act="arc-plan"' +
        (st.busy ? " disabled" : "") + ">归档未使用模型…</button></div>" +
      '<div class="appst-list">' + (rows || '<div class="appst-dim">还没有归档的模型。</div>') + "</div>" +
      (list(ar.warnings).length ? '<div class="appst-warn">' +
        list(ar.warnings).map(escText).join("<br/>") + "</div>" : "") +
      (ar.unsupported ? '<div class="appst-warn">归档清单版本不支持，恢复已停用。</div>' : "");
  }

  function healthHtml(st) {
    if (st.healthError) return '<div class="appst-error">' + escText(st.healthError) + "</div>";
    const data = st.health;
    const actions = '<div class="appst-actions">' +
      '<button class="btn" type="button" data-app-act="health-run"' + (st.healthBusy ? " disabled" : "") +
      ">" + (data ? "重新检查结构" : "检查备份结构") + "</button>" +
      '<button class="btn" type="button" data-app-act="health-deep"' + (st.healthBusy ? " disabled" : "") +
      ">深度校验哈希</button></div>";
    if (!data) {
      return '<p class="appst-note">校验备份与恢复点的 manifest、条目存在性与清单哈希；只读，不会修改 ZIP。</p>' + actions;
    }
    const items = list(data.items);
    const summary = data.summary || {};
    const rows = items.map((item) => {
      const structure = item.structure || {};
      const deep = item.deep || {};
      const restorable = item.restorable;
      const badge = restorable === true ? '<span class="appst-badge ok">可恢复</span>'
        : restorable === false ? '<span class="appst-badge bad">不可恢复</span>'
          : '<span class="appst-badge dim">unknown</span>';
      const deepBadge = data.deep
        ? '<span class="appst-badge ' + (deep.status === "ok" ? "ok" : deep.status === "failed" ? "bad" : "dim") + '">深度 ' +
          escText(deep.status === "ok" ? "通过" : deep.status === "failed" ? "失败" : deep.status === "partial" ? "部分跳过" : "未执行") + "</span>"
        : "";
      const issues = list(item.warnings);
      return '<div class="appst-row">' +
        '<span class="appst-name">' + escText(item.name) +
          "<small>" + escText(item.kind === "recovery" ? "恢复点" : "状态备份") + " · " +
          escText(clock(item.mtime)) + "</small></span>" +
        '<span class="appst-dim">' + fmtBytes(item.size) + " · " +
          (structure.ok ? "结构通过" : "结构失败") + "</span>" + deepBadge + badge + "</div>" +
        (issues.length ? '<div class="appst-warn">' + issues.slice(0, 4).map(escText).join("<br/>") + "</div>" : "");
    }).join("");
    const recoverable = list(data.state_files).filter((row) => row.recoverable);
    return '<p class="appst-note">校验备份与恢复点的 manifest、条目存在性与清单哈希；只读，不会修改 ZIP。</p>' +
      '<div class="appst-summary">' +
        '<span class="appst-stat">备份 <b>' + Number(summary.total || items.length) + "</b></span>" +
        '<span class="appst-stat ok">可恢复 <b>' + Number(summary.restorable || 0) + "</b></span>" +
        '<span class="appst-stat warn">不可恢复 <b>' + Number(summary.unrestorable || 0) + "</b></span>" +
        '<span class="appst-stat">unknown <b>' + Number(summary.unknown || 0) + "</b></span>" +
        (data.deep ? '<span class="appst-stat">深度通过 <b>' + Number(summary.deep_checked || 0) + "</b></span>" : "") +
      "</div>" +
      '<div class="appst-list">' + (rows || '<div class="appst-dim">没有找到本应用命名的状态备份或恢复点。</div>') + "</div>" +
      '<div class="appst-dim">状态文件 .bak：可恢复 ' + recoverable.length + " 个" +
        (recoverable.length ? "（" + recoverable.map((row) => escText(row.name)).join("、") + "）" : "") + "</div>" +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).slice(0, 8).map(escText).join("<br/>") + "</div>" : "") +
      actions;
  }

  function recoveryHtml(st) {
    const rec = st.rec;
    if (!rec) return '<div class="appst-note">正在读取恢复点设置…</div>';
    if (st.recoveryError) return '<div class="appst-error">' + escText(st.recoveryError) + '</div>';
    const raw = st.recovery || {};
    const pts = raw.points || {};
    const due = raw.due || {};
    const plan = raw.plan || {};
    const items = list(pts.items);
    const rows = items.map((p) => '<div class="appst-row">' +
      '<span class="appst-name">' + escText(p.name) +
        '<small>' + escText(clock(p.mtime)) + "</small></span>" +
      '<span class="appst-dim">' + fmtBytes(p.size) + "</span>" +
      '<button class="btn" type="button" data-app-act="rec-preview" data-path="' +
        escText(p.path) + '"' + (st.busy ? " disabled" : "") + ">预览/恢复</button></div>").join("");
    const state = pts.valid
      ? ("目录可用" + (due.due ? "；已到创建间隔" : "；" + (due.reason || "")))
      : (pts.reason || "恢复点目录不可用");
    const rotation = Number(plan.remove_count || 0)
      ? '<div class="appst-warn">当前超出保留数：下次创建后最旧 ' + Number(plan.remove_count) +
        " 个恢复点将移入回收站（保留 " + Number(plan.keep || rec.keep) + " 个，可还原）。</div>"
      : "";
    return '<p class="appst-note">把状态备份保存为固定命名的恢复点，可预览并恢复。轮换只处理本应用命名的 ZIP，' +
        "移入回收站可还原，绝不碰其它文件；默认不含模型、媒体与密钥。</p>" +
      '<div class="appst-options">' +
        '<label class="appst-check"><input type="checkbox" data-app-rec="enabled"' +
          (rec.enabled ? " checked" : "") + "/>启用自动恢复点</label>" +
        '<label class="appst-check">保留 <input class="appst-num" type="number" min="1" max="30" ' +
          'data-app-rec="keep" value="' + escText(rec.keep) + '"/> 个</label>' +
        '<label class="appst-check">间隔 <input class="appst-num" type="number" min="1" max="30" ' +
          'data-app-rec="interval" value="' + escText(rec.interval) + '"/> 天</label>' +
      "</div>" +
      '<div class="appst-dir"><span>目录：' + escText(rec.dir || "未设置") + "</span>" +
        '<button class="btn" type="button" data-app-act="rec-pick"' + (st.busy ? " disabled" : "") +
        ">选择目录</button></div>" +
      '<div class="appst-dim">最近一次：' + escText(clock(rec.lastAt)) +
        "；" + escText(state) +
        (due.next_at ? "；下次约 " + escText(clock(due.next_at)) : "") +
        "；共 " + Number(pts.count || 0) + " 个 · " + fmtBytes(pts.total_size) + "</div>" +
      '<div class="appst-actions">' +
        '<button class="btn btn-primary" type="button" data-app-act="rec-save"' +
          (st.busy ? " disabled" : "") + ">保存设置</button>" +
        '<button class="btn" type="button" data-app-act="rec-create"' +
          (st.busy || !pts.valid ? " disabled" : "") + ">立即创建恢复点</button>" +
        '<button class="btn" type="button" data-app-act="rec-refresh"' +
          (st.busy ? " disabled" : "") + ">刷新</button>" +
      "</div>" + rotation +
      (list(pts.warnings).length ? '<div class="appst-warn">' +
        list(pts.warnings).slice(0, 6).map(escText).join("<br/>") + "</div>" : "") +
      '<div class="appst-list">' + (rows || '<div class="appst-dim">还没有恢复点。</div>') + "</div>";
  }

  function diagnosticsHtml(st) {
    const rows = list(st.slow).slice(0, 8).map((row) =>
      '<div class="appst-row"><span class="appst-name">' + escText(row.name) +
        '<small>' + escText(clock(row.at)) + "</small></span>" +
        '<span class="appst-dim">' + Number(row.ms || 0) + " ms</span></div>").join("");
    const opsSummary = list(st.ops && st.ops.summary && st.ops.summary.kinds).slice(0, 6).map((row) =>
      '<div class="appst-row"><span class="appst-name">' + escText(row.kind) +
        '<small>' + escText(tr("diagnostics.opsMeta")
          .replace("{count}", String(Number(row.count || 0)))
          .replace("{errors}", String(Number(row.errors || 0)))) + "</small></span>" +
        '<span class="appst-dim">p50 ' + Number(row.p50_ms || 0) + " ms · p95 " +
        Number(row.p95_ms || 0) + " ms</span></div>").join("");
    const opsRows = list(st.ops && st.ops.recent).slice(0, 10).map((row) =>
      '<div class="appst-row"><span class="appst-name">' + escText(row.name) +
        '<small>' + escText(row.kind) + " · " + escText(row.at) + "</small></span>" +
        '<span class="appst-dim">' + Number(row.ms || 0) + " ms" +
        (row.ok ? "" : " · " + escText(tr("diagnostics.opsFailed"))) + "</span></div>").join("");
    const supportRows = list(st.support).slice(0, 8).map((row) =>
      '<div class="appst-row"><span class="appst-name">' + escText(row.name) +
        '<small>' + escText(clock(row.at)) + "</small></span>" +
        '<span class="appst-dim">' + fmtBytes(row.bytes) + "</span></div>").join("");
    return '<p class="appst-note">' + escText(tr("diagnostics.note",
      "生成脱敏支持包：应用版本、系统、配置摘要、最近错误、作业与慢操作；不含 API Key、Token、Cookie 或模型/媒体内容。")) + "</p>" +
      '<div class="appst-actions"><button class="btn btn-primary" type="button" data-app-act="diag-support"' +
        (st.diagBusy ? " disabled" : "") + ">" + escText(tr("diagnostics.support", "生成诊断包")) + "</button>" +
        '<button class="btn" type="button" data-app-act="diag-slow"' + (st.diagBusy ? " disabled" : "") + ">" +
        escText(tr("diagnostics.slow", "查看慢操作")) + "</button>" +
        '<button class="btn" type="button" data-app-act="diag-files"' + (st.diagBusy ? " disabled" : "") + ">" +
        escText(tr("diagnostics.files", "Generated support bundles")) + "</button>" +
        '<button class="btn" type="button" data-app-act="diag-ops"' + (st.opsBusy ? " disabled" : "") + ">" +
        escText(tr("diagnostics.opsRefresh")) + "</button></div>" +
      (st.diagMessage ? '<div class="appst-message">' + escText(st.diagMessage) + "</div>" : "") +
      (st.slow ? ('<div class="appst-dim">' + escText(tr("diagnostics.threshold", "超过阈值（毫秒）")) +
        "：" + Number(st.slow.threshold_ms || 0) + "</div>" +
        '<div class="appst-list">' + (rows || '<div class="appst-dim">' +
          escText(tr("diagnostics.empty", "还没有达到阈值的慢操作。")) + "</div>") + "</div>") : "") +
      (st.support ? ('<div class="appst-list">' + (supportRows ||
        '<div class="appst-dim">' + escText(tr("diagnostics.filesEmpty",
          "No support bundles yet.")) + "</div>") + "</div>") : "") +
      (st.ops ? ('<div class="appst-dim">' + escText(tr("diagnostics.opsRecent")) + "</div>" +
        '<div class="appst-list">' + (opsSummary || '<div class="appst-dim">' +
          escText(tr("diagnostics.opsEmpty")) + "</div>") + "</div>" +
        '<div class="appst-list">' + (opsRows || "") + "</div>") : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    const body =
      '<section class="appst-sec"><div class="appst-sec-head"><h3>状态自检</h3>' +
        '<button class="btn" type="button" data-app-act="audit"' + (st.busy ? " disabled" : "") + ">重新检查</button></div>" +
        auditHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>恢复点</h3></div>' +
        recoveryHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>备份健康</h3></div>' +
        healthHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>存储占用</h3></div>' +
        storageHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>存储位置</h3></div>' +
        locationsHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>媒体缓存</h3></div>' +
        cachePlanHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>资源库缺失</h3></div>' +
        missingHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>资源库数据库</h3></div>' +
        dbHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>模型归档</h3></div>' +
        archiveHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>' +
        escText(tr("diagnostics.title", "诊断与支持包")) + "</h3></div>" +
        diagnosticsHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>导出备份</h3></div>' +
        '<p class="appst-note">只导出应用状态与资源库标注；默认剔除密钥、模型/媒体本体和海报缓存。</p>' +
        '<div class="appst-options">' +
          '<label class="appst-check"><input type="checkbox" data-app-opt="hash"' + (st.includeHash ? " checked" : "") + "/>包含内容哈希索引（可能较大）</label>" +
          '<label class="appst-check"><input type="checkbox" data-app-opt="posters"' + (st.includePosters ? " checked" : "") + "/>包含资源库海报缓存</label>" +
        "</div>" +
        '<div class="appst-actions"><button class="btn btn-primary" type="button" data-app-act="export"' +
          (st.busy ? " disabled" : "") + ">选择目录并导出</button></div>" +
        exportConfirmHtml(st) + "</section>" +
      '<section class="appst-sec"><div class="appst-sec-head"><h3>从备份恢复</h3></div>' +
        '<p class="appst-note">恢复前会自动备份当前状态；不会修改模型、媒体或回收站。下载队列与历史在下次启动生效。</p>' +
        '<div class="appst-actions"><button class="btn" type="button" data-app-act="pick-restore"' +
          (st.busy ? " disabled" : "") + ">选择备份 ZIP</button></div>" +
        previewHtml(st) + "</section>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      (st.result ? '<div class="appst-result">' + escText(st.result) + "</div>" : "");

    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>数据与备份</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">检查应用状态文件、导出脱敏备份，或从备份恢复。' +
        "所有写入都只针对应用状态；模型、媒体与回收站不会被修改。</p>" +
      '<div class="appst-body">' + body + "</div>" +
      '<div class="rd-actions"><button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    st.dlg.querySelectorAll("[data-app-act]").forEach((btn) => {
      btn.addEventListener("click", () => onAction(st, btn.dataset.appAct, btn));
    });
    st.dlg.querySelectorAll("[data-app-opt]").forEach((box) => {
      box.addEventListener("change", () => {
        if (box.dataset.appOpt === "hash") st.includeHash = box.checked;
        if (box.dataset.appOpt === "posters") st.includePosters = box.checked;
      });
    });
    st.dlg.querySelectorAll("[data-app-rec]").forEach((el) => {
      const key = el.dataset.appRec;
      const event = el.type === "checkbox" ? "change" : "input";
      el.addEventListener(event, () => {
        if (!st.rec) return;
        if (key === "enabled") st.rec.enabled = el.checked;
        else if (key === "keep") st.rec.keep = el.value;
        else if (key === "interval") st.rec.interval = el.value;
      });
    });
    st.dlg.querySelectorAll("[data-app-restore]").forEach((box) => {
      box.addEventListener("change", () => {
        if (!st.restoreSel) st.restoreSel = new Set();
        const name = box.dataset.appRestore || "";
        if (box.checked) st.restoreSel.add(name); else st.restoreSel.delete(name);
        render();
      });
    });
    st.dlg.querySelectorAll("[data-app-cache]").forEach((box) => {
      box.addEventListener("change", () => {
        if (!st.cacheSel) st.cacheSel = new Set();
        const path = box.dataset.appCache || "";
        if (box.checked) st.cacheSel.add(path); else st.cacheSel.delete(path);
        render();
      });
    });
    st.dlg.querySelectorAll("[data-app-miss]").forEach((box) => {
      box.addEventListener("change", () => {
        if (!st.missingSel) st.missingSel = new Set();
        const id = box.dataset.appMiss || "";
        if (box.checked) st.missingSel.add(id); else st.missingSel.delete(id);
        render();
      });
    });
    const keep = st.dlg.querySelector("[data-app-keep]");
    if (keep) keep.addEventListener("change", () => { st.keepSecrets = keep.checked; });
  }

  async function loadAudit(st) {
    st.busy = true;
    st.auditError = "";
    render();
    try {
      const raw = asJson(await api.call("app_state_audit"));
      if (current !== st) return;
      if (!raw.ok) st.auditError = raw.msg || "状态自检失败";
      else st.audit = raw;
    } catch (e) {
      if (current !== st) return;
      st.auditError = "状态自检失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
  }

  async function chooseExport(st) {
    st.message = "";
    st.result = "";
    st.pendingExport = "";
    try {
      const dir = await api.call("pick_dir");
      if (!dir) return;
      const now = new Date();
      const pad = (n) => String(n).padStart(2, "0");
      const name = "CFT-state-" + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) +
        "-" + pad(now.getHours()) + pad(now.getMinutes()) + ".zip";
      const dest = String(dir).replace(/[\\/]+$/, "") + "/" + name;
      st.pendingExport = dest;
      await submitExport(st, false);
    } catch (e) {
      st.message = "导出失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function submitExport(st, overwrite) {
    const dest = st.pendingExport;
    if (!dest) return;
    st.busy = true;
    st.message = "正在生成备份…";
    render();
    try {
      const raw = asJson(await api.call("app_state_backup", dest, st.includeHash,
        st.includePosters, !!overwrite));
      if (current !== st) return;
      st.busy = false;
      if (raw.need_confirm) {
        st.message = raw.msg || "目标备份已存在，确认后才覆盖";
        render();
        return;
      }
      if (!raw.ok) {
        st.message = raw.msg || "备份失败";
      } else {
        st.pendingExport = "";
        st.result = "已导出：" + (raw.path || dest) + "（" + fmtBytes(raw.size) +
          "；脱敏键 " + list(raw.redacted_keys).join("、") + "）";
      }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "备份失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function chooseRestore(st) {
    st.message = "";
    st.result = "";
    st.preview = null;
    try {
      const zip = await api.call("pick_state_backup");
      if (!zip) return;
      st.zip = zip;
      st.busy = true;
      render();
      const raw = asJson(await api.call("app_state_restore_preview", zip));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "备份预览失败";
      } else {
        st.preview = raw.preview || {};
        st.restoreSel = new Set(list(st.preview.files)
          .map((row) => String(row.name || ""))
          .filter((name) => name && name !== "user_config.json"));
        st.message = "请核对下方文件，确认后才写入";
      }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "备份预览失败：" + String((e && e.message) || e);
    }
    render();
  }

  function selectAllRestore(st, on) {
    if (!st.preview) return;
    st.restoreSel = on ? new Set(list(st.preview.files).map((row) => String(row.name || ""))) : new Set();
    render();
  }

  async function makeSupport(st) {
    st.diagBusy = true;
    st.diagMessage = tr("diagnostics.building", "正在生成诊断包…");
    render();
    try {
      const raw = asJson(await api.call("diagnostics_support_package", ""));
      if (current !== st) return;
      st.diagBusy = false;
      st.diagMessage = raw.ok
        ? tr("diagnostics.done", "诊断包已生成") + "：" + String(raw.path || "") +
          "（" + fmtBytes(raw.bytes) + "）"
        : (raw.msg || tr("diagnostics.failed"));
    } catch (e) {
      if (current !== st) return;
      st.diagBusy = false;
      st.diagMessage = tr("diagnostics.failed") + "：" + String((e && e.message) || e);
    }
    render();
  }

  async function loadSupport(st) {
    st.diagBusy = true;
    render();
    try {
      const raw = asJson(await api.call("diagnostics_support_files", 10));
      if (current !== st) return;
      st.diagBusy = false;
      st.support = raw.ok ? list(raw.items) : [];
      if (!raw.ok) st.diagMessage = raw.msg || tr("diagnostics.filesFailed",
        "Could not load support bundles");
    } catch (e) {
      if (current !== st) return;
      st.diagBusy = false;
      st.support = [];
      st.diagMessage = String((e && e.message) || e);
    }
    render();
  }

  async function loadOps(st) {
    st.opsBusy = true;
    render();
    try {
      const raw = asJson(await api.call("diagnostics_ops_summary", 20));
      if (current !== st) return;
      st.ops = raw.ok ? raw : { summary: { kinds: [] }, recent: [] };
      if (!raw.ok) st.diagMessage = raw.msg || tr("diagnostics.failed");
    } catch (e) {
      if (current !== st) return;
      st.ops = { summary: { kinds: [] }, recent: [] };
      st.diagMessage = String((e && e.message) || e);
    } finally {
      if (current === st) { st.opsBusy = false; render(); }
    }
  }

  async function loadSlow(st) {
    st.diagBusy = true;
    render();
    try {
      const raw = asJson(await api.call("diagnostics_slow_operations"));
      if (current !== st) return;
      st.diagBusy = false;
      st.slow = raw.ok ? raw : { items: [], threshold_ms: 0 };
      if (!raw.ok) st.diagMessage = raw.msg || tr("diagnostics.failed");
    } catch (e) {
      if (current !== st) return;
      st.diagBusy = false;
      st.slow = { items: [], threshold_ms: 0 };
      st.diagMessage = String((e && e.message) || e);
    }
    render();
  }

  async function confirmRestore(st) {
    if (!st.zip || !st.preview) return;
    st.busy = true;
    st.message = "正在恢复，请稍候…";
    render();
    try {
      const names = Array.from(st.restoreSel || []);
      const raw = asJson(await api.call("app_state_restore", st.zip, true, st.keepSecrets, names));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "恢复失败";
        render();
        return;
      }
      st.preview = null;
      st.zip = "";
      const check = raw.post_check && raw.post_check.summary;
      st.result = "恢复完成：" + list(raw.restored).join("、") +
        (raw.pre_backup ? "；恢复前备份：" + raw.pre_backup : "") +
        (check ? "；自检：有效 " + Number(check.ok || 0) + "，缺失 " + Number(check.missing || 0) +
          "，无效 " + Number(check.invalid || 0) : "") +
        (list(raw.warnings).length ? "；" + list(raw.warnings).join("；") : "") +
        (raw.msg ? "；" + raw.msg : "");
      await loadAudit(st);
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "恢复失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function loadRecovery(st) {
    try {
      const raw = asJson(await api.call("app_state_recovery_points"));
      if (current !== st) return;
      if (!raw.ok) {
        st.recoveryError = raw.msg || "读取恢复点失败";
        if (!st.rec) st.rec = { enabled: false, dir: "", keep: 5, interval: 7, lastAt: 0 };
      } else {
        st.recoveryError = "";
        st.recovery = raw;
        const s = raw.settings || {};
        st.rec = {
          enabled: !!s.enabled, dir: s.dir || "",
          keep: Number(s.keep || 5), interval: Number(s.interval_days || 7),
          lastAt: Number(s.last_at || 0),
        };
      }
    } catch (e) {
      if (current !== st) return;
      st.recoveryError = "读取恢复点失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function pickRecoveryDir(st) {
    try {
      const dir = await api.call("pick_dir");
      if (current !== st || !dir) return;
      st.rec.dir = String(dir);
      st.message = "已选择目录；点「保存设置」后生效";
      render();
    } catch (e) {
      st.message = "选择目录失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function saveRecoverySettings(st) {
    if (!st.rec) return;
    st.busy = true;
    st.message = "正在保存恢复点设置…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("app_state_recovery_settings",
        !!st.rec.enabled, st.rec.dir || "", clampNum(st.rec.keep, 5, 1, 30),
        clampNum(st.rec.interval, 7, 1, 30)));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "保存恢复点设置失败";
        render();
        return;
      }
      st.result = "恢复点设置已保存";
      await loadRecovery(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "保存恢复点设置失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function createRecoveryPoint(st) {
    const rec = st.rec;
    if (!rec) return;
    const saved = (st.recovery && st.recovery.settings) || {};
    if (!rec.dir) { st.message = "请先选择恢复点目录并保存"; render(); return; }
    if (String(rec.dir) !== String(saved.dir || "") ||
        Number(rec.keep) !== Number(saved.keep || 5) ||
        Number(rec.interval) !== Number(saved.interval_days || 7)) {
      st.message = "恢复点设置有未保存的修改，请先点「保存设置」";
      render();
      return;
    }
    const points = (st.recovery && st.recovery.points) || {};
    if (!points.valid) { st.message = points.reason || "恢复点目录不可用"; render(); return; }
    const pending = Number(((st.recovery || {}).plan || {}).remove_count || 0);
    const msg = "将在以下目录创建脱敏恢复点（不含模型、媒体与密钥）：\n" + rec.dir +
      "\n\n保留 " + Number(saved.keep || 5) + " 个" +
      (pending ? "；最旧 " + pending + " 个将移入回收站（可还原）" : "") + "。确认创建？";
    const ok = typeof window.confirmBox === "function" ? await window.confirmBox(msg) : false;
    if (!ok) return;
    st.busy = true;
    st.message = "正在创建恢复点…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("app_state_recovery_create", true));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "创建恢复点失败";
        render();
        return;
      }
      const rot = raw.rotation || {};
      st.result = "已创建恢复点：" + (raw.name || "") + "（" + fmtBytes(raw.size) + "）" +
        (list(rot.removed).length ? "；已回收 " + list(rot.removed).length + " 个旧恢复点" : "") +
        (list(rot.failed).length ? "；" + list(rot.failed).length + " 个未能回收（已保留）" : "") +
        (list(raw.warnings).length ? "；" + list(raw.warnings).join("；") : "");
      await loadRecovery(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "创建恢复点失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function previewRecoveryPoint(st, path) {
    if (!path) return;
    st.busy = true;
    st.message = "正在读取恢复点…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("app_state_restore_preview", path));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "恢复点预览失败";
      } else {
        st.zip = path;
        st.preview = raw.preview || {};
        st.message = "请核对下方「恢复预览」，确认后才写入；恢复前会自动备份当前状态";
      }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "恢复点预览失败：" + String((e && e.message) || e);
    }
    render();
    const box = st.dlg.querySelector(".appst-preview");
    if (box && box.scrollIntoView) box.scrollIntoView({ block: "nearest" });
  }

  async function copyStorage(st) {
    if (!st.storage) return;
    const ok = typeof window.__copyText === "function"
      ? await window.__copyText(JSON.stringify(st.storage, null, 2)) : false;
    st.message = ok ? "存储报告 JSON 已复制" : "复制失败";
    render();
  }

  async function loadStorage(st) {
    if (st.storageBusy) return;
    st.storageBusy = true;
    st.storageError = "";
    render();
    try {
      const raw = asJson(await api.call("storage_report", true));
      if (current !== st) return;
      if (!raw.ok) st.storageError = raw.msg || "存储报告生成失败";
      else st.storage = raw;
    } catch (e) {
      if (current !== st) return;
      st.storageError = "存储报告生成失败：" + String((e && e.message) || e);
    }
    st.storageBusy = false;
    render();
  }

  async function loadCachePlan(st) {
    if (st.cacheBusy) return;
    st.cacheBusy = true;
    st.cacheError = "";
    render();
    try {
      const raw = asJson(await api.call("media_cache_plan"));
      if (current !== st) return;
      if (!raw.ok) {
        st.cacheError = raw.msg || "媒体缓存计划生成失败";
      } else {
        st.cachePlan = raw;
        st.cacheSel = new Set();
      }
    } catch (e) {
      if (current !== st) return;
      st.cacheError = "媒体缓存计划生成失败：" + String((e && e.message) || e);
    }
    st.cacheBusy = false;
    render();
  }

  async function recycleCache(st) {
    const sel = Array.from(st.cacheSel || []);
    if (!sel.length) {
      st.message = "请先勾选要回收的缓存项";
      render();
      return;
    }
    const plan = st.cachePlan || {};
    const items = list((plan.orphans || {}).posters).concat(list((plan.orphans || {}).images));
    const chosen = items.filter((item) => st.cacheSel.has(String(item.path || "")));
    const bytes = chosen.reduce((sum, item) => sum + Number(item.size || 0), 0);
    const ok = typeof window.confirmBox === "function"
      ? await window.confirmBox("将把 " + chosen.length + " 项缓存（" + fmtBytes(bytes) +
        "）移入回收站，可还原；不会删除媒体原文件。确认？")
      : false;
    if (!ok) return;
    st.cacheBusy = true;
    st.message = "正在移入回收站…";
    render();
    try {
      const raw = asJson(await api.call("media_cache_recycle", sel, true));
      if (current !== st) return;
      st.cacheBusy = false;
      if (!raw.ok) {
        st.message = raw.msg || "缓存回收失败";
        render();
        return;
      }
      st.result = raw.msg + (list(raw.failed).length ? "；失败项已保留" : "");
      st.storage = null;
      await loadCachePlan(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.cacheBusy = false;
      st.message = "缓存回收失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function loadLocations(st) {
    if (st.locationsBusy) return;
    st.locationsBusy = true;
    st.locationsError = "";
    render();
    try {
      const raw = asJson(await api.call("storage_locations"));
      if (current !== st) return;
      if (!raw.ok) st.locationsError = raw.msg || "存储位置巡检失败";
      else st.locations = raw;
    } catch (e) {
      if (current !== st) return;
      st.locationsError = "存储位置巡检失败：" + String((e && e.message) || e);
    }
    st.locationsBusy = false;
    render();
  }

  async function loadMissing(st) {
    if (st.missingBusy) return;
    st.missingBusy = true;
    st.missingError = "";
    render();
    try {
      const raw = asJson(await api.call("lib_missing_plan"));
      if (current !== st) return;
      if (!raw.ok) {
        st.missingError = raw.msg || "生成缺失清单失败";
      } else {
        st.missingPlan = raw;
        st.missingSel = new Set();
      }
    } catch (e) {
      if (current !== st) return;
      st.missingError = "生成缺失清单失败：" + String((e && e.message) || e);
    }
    st.missingBusy = false;
    render();
  }

  function missingRejectText(raw) {
    return list(raw.rejected).slice(0, 3).map((x) => String(x.reason || "")).filter(Boolean).join("；");
  }

  async function relinkMissing(st) {
    const ids = Array.from(st.missingSel || []);
    if (!ids.length) { st.message = "请先勾选要重连的缺失条目"; render(); return; }
    const chosen = list((st.missingPlan || {}).items).filter((item) => ids.includes(String(item.id)));
    const bad = chosen.filter((item) => item.status !== "relinkable");
    if (bad.length) {
      st.message = "只能重连 1:1 匹配的条目；请取消勾选 " + bad.length + " 条歧义/无匹配项";
      render();
      return;
    }
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("将把 " + chosen.length + " 条缺失行的收藏与标签复制到对应新行，" +
          "并删除旧索引行。只改数据库，不移动、不删除任何文件。确认？")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.missingBusy = true;
    st.message = "正在重连…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("lib_missing_relink", ids, true));
      if (current !== st) return;
      st.missingBusy = false;
      if (!raw.ok) {
        const why = missingRejectText(raw);
        st.message = raw.msg || ("重连失败" + (why ? "：" + why : ""));
        render();
        return;
      }
      st.result = raw.msg || ("已重连 " + Number(raw.relinked || 0) + " 条缺失行");
      await loadMissing(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.missingBusy = false;
      st.message = "重连失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function purgeMissing(st) {
    const ids = Array.from(st.missingSel || []);
    if (!ids.length) { st.message = "请先勾选要清理的缺失条目"; render(); return; }
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("将删除 " + ids.length + " 条缺失索引行及其标签关联。" +
          "只删数据库行，不删除任何文件与海报，且不可撤销。确认？")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.missingBusy = true;
    st.message = "正在清理缺失索引行…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("lib_missing_purge", ids, true));
      if (current !== st) return;
      st.missingBusy = false;
      if (!raw.ok) {
        const why = missingRejectText(raw);
        st.message = raw.msg || ("清理失败" + (why ? "：" + why : ""));
        render();
        return;
      }
      st.result = raw.msg || ("已删除 " + Number(raw.purged || 0) + " 条缺失索引行");
      await loadMissing(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.missingBusy = false;
      st.message = "清理失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function loadDbHealth(st, deep) {
    if (st.dbBusy) return;
    st.dbBusy = true;
    st.dbError = "";
    st.message = deep ? "正在进行深度完整性检查…" : "正在检查资源库数据库…";
    render();
    try {
      const raw = asJson(await api.call("lib_db_health", !!deep));
      if (current !== st) return;
      if (!raw.ok) st.dbError = raw.msg || "数据库检查失败";
      else st.dbHealth = raw;
    } catch (e) {
      if (current !== st) return;
      st.dbError = "数据库检查失败：" + String((e && e.message) || e);
    }
    st.dbBusy = false;
    st.message = "";
    render();
  }

  async function vacuumDb(st) {
    if (st.dbBusy) return;
    st.dbBusy = true;
    st.dbError = "";
    st.message = "正在读取压缩预览…";
    render();
    let preview;
    try {
      preview = asJson(await api.call("lib_db_vacuum", false));
    } catch (e) {
      if (current !== st) return;
      st.dbBusy = false;
      st.dbError = "压缩预览失败：" + String((e && e.message) || e);
      render();
      return;
    }
    if (current !== st) return;
    st.dbBusy = false;
    if (!preview.ok) {
      st.dbError = preview.msg || "压缩预览失败";
      render();
      return;
    }
    if (preview.busy) {
      st.dbError = preview.busy;
      render();
      return;
    }
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("将在同目录创建快照后压缩资源库数据库，预计可回收 " +
          fmtBytes(preview.reclaimable_bytes) + "。只改数据库文件，不修改条目内容与媒体。确认？")
        : false;
    } catch (_) { ok = false; }
    if (!ok) { st.message = "已取消压缩"; render(); return; }
    st.dbBusy = true;
    st.message = "正在创建快照并压缩数据库…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("lib_db_vacuum", true));
      if (current !== st) return;
      st.dbBusy = false;
      if (!raw.ok) {
        st.dbError = raw.msg || "压缩失败";
        render();
        return;
      }
      st.result = "已压缩：" + fmtBytes(raw.before_bytes) + " → " + fmtBytes(raw.after_bytes) +
        "；快照：" + (raw.snapshot || "未生成");
      await loadDbHealth(st, false);
      return;
    } catch (e) {
      if (current !== st) return;
      st.dbBusy = false;
      st.dbError = "压缩失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function loadArchive(st) {
    st.archiveError = "";
    try {
      const raw = asJson(await api.call("model_archive_state"));
      if (current !== st) return;
      if (!raw.ok) st.archiveError = raw.msg || "读取模型归档失败";
      else {
        st.arch = raw;
        st.arcDir = raw.archive_dir || "";
      }
    } catch (e) {
      if (current !== st) return;
      st.archiveError = "读取模型归档失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function pickArchiveDir(st) {
    try {
      const dir = await api.call("pick_dir");
      if (current !== st || !dir) return;
      st.arcDir = String(dir);
      st.message = "已选择归档目录；点「保存」后生效";
      render();
    } catch (e) {
      if (current !== st) return;
      st.message = "选择目录失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function saveArchiveDir(st) {
    st.busy = true;
    st.message = "正在保存归档目录…";
    render();
    try {
      const raw = asJson(await api.call("model_archive_settings", st.arcDir || ""));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "保存归档目录失败";
        render();
        return;
      }
      st.arch = raw;
      st.arcDir = raw.archive_dir || "";
      st.message = raw.msg || "归档目录已保存";
      render();
      try { window.dispatchEvent(new CustomEvent("cft-archive-changed")); } catch (_) { }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "保存归档目录失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function restoreArchived(st, path) {
    if (!path) return;
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("把该模型及侧车从归档移回原位置？原位置已有同名文件时会整批拒绝。")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在恢复归档模型…";
    render();
    try {
      const raw = asJson(await api.call("model_archive_restore", [path], true));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "恢复失败";
        render();
        return;
      }
      st.arch = raw.state || st.arch;
      st.arcDir = (raw.state || {}).archive_dir || st.arcDir;
      st.message = raw.msg || "已恢复";
      render();
      try { window.dispatchEvent(new CustomEvent("cft-archive-changed")); } catch (_) { }
      if (typeof window.mmScan === "function") { try { window.mmScan(); } catch (_) { } }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "恢复失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function loadHealth(st, deep) {
    if (st.healthBusy) return;
    st.healthBusy = true;
    st.healthError = "";
    st.message = deep ? "正在深度校验备份哈希…" : "正在检查备份结构…";
    render();
    try {
      const raw = asJson(await api.call("backup_health", !!deep));
      if (current !== st) return;
      st.healthBusy = false;
      if (!raw.ok) st.healthError = raw.msg || "备份健康检查失败";
      else st.health = raw;
      st.message = raw.ok
        ? (deep ? "深度校验完成" : "结构检查完成") : "";
    } catch (e) {
      if (current !== st) return;
      st.healthBusy = false;
      st.healthError = "备份健康检查失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function onAction(st, act, btn) {
    if (!act) return;
    if (act === "audit") { await loadAudit(st); return; }
    if (act === "health-run") { await loadHealth(st, false); return; }
    if (act === "health-deep") { await loadHealth(st, true); return; }
    if (act === "storage-run") { await loadStorage(st); return; }
    if (act === "storage-copy") { await copyStorage(st); return; }
    if (act === "loc-run") { await loadLocations(st); return; }
    if (act === "cache-run") { await loadCachePlan(st); return; }
    if (act === "cache-recycle") { await recycleCache(st); return; }
    if (act === "miss-run") { await loadMissing(st); return; }
    if (act === "miss-relink") { await relinkMissing(st); return; }
    if (act === "miss-purge") { await purgeMissing(st); return; }
    if (act === "db-run") { await loadDbHealth(st, false); return; }
    if (act === "db-deep") { await loadDbHealth(st, true); return; }
    if (act === "db-vacuum") { await vacuumDb(st); return; }
    if (act === "arc-pick") { await pickArchiveDir(st); return; }
    if (act === "arc-save") { await saveArchiveDir(st); return; }
    if (act === "arc-plan") {
      if (typeof window.CftModelArchive?.openPlan === "function") window.CftModelArchive.openPlan([]);
      else st.message = "归档面板未加载";
      render();
      return;
    }
    if (act === "arc-restore") { await restoreArchived(st, btn && btn.dataset.path); return; }
    if (act === "rec-refresh") { await loadRecovery(st); return; }
    if (act === "rec-pick") { await pickRecoveryDir(st); return; }
    if (act === "rec-save") { await saveRecoverySettings(st); return; }
    if (act === "rec-create") { await createRecoveryPoint(st); return; }
    if (act === "rec-preview") { await previewRecoveryPoint(st, btn && btn.dataset.path); return; }
    if (act === "export") { await chooseExport(st); return; }
    if (act === "export-yes") { await submitExport(st, true); return; }
    if (act === "export-cancel") { st.pendingExport = ""; st.message = ""; render(); return; }
    if (act === "pick-restore") { await chooseRestore(st); return; }
    if (act === "diag-support") { await makeSupport(st); return; }
    if (act === "diag-slow") { await loadSlow(st); return; }
    if (act === "diag-files") { await loadSupport(st); return; }
    if (act === "diag-ops") { await loadOps(st); return; }
    if (act === "restore-all") { selectAllRestore(st, true); return; }
    if (act === "restore-none") { selectAllRestore(st, false); return; }
    if (act === "restore-yes") { await confirmRestore(st); return; }
    if (act === "restore-cancel") { st.preview = null; st.zip = ""; st.message = "已取消恢复"; render(); return; }
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "数据与备份");
    const st = {
      mask, dlg, audit: null, auditError: "", busy: false, message: "", result: "",
      preview: null, zip: "", pendingExport: "", includeHash: false, includePosters: false,
      keepSecrets: true, aiOff: null, rec: null, recovery: null, recoveryError: "",
      slow: null, support: null, ops: null, diagBusy: false, opsBusy: false, diagMessage: "",
      storage: null, storageBusy: false, storageError: "",
      locations: null, locationsBusy: false, locationsError: "",
      cachePlan: null, cacheSel: new Set(), cacheBusy: false, cacheError: "",
      missingPlan: null, missingSel: new Set(), missingBusy: false, missingError: "",
      dbHealth: null, dbBusy: false, dbError: "",
      arch: null, archiveError: "", arcDir: "",
      health: null, healthBusy: false, healthError: "",
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("app_state", close,
        { group: "dialogs", kind: "info", title: "数据与备份", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("click", (e) => {
      if (e.target.closest(".appst-close")) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    loadAudit(st);
    loadRecovery(st);
    loadArchive(st);
    loadOps(st);
    st._archiveListener = () => {
      if (current !== st) return;
      loadArchive(st);
    };
    try { window.addEventListener("cft-archive-changed", st._archiveListener); } catch (_) { }
  }

  window.CftAppState = { open, close };
})();
