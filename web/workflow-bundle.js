/* 工作流迁移包：导出工作流+配方+节点计划；导入只预览，下载/写文件都要二次确认。 */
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
  const badge = (text, cls) => '<span class="insp-badge ' + cls + '">' + escText(text) + '</span>';
  const PREVIEW_LIMIT = 20000;
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function copyText(value) {
    if (typeof window.__copyText === "function") return window.__copyText(String(value || ""));
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(String(value || "")).then(() => true).catch(() => false);
    }
    return Promise.resolve(false);
  }

  function downloadText(text, filename) {
    const blob = new Blob([String(text || "")], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "cft-workflow.cftbundle";
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  function head(st) {
    return '<div class="insp-head"><div><h3>' + escText(st.title) + '</h3>' +
      '<div class="insp-sub">' + escText(st.subtitle || "") + '</div></div>' +
      '<button class="icon-btn bundle-close" type="button" aria-label="关闭">' + icon("x") + '</button></div>';
  }

  function warningsHtml(list) {
    const warnings = Array.isArray(list) ? list : [];
    if (!warnings.length) return "";
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>提示</strong></div><ul class="insp-list">' +
      warnings.map((w) => '<li>' + escText(w) + '</li>').join("") + '</ul></div>';
  }

  function exportHtml(st) {
    if (st.loading) return head(st) + '<div class="insp-body"><div class="insp-note">正在生成迁移包…</div></div>';
    if (st.error) return head(st) + '<div class="insp-body"><div class="insp-error">' + escText(st.error) + '</div></div>' +
      '<div class="rd-actions"><button class="btn bundle-close" type="button">关闭</button></div>';
    const data = st.data || {};
    const bundle = data.bundle || {};
    const recipe = bundle.recipe || {};
    const models = Array.isArray(recipe.models) ? recipe.models : [];
    const nodes = Array.isArray(recipe.nodes) ? recipe.nodes : [];
    const workflow = bundle.workflow || {};
    const file = bundle.workflow_file || {};
    const json = data.json || "";
    const preview = json.length > PREVIEW_LIMIT
      ? json.slice(0, PREVIEW_LIMIT) + "\n…（预览已截断，复制/保存仍是完整内容）" : json;
    return head(st) +
      '<div class="insp-body">' +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>' + escText(bundle.title || "工作流迁移包") + '</strong>' +
      '<span class="insp-badge info">版本 ' + escText(bundle.schema_version || 1) + '</span>' +
      '<span class="insp-badge">模型 ' + models.length + '</span>' +
      '<span class="insp-badge">节点 ' + nodes.length + '</span>' +
      (file.name ? badge("含工作流", "ok") : badge("仅依赖配方", "warn")) + '</div>' +
      '<div class="insp-kv">' +
      '<span>来源</span><span>' + escText((bundle.source || {}).file || workflow.file || "—") + '</span>' +
      '<span>工作流文件</span><span>' + escText(file.name || "未打包（源文件不可读或超过 16MB）") + '</span>' +
      '<span>节点数</span><span>' + Number(workflow.node_count || 0) + '</span>' +
      '</div>' +
      '<div class="insp-note">只含工作流本体、C 站 ID/文件名/哈希与节点安装计划；不含模型权重、本机路径、API Key 或 Cookie。</div></div>' +
      warningsHtml(data.warnings) +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>包预览</strong><span class="insp-dim">' + escText(data.filename || "") + '</span></div>' +
      '<pre class="insp-pre" aria-label="迁移包预览">' + escText(preview) + '</pre></div>' +
      (st.message ? '<div class="insp-note">' + escText(st.message) + '</div>' : "") +
      '</div>' +
      '<div class="rd-actions">' +
      '<button class="btn" type="button" data-act="copy">复制 JSON</button>' +
      '<button class="btn btn-primary" type="button" data-act="save">保存迁移包</button>' +
      '<button class="btn bundle-close" type="button">关闭</button></div>';
  }

  function modelBadge(m) {
    if (m.ambiguous) return badge("本地多份", "warn");
    if (m.local) return badge("本地已有", "ok");
    if (m.match === "exact") return badge("可精确补齐", "info");
    return badge("需确认", "warn");
  }

  function modelsHtml(plan) {
    const models = plan.models || {};
    const items = Array.isArray(models.items) ? models.items : [];
    const rows = items.slice(0, 30).map((m) => {
      const ids = [m.model_id ? "模型 " + m.model_id : "", m.version_id ? "版本 " + m.version_id : ""]
        .filter(Boolean).join(" · ");
      return '<div class="insp-row"><span class="insp-title"><strong>' + escText(m.name || m.ref || "未命名") + '</strong>' +
        (ids ? '<div class="insp-dim">' + escText(ids) + '</div>' : '') +
        (m.ambiguous && (m.paths || []).length ? '<div class="insp-dim">' + escText(m.paths.join(" / ")) + '</div>' : "") +
        '</span>' + modelBadge(m) + '</div>';
    }).join("");
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>模型</strong>' +
      badge("本地 " + Number(models.local || 0), "ok") +
      (models.exact ? badge("可精确补齐 " + Number(models.exact), "info") : "") +
      (models.candidate ? badge("需确认 " + Number(models.candidate), "warn") : "") +
      (models.ambiguous ? badge("本地多份 " + Number(models.ambiguous), "warn") : "") +
      '</div>' + (rows || '<div class="insp-note">迁移包里没有模型条目。</div>') +
      (items.length > 30 ? '<div class="insp-note">另有 ' + (items.length - 30) + ' 个模型未展开。</div>' : "") + '</div>';
  }

  function nodesHtml(plan) {
    const nodes = plan.nodes || {};
    const env = plan.environment || {};
    const missing = Array.isArray(nodes.missing) ? nodes.missing : [];
    const unknown = Array.isArray(nodes.unknown) ? nodes.unknown : [];
    const packs = Array.isArray(env.missing_packs) ? env.missing_packs : [];
    const packRows = packs.map((p) => {
      const classes = Array.isArray(p.classes) ? p.classes : [];
      return '<div class="insp-row"><span class="insp-title"><strong>' + escText(p.title || p.repo || "未知节点包") + '</strong>' +
        '<div class="insp-dim">class：' + escText(classes.join(", ") || "未知") + '</div>' +
        (p.install_hint ? '<code class="insp-code">' + escText(p.install_hint) + '</code>' : "") +
        '</span>' + badge("缺失", "miss") + '</div>';
    }).join("");
    const unknownRows = unknown.slice(0, 20).map((x) =>
      '<li>' + escText(x.class_type || "未知节点") + ' <span class="insp-dim">' + escText(x.reason || "") + '</span></li>').join("");
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>自定义节点</strong>' +
      badge(nodes.mode === "object_info" ? "在线 /object_info" : "离线映射", nodes.mode === "object_info" ? "ok" : "warn") +
      badge("缺失 " + missing.length, missing.length ? "miss" : "ok") +
      (unknown.length ? badge("无法确认 " + Number(nodes.unknown_total || unknown.length), "warn") : "") +
      '</div>' +
      (missing.length ? '<ul class="insp-list">' + missing.slice(0, 20).map((x) =>
        '<li><strong>' + escText(x.class_type) + '</strong>' +
        ((x.packs || []).length ? ' <span class="insp-dim">· ' + escText(x.packs.map((p) => p.title || p.url || "未知").join(" / ")) + '</span>' : "") +
        '</li>').join("") + '</ul>' : '<div class="insp-note">当前环境没有发现缺失节点。</div>') +
      packRows +
      (unknownRows ? '<details class="insp-collapse"><summary>无法确认的节点（' + Number(nodes.unknown_total || unknown.length) + '）</summary><ul class="insp-list">' + unknownRows + '</ul></details>' : "") +
      '<div class="insp-note">节点安装计划只展示/复制，不自动安装、不运行 pip、不执行节点代码。</div></div>';
  }

  function blockersHtml(plan) {
    const blockers = Array.isArray(plan.blockers) ? plan.blockers : [];
    if (!blockers.length) return '<div class="insp-sec"><div class="insp-sec-h"><strong>就绪检查</strong>' +
      badge("可以运行", "ok") + '</div><div class="insp-note">模型、节点与路径没有发现 blocker；仍需你手动运行工作流。</div></div>';
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>就绪检查</strong>' + badge("有 " + blockers.length + " 个 blocker", "miss") + '</div>' +
      '<ul class="insp-list">' + blockers.map((b) =>
        '<li>' + escText(b.label || b.code) + (b.count > 1 ? ' <span class="insp-dim">×' + Number(b.count) + '</span>' : "") + '</li>').join("") +
      '</ul></div>';
  }

  function pathsHtml(plan) {
    const p = plan.paths || {};
    const c = plan.comfyui || {};
    const missing = Array.isArray(p.type_dirs_missing) ? p.type_dirs_missing : [];
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>本机环境</strong>' +
      badge(c.reachable ? "ComfyUI 在线" : "ComfyUI 离线", c.reachable ? "ok" : "warn") + '</div>' +
      '<div class="insp-kv">' +
      '<span>ComfyUI 根</span><span>' + escText(p.comfy_root || "未找到") + '</span>' +
      '<span>models 根</span><span>' + escText(p.models_root || "未找到") + '</span>' +
      '<span>存在 / 可写</span><span>' + (p.exists ? "是" : "否") + " / " + (p.writable ? "是" : "否") + '</span>' +
      (missing.length ? '<span>缺少类型目录</span><span>' + escText(missing.join(", ")) + '</span>' : "") +
      '</div></div>';
  }

  function confirmHtml(st) {
    const c = st.confirm;
    if (!c) return "";
    const text = c.kind === "save"
      ? "将把 " + ((st.parsed && st.parsed.plan.workflow.file) || "工作流文件") +
        " 写入 " + c.dir + "；同名文件不会覆盖，也不会下载模型。"
      : "将只把 " + Number(c.count) + " 个可按版本精确确定的模型加入下载队列；候选与本地多份不会自动选择。";
    return '<div class="insp-sec bundle-confirm"><div class="insp-sec-h"><strong>需要确认</strong>' +
      badge("不会自动运行工作流", "warn") + '</div>' +
      '<div class="insp-note">' + escText(text) + '</div>' +
      '<div class="insp-actions"><button class="btn btn-primary" type="button" data-act="confirm-yes">' +
      (c.kind === "save" ? "确认保存" : "确认下载") + '</button>' +
      '<button class="btn" type="button" data-act="confirm-no">取消</button></div></div>';
  }

  function importHtml(st) {
    const parsed = st.parsed;
    const bundle = parsed && parsed.bundle;
    const plan = parsed && parsed.plan;
    return head(st) +
      '<div class="insp-body">' +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>选择或粘贴迁移包</strong>' +
      '<span class="insp-dim">.cftbundle / JSON</span></div>' +
      '<textarea class="input insp-import-text" rows="7" aria-label="粘贴迁移包 JSON" placeholder="把迁移包 JSON 粘贴到这里，或从文件选择…">' + escText(st.text || "") + '</textarea>' +
      '<div class="insp-actions"><button class="btn" type="button" data-act="choose">' + icon("upload") + '选择文件</button>' +
      '<button class="btn btn-primary" type="button" data-act="parse">解析迁移包</button></div>' +
      (st.filename ? '<div class="insp-dim">已读取：' + escText(st.filename) + '</div>' : "") +
      '</div>' +
      (st.busy ? '<div class="insp-note">正在解析…</div>' : "") +
      (st.error ? '<div class="insp-error">' + escText(st.error) + '</div>' : "") +
      (parsed && parsed.ok ? (
        '<div class="insp-sec"><div class="insp-sec-h"><strong>' + escText(bundle.title || "迁移包") + '</strong>' +
        badge(plan.ready ? "可以运行" : "未就绪", plan.ready ? "ok" : "miss") +
        badge(plan.workflow.has_file ? "含工作流" : "仅依赖", plan.workflow.has_file ? "info" : "warn") + '</div>' +
        '<div class="insp-kv">' +
        '<span>来源</span><span>' + escText((bundle.source || {}).file || "—") + '</span>' +
        '<span>工作流文件</span><span>' + escText(plan.workflow.file || "—") +
        (plan.workflow.bytes ? "（" + Math.ceil(plan.workflow.bytes / 1024) + " KB）" : "") + '</span>' +
        '<span>节点数</span><span>' + Number(plan.workflow.node_count || 0) + '</span>' +
        '</div></div>' +
        blockersHtml(plan) + modelsHtml(plan) + nodesHtml(plan) + pathsHtml(plan) +
        warningsHtml(parsed.warnings) +
        (st.message ? '<div class="insp-note">' + escText(st.message) + '</div>' : "") +
        confirmHtml(st)
      ) : "") +
      '</div>' +
      '<div class="rd-actions">' +
      '<button class="btn" type="button" data-act="to-deps"' + (parsed && parsed.ok && depsRefs(parsed).length ? "" : " disabled") + '>交给依赖面板</button>' +
      (parsed && parsed.ok && Number(plan.models.exact || 0) > 0
        ? '<button class="btn" type="button" data-act="download-exact">补齐可确定项（' + Number(plan.models.exact) + '）</button>' : "") +
      (parsed && parsed.ok && plan.workflow.has_file
        ? '<button class="btn" type="button" data-act="save-workflow">保存工作流文件</button>' : "") +
      '<button class="btn bundle-close" type="button">关闭</button></div>';
  }

  function depsRefs(parsed) {
    const items = (((parsed || {}).plan || {}).models || {}).items || [];
    return items.filter((m) => !m.local || m.ambiguous).map((m) => {
      const ref = { name: m.name || m.ref || "" };
      if (m.model_id) ref.modelId = m.model_id;
      if (m.version_id) ref.modelVersionId = m.version_id;
      if (m.type) ref.type = m.type;
      if (m.base) ref.baseModel = m.base;
      return ref;
    });
  }

  function render() {
    const st = current;
    if (!st) return;
    const scroll = st.dlg.querySelector(".insp-body");
    const top = scroll ? scroll.scrollTop : 0;
    st.dlg.innerHTML = st.mode === "import" ? importHtml(st) : exportHtml(st);
    const body = st.dlg.querySelector(".insp-body");
    if (body) body.scrollTop = top;
  }

  function shell(mode, opts) {
    close();
    const o = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog recipe-dialog bundle-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", o.title || "工作流迁移包");
    const st = {
      mode, mask, dlg, title: o.title || "工作流迁移包",
      subtitle: o.subtitle || "工作流本体 + 模型配方 + 节点计划；不含模型权重与本机路径。",
      text: o.text || "", filename: "", parsed: null,
      data: null, loading: mode === "export", busy: false, error: "", message: "",
      confirm: null, pendingDir: "", aiOff: null, openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("workflow_bundle", close,
        { group: "dialogs", kind: "info", title: st.title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("input", onInput);
    dlg.addEventListener("change", onChange);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    return st;
  }

  function exportWorkflow(path, title) {
    if (!path) { say("先分析一个工作流文件"); return; }
    const st = shell("export", {
      title: title || "工作流迁移包",
      subtitle: "打包当前工作流、模型配方与节点安装计划；不写盘、不下载、不执行工作流。",
    });
    Promise.resolve(api.call("export_workflow_bundle", path)).then((raw) => {
      if (current !== st) return;
      st.loading = false;
      const data = asJson(raw);
      if (!data.ok) st.error = data.msg || "导出迁移包失败";
      else { st.data = data; st.title = (data.bundle && data.bundle.title) || st.title; }
      render();
    }).catch((e) => {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    });
  }

  function openImport(opts) {
    const o = opts || {};
    const st = shell("import", {
      title: "导入迁移包",
      subtitle: "先预览本机缺什么；下载模型与写工作流文件都要你再次确认。",
      text: o.text || "",
    });
    if (st.text.trim()) parseImport(st, st.text);
  }

  async function parseImport(st, text) {
    st.text = text;
    st.busy = true;
    st.error = "";
    st.message = "";
    st.confirm = null;
    render();
    try {
      const payload = asJson(await api.call("inspect_workflow_bundle", text));
      if (current !== st) return;
      st.busy = false;
      if (!payload.ok) {
        st.parsed = null;
        st.error = payload.msg || "迁移包无法解析";
      } else {
        st.parsed = payload;
      }
      render();
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.parsed = null;
      st.error = String(e && e.message || e);
      render();
    }
  }

  async function saveExport(st) {
    if (!st.data) return;
    st.message = "正在保存…";
    render();
    try {
      const r = asJson(await api.call("save_recipe_file", st.data.json, st.data.filename, "bundle"));
      if (r.ok) { st.message = r.msg || "迁移包已保存"; render(); say(st.message); return; }
      if (r.canceled) { st.message = r.msg || "已取消保存"; render(); return; }
      if (r.browser) {
        downloadText(st.data.json, st.data.filename);
        st.message = "浏览器模式：已交给浏览器下载";
        render();
        return;
      }
      st.message = r.msg || "保存失败";
      render();
    } catch (e) {
      downloadText(st.data.json, st.data.filename);
      st.message = "当前后端不支持另存为，已交给浏览器下载";
      render();
    }
  }

  async function saveWorkflow(st) {
    let dir = "";
    try { dir = await api.call("pick_dir"); } catch (_) { dir = ""; }
    if (Array.isArray(dir)) dir = dir[0] || "";
    if (!dir) { st.message = "未选择目标目录，工作流文件未写入"; render(); return; }
    st.pendingDir = String(dir);
    st.confirm = { kind: "save", dir: st.pendingDir };
    render();
  }

  async function confirmAction(st) {
    const c = st.confirm;
    if (!c) return;
    st.confirm = null;
    st.busy = true;
    st.message = "";
    render();
    try {
      const payload = asJson(await api.call(
        "restore_workflow_bundle", st.text, c.kind === "save" ? st.pendingDir : "",
        true, c.kind !== "save", c.kind === "save"));
      if (current !== st) return;
      st.busy = false;
      if (c.kind === "models") {
        const tasks = (payload.downloads && payload.downloads.task_ids) || [];
        const errors = Array.isArray(payload.errors) ? payload.errors : [];
        st.message = errors.length
          ? "下载未能全部入队：" + errors.join("；")
          : (tasks.length ? "已加入下载队列 " + tasks.length + " 项；仍需你启动下载任务。" : (payload.downloads && payload.downloads.msg) || "没有可下载的模型");
      } else {
        const wf = payload.workflow_file || {};
        st.message = wf.saved ? "工作流已保存：" + wf.path : (wf.msg || "工作流未写入");
      }
      if (!payload.ok && !st.message) st.message = payload.msg || "复原未完成";
      render();
      say(st.message);
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "复原失败：" + String(e && e.message || e);
      render();
    }
  }

  function onClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".bundle-close")) { close(); return; }
    if (e.target.closest("[data-act='copy']") && st.mode === "export" && st.data) {
      copyText(st.data.json).then((ok) => {
        st.message = ok ? "JSON 已复制" : "复制失败，可在预览里手动选中";
        render();
        if (ok) say("JSON 已复制");
      });
      return;
    }
    if (e.target.closest("[data-act='save']") && st.mode === "export") { saveExport(st); return; }
    if (e.target.closest("[data-act='choose']") && st.mode === "import") {
      const input = st.dlg.querySelector(".insp-file-input");
      if (input) { input.value = ""; input.click(); }
      return;
    }
    if (e.target.closest("[data-act='parse']") && st.mode === "import") {
      const ta = st.dlg.querySelector(".insp-import-text");
      const text = ta ? ta.value : st.text;
      if (!String(text || "").trim()) { st.error = "先粘贴迁移包或选择一个文件"; render(); return; }
      parseImport(st, text);
      return;
    }
    if (e.target.closest("[data-act='download-exact']") && st.parsed) {
      st.confirm = { kind: "models", count: Number(st.parsed.plan.models.exact || 0) };
      render();
      return;
    }
    if (e.target.closest("[data-act='save-workflow']") && st.parsed) { saveWorkflow(st); return; }
    if (e.target.closest("[data-act='confirm-yes']")) { confirmAction(st); return; }
    if (e.target.closest("[data-act='confirm-no']")) {
      st.confirm = null;
      st.message = "已取消，没有下载或写入";
      render();
      return;
    }
    if (e.target.closest("[data-act='to-deps']") && st.parsed) {
      const refs = depsRefs(st.parsed);
      if (!refs.length) return;
      if (!window.CftModelDeps) { st.error = "依赖面板未加载，请刷新页面"; render(); return; }
      const title = (st.parsed.bundle && st.parsed.bundle.title) || "迁移包";
      close();
      window.CftModelDeps.open({ refs, title: "迁移包依赖 · " + title });
    }
  }

  function onInput(e) {
    const st = current;
    if (!st || st.mode !== "import") return;
    const ta = e.target.closest(".insp-import-text");
    if (ta) st.text = ta.value;
  }

  function readFile(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result == null ? "" : fr.result));
      fr.onerror = () => reject(new Error("文件读不出来（可能被占用或没有读取权限）"));
      fr.readAsText(file, "utf-8");
    });
  }

  async function onChange(e) {
    const st = current;
    if (!st || st.mode !== "import") return;
    const input = e.target.closest(".insp-file-input");
    const file = input && input.files && input.files[0] ? input.files[0] : null;
    if (!file) return;
    input.value = "";
    st.filename = file.name || "";
    st.error = "";
    try {
      const text = await readFile(file);
      await parseImport(st, text);
    } catch (err) {
      if (current !== st) return;
      st.busy = false;
      st.error = String(err && err.message || err);
      render();
    }
  }

  window.CftBundle = { exportWorkflow, openImport, close };
})();
