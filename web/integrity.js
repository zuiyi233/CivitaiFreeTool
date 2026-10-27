/* 内容索引与完整性面板：只读体检，重新下载/回收站都必须显式确认。 */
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
  const fmtSize = (bytes) => {
    const n = Number(bytes || 0);
    if (!n) return "0 B";
    if (typeof window.fmtSize === "function") return window.fmtSize(n);
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : v) + " " + u[i];
  };
  const shortHash = (sha) => {
    const s = String(sha || "");
    return s ? s.slice(0, 12) + "…" : "";
  };
  const clock = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "从未";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "未知"; }
  };
  const openFolder = (path) => api.call("open_in_folder", path).catch(() =>
    api.call("open_folder_location", path));

  const VERDICT = {
    bad: { label: "损坏 / 异常", cls: "bad" },
    warn: { label: "警告", cls: "warn" },
    unknown: { label: "未知", cls: "unknown" },
    ok: { label: "正常", cls: "ok" },
  };
  const verdictOf = (v) => VERDICT[v] || VERDICT.unknown;
  const HEADER = { ok: "头正常", bad: "头异常", unknown: "无法判定", skipped: "不适用" };
  const PICKLE = { ok: "前缀正常", warn: "可疑 opcode", unknown: "未知", skipped: "不扫描" };
  const SIDECAR = { claims: "有 SHA 声明", no_claim: "无 SHA 声明", missing: "缺失", unreadable: "无法读取" };
  const INDEX = { indexed: "已索引", stale: "需重算", missing: "未索引" };
  const SEVERITY = {
    invalid: { label: "数据异常", cls: "bad" },
    conflict: { label: "冲突", cls: "warn" },
    duplicate: { label: "完全重复", cls: "ok" },
  };
  const CONFLICT_KIND = {
    basename: "跨目录同名",
    relpath: "同相对路径跨多个模型根",
    "model-version": "同一 model / version 多份文件",
  };
  const HASH_STATE = {
    same: "SHA 全部一致", different: "SHA 不同", partial: "部分 SHA 已知",
    unknown: "SHA 未知",
  };

  function hashText(item) {
    const h = item.hash || {};
    if (h.status === "match") return "与侧车一致";
    if (h.status === "mismatch") return "不一致";
    if (h.status === "no_claim") return "已计算，侧车无声明";
    return "未计算";
  }

  function itemExists(item) {
    return !(item.issues || []).some((i) => i.code === "missing");
  }

  function canRedownload(item) {
    const sc = item.sidecar || {};
    return !!(sc.version_id && (sc.model_id || sc.version_id));
  }

  function issueList(item, limit) {
    const issues = (item.issues || []).filter((i) => i.severity !== "info");
    if (!issues.length) return "";
    return '<ul class="int-issues">' + issues.slice(0, limit || 20).map((i) =>
      '<li class="int-issue ' + escText(i.severity || "info") + '">' +
      '<span class="int-issue-code">' + escText(i.code || "") + '</span>' +
      '<span>' + escText(i.msg || "") + '</span></li>').join("") +
      (issues.length > (limit || 20) ? '<li class="int-dim">还有 ' + (issues.length - (limit || 20)) + ' 条…</li>' : "") +
      "</ul>";
  }

  function actionButtons(item, st) {
    const key = st.pending && st.pending.key === item.path ? st.pending : null;
    if (key) {
      const warn = key.act === "redownload"
        ? "先移入回收站，再按同版本重新下载？"
        : (item.orphan_part ? "确认清理这个未完成的 .part 临时文件？" : "确认移入回收站？");
      return '<div class="int-confirm" role="alert">' +
        '<span>' + escText(warn) + '</span>' +
        '<button class="btn btn-danger int-yes" type="button" data-int-confirm="yes">确认</button>' +
        '<button class="btn int-no" type="button" data-int-confirm="no">取消</button></div>';
    }
    let html = '<button class="btn int-act" type="button" data-int-act="open" data-int-path="' + escText(item.path) + '">打开目录</button>';
    if (!item.orphan_part && (!item.index || item.index.status !== "indexed")) {
      html += '<button class="btn int-act" type="button" data-int-act="index" data-int-path="' + escText(item.path) + '">计算哈希</button>';
    }
    if (!item.orphan_part && canRedownload(item)) {
      html += '<button class="btn int-act" type="button" data-int-act="redownload" data-int-path="' + escText(item.path) + '">重新下载</button>';
    }
    if (itemExists(item)) {
      html += '<button class="btn btn-danger int-act" type="button" data-int-act="recycle" data-int-path="' + escText(item.path) + '">' +
        (item.orphan_part ? "清理临时文件" : "移入回收站") + "</button>";
    }
    return '<div class="int-actions">' + html + "</div>";
  }

  function facts(item) {
    const idx = item.index || {};
    const header = item.header || {};
    const pickle = item.pickle || {};
    const sidecar = item.sidecar || {};
    const parts = [];
    parts.push('<span class="int-fact"><b>索引</b>' + escText(INDEX[idx.status] || idx.status || "-") + "</span>");
    parts.push('<span class="int-fact"><b>头校验</b>' + escText(HEADER[header.status] || "-") + "</span>");
    parts.push('<span class="int-fact"><b>SHA256</b>' + escText(hashText(item)) + "</span>");
    parts.push('<span class="int-fact"><b>侧车</b>' + escText(SIDECAR[sidecar.status] || "-") + "</span>");
    if (pickle.status && pickle.status !== "skipped") {
      parts.push('<span class="int-fact"><b>旧格式扫描</b>' + escText(PICKLE[pickle.status] || "-") +
        (pickle.partial ? "（仅前缀 " + fmtSize(pickle.scanned_bytes) + "）" : "") + "</span>");
    }
    if (idx.status === "indexed" && idx.sha256) {
      parts.push('<span class="int-fact int-mono" title="' + escText(idx.sha256) + '"><b>内容哈希</b>' + escText(shortHash(idx.sha256)) + "</span>");
    }
    return '<div class="int-facts">' + parts.join("") + "</div>";
  }

  function card(item, st) {
    const v = verdictOf(item.verdict);
    return '<div class="int-card int-' + v.cls + '">' +
      '<div class="int-card-head"><span class="int-badge ' + v.cls + '">' + v.label + "</span>" +
      "<strong>" + escText(item.name || item.path || "文件") + "</strong>" +
      '<span class="int-dim">' + fmtSize(item.size) + "</span></div>" +
      '<div class="int-path" title="' + escText(item.path) + '">' + escText(item.path) + "</div>" +
      (item.orphan_part ? "" : facts(item)) + issueList(item) + actionButtons(item, st) + "</div>";
  }

  // ---------------- 对话框 ----------------
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    if (st.timer) { clearTimeout(st.timer); st.timer = null; }
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function statusHtml(st) {
    const status = st.status || {};
    const cov = status.coverage || {};
    const idx = status.index || {};
    const pct = cov.percent == null ? null : Math.max(0, Math.min(100, Number(cov.percent)));
    const running = !!status.running;
    const done = Number(status.done || 0), total = Number(status.total || 0);
    const progress = total ? Math.round(done * 100 / total) : 0;
    const coverageText = cov.models
      ? "覆盖率 " + (pct == null ? "-" : pct + "%") + " · 已索引 " + Number(cov.indexed || 0) +
        " / " + cov.models + " 个模型" + (cov.stale ? " · 过期 " + cov.stale : "")
      : "索引条目 " + Number(idx.entries || cov.entries || 0) + " 个（模型库尚未扫描，覆盖率未知）";
    const errors = Array.isArray(status.errors) ? status.errors : [];
    return '<div class="int-status">' +
      '<div class="int-cov"><strong>' + escText(coverageText) + "</strong>" +
      '<div class="int-dim">索引文件 ' + escText(idx.path || "-") + " · 更新 " + clock(status.at || idx.updated_at) + "</div>" +
      (pct == null ? "" : '<div class="int-bar" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100"><i style="width:' + pct + '%"></i></div>') +
      "</div>" +
      '<div class="int-actions">' +
      '<button class="btn' + (st.view === "conflicts" ? "" : " btn-primary") + ' int-view-report" type="button">体检结果</button>' +
      '<button class="btn' + (st.view === "conflicts" ? " btn-primary" : "") + ' int-view-conflicts" type="button">同名冲突</button>' +
      '<button class="btn btn-primary int-start" type="button"' + (running ? " disabled" : "") + ">开始索引</button>" +
      '<button class="btn int-pause" type="button"' + (running ? "" : " disabled") + ">暂停</button>" +
      '<button class="btn int-report" type="button">' + (st.scopePaths ? "体检当前模型" : "全库体检") + "</button>" +
      (st.scopePaths ? '<button class="btn int-report-all" type="button">全库体检</button>' : "") +
      '<button class="btn int-plan-open" type="button">清理计划</button>' +
      '<button class="btn int-refresh" type="button">刷新状态</button>' +
      "</div></div>" +
      (running
        ? '<div class="int-progress"><div class="int-bar"><i style="width:' + progress + '%"></i></div>' +
          '<div class="int-dim">正在索引 ' + done + " / " + total + "（" + progress + "%）" +
          (status.current ? " · " + escText(status.current) : "") + "</div></div>"
        : "") +
      (status.msg ? '<div class="int-status-line">' + escText(status.msg) + "</div>" : "") +
      (st.message ? '<div class="int-message">' + escText(st.message) + "</div>" : "") +
      (errors.length
        ? '<details class="int-errors"><summary>错误 ' + errors.length + " 条</summary><ul>" +
          errors.slice(0, 30).map((e) => "<li>" + escText(e.path ? e.path + "：" : "") + escText(e.msg || "") + "</li>").join("") +
          (errors.length > 30 ? "<li>还有 " + (errors.length - 30) + " 条…</li>" : "") + "</ul></details>"
        : "") +
      (status.warnings && status.warnings.length
        ? '<div class="int-warnline">' + status.warnings.map(escText).join("<br/>") + "</div>" : "");
  }

  function reportHtml(st) {
    const report = st.report;
    if (!report) {
      return st.reportLoading ? '<div class="int-note">正在体检…</div>' : "";
    }
    if (!report.ok) {
      return '<div class="int-error">' + escText(report.msg || "体检失败") + "</div>";
    }
    const items = Array.isArray(report.items) ? report.items : [];
    const groups = { bad: [], warn: [], unknown: [], ok: [] };
    for (const item of items) {
      const v = verdictOf(item.verdict).cls;
      (groups[v] || groups.unknown).push(item);
    }
    const labels = { bad: "损坏 / 异常", warn: "警告", unknown: "未知（不代表安全）", ok: "正常" };
    const summary = report.summary || {};
    let html = '<div class="int-summary">' +
      ["bad", "warn", "unknown", "ok"].map((k) =>
        '<span class="int-badge ' + k + '">' + labels[k] + " " + Number(summary[k] || 0) + "</span>").join("") +
      '<span class="int-dim">检查 ' + items.length + " 个文件" +
      (report.truncated ? "（已截断）" : "") + " · " + clock(report.checked_at) + "</span></div>";
    for (const key of ["bad", "warn", "unknown", "ok"]) {
      const list = groups[key];
      if (!list.length) continue;
      const body = list.map((item) => card(item, st)).join("");
      html += key === "ok"
        ? '<details class="int-group"><summary>' + labels[key] + " " + list.length + "</summary>" + body + "</details>"
        : '<div class="int-group"><div class="int-group-head">' + labels[key] + " " + list.length + "</div>" + body + "</div>";
    }
    const parts = Array.isArray(report.orphan_parts) ? report.orphan_parts : [];
    if (parts.length) {
      html += '<div class="int-group"><div class="int-group-head">孤儿 .part 文件 ' + parts.length +
        ' <span class="int-dim">（没有对应下载任务；只提示，不自动删除）</span></div>' +
        parts.map((p) => {
          const item = { path: p.path, name: p.path.replace(/^.*[\\\\/]/, ""), size: p.size,
                         verdict: "warn", orphan_part: true,
                         issues: [{ severity: "warn", code: "orphan_part",
                         msg: "未完成的临时文件" + (p.base_exists ? "，同名成品已存在" : "，没有同名成品") }] };
          return card(item, st);
        }).join("") + "</div>";
    }
    if (report.warnings && report.warnings.length) {
      html += '<div class="int-warnline">' + report.warnings.map(escText).join("<br/>") + "</div>";
    }
    return html;
  }

  function planChecked(st, path) {
    return st.planSelected && st.planSelected.has(path) ? " checked" : "";
  }

  function planRow(st, path, name, meta) {
    return '<label class="int-plan-row"><input type="checkbox" data-plan-path="' + escText(path) + '"' +
      planChecked(st, path) + '/><span class="int-plan-name">' + escText(name) + "</span>" +
      '<span class="int-dim">' + escText(meta) + "</span></label>";
  }

  function planHtml(st) {
    if (st.planLoading) return '<div class="int-note">正在生成清理计划…</div>';
    const plan = st.plan;
    if (!plan) return "";
    if (!plan.ok) return '<div class="int-error">' + escText(plan.msg || "清理计划失败") + "</div>";
    const duplicates = Array.isArray(plan.duplicates) ? plan.duplicates : [];
    const conflicts = Array.isArray(plan.conflicts) ? plan.conflicts : [];
    const orphans = Array.isArray(plan.orphans) ? plan.orphans : [];
    const totals = plan.totals || {};
    const cov = plan.coverage || {};
    let html = '<div class="int-plan"><div class="int-plan-head"><strong>清理计划</strong>' +
      '<span class="int-dim">覆盖 ' + Number(cov.indexed || 0) + " / " + Number(cov.models || 0) +
      " 个已索引模型" + (cov.percent == null ? "" : " · " + cov.percent + "%") +
      " · 可释放约 " + fmtSize(Number(totals.waste_bytes || 0) + Number(totals.orphan_bytes || 0)) +
      " · " + clock(plan.checked_at) + "</span></div>" +
      '<div class="int-note">只认 size/mtime 与索引一致的新鲜 SHA256；没有哈希的文件不会参与判定。' +
      "所有清理都移入回收站（可还原），默认不勾选任何文件。</div>";
    if (!duplicates.length && !conflicts.length && !orphans.length) {
      html += '<div class="int-note">没有发现可证明的重复、同名冲突或孤儿文件。</div>';
    }
    if (duplicates.length) {
      html += '<div class="int-group"><div class="int-group-head">完全相同的文件 ' + duplicates.length +
        " 组 · 可释放 " + fmtSize(totals.waste_bytes || 0) +
        ' <span class="int-dim">（建议保留只作参考，不会替你保留或清理）</span></div>' +
        duplicates.slice(0, 100).map((group) =>
          '<div class="int-plan-group"><div class="int-plan-keep">建议保留 <b>' +
          escText(group.keep_name) + "</b><div class='int-dim'>" + escText(group.keep_dir) +
          " · " + fmtSize(group.size) + "</div></div>" +
          (group.dups || []).map((dup) =>
            planRow(st, dup.path, dup.name, dup.dir + " · " + fmtSize(dup.size))).join("") +
          "</div>").join("") + "</div>";
    }
    if (conflicts.length) {
      html += '<div class="int-group"><div class="int-group-head">同名同体积但内容不同 ' + conflicts.length +
        ' 组 <span class="int-dim">（不提供清理建议，请人工核对）</span></div>' +
        conflicts.slice(0, 50).map((group) =>
          '<div class="int-plan-group"><div class="int-plan-keep"><b>' + escText(group.name) +
          "</b><div class='int-dim'>" + fmtSize(group.size) + " · 多个不同 SHA256</div></div>" +
          (group.items || []).map((item) =>
            '<div class="int-plan-conflict"><span>' + escText(item.path) + "</span>" +
            '<span class="int-dim">' + escText(shortHash(item.sha256)) + "</span></div>").join("") +
          "</div>").join("") + "</div>";
    }
    if (orphans.length) {
      const kindLabel = { sidecar: "孤儿附属", images: "孤儿预览目录", part: "未完成 .part" };
      html += '<div class="int-group"><div class="int-group-head">孤儿文件 ' + orphans.length +
        " 个 · 约 " + fmtSize(totals.orphan_bytes || 0) +
        ' <span class="int-dim">（没有对应模型本体）</span></div>' +
        orphans.slice(0, 200).map((row) =>
          planRow(st, row.path, row.name,
                  (kindLabel[row.kind] || row.kind || "孤儿") + " · " + fmtSize(row.size) +
                  (row.kind === "part" && row.base_exists ? " · 同名成品已存在" : ""))).join("") +
        "</div>";
    }
    const warnings = Array.isArray(plan.warnings) ? plan.warnings : [];
    if (warnings.length) {
      html += '<div class="int-warnline">' + warnings.map(escText).join("<br/>") + "</div>";
    }
    html += '<div class="int-actions">' +
      '<button class="btn int-plan-all" type="button">全选可清理</button>' +
      '<button class="btn int-plan-none" type="button">全不选</button>' +
      '<button class="btn int-plan-copy" type="button">复制计划 JSON</button>' +
      '<button class="btn btn-danger int-plan-apply" type="button">移入回收站（0）</button>' +
      '<button class="btn int-plan-close" type="button">收起</button></div></div>';
    return html;
  }

  function planCount(st) {
    const btn = st.dlg.querySelector(".int-plan-apply");
    if (!btn) return;
    const n = st.planSelected ? st.planSelected.size : 0;
    btn.textContent = "移入回收站（" + n + "）";
    btn.disabled = !n;
  }

  function conflictHtml(st) {
    if (st.conflictsLoading) return '<div class="int-note">正在检测同名冲突…</div>';
    if (st.conflictsError) return '<div class="int-error">' + escText(st.conflictsError) + "</div>";
    const data = st.conflicts;
    if (!data) {
      return '<div class="int-note">检测跨目录同名、同相对路径跨模型根与同 model/version 多份文件。' +
        '只有新鲜 SHA256 全部一致才算完全重复；只读，不移动文件。</div>' +
        '<div class="int-actions"><button class="btn btn-primary int-conflict-refresh" type="button">检测冲突</button></div>';
    }
    if (!data.ok) return '<div class="int-error">' + escText(data.msg || "同名冲突检测失败") + "</div>";
    const groups = Array.isArray(data.groups) ? data.groups : [];
    const totals = data.totals || {};
    const kindHtml = Object.keys(CONFLICT_KIND).map((kind) => {
      const rows = groups.map((g, index) => ({ g, index })).filter((x) => x.g.kind === kind);
      if (!rows.length) return "";
      return '<div class="int-group"><div class="int-group-head">' + escText(CONFLICT_KIND[kind]) +
        " " + rows.length + "</div>" + rows.map(({ g, index }) => {
          const sev = SEVERITY[g.severity] || SEVERITY.conflict;
          const paths = (g.paths || []).map((p) =>
            '<div class="int-conflict-path"><span class="int-mono" title="' + escText(p.path) + '">' +
            escText(p.path) + "</span><span class=\"int-dim\">" + fmtSize(p.size) + " · " +
            (p.sha_state === "known" ? escText(shortHash(p.sha256)) : "SHA unknown") +
            (p.exists === false ? " · 缺失" : "") + "</span></div>").join("");
          return '<div class="int-card int-conflict-group">' +
            '<div class="int-card-head"><span class="int-badge ' + sev.cls + '">' + sev.label + "</span>" +
            "<strong>" + escText(g.label) + "</strong>" +
            '<span class="int-dim">' + Number(g.count || 0) + " 个 · " + fmtSize(g.bytes) +
            " · " + escText(HASH_STATE[g.hash_state] || g.hash_state || "unknown") + "</span></div>" +
            paths + (g.paths_truncated ? '<div class="int-dim">路径已截断，仅显示前 ' + (g.paths || []).length + " 个</div>" : "") +
            '<div class="int-actions">' +
            '<button class="btn int-conflict-usage" type="button">使用画像</button>' +
            '<button class="btn int-conflict-plan" type="button">清理计划</button>' +
            '<button class="btn int-conflict-archive" type="button" data-conflict-group="' + index + '">归档…</button>' +
            "</div></div>";
        }).join("") + "</div>";
    }).join("");
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    return '<div class="int-conflict">' +
      '<div class="int-summary">' +
        '<span class="int-badge bad">数据异常 ' + Number(totals.invalid || 0) + "</span>" +
        '<span class="int-badge warn">冲突 ' + Number(totals.conflict || 0) + "</span>" +
        '<span class="int-badge ok">完全重复 ' + Number(totals.duplicate || 0) + "</span>" +
        '<span class="int-dim">文件 ' + Number(totals.files || 0) + " · SHA 已知 " +
          Number(totals.known_hashes || 0) + " / 未知 " + Number(totals.unknown_hashes || 0) + "</span>" +
      "</div>" +
      '<div class="int-note">只有所有文件都有新鲜 SHA256 且完全一致才判「完全重复」（可去清理计划）；' +
        "哈希不同、部分缺失或全部未知一律「冲突」，不会自动处理。同一路径重复出现判「数据异常」。</div>" +
      (!data.library_ready ? '<div class="int-note">模型库尚未扫描：先扫描模型库再检测。</div>' : "") +
      '<div class="int-actions"><button class="btn int-conflict-refresh" type="button">刷新冲突</button></div>' +
      (kindHtml || '<div class="int-note">没有发现同名、同相对路径或同版本多文件。</div>') +
      (warnings.length ? '<div class="int-warnline">' + warnings.map(escText).join("<br/>") + "</div>" : "") +
      "</div>";
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title int-head"><span>内容索引与完整性</span>' +
      '<button class="icon-btn int-close" type="button" aria-label="关闭">' +
      '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="int-lead">索引只读取配置的模型目录，分块计算内容 SHA256；体检不联网、不执行代码、不修改文件。' +
      '“未知”表示无法证明安全，不是通过。</p>' +
      (statusHtml(st) || '<div class="int-note">读取索引状态…</div>') +
      '<div class="int-body">' + (st.view === "conflicts" ? conflictHtml(st) :
        ((reportHtml(st) || '<div class="int-note">点「全库体检」查看每个文件的头校验、SHA256 对账与旧格式扫描结果。</div>') +
         planHtml(st))) + "</div>" +
      '<div class="rd-actions"><button class="btn int-close" type="button">关闭</button></div>';
    planCount(st);
  }

  function schedule(st) {
    if (st.timer) clearTimeout(st.timer);
    st.timer = setTimeout(async () => {
      if (current !== st) return;
      await refreshStatus(st, true);
      if (current !== st) return;
      if (st.status && st.status.running) {
        schedule(st);
      } else if (st.reportDirty) {
        st.reportDirty = false;
        await refreshReport(st, st.scopePaths);
      }
    }, 700);
  }

  async function refreshStatus(st, rerender) {
    try {
      st.status = asJson(await api.call("hash_index_status")) || {};
    } catch (e) {
      st.message = "索引状态读取失败：" + String((e && e.message) || e);
    }
    if (current !== st) return st.status;
    if (rerender !== false) render();
    return st.status;
  }

  async function refreshReport(st, paths) {
    st.reportLoading = true;
    st.message = st.message || "";
    render();
    try {
      const raw = paths ? await api.call("model_integrity_report", paths)
                        : await api.call("model_integrity_report");
      const report = asJson(raw);
      if (current !== st) return;
      st.report = report;
      st.reportLoading = false;
      if (!report.ok) st.message = report.msg || "体检失败";
    } catch (e) {
      if (current !== st) return;
      st.reportLoading = false;
      st.message = "体检失败：" + String((e && e.message) || e);
    }
    render();
  }

  function planSelectable(st) {
    const out = [];
    const plan = st.plan || {};
    (plan.duplicates || []).forEach((group) => (group.dups || []).forEach((dup) => out.push(dup.path)));
    (plan.orphans || []).forEach((row) => out.push(row.path));
    return out;
  }

  async function refreshConflicts(st) {
    st.conflictsLoading = true;
    st.conflictsError = "";
    render();
    try {
      const data = asJson(await api.call("model_conflicts"));
      if (current !== st) return;
      st.conflicts = data || { ok: false, msg: "同名冲突检测返回为空" };
    } catch (e) {
      if (current !== st) return;
      st.conflictsError = "同名冲突检测失败：" + String((e && e.message) || e);
    }
    st.conflictsLoading = false;
    render();
  }

  async function refreshPlan(st) {
    st.planLoading = true;
    st.message = "";
    render();
    try {
      const plan = asJson(await api.call("library_cleanup_plan"));
      if (current !== st) return;
      st.plan = plan || { ok: false, msg: "清理计划返回为空" };
      st.planSelected = new Set();
      if (!st.plan.ok) st.message = st.plan.msg || "清理计划失败";
    } catch (e) {
      if (current !== st) return;
      st.plan = { ok: false, msg: "清理计划失败：" + String((e && e.message) || e) };
      st.planSelected = new Set();
    }
    st.planLoading = false;
    render();
  }

  async function copyPlanJson(st) {
    try {
      await navigator.clipboard.writeText(JSON.stringify(st.plan || {}, null, 2));
      st.message = "清理计划已复制";
    } catch (_) {
      st.message = "复制失败：当前环境不允许访问剪贴板";
    }
    render();
  }

  async function waitCleanup(st) {
    for (let i = 0; i < 120; i++) {
      if (current !== st) return;
      const progress = asJson(await api.call("get_mm_progress"));
      if (!progress || !progress.running) {
        if (progress && progress.msg) st.message = progress.msg;
        return;
      }
      st.message = progress.msg || "正在移入回收站…";
      render();
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }

  async function applyPlan(st) {
    const paths = Array.from(st.planSelected || []);
    if (!paths.length) return;
    const ok = typeof window.confirmBox === "function"
      ? await window.confirmBox("以下 " + paths.length +
          " 个文件将移入回收站（可在回收站还原，不会直接删除）。同名附属文件会随主模型一并回收。")
      : false;
    if (!ok) return;
    let res;
    try {
      res = asJson(await api.call("mm_dedupe_delete", paths));
    } catch (e) {
      st.message = "清理失败：" + String((e && e.message) || e);
      render();
      return;
    }
    if (!res.ok) {
      st.message = res.msg || "清理未执行";
      render();
      return;
    }
    st.message = res.msg || "开始清理";
    st.planSelected = new Set();
    render();
    await waitCleanup(st);
    const doneMsg = st.message;
    st.plan = null;
    await refreshPlan(st);
    if (doneMsg) { st.message = doneMsg; render(); }
    if (st.report) await refreshReport(st, st.scopePaths);
  }

  async function startIndex(st, paths) {
    st.message = "";
    try {
      const res = asJson(await api.call("hash_index_start", paths || null, false));
      if (!res.ok) {
        st.message = res.msg || "无法开始索引";
        render();
        return false;
      }
      st.message = res.started ? "内容索引已开始" : (res.msg || "内容索引已在运行");
      st.reportDirty = !!st.report;
      await refreshStatus(st, false);
      render();
      schedule(st);
      return true;
    } catch (e) {
      st.message = "无法开始索引：" + String((e && e.message) || e);
      render();
      return false;
    }
  }

  async function pauseIndex(st) {
    try {
      const res = asJson(await api.call("hash_index_pause"));
      st.message = res.msg || (res.ok ? "已请求暂停" : "没有正在运行的内容索引");
    } catch (e) {
      st.message = "暂停失败：" + String((e && e.message) || e);
    }
    await refreshStatus(st, false);
    render();
    if (st.status && st.status.running) schedule(st);
  }

  function findItem(st, path) {
    if (!st.report) return null;
    const hit = (st.report.items || []).find((item) => item.path === path);
    if (hit) return hit;
    const part = (st.report.orphan_parts || []).find((p) => p.path === path);
    return part ? { path: part.path, name: part.path, size: part.size, verdict: "warn",
                    orphan_part: true,
                    issues: [{ severity: "warn", code: "orphan_part", msg: "未完成的临时文件" }] } : null;
  }

  async function repairRedownload(item) {
    const sc = item.sidecar || {};
    if (!sc.version_id) return { ok: false, msg: "侧车缺少版本 ID，无法自动重新下载" };
    if (itemExists(item)) {
      const removed = asJson(await api.call("rm_file", item.path));
      if (!removed.ok) return { ok: false, msg: removed.msg || "移入回收站失败，已停止重新下载" };
    }
    const payload = { model_id: String(sc.model_id || ""), version_id: String(sc.version_id) };
    if (sc.file_id) payload.file_ids = [String(sc.file_id)];
    try {
      const res = asJson(await api.call("download_model_dependencies", [payload]));
      let msg = res.ok ? "已加入下载队列" : (res.msg || "重新下载提交失败");
      if (!res.ok && res.items && res.items.length) msg += "：" + (res.items[0].msg || "");
      return { ok: !!res.ok, msg };
    } catch (e) {
      return { ok: false, msg: "重新下载失败：" + String((e && e.message) || e) };
    }
  }

  async function doRedownload(st, item) {
    const res = await repairRedownload(item);
    st.message = res.msg;
    await refreshReport(st, st.scopePaths);
  }

  async function confirmPending(st) {
    const pending = st.pending;
    st.pending = null;
    if (!pending) { render(); return; }
    const item = pending.item;
    if (pending.act === "recycle") {
      let res;
      if (item.orphan_part) {
        res = asJson(await api.call("recycle_orphan_parts", [item.path]));
        if (res.ok) {
          for (let i = 0; i < 30; i++) {
            const progress = asJson(await api.call("get_mm_progress"));
            if (!progress || !progress.running) break;
            await new Promise((resolve) => setTimeout(resolve, 300));
          }
          res.msg = "临时文件已移入回收站";
        }
      } else {
        res = asJson(await api.call("rm_file", item.path));
      }
      st.message = res.msg || (res.ok ? "已移入回收站" : "操作失败");
      await refreshReport(st, st.scopePaths);
      return;
    }
    if (pending.act === "redownload") {
      await doRedownload(st, item);
      return;
    }
    render();
  }

  async function onDialogClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".int-close")) { close(); return; }
    if (e.target.closest(".int-view-report")) { st.view = "report"; render(); return; }
    if (e.target.closest(".int-view-conflicts")) {
      st.view = "conflicts";
      render();
      if (!st.conflicts && !st.conflictsLoading) await refreshConflicts(st);
      return;
    }
    if (e.target.closest(".int-conflict-refresh")) { await refreshConflicts(st); return; }
    if (e.target.closest(".int-conflict-usage")) {
      if (!window.CftUsage) { st.message = "使用画像面板未加载"; render(); return; }
      close();
      CftUsage.openReport();
      return;
    }
    if (e.target.closest(".int-conflict-plan")) {
      st.view = "report";
      render();
      await refreshPlan(st);
      return;
    }
    const archiveBtn = e.target.closest(".int-conflict-archive");
    if (archiveBtn) {
      const group = ((st.conflicts || {}).groups || [])[Number(archiveBtn.dataset.conflictGroup)];
      const paths = ((group || {}).paths || []).map((p) => p.path).filter(Boolean);
      if (!window.CftModelArchive || !paths.length) {
        st.message = window.CftModelArchive ? "这一组没有可归档的路径" : "归档面板未加载";
        render();
        return;
      }
      close();
      window.CftModelArchive.openPlan(paths);
      return;
    }
    if (e.target.closest(".int-plan-open")) { await refreshPlan(st); return; }
    if (e.target.closest(".int-plan-close")) {
      st.plan = null;
      st.planSelected = new Set();
      render();
      return;
    }
    if (e.target.closest(".int-plan-all")) {
      st.planSelected = new Set(planSelectable(st));
      render();
      return;
    }
    if (e.target.closest(".int-plan-none")) {
      st.planSelected = new Set();
      render();
      return;
    }
    if (e.target.closest(".int-plan-copy")) { await copyPlanJson(st); return; }
    if (e.target.closest(".int-plan-apply")) { await applyPlan(st); return; }
    const confirm = e.target.closest("[data-int-confirm]");
    if (confirm) {
      if (confirm.dataset.intConfirm === "yes") await confirmPending(st);
      else { st.pending = null; render(); }
      return;
    }
    const btn = e.target.closest("[data-int-act]");
    if (btn) {
      const path = btn.dataset.intPath || "";
      const act = btn.dataset.intAct;
      const item = findItem(st, path);
      if (!item) return;
      if (act === "open") { openFolder(path); return; }
      if (act === "index") { await startIndex(st, [path]); return; }
      if (act === "recycle" || act === "redownload") {
        st.pending = { key: path, act, item };
        render();
      }
      return;
    }
    if (e.target.closest(".int-start")) { st.view = "report"; await startIndex(st, st.scopePaths); return; }
    if (e.target.closest(".int-pause")) { st.view = "report"; await pauseIndex(st); return; }
    if (e.target.closest(".int-report")) { st.view = "report"; await refreshReport(st, st.scopePaths); return; }
    if (e.target.closest(".int-report-all")) { st.view = "report"; await refreshReport(st, null); return; }
    if (e.target.closest(".int-refresh")) { await refreshStatus(st, true); return; }
  }

  function open(opts) {
    close();
    const options = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog int-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", options.title || "内容索引与完整性");
    const st = {
      opts: options, mask, dlg, status: null, report: options.report || null,
      scopePaths: Array.isArray(options.paths) && options.paths.length ? options.paths : null,
      reportLoading: false, reportDirty: false, message: "", pending: null,
      plan: null, planSelected: new Set(), planLoading: false,
      view: "report", conflicts: null, conflictsLoading: false, conflictsError: "",
      timer: null, aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("integrity", close,
        { group: "dialogs", kind: "info", title: "内容索引与完整性", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("click", onDialogClick);
    dlg.addEventListener("change", (e) => {
      const box = e.target.closest("[data-plan-path]");
      if (!box) return;
      if (box.checked) st.planSelected.add(box.dataset.planPath);
      else st.planSelected.delete(box.dataset.planPath);
      planCount(st);
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    refreshStatus(st, true).then(() => {
      if (current !== st) return;
      if (options.autoReport) refreshReport(st, st.scopePaths);
      if (st.status && st.status.running) schedule(st);
    });
  }

  // ---------------- 模型详情内联块 ----------------
  const detailState = new WeakMap();

  function inlineFacts(item) {
    const v = verdictOf(item.verdict);
    const bits = [];
    bits.push(HEADER[(item.header || {}).status] || "头校验未做");
    bits.push("SHA256 " + hashText(item));
    bits.push("侧车 " + (SIDECAR[(item.sidecar || {}).status] || "未知"));
    const pickle = item.pickle || {};
    if (pickle.status && pickle.status !== "skipped") {
      bits.push("旧格式 " + (PICKLE[pickle.status] || "未知") +
        (pickle.partial ? "（仅前缀）" : ""));
    }
    return '<div class="int-inline-head"><span class="int-badge ' + v.cls + '">' + v.label + "</span>" +
      '<span class="int-dim">' + bits.map(escText).join(" · ") + "</span></div>" +
      issueList(item, 4) +
      '<div class="int-actions">' +
      '<button class="btn int-act" type="button" data-int-inline="open">打开目录</button>' +
      (item.index && item.index.status === "indexed" ? "" :
        '<button class="btn int-act" type="button" data-int-inline="index">计算哈希</button>') +
      (canRedownload(item) ? '<button class="btn int-act" type="button" data-int-inline="redownload">重新下载</button>' : "") +
      (itemExists(item) ? '<button class="btn btn-danger int-act" type="button" data-int-inline="recycle">移入回收站</button>' : "") +
      '<button class="btn" type="button" data-int-inline="dialog">打开完整面板</button>' +
      "</div>";
  }

  async function fetchOne(path) {
    const report = asJson(await api.call("model_integrity_report", [path]));
    if (!report.ok) throw new Error(report.msg || "体检失败");
    return { report, item: (report.items || [])[0] || null };
  }

  async function mountDetail(el, path) {
    if (!el || !path) return;
    el.dataset.intPath = path;
    const token = String((detailState.get(el) || 0) + 1);
    detailState.set(el, token);
    const alive = () => el.isConnected && String(detailState.get(el)) === token && el.dataset.intPath === path;
    el.innerHTML = '<span class="dt-dim">体检中…</span>';
    let data;
    try { data = await fetchOne(path); } catch (e) {
      if (alive()) el.innerHTML = '<span class="dt-dim">' + escText("体检失败：" + String((e && e.message) || e)) + "</span>";
      return;
    }
    if (!alive()) return;
    if (!data.item) {
      el.innerHTML = '<span class="dt-dim">当前文件不在已配置的模型目录内，无法体检。</span>';
      return;
    }
    el.innerHTML = inlineFacts(data.item);
    if (!el._intBound) {
      el._intBound = true;
      el.addEventListener("click", async (ev) => {
        const btn = ev.target.closest("[data-int-inline]");
        if (!btn) return;
        const act = btn.dataset.intInline;
        const currentPath = el.dataset.intPath;
        let info;
        try { info = await fetchOne(currentPath); } catch (e) {
          el.innerHTML = '<span class="dt-dim">' + escText("体检失败：" + String((e && e.message) || e)) + "</span>";
          return;
        }
        const item = info.item;
        if (!item) return;
        if (act === "open") { openFolder(currentPath); return; }
        if (act === "dialog") { open({ paths: [currentPath], autoReport: true, title: "模型完整性" }); return; }
        if (act === "index") {
          const res = asJson(await api.call("hash_index_start", [currentPath], false));
          if (!res.ok && !res.running) {
            el.innerHTML = '<span class="dt-dim">' + escText(res.msg || "无法开始索引") + "</span>";
            return;
          }
          await inlinePoll(el, currentPath, alive);
          return;
        }
        if (act === "recycle" || act === "redownload") {
          const msg = act === "redownload"
            ? "先移入回收站，再按侧车记录的版本重新下载该文件？"
            : "把这一个模型文件及同名侧车移入回收站？";
          const ok = typeof window.confirmBox === "function" ? await window.confirmBox(msg) : false;
          if (!ok) return;                    // 确认框不可用 → 取消，绝不代确认
          if (act === "redownload") {
            const res = await repairRedownload(item);
            el.innerHTML = '<span class="dt-dim">' + escText(res.msg || "已处理") + "</span>";
            setTimeout(() => { if (alive()) mountDetail(el, currentPath); }, 1200);
          } else {
            const res = asJson(await api.call("rm_file", currentPath));
            el.innerHTML = '<span class="dt-dim">' + escText(res.msg || (res.ok ? "已移入回收站" : "操作失败")) + "</span>";
            if (res.ok) { setTimeout(() => { if (alive()) mountDetail(el, currentPath); }, 1200); }
          }
        }
      });
    }
  }

  async function inlinePoll(el, path, alive) {
    for (let i = 0; i < 240; i++) {
      await new Promise((r) => setTimeout(r, 500));
      if (!alive()) return;
      const status = asJson(await api.call("hash_index_status"));
      if (status.running) {
        el.innerHTML = '<span class="dt-dim">正在索引 ' + Number(status.done || 0) + " / " +
          Number(status.total || 0) + "…</span>";
        continue;
      }
      await mountDetail(el, path);
      return;
    }
    if (alive()) el.innerHTML = '<span class="dt-dim">索引耗时较长，请稍后点「打开完整面板」查看进度。</span>';
  }

  window.CftIntegrity = {
    open,
    close,
    openIndex: () => open({}),
    openReport: (paths) => open({ paths: paths || null, autoReport: true, title: "完整性体检" }),
    openForModel: (path) => open({ paths: [path], autoReport: true, title: "模型完整性" }),
    mountDetail,
  };
})();
