/* 模型使用画像：只读总览 + 单模型引用样本；清理只走回收站并二次确认。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const icon = (name) => '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  const fmtSize = (n) => (typeof window.fmtSize === "function" ? window.fmtSize(Number(n || 0)) : String(n || 0));
  const fmtTime = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
  };
  const ISSUES = { missing: "文件不存在", outside_roots: "不在模型目录内" };
  const TABS = [
    ["unused", "未引用"], ["multi_version", "多版本"],
    ["path_issues", "路径异常"], ["missing_sidecar", "缺侧车"],
  ];
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function head(st) {
    return '<div class="insp-head"><div><h3>' + escText(st.title) + '</h3>' +
      '<div class="insp-sub">' + escText(st.subtitle || "") + '</div></div>' +
      '<button class="icon-btn usage-close" type="button" aria-label="关闭">' + icon("x") + '</button></div>';
  }

  function coverageHtml(st) {
    const c = (st.data && st.data.coverage) || {};
    const media = Number(c.media_scanned || 0) + " / " + Number(c.media_total ? c.media_total : c.media_scanned || 0);
    const workflows = Number(c.workflows_scanned || 0) + (c.workflows_truncated ? "（已截断）" : "");
    const notes = Array.isArray(c.notes) ? c.notes : [];
    return '<div class="insp-sec">' +
      '<div class="insp-sec-h"><strong>覆盖范围</strong>' +
      '<span class="insp-badge">模型 ' + Number(c.models || 0) + '</span>' +
      '<span class="insp-badge">资源库 ' + escText(media) + '</span>' +
      '<span class="insp-badge">工作流 ' + escText(workflows) + '</span>' +
      (c.unused_reliable ? '<span class="insp-badge ok">未引用结论完整</span>' :
        '<span class="insp-badge warn">未引用结论不完整</span>') + '</div>' +
      '<div class="insp-kv">' +
      '<span>资源库目录</span><span>' + escText((c.media_ready ? "已扫描" : "未扫描或为空") +
        (c.media_no_meta ? "；" + c.media_no_meta + " 个文件无元数据" : "")) + '</span>' +
      '<span>工作流目录</span><span>' + escText((c.workflow_sources && c.workflow_sources.length)
        ? c.workflow_sources.join("；") : "未找到标准目录") + '</span>' +
      '<span>分析历史</span><span>' + escText(Number(c.workflow_history || 0) + " 个 JSON 文件") + '</span>' +
      '<span>扫描时间</span><span>' + escText(fmtTime(c.scanned_at)) + '</span>' +
      '</div>' +
      (notes.length ? '<ul class="insp-list">' + notes.map((n) => '<li>' + escText(n) + '</li>').join("") + '</ul>' : "") +
      '<div class="insp-actions">' +
      '<button class="btn" type="button" data-act="reload">' + icon("refresh") + '重新统计（含工作流）</button>' +
      '</div></div>';
  }

  function usageLine(item) {
    return '资源库 ' + Number(item.media_count || 0) + ' · 工作流 ' +
      Number(item.workflow_count || 0) + ' · 最后使用 ' + fmtTime(item.last_used) +
      (item.base ? ' · ' + item.base : "") + (item.type ? ' · ' + item.type : "");
  }

  function itemButtons(st, item, optional) {
    const opts = optional || {};
    let html = '<button class="btn" type="button" data-act="profile" data-path="' + escText(item.path) + '">查看引用</button>' +
      '<button class="btn" type="button" data-act="folder" data-path="' + escText(item.path) + '">' + icon("folder") + '位置</button>';
    if (opts.model !== false) {
      html += '<button class="btn" type="button" data-act="model" data-path="' + escText(item.path) + '">模型详情</button>';
    }
    if (opts.cleanup && st.data && st.data.coverage && st.data.coverage.unused_reliable) {
      const pending = st.pendingDelete === item.path;
      html += '<button class="btn btn-danger" type="button" data-act="delete" data-path="' + escText(item.path) + '">' +
        (pending ? "确认移入回收站" : "移入回收站") + '</button>';
    }
    return html;
  }

  function itemRow(st, item, optional) {
    const issue = item.path_issue ? '<span class="insp-badge miss">' + escText(ISSUES[item.path_issue] || item.path_issue) + '</span>' : "";
    const dup = item.duplicate_group ? '<span class="insp-badge warn">同名/同版本重复</span>' : "";
    const side = item.has_sidecar ? "" : '<span class="insp-badge warn">缺侧车</span>';
    return '<div class="insp-row usage-row">' +
      '<div class="usage-main"><div class="usage-title"><strong>' + escText(item.name || "未命名模型") + '</strong>' +
      issue + dup + side + '</div>' +
      '<div class="insp-dim">' + escText(usageLine(item)) + ' · ' + escText(fmtSize(item.size)) + '</div>' +
      '<div class="insp-path" title="' + escText(item.path) + '">' + escText(item.path) + '</div></div>' +
      '<div class="insp-actions usage-actions">' + itemButtons(st, item, optional) + '</div></div>';
  }

  function tabCount(st, key) {
    const data = st.data || {};
    if (key === "unused") return (data.unused || []).length;
    if (key === "multi_version") return (data.multi_version || []).length;
    if (key === "path_issues") return (data.path_issues || []).length;
    return (data.missing_sidecar || []).length;
  }

  function tabHtml(st) {
    return '<div class="insp-tabs usage-tabs" role="tablist" aria-label="使用画像分类">' +
      TABS.map(([key, label]) => '<button class="btn' + (st.tab === key ? " btn-primary" : "") +
        '" type="button" data-tab="' + key + '" role="tab" aria-selected="' + (st.tab === key) + '">' +
        escText(label) + ' ' + tabCount(st, key) + '</button>').join("") + '</div>';
  }

  function tabBody(st) {
    const data = st.data || {};
    if (st.tab === "multi_version") {
      const groups = data.multi_version || [];
      if (!groups.length) return '<div class="insp-note">没有同一模型 ID 下的多版本文件。</div>';
      return groups.slice(0, 100).map((g) =>
        '<div class="insp-sec"><div class="insp-sec-h"><strong>' + escText(g.name || ("模型 " + g.model_id)) +
        '</strong><span class="insp-badge">' + Number(g.count || 0) + ' 个文件</span>' +
        '<span class="insp-badge">' + Number((g.versions || []).length) + ' 个版本</span>' +
        '<span class="insp-dim">' + escText(fmtSize(g.size)) + '</span></div>' +
        '<div class="insp-dim">版本：' + escText((g.versions || []).join(" / ") || "—") + '</div>' +
        '<ul class="insp-list">' + (g.paths || []).map((p) =>
          '<li class="usage-path-row"><span class="insp-path">' + escText(p) + '</span>' +
          '<button class="btn btn-tiny" type="button" data-act="profile" data-path="' + escText(p) + '">查看引用</button>' +
          '<button class="btn btn-tiny" type="button" data-act="folder" data-path="' + escText(p) + '">位置</button></li>').join("") +
        '</ul></div>').join("") + (groups.length > 100 ? '<div class="insp-note">只显示前 100 组。</div>' : "");
    }
    const items = st.tab === "unused" ? (data.unused || [])
      : st.tab === "path_issues" ? (data.path_issues || []) : (data.missing_sidecar || []);
    if (!items.length) return '<div class="insp-note">这一分类没有条目。</div>';
    const limited = items.slice(0, 100);
    return '<div class="insp-sec">' +
      (st.tab === "unused" && !(data.coverage && data.coverage.unused_reliable)
        ? '<div class="insp-note usage-warn">覆盖范围不完整，这里的“未引用”只能作为线索，界面不会提供删除。</div>' : "") +
      limited.map((item) => itemRow(st, item, { cleanup: st.tab === "unused" })).join("") +
      (items.length > limited.length ? '<div class="insp-note">另有 ' + (items.length - limited.length) + ' 条，请缩小范围后刷新。</div>' : "") +
      '</div>';
  }

  function reportHtml(st) {
    if (st.loading) return head(st) + '<div class="insp-body"><div class="insp-note">正在统计模型引用…</div></div>';
    if (st.error) return head(st) + '<div class="insp-body"><div class="insp-error">' + escText(st.error) + '</div></div>' +
      '<div class="rd-actions"><button class="btn usage-close" type="button">关闭</button></div>';
    return head(st) + '<div class="insp-body">' + coverageHtml(st) + tabHtml(st) + tabBody(st) +
      (st.message ? '<div class="insp-note">' + escText(st.message) + '</div>' : "") + '</div>' +
      '<div class="rd-actions"><button class="btn usage-close" type="button">关闭</button></div>';
  }

  function sampleList(rows, kind) {
    if (!rows || !rows.length) return '<div class="insp-note">没有' + (kind === "media" ? "资源库" : "工作流") + '引用样本。</div>';
    return '<ul class="insp-list">' + rows.slice(0, 50).map((row) => {
      const name = kind === "media" ? (row.filename || row.path) : (row.title || row.path);
      return '<li class="usage-path-row"><span class="usage-sample">' + escText(name) +
        (row.ambiguous ? '<span class="insp-badge warn">同名多份</span>' : "") +
        '</span><span class="insp-dim">' + escText(fmtTime(row.mtime)) + '</span>' +
        '<button class="btn btn-tiny" type="button" data-act="folder" data-path="' + escText(row.path) + '">位置</button>' +
        (kind === "workflow" ? '<button class="btn btn-tiny" type="button" data-act="analyze" data-path="' + escText(row.path) + '">分析</button>' : "") +
        '</li>';
    }).join("") + '</ul>';
  }

  function profileHtml(st) {
    if (st.loading) return head(st) + '<div class="insp-body"><div class="insp-note">正在读取引用样本…</div></div>';
    if (st.error) return head(st) + '<div class="insp-body"><div class="insp-error">' + escText(st.error) + '</div></div>' +
      '<div class="rd-actions"><button class="btn" type="button" data-act="report">返回总览</button><button class="btn usage-close" type="button">关闭</button></div>';
    const item = st.data.item || {};
    const covers = st.data.coverage || {};
    const notes = Array.isArray(covers.notes) ? covers.notes : [];
    return head(st) + '<div class="insp-body">' +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>' + escText(item.name || "模型") + '</strong>' +
      (item.path_issue ? '<span class="insp-badge miss">' + escText(ISSUES[item.path_issue] || item.path_issue) + '</span>' : "") +
      (!item.has_sidecar ? '<span class="insp-badge warn">缺侧车</span>' : "") + '</div>' +
      '<div class="insp-path">' + escText(item.path || "") + '</div>' +
      '<div class="insp-kv"><span>类型</span><span>' + escText(item.type || "—") + '</span>' +
      '<span>底模</span><span>' + escText(item.base || "—") + '</span>' +
      '<span>引用</span><span>资源库 ' + Number(item.media_count || 0) + ' · 工作流 ' + Number(item.workflow_count || 0) + '</span>' +
      '<span>最后使用</span><span>' + escText(fmtTime(item.last_used)) + '</span>' +
      '<span>重复组</span><span>' + escText(item.duplicate_group || "—") + '</span></div>' +
      '<div class="insp-actions"><button class="btn" type="button" data-act="folder" data-path="' + escText(item.path) + '">' + icon("folder") + '打开位置</button>' +
      '<button class="btn" type="button" data-act="model" data-path="' + escText(item.path) + '">模型详情</button>' +
      '<button class="btn" type="button" data-act="reload-profile" data-path="' + escText(item.path) + '">' + icon("refresh") + '刷新</button></div></div>' +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>资源库引用</strong><span class="insp-badge">' + Number(item.media_count || 0) + '</span></div>' +
      sampleList(st.data.media, "media") + '</div>' +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>工作流引用</strong><span class="insp-badge">' + Number(item.workflow_count || 0) + '</span></div>' +
      sampleList(st.data.workflows, "workflow") + '</div>' +
      (notes.length ? '<div class="insp-sec"><div class="insp-sec-h"><strong>覆盖提示</strong></div><ul class="insp-list">' +
        notes.map((n) => '<li>' + escText(n) + '</li>').join("") + '</ul></div>' : "") +
      '</div>' +
      '<div class="rd-actions"><button class="btn" type="button" data-act="report">返回总览</button>' +
      '<button class="btn usage-close" type="button">关闭</button></div>';
  }

  function render() {
    const st = current;
    if (!st) return;
    const body = st.dlg.querySelector(".insp-body");
    const top = body ? body.scrollTop : 0;
    st.dlg.innerHTML = st.mode === "profile" ? profileHtml(st) : reportHtml(st);
    const next = st.dlg.querySelector(".insp-body");
    if (next) next.scrollTop = top;
  }

  async function loadReport(st, refresh) {
    st.loading = true;
    st.error = "";
    render();
    try {
      const data = asJson(await api.call("model_usage_report", !!refresh));
      if (current !== st) return;
      st.loading = false;
      if (!data.ok) throw new Error(data.msg || "统计失败");
      st.data = data;
      if (!TABS.some(([key]) => key === st.tab)) st.tab = "unused";
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  async function loadProfile(st, path) {
    st.loading = true;
    st.error = "";
    render();
    try {
      const data = asJson(await api.call("model_usage_profile", path));
      if (current !== st) return;
      st.loading = false;
      if (!data.ok) throw new Error(data.msg || "读取失败");
      st.data = data;
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  function shell(mode, title, subtitle) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog usage-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", title);
    const st = {
      mode, mask, dlg, title, subtitle, tab: "unused", data: null,
      loading: true, error: "", message: "", pendingDelete: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("usage", close, { group: "dialogs", kind: "info", title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    return st;
  }

  function openReport() {
    const st = shell("report", "模型使用画像", "只读统计：模型被资源库与工作流引用的情况；清理只走回收站。");
    loadReport(st, false);
  }

  function openProfile(path) {
    if (!path) return;
    const st = shell("profile", "模型使用情况", "资源库与工作流对当前模型的引用样本；不修改任何文件。");
    loadProfile(st, path);
  }

  function deleteItem(st, path) {
    if (!st.data || !st.data.coverage || !st.data.coverage.unused_reliable) return;
    if (st.pendingDelete !== path) {
      st.pendingDelete = path;
      st.message = "再次点击“确认移入回收站”才会删除；文件可从系统回收站还原。";
      render();
      return;
    }
    st.pendingDelete = "";
    st.message = "正在移入回收站…";
    render();
    api.call("rm_file", path).then((raw) => {
      if (current !== st) return;
      const r = asJson(raw);
      if (!r.ok) { st.message = r.msg || "删除失败"; render(); return; }
      const drop = (arr) => (Array.isArray(arr) ? arr.filter((x) => x.path !== path) : arr);
      st.data.unused = drop(st.data.unused);
      st.data.items = drop(st.data.items);
      st.data.path_issues = drop(st.data.path_issues);
      st.data.missing_sidecar = drop(st.data.missing_sidecar);
      st.data.multi_version = (st.data.multi_version || [])
        .map((g) => ({ ...g, paths: (g.paths || []).filter((p) => p !== path) }))
        .filter((g) => (g.paths || []).length > 1);
      st.message = "已移入回收站；模型列表与统计会在下次扫描后更新。";
      render();
      say(st.message);
    }).catch((e) => {
      if (current !== st) return;
      st.message = String(e && e.message || e);
      render();
    });
  }

  function openFolder(path) {
    if (!path) return;
    api.call("open_in_folder", path).then((raw) => {
      const r = asJson(raw);
      if (!r.ok && r.msg) say(r.msg);
    }).catch(() => say("打开位置失败"));
  }

  function openModel(path) {
    close();
    if (typeof window.switchPage === "function") window.switchPage("models");
    if (typeof window.showModelDetail === "function") {
      Promise.resolve(window.showModelDetail(path)).catch(() => { });
    }
  }

  function analyzeWorkflow(path) {
    close();
    if (typeof window.switchPage === "function") window.switchPage("workflow");
    if (typeof window.wfAnalyze === "function") window.wfAnalyze(path);
  }

  function onClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".usage-close")) { close(); return; }
    const tab = e.target.closest("[data-tab]");
    if (tab) { st.tab = tab.dataset.tab; st.pendingDelete = ""; render(); return; }
    const pathEl = e.target.closest("[data-path]");
    const act = e.target.closest("[data-act]");
    if (act) {
      const path = act.dataset.path || (pathEl && pathEl.dataset.path) || "";
      if (act.dataset.act === "reload") { loadReport(st, true); return; }
      if (act.dataset.act === "reload-profile") { loadProfile(st, path); return; }
      if (act.dataset.act === "folder") { openFolder(path); return; }
      if (act.dataset.act === "model") { openModel(path); return; }
      if (act.dataset.act === "profile") { openProfile(path); return; }
      if (act.dataset.act === "analyze") { analyzeWorkflow(path); return; }
      if (act.dataset.act === "delete") { deleteItem(st, path); return; }
      if (act.dataset.act === "report") { openReport(); return; }
    }
  }

  window.CftUsage = { openReport, openProfile, close };
})();
