/* 工作流库：只读扫描/筛选/就绪度；动作只打开既有面板或确认链。 */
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
  const clock = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  };
  const statusMeta = {
    ready: { label: "就绪", cls: "ready" },
    blocked: { label: "未就绪", cls: "blocked" },
    unknown: { label: "未知", cls: "unknown" },
    error: { label: "解析失败", cls: "error" },
  };

  const SEV = {
    error: { label: "错误", cls: "error" },
    warning: { label: "警告", cls: "warning" },
    info: { label: "提示", cls: "info" },
  };

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function badge(item) {
    const meta = statusMeta[item.status] || statusMeta.unknown;
    return '<span class="wl-badge ' + meta.cls + '">' + meta.label + "</span>";
  }

  function chips(item) {
    const m = item.models || {};
    const n = item.nodes || {};
    const bits = [];
    bits.push('<span class="wl-chip ok">本地 ' + Number(m.local || 0) + "</span>");
    if (Number(m.exact || 0)) bits.push('<span class="wl-chip exact">可精确 ' + Number(m.exact) + "</span>");
    if (Number(m.candidate || 0)) bits.push('<span class="wl-chip miss">候选 ' + Number(m.candidate) + "</span>");
    if (Number(m.ambiguous || 0)) bits.push('<span class="wl-chip warn">同名多份 ' + Number(m.ambiguous) + "</span>");
    bits.push('<span class="wl-chip">模型 ' + Number(m.total || 0) + "</span>");
    bits.push('<span class="wl-chip">节点 ' + Number(item.node_count || 0) + "</span>");
    if (Number(n.unknown_total || 0)) bits.push('<span class="wl-chip warn">无法确认节点 ' + Number(n.unknown_total) + "</span>");
    return '<div class="wl-chips">' + bits.join("") + "</div>";
  }

  function missingHtml(item) {
    const models = list((item.models || {}).missing);
    const nodes = list((item.nodes || {}).missing);
    const unknown = list((item.nodes || {}).unknown);
    let html = "";
    if (models.length) {
      html += '<div class="wl-missing"><b>缺模型</b> ' + models.slice(0, 12).map((m) =>
        escText(m.name || "未命名") + (m.match === "candidate" ? "（候选）" : "")).join("、") +
        (models.length > 12 ? "…" : "") + "</div>";
    }
    if (nodes.length) {
      html += '<div class="wl-missing"><b>缺节点</b> ' + nodes.slice(0, 12).map((n) =>
        escText(n.class_type || "")).join("、") + (nodes.length > 12 ? "…" : "") + "</div>";
    }
    if (unknown.length) {
      html += '<div class="wl-missing dim"><b>无法确认</b> ' + unknown.slice(0, 12).map((n) =>
        escText(n.class_type || "")).join("、") + (unknown.length > 12 ? "…" : "") + "</div>";
    }
    if (item.error) html += '<div class="wl-missing error">' + escText(item.error) + "</div>";
    return html;
  }

  function itemHtml(item, index, selected) {
    const meta = statusMeta[item.status] || statusMeta.unknown;
    return '<article class="wl-item ' + meta.cls + (selected ? " selected" : "") + '" data-index="' + index + '">' +
      '<div class="wl-item-head">' +
        '<label class="wl-check" title="选中后可合并依赖"><input type="checkbox" data-wl-check data-path="' +
          escText(item.path || "") + '"' + (selected ? " checked" : "") + '/></label>' +
        '<div class="wl-title-wrap"><strong title="' + escText(item.title || "") + '">' +
          escText(item.title || "未命名工作流") + "</strong>" +
          '<span class="wl-path" title="' + escText(item.path || "") + '">' + escText(item.path || "") + "</span></div>" +
        badge(item) +
      "</div>" +
      '<div class="wl-meta"><span>' + escText(item.source === "history" ? "分析历史" : "工作流目录") +
        "</span><span>修改 " + clock(item.mtime) + "</span></div>" +
      chips(item) + missingHtml(item) +
      '<div class="wl-actions">' +
        '<button class="btn" type="button" data-wl-act="analyze" data-index="' + index + '">分析</button>' +
        '<button class="btn" type="button" data-wl-act="prepare" data-index="' + index + '">准备</button>' +
        '<button class="btn" type="button" data-wl-act="deps" data-index="' + index + '">依赖</button>' +
        '<button class="btn" type="button" data-wl-act="lock" data-index="' + index + '">环境锁</button>' +
        '<button class="btn" type="button" data-wl-act="folder" data-index="' + index + '">打开目录</button>' +
      "</div></article>";
  }

  function summaryHtml(summary, comfyui) {
    const s = summary || {};
    return '<div class="wl-summary">' +
      '<span class="wl-stat">文件 <b>' + Number(s.files || 0) + "</b></span>" +
      '<span class="wl-stat ok">就绪 <b>' + Number(s.ready || 0) + "</b></span>" +
      '<span class="wl-stat blocked">未就绪 <b>' + Number(s.blocked || 0) + "</b></span>" +
      '<span class="wl-stat unknown">未知 <b>' + Number(s.unknown || 0) + "</b></span>" +
      '<span class="wl-stat error">失败 <b>' + Number(s.error || 0) + "</b></span>" +
      (s.truncated ? '<span class="wl-stat warn">已达扫描上限，结果截断</span>' : "") +
      "</div>" +
      '<div class="wl-comfy">ComfyUI：' +
        (comfyui && comfyui.reachable ? "已连接 · " + escText(comfyui.mode || "object_info")
          : "未连接 · " + escText((comfyui && comfyui.mode) || "unknown") + "（离线无法证明节点齐全）") +
      " · 扫描于 " + clock(s.scanned_at) + "</div>";
  }

  function variantsHtml(st) {
    if (st.variantsLoading && !st.variants) {
      return '<div class="wl-note">正在按节点图结构分组工作流…</div>';
    }
    if (st.variantsError) {
      return '<div class="wl-error">' + escText(st.variantsError) + "</div>" +
        '<div class="wl-actions"><button class="btn" type="button" data-wl-varact="refresh">重试</button></div>';
    }
    const data = st.variants;
    if (!data) return '<div class="wl-note">正在准备结构变体视图…</div>';
    const groups = list(data.groups);
    const totals = data.totals || {};
    const summary = '<div class="wl-summary">' +
        '<span class="wl-stat">分析文件 <b>' + Number(totals.files || 0) + "</b></span>" +
        '<span class="wl-stat ok">变体组 <b>' + Number(totals.groups || 0) + "</b></span>" +
        '<span class="wl-stat">组内文件 <b>' + Number(totals.grouped_files || 0) + "</b></span>" +
        '<span class="wl-stat error">解析失败 <b>' + Number(totals.errors || 0) + "</b></span>" +
      "</div>";
    const groupRows = groups.map((group, index) => {
      const members = list(group.members);
      const memberRows = members.map((member, mIndex) => {
        const models = list(member.models);
        return '<div class="wl-var-member">' +
          '<div class="wl-title-wrap"><strong>' + escText(member.title || "未命名工作流") + "</strong>" +
            '<span class="wl-path">' + escText(member.path || "") + "</span></div>" +
          '<span class="wl-var-meta">' + clock(member.mtime) + " · 模型 " + models.length + "</span>" +
          '<div class="wl-actions">' +
            '<button class="btn" type="button" data-wl-varact="analyze" data-group="' + index +
              '" data-member="' + mIndex + '">分析</button>' +
            '<button class="btn" type="button" data-wl-varact="deps" data-group="' + index +
              '" data-member="' + mIndex + '">依赖</button>' +
            '<button class="btn" type="button" data-wl-varact="folder" data-group="' + index +
              '" data-member="' + mIndex + '">打开目录</button>' +
          "</div>" +
          (models.length ? '<div class="wl-var-models">' + models.map((model) =>
            '<span class="wl-chip">' + escText(model) + "</span>").join("") + "</div>" : "") +
          "</div>";
      }).join("");
      return '<article class="wl-var-group">' +
        '<div class="wl-item-head"><div><strong>结构变体 ' + (index + 1) + "</strong>" +
          '<span class="wl-dim"> ' + Number(group.count || 0) + " 个文件 · " +
          Number(group.node_count || 0) + " 节点 / " + Number(group.edge_count || 0) + " 连线</span></div>" +
          '<span class="wl-badge ' + (group.same_models ? "ready" : "unknown") + '">' +
          (group.same_models ? "模型相同" : "模型不同") + "</span></div>" +
        (list(group.classes).length ? '<div class="wl-chips">' + list(group.classes).map((name) =>
          '<span class="wl-chip">' + escText(name) + "</span>").join("") + "</div>" : "") +
        (group.truncated ? '<div class="wl-missing dim">组内还有 ' +
          Math.max(0, Number(group.count || 0) - members.length) + " 个文件未列出</div>" : "") +
        '<div class="wl-var-members">' + memberRows + "</div></article>";
    }).join("");
    return summary +
      (groups.length ? '<div class="wl-list">' + groupRows + "</div>"
        : '<div class="wl-empty">没有发现同结构的多个工作流。</div>') +
      '<div class="wl-actions" style="margin-top:8px"><button class="btn" type="button" data-wl-varact="refresh"' +
        (st.loading ? " disabled" : "") + ">刷新结构变体</button></div>" +
      (list(data.warnings).length ? '<div class="wl-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function issueHtml(issue) {
    const sev = SEV[issue.severity] || SEV.info;
    const node = [issue.node_class, issue.node_id ? "#" + issue.node_id : ""].filter(Boolean).join(" ");
    return '<div class="wl-issue"><span class="wl-sev ' + sev.cls + '">' + sev.label + "</span>" +
      '<span class="wl-issue-msg"><b>' + escText(issue.code || "") + "</b> " +
      escText(issue.message || "") +
      (node ? ' <span class="wl-dim-inline">' + escText(node) + "</span>" : "") + "</span></div>";
  }

  function lintHtml(st) {
    if (st.lintLoading && !st.lint) {
      return '<div class="wl-note">正在静态检查工作流结构…</div>';
    }
    if (st.lintError) {
      return '<div class="wl-error">' + escText(st.lintError) + "</div>" +
        '<div class="wl-actions"><button class="btn" type="button" data-wl-lintact="refresh">重试</button></div>';
    }
    const data = st.lint;
    if (!data) return '<div class="wl-note">正在准备静态体检视图…</div>';
    const totals = data.totals || {};
    const files = list(data.files);
    const parseErrors = list(data.errors);
    return '<div class="wl-summary">' +
        '<span class="wl-stat">文件 <b>' + Number(totals.files || 0) + "</b></span>" +
        '<span class="wl-stat ok">无问题 <b>' + Number(totals.clean || 0) + "</b></span>" +
        '<span class="wl-stat blocked">有问题 <b>' + Number(totals.with_issues || 0) + "</b></span>" +
        '<span class="wl-stat error">错误 <b>' + Number(totals.error || 0) + "</b></span>" +
        '<span class="wl-stat warn">警告 <b>' + Number(totals.warning || 0) + "</b></span>" +
        '<span class="wl-stat">提示 <b>' + Number(totals.info || 0) + "</b></span>" +
        (Number(totals.parse_errors || 0) ? '<span class="wl-stat error">解析失败 <b>' +
          Number(totals.parse_errors) + "</b></span>" : "") +
      "</div>" +
      '<div class="wl-dim" style="margin-top:8px">只检查文件结构，不代表工作流一定能运行；' +
        "不会自动修复、不会执行、不会写盘。</div>" +
      (files.length ? '<div class="wl-list">' + files.map((item) => {
        const counts = item.counts || {};
        return '<article class="wl-item"><div class="wl-item-head">' +
          '<div class="wl-title-wrap"><strong title="' + escText(item.title || "") + '">' +
            escText(item.title || "未命名工作流") + "</strong>" +
            '<span class="wl-path" title="' + escText(item.path || "") + '">' +
            escText(item.path || "") + "</span></div>" +
          '<span class="wl-badge error">错误 ' + Number(counts.error || 0) + "</span>" +
          '<span class="wl-badge blocked">警告 ' + Number(counts.warning || 0) + "</span>" +
          '<span class="wl-badge unknown">提示 ' + Number(counts.info || 0) + "</span></div>" +
          '<div class="wl-meta"><span>' + escText(item.source === "history" ? "分析历史" : "工作流目录") +
            "</span><span>修改 " + clock(item.mtime) + "</span><span>" + Number(item.node_count || 0) +
            " 节点 / " + Number(item.edge_count || 0) + " 连线</span></div>" +
          list(item.issues).map(issueHtml).join("") +
          (item.truncated ? '<div class="wl-missing dim">问题超过 100 条，已截断</div>' : "") +
          "</article>";
      }).join("") + "</div>" : '<div class="wl-empty">没有发现结构问题。</div>') +
      (parseErrors.length ? '<details class="wl-lint-errors"><summary>解析失败 ' +
        parseErrors.length + " 个</summary>" + parseErrors.map((item) =>
          '<div class="wl-missing error">' + escText(item.title || item.path || "") + "：" +
          escText(item.error || "解析失败") + "</div>").join("") + "</details>" : "") +
      '<div class="wl-actions" style="margin-top:8px"><button class="btn" type="button" data-wl-lintact="refresh"' +
        (st.lintLoading ? " disabled" : "") + ">重新体检</button></div>" +
      (list(data.warnings).length ? '<div class="wl-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function bodyHtml(st) {
    if (st.view === "variants") return variantsHtml(st);
    if (st.view === "lint") return lintHtml(st);
    if (st.loading && !st.items.length) {
      return '<div class="wl-note">正在扫描工作流目录并核对模型/节点…</div>';
    }
    if (st.error) {
      return '<div class="wl-error">' + escText(st.error) + "</div>";
    }
    const start = st.total ? st.offset + 1 : 0;
    const end = Math.min(st.offset + st.items.length, st.total);
    const selectedCount = st.selected.size;
    return summaryHtml(st.summary, st.comfyui) +
      '<div class="wl-filters">' +
        '<input class="input" id="wlQuery" type="search" aria-label="搜索工作流" placeholder="搜索标题、路径或模型名" value="' +
          escText(st.query) + '"/>' +
        '<select class="input" id="wlStatus" aria-label="按状态筛选">' +
          ["", "ready", "blocked", "unknown", "error"].map((v) =>
            '<option value="' + v + '"' + (st.status === v ? " selected" : "") + ">" +
            (v ? (statusMeta[v] || {}).label : "全部状态") + "</option>").join("") +
        "</select>" +
        '<select class="input" id="wlSource" aria-label="按来源筛选">' +
          ["", "directory", "history"].map((v) =>
            '<option value="' + v + '"' + (st.source === v ? " selected" : "") + ">" +
            (v === "directory" ? "工作流目录" : v === "history" ? "分析历史" : "全部来源") + "</option>").join("") +
        "</select>" +
        '<button class="btn" type="button" id="wlRefresh"' + (st.loading ? " disabled" : "") + ">刷新</button>" +
      "</div>" +
      '<div class="wl-toolbar"><span class="wl-dim">第 ' + start + "–" + end + " / " + Number(st.total || 0) +
        " 条 · 已选 " + selectedCount + " 条</span>" +
        '<button class="btn" type="button" id="wlSelAll">全选本页</button>' +
        '<button class="btn" type="button" id="wlSelNone">清除选择</button>' +
        '<button class="btn btn-primary" type="button" id="wlMerge"' +
          (selectedCount ? "" : " disabled") + ">合并依赖到依赖面板</button>" +
        '<button class="btn" type="button" id="wlLockImport">导入环境锁…</button></div>' +
      '<div class="wl-list">' + (st.items.length
        ? st.items.map((item, index) => itemHtml(item, index, st.selected.has(item.path))).join("")
        : '<div class="wl-empty">没有匹配的工作流。可清除筛选或刷新目录。</div>') + "</div>" +
      '<div class="wl-pager">' +
        '<button class="btn" type="button" id="wlPrev"' + (st.offset > 0 ? "" : " disabled") + ">上一页</button>" +
        '<button class="btn" type="button" id="wlNext"' +
          (st.offset + st.limit < st.total ? "" : " disabled") + ">下一页</button></div>" +
      (list((st.summary || {}).warnings).length
        ? '<div class="wl-warn">' + list(st.summary.warnings).map(escText).join("<br/>") + "</div>" : "") +
      (st.message ? '<div class="wl-message">' + escText(st.message) + "</div>" : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title wl-head"><span>工作流库</span>' +
        '<button class="icon-btn wl-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="wl-lead">' + (st.view === "variants"
        ? "按忽略坐标、标题与参数值的节点图签名分组工作流，找出同一结构的多个变体；只读，不执行、不下载、不写盘。"
        : st.view === "lint"
          ? "静态检查工作流文件结构：重复节点 id、悬空连线、非法 slot、绝对路径、空提示词与孤立节点；只读，不修复、不执行、不写盘。"
          : "扫描 ComfyUI 标准工作流目录与分析历史，显示每个工作流的模型/节点就绪度。" +
            "只读：不执行工作流、不下载、不写盘；准备与依赖仍走既有确认链。") + "</p>" +
      '<div class="wl-view" role="tablist">' +
        '<button class="wl-view-btn' + (st.view === "list" ? " active" : "") +
          '" type="button" role="tab" data-wl-view="list">列表</button>' +
        '<button class="wl-view-btn' + (st.view === "variants" ? " active" : "") +
          '" type="button" role="tab" data-wl-view="variants">结构变体</button>' +
        '<button class="wl-view-btn' + (st.view === "lint" ? " active" : "") +
          '" type="button" role="tab" data-wl-view="lint">静态体检</button>' +
      "</div>" +
      '<div class="wl-body">' + bodyHtml(st) + "</div>" +
      '<div class="rd-actions"><button class="btn wl-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    const q = (s) => st.dlg.querySelector(s);
    st.dlg.querySelectorAll("[data-wl-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const view = btn.dataset.wlView === "variants" ? "variants"
          : (btn.dataset.wlView === "lint" ? "lint" : "list");
        if (view === st.view) return;
        st.view = view;
        st.message = "";
        render();
        if (view === "variants" && !st.variants && !st.variantsLoading) loadVariants(st, false);
        if (view === "lint" && !st.lint && !st.lintLoading) loadLint(st, false);
      });
    });
    st.dlg.querySelectorAll("[data-wl-lintact]").forEach((btn) => {
      if (btn.dataset.wlLintact === "refresh") btn.addEventListener("click", () => loadLint(st, true));
    });
    st.dlg.querySelectorAll("[data-wl-varact]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.wlVaract;
        if (act === "refresh") { loadVariants(st, true); return; }
        const group = list((st.variants || {}).groups)[Number(btn.dataset.group)];
        const member = group && list(group.members)[Number(btn.dataset.member)];
        if (member) onVariantAction(st, act, member);
      });
    });
    const query = q("#wlQuery");
    if (query) {
      let timer = 0;
      query.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          st.query = query.value.trim();
          st.offset = 0;
          load(st, false);
        }, 250);
      });
    }
    const status = q("#wlStatus");
    if (status) status.addEventListener("change", () => {
      st.status = status.value;
      st.offset = 0;
      load(st, false);
    });
    const source = q("#wlSource");
    if (source) source.addEventListener("change", () => {
      st.source = source.value;
      st.offset = 0;
      load(st, false);
    });
    const refresh = q("#wlRefresh");
    if (refresh) refresh.addEventListener("click", () => load(st, true));
    const selAll = q("#wlSelAll");
    if (selAll) selAll.addEventListener("click", () => {
      st.items.forEach((item) => { if (item.path) st.selected.add(item.path); });
      render();
    });
    const selNone = q("#wlSelNone");
    if (selNone) selNone.addEventListener("click", () => { st.selected.clear(); render(); });
    const merge = q("#wlMerge");
    if (merge) merge.addEventListener("click", () => mergeDeps(st));
    const lockImport = q("#wlLockImport");
    if (lockImport) lockImport.addEventListener("click", () => {
      if (window.CftEnvLock) window.CftEnvLock.openImport();
      else { st.message = "环境锁面板未加载，请刷新页面"; render(); }
    });
    const prev = q("#wlPrev");
    if (prev) prev.addEventListener("click", () => {
      st.offset = Math.max(0, st.offset - st.limit);
      load(st, false);
    });
    const next = q("#wlNext");
    if (next) next.addEventListener("click", () => {
      st.offset += st.limit;
      load(st, false);
    });
    st.dlg.querySelectorAll("[data-wl-check]").forEach((box) => {
      box.addEventListener("change", () => {
        const path = box.dataset.path || "";
        if (!path) return;
        if (box.checked) st.selected.add(path); else st.selected.delete(path);
        const row = box.closest(".wl-item");
        if (row) row.classList.toggle("selected", box.checked);
        const count = st.dlg.querySelector(".wl-toolbar .wl-dim");
        if (count) count.textContent = "第 " + (st.total ? st.offset + 1 : 0) + "–" +
          Math.min(st.offset + st.items.length, st.total) + " / " + Number(st.total || 0) +
          " 条 · 已选 " + st.selected.size + " 条";
        const btn = st.dlg.querySelector("#wlMerge");
        if (btn) btn.disabled = !st.selected.size;
      });
    });
    st.dlg.querySelectorAll("[data-wl-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = st.items[Number(btn.dataset.index)];
        if (item) onAction(st, btn.dataset.wlAct, item);
      });
    });
  }

  async function onVariantAction(st, act, member) {
    if (act === "analyze") {
      close();
      if (typeof wfAnalyze === "function") wfAnalyze(member.path);
      else if (window.api) window.api.call("analyze_workflow", member.path).catch(() => { });
      return;
    }
    if (act === "deps") {
      const refs = list(member.models).map((name) => ({ name: String(name) }));
      openDeps(st, refs, "结构变体依赖 · " + (member.title || ""));
      return;
    }
    if (act === "folder") {
      try {
        const res = await api.call("open_folder_location", member.path);
        st.message = res && res.ok ? "已打开所在目录" : ((res && res.msg) || "目录打开失败");
      } catch (e) {
        st.message = "目录打开失败：" + String((e && e.message) || e);
      }
      render();
    }
  }

  async function loadVariants(st, refresh) {
    if (!st || current !== st) return;
    st.variantsLoading = true;
    st.variantsError = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("workflow_variants", !!refresh));
      if (current !== st) return;
      if (!raw.ok) {
        st.variants = null;
        st.variantsError = raw.msg || "结构变体分析失败";
      } else {
        st.variants = raw;
      }
    } catch (e) {
      if (current !== st) return;
      st.variants = null;
      st.variantsError = "结构变体分析失败：" + String((e && e.message) || e);
    }
    st.variantsLoading = false;
    render();
  }

  async function loadLint(st, refresh) {
    if (!st || current !== st) return;
    st.lintLoading = true;
    st.lintError = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("workflow_lint", !!refresh));
      if (current !== st) return;
      if (!raw.ok) {
        st.lint = null;
        st.lintError = raw.msg || "工作流静态体检失败";
      } else {
        st.lint = raw;
      }
    } catch (e) {
      if (current !== st) return;
      st.lint = null;
      st.lintError = "工作流静态体检失败：" + String((e && e.message) || e);
    }
    st.lintLoading = false;
    render();
  }

  async function load(st, refresh) {
    st.loading = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("workflow_library", !!refresh, st.query,
        st.status, st.source, st.offset, st.limit));
      if (current !== st) return;
      if (!raw.ok) {
        st.error = raw.msg || "工作流库读取失败";
        st.items = [];
        st.total = 0;
      } else {
        st.items = list(raw.items);
        st.total = Number(raw.total || 0);
        st.summary = raw.summary || {};
        st.comfyui = raw.comfyui || {};
        const visible = new Set(st.items.map((item) => item.path));
        st.selected.forEach((path) => { if (!visible.has(path)) st.selected.delete(path); });
      }
    } catch (e) {
      if (current !== st) return;
      st.error = "工作流库读取失败：" + String((e && e.message) || e);
      st.items = [];
      st.total = 0;
    }
    st.loading = false;
    render();
  }

  function refsOf(item) {
    return list((item.models || {}).refs).map((r) => {
      const ref = { name: r.name || "" };
      if (r.model_id) ref.modelId = r.model_id;
      if (r.version_id) ref.modelVersionId = r.version_id;
      return ref;
    }).filter((r) => r.name || r.modelId || r.modelVersionId);
  }

  function openDeps(st, refs, title) {
    if (!refs.length) {
      st.message = "这个工作流没有可交给依赖面板的模型引用";
      render();
      return;
    }
    if (!window.CftModelDeps) {
      st.message = "依赖面板脚本未加载，请刷新页面";
      render();
      return;
    }
    close();
    window.CftModelDeps.open({ refs, title });
  }

  function mergeDeps(st) {
    const refs = [];
    const seen = new Set();
    st.items.filter((item) => st.selected.has(item.path)).forEach((item) => {
      refsOf(item).forEach((ref) => {
        const key = [ref.name || "", ref.modelId || "", ref.modelVersionId || ""].join("|").toLowerCase();
        if (seen.has(key) || refs.length >= 200) return;
        seen.add(key);
        refs.push(ref);
      });
    });
    openDeps(st, refs, "工作流库合并依赖");
  }

  async function onAction(st, act, item) {
    if (act === "analyze") {
      close();
      if (typeof wfAnalyze === "function") wfAnalyze(item.path);
      else if (window.api) window.api.call("analyze_workflow", item.path).catch(() => { });
      return;
    }
    if (act === "prepare") {
      if (!window.CftPrepare) { st.message = "一键准备脚本未加载，请刷新页面"; render(); return; }
      close();
      window.CftPrepare.open(item.path);
      return;
    }
    if (act === "deps") {
      openDeps(st, refsOf(item), "工作流依赖 · " + (item.title || ""));
      return;
    }
    if (act === "lock") {
      if (!window.CftEnvLock) { st.message = "环境锁面板未加载，请刷新页面"; render(); return; }
      window.CftEnvLock.openExport(item);
      return;
    }
    if (act === "folder") {
      try {
        const res = await api.call("open_folder_location", item.path);
        st.message = res && res.ok ? "已打开所在目录" : ((res && res.msg) || "目录打开失败");
      } catch (e) {
        st.message = "目录打开失败：" + String((e && e.message) || e);
      }
      render();
    }
  }

  function open(opts) {
    close();
    const preset = opts && typeof opts === "object" ? opts : {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog wl-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "工作流库");
    const st = {
      mask, dlg, items: [], summary: {}, comfyui: {}, total: 0,
      query: String(preset.query || "").trim().slice(0, 100),
      status: "", source: "", offset: 0, limit: 200,
      loading: true, error: "", message: "", selected: new Set(), aiOff: null,
      view: "list", variants: null, variantsLoading: false, variantsError: "",
      lint: null, lintLoading: false, lintError: "",
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("workflow_library", close,
        { group: "dialogs", kind: "info", title: "工作流库", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("click", (e) => {
      if (e.target.closest(".wl-close")) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    load(st, false);
  }

  window.CftWorkflowLibrary = { open, close };
})();
