/* 一键准备计划：只读聚合；所有执行按钮仍打开既有确认链。 */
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
  const clock = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  };
  const list = (v) => Array.isArray(v) ? v : [];

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function badge(plan) {
    return plan.ready
      ? '<span class="prep-badge ready">就绪</span>'
      : '<span class="prep-badge blocked">未就绪</span>';
  }

  function blockersHtml(plan) {
    const blockers = list(plan.blockers);
    if (!blockers.length) {
      return '<div class="prep-ok">没有发现阻塞项。计划不会自动运行工作流；启动仍由你在 ComfyUI 里完成。</div>';
    }
    return '<ul class="prep-blockers">' + blockers.map((b) =>
      '<li><span class="prep-code">' + escText(b.code || "blocker") + "</span>" +
      '<span>' + escText(b.label || "") + "</span>" +
      (Number(b.count) > 1 ? '<span class="prep-dim">× ' + Number(b.count) + "</span>" : "") +
      "</li>").join("") + "</ul>";
  }

  function modelLine(plan) {
    const m = plan.models || {};
    return '<div class="prep-chips">' +
      '<span class="prep-chip ok">本地 ' + Number(m.local || 0) + "</span>" +
      '<span class="prep-chip exact">可精确 ' + Number(m.exact || 0) + "</span>" +
      '<span class="prep-chip miss">候选 ' + Number(m.candidate || 0) + "</span>" +
      (Number(m.ambiguous || 0) ? '<span class="prep-chip warn">同名多份 ' + Number(m.ambiguous || 0) + "</span>" : "") +
      '<span class="prep-dim">共 ' + Number(m.total || 0) + " 个模型引用</span></div>";
  }

  function nodesLine(plan) {
    const nodes = plan.nodes || {};
    const env = plan.environment || {};
    const missing = list(nodes.missing);
    const packs = list(env.missing_packs);
    const conflicts = list(env.conflicts);
    const loadErrors = list(env.load_errors);
    const bits = [];
    bits.push("节点 " + Number(nodes.required || 0) + " 类 · 模式 " + (nodes.mode || "unknown"));
    if (missing.length) bits.push("缺失节点 " + missing.length + " 类");
    if (packs.length) bits.push("缺失节点包 " + packs.length + " 个");
    if (Number(nodes.unknown_total || 0)) bits.push("无法确认 " + Number(nodes.unknown_total) + " 类");
    if (conflicts.length) bits.push("class 冲突 " + conflicts.length);
    if (loadErrors.length) bits.push("加载失败 " + loadErrors.length);
    let html = '<div class="prep-dim">' + escText(bits.join(" · ")) + "</div>";
    if (missing.length) {
      html += '<div class="prep-names">缺失：' + missing.slice(0, 12).map((x) =>
        escText(x.class_type || x.type || x.name || x)).join("、") +
        (missing.length > 12 ? "…" : "") + "</div>";
    }
    if (packs.length) {
      html += '<div class="prep-names">节点包：' + packs.slice(0, 8).map((p) =>
        escText(p.title || p.name || p.repo || "")).join("、") +
        (packs.length > 8 ? "…" : "") + "</div>";
    }
    return html;
  }

  function pathsHtml(plan) {
    const paths = plan.paths || {};
    const warnings = list(paths.warnings);
    return '<div class="prep-dim">models 根：' + escText(paths.models_root || "未找到") +
      " · " + (paths.ok ? "可用" : "不可用") + "</div>" +
      (warnings.length ? '<div class="prep-warn">' + warnings.map(escText).join("<br/>") + "</div>" : "");
  }

  function recipeHtml(plan) {
    const rec = plan.recipe || {};
    const models = list(rec.models);
    const nodes = list(rec.nodes);
    if (!models.length && !nodes.length) return "";
    const modelNames = models.slice(0, 20).map((m) => escText(m.name || m.model_id || "模型")).join("、") +
      (models.length > 20 ? "…" : "");
    const nodeNames = nodes.slice(0, 20).map((n) => escText(n.class_type || "")).join("、") +
      (nodes.length > 20 ? "…" : "");
    return '<details class="prep-details"><summary>配方快照：' + models.length + " 个模型 / " +
      nodes.length + " 个节点</summary>" +
      (models.length ? '<div class="prep-names">模型：' + modelNames + "</div>" : "") +
      (nodes.length ? '<div class="prep-names">节点：' + nodeNames + "</div>" : "") +
      '<div class="prep-dim">只含 C 站 ID/文件名/节点类名；不含本机路径或密钥。</div></details>';
  }

  function actionIds(plan) {
    return new Set(list(plan.actions).map((a) => a && a.id).filter(Boolean));
  }

  function actionsHtml(st) {
    const plan = st.plan || {};
    const ids = actionIds(plan);
    let html = "";
    const add = (act, label, cls) => {
      html += '<button class="btn ' + (cls || "") + ' prep-act" type="button" data-prep-act="' +
        act + '"' + (st.busy ? " disabled" : "") + ">" + label + "</button>";
    };
    if (ids.has("download_exact")) add("download_exact", "补齐可确定模型（" + Number((plan.models || {}).exact || 0) + "）", "btn-primary");
    if (ids.has("open_deps")) add("open_deps", "检查候选模型");
    if (ids.has("open_nodes")) add("open_nodes", "节点安装计划");
    if (ids.has("open_runtime")) add("open_runtime", "运行体检");
    if (ids.has("export_bundle")) add("export_bundle", "导出迁移包");
    add("refresh", "刷新计划");
    return '<div class="prep-actions">' + html + "</div>";
  }

  function render() {
    const st = current;
    if (!st) return;
    const plan = st.plan;
    let body;
    if (st.loading) {
      body = '<div class="prep-note">正在生成只读计划（分析 + 模型匹配 + 节点/路径检查）…</div>';
    } else if (st.error) {
      body = '<div class="prep-error">' + escText(st.error) + "</div>";
    } else if (!plan) {
      body = '<div class="prep-note">尚未生成计划。</div>';
    } else {
      body = badge(plan) +
        '<div class="prep-workflow"><strong>' + escText((plan.workflow || {}).file || "工作流") + "</strong>" +
        '<span class="prep-dim">' + Number((plan.workflow || {}).node_count || 0) + " 个节点 · 检查于 " +
        clock(plan.checked_at) + "</span></div>" +
        blockersHtml(plan) +
        '<div class="prep-sec"><div class="prep-sec-h">模型</div>' + modelLine(plan) + "</div>" +
        '<div class="prep-sec"><div class="prep-sec-h">节点与环境</div>' + nodesLine(plan) + "</div>" +
        '<div class="prep-sec"><div class="prep-sec-h">路径</div>' + pathsHtml(plan) + "</div>" +
        recipeHtml(plan) +
        (list(plan.warnings).length
          ? '<div class="prep-warn">' + list(plan.warnings).map(escText).join("<br/>") + "</div>" : "") +
        actionsHtml(st) +
        (st.confirm
          ? '<div class="prep-confirm" role="alert"><span>把可按版本精确补齐的模型加入下载队列？不会覆盖已有文件。</span>' +
            '<button class="btn btn-primary prep-yes" type="button">确认下载</button>' +
            '<button class="btn prep-no" type="button">取消</button></div>' : "") +
        (st.message ? '<div class="prep-message">' + escText(st.message) + "</div>" : "");
    }
    st.dlg.innerHTML =
      '<div class="rd-title prep-head"><span>一键准备</span>' +
      '<button class="icon-btn prep-close" type="button" aria-label="关闭">' +
      '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="prep-lead">把分析、模型匹配、节点计划、路径检查与配方串成一份只读计划。' +
      "计划阶段不下载、不写盘、不执行；执行按钮仍走既有确认链。</p>" +
      '<div class="prep-body">' + body + "</div>" +
      '<div class="rd-actions"><button class="btn prep-close" type="button">关闭</button></div>';
  }

  async function load(st, refresh) {
    st.loading = true;
    st.error = "";
    st.confirm = false;
    render();
    try {
      const plan = asJson(await api.call("workflow_prepare", st.path, !!refresh));
      if (current !== st) return;
      st.plan = plan;
      st.loading = false;
      if (!plan.ok) st.error = plan.msg || "准备计划生成失败";
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = "准备计划读取失败：" + String((e && e.message) || e);
    }
    render();
  }

  function recipeRefs(plan) {
    const models = list((plan.recipe || {}).models);
    return models.map((m) => {
      const ref = { name: m.name || "" };
      if (m.model_id) ref.modelId = m.model_id;
      if (m.version_id) ref.modelVersionId = m.version_id;
      if (m.type) ref.type = m.type;
      if (m.base_model) ref.baseModel = m.base_model;
      return ref;
    }).filter((r) => r.name || r.modelId || r.modelVersionId);
  }

  async function submitDownload(st) {
    const plan = st.plan || {};
    const items = list((plan.models || {}).items)
      .filter((m) => m && m.can_download && m.download)
      .map((m) => m.download);
    st.confirm = false;
    if (!items.length) {
      st.message = "计划里没有可按版本精确补齐的模型";
      render();
      return;
    }
    st.busy = true;
    st.message = "正在提交 " + items.length + " 个下载…";
    render();
    try {
      const res = asJson(await api.call("download_model_dependencies", items));
      if (current !== st) return;
      if (!res.ok && res.requires_api_key) {
        st.message = res.msg || "请先在设置里填写 Civitai API Key";
      } else if (!res.ok && !Array.isArray(res.items)) {
        st.message = res.msg || "下载提交失败";
      } else {
        const results = list(res.items);
        st.message = "已提交下载：成功 " + results.filter((r) => r.ok || r.skipped).length +
          " / " + results.length + "；完成后再刷新计划。";
      }
    } catch (e) {
      if (current !== st) return;
      st.message = "下载提交失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
  }

  async function onAction(st, act) {
    if (act === "refresh") { await load(st, true); return; }
    if (act === "download_exact") { st.confirm = true; render(); return; }
    if (act === "open_deps") {
      const refs = recipeRefs(st.plan || {});
      if (!refs.length) { st.message = "计划里没有可交给依赖面板的模型引用"; render(); return; }
      if (!window.CftModelDeps) { st.message = "依赖面板脚本未加载，请刷新页面"; render(); return; }
      close();
      window.CftModelDeps.open({ refs, title: "补齐工作流依赖" });
      return;
    }
    if (act === "open_nodes" || act === "open_runtime") {
      if (!window.CftRuntime) { st.message = "运行体检脚本未加载，请刷新页面"; render(); return; }
      close();
      window.CftRuntime.open(st.path);
      return;
    }
    if (act === "export_bundle") {
      if (!window.CftBundle) { st.message = "迁移包脚本未加载，请刷新页面"; render(); return; }
      close();
      window.CftBundle.exportWorkflow(st.path);
      return;
    }
  }

  function open(path, opts) {
    if (!path) return;
    close();
    const options = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog prep-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "一键准备");
    const st = {
      path, opts: options, mask, dlg, plan: options.plan || null,
      loading: !options.plan, error: "", busy: false, message: "", confirm: false, aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("workflow_prepare", close,
        { group: "dialogs", kind: "info", title: "一键准备", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("click", async (e) => {
      if (e.target.closest(".prep-close")) { close(); return; }
      if (e.target.closest(".prep-yes")) { await submitDownload(st); return; }
      if (e.target.closest(".prep-no")) { st.confirm = false; render(); return; }
      const btn = e.target.closest("[data-prep-act]");
      if (btn) await onAction(st, btn.dataset.prepAct);
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    if (!options.plan) load(st, false);
  }

  function onWorkflowAnalyzed(path) {
    const st = current;
    if (!st) return;
    if (!path) { close(); return; }
    if (String(st.path).toLowerCase() === String(path).toLowerCase()) load(st, true);
    else close();
  }

  window.CftPrepare = { open, close, onWorkflowAnalyzed };
})();
