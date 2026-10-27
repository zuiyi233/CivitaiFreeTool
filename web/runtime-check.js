/* 工作流运行前体检：模型 + 自定义节点 + 路径。只读，不执行工作流/节点。 */
(function () {
  "use strict";
  const esc = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const asJson = (raw) => {
    if (typeof raw === "string") { try { return JSON.parse(raw || "{}"); } catch (_) { return {}; } }
    return raw || {};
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

  function badge(text, cls) { return '<span class="insp-badge ' + cls + '">' + esc(text) + '</span>'; }

  function modelRef(m) {
    const ref = { name: m.name || m.ref || "" };
    if (m.model_id) ref.modelId = m.model_id;
    if (m.version_id) ref.modelVersionId = m.version_id;
    if (m.type) ref.type = m.type;
    if (m.base) ref.baseModel = m.base;
    return ref;
  }

  function modelsHtml(data) {
    const m = data.models || {};
    const items = Array.isArray(m.items) ? m.items : [];
    const missing = items.filter((x) => !x.local && !x.ambiguous);
    const ambiguous = items.filter((x) => x.ambiguous);
    const local = items.filter((x) => x.local && !x.ambiguous);
    const rows = items.map((x) => {
      const isMiss = !x.local && !x.ambiguous;
      const b = x.ambiguous ? badge("本地多份", "warn") : x.local ? badge("本地已有", "ok") : badge("缺失", "miss");
      const ids = [x.model_id ? "模型 " + x.model_id : "", x.version_id ? "版本 " + x.version_id : ""].filter(Boolean).join(" · ");
      return '<div class="insp-row"><span class="insp-title">' + esc(x.name || x.ref || "未命名引用") +
        (ids ? '<div class="insp-dim">' + esc(ids) + '</div>' : "") +
        (x.path ? '<div class="insp-dim">' + esc(x.path) + '</div>' : "") +
        '</span>' + b +
        (isMiss || x.ambiguous ? '<button class="btn insp-one" data-ref="' + esc(JSON.stringify(modelRef(x))) + '" type="button">交给依赖面板</button>' : "") +
        '</div>';
    }).join("");
    return '<section class="insp-sec"><div class="insp-sec-h"><strong>模型</strong>' +
      badge("本地 " + local.length, "ok") +
      (ambiguous.length ? badge("待确认 " + ambiguous.length, "warn") : "") +
      badge("缺失 " + missing.length, missing.length ? "miss" : "ok") +
      '</div>' + (rows || '<div class="insp-note">工作流里没有识别到模型引用。</div>') +
      (missing.length || ambiguous.length
        ? '<div class="insp-actions"><button class="btn btn-primary" id="rtModels" type="button">补齐缺失/待确认模型（' + (missing.length + ambiguous.length) + '）</button></div>'
        : "") + '</section>';
  }

  function nodesHtml(data) {
    const n = data.nodes || {};
    const missing = Array.isArray(n.missing) ? n.missing : [];
    const unknown = Array.isArray(n.unknown) ? n.unknown : [];
    const rows = missing.map((x) => {
      const packs = Array.isArray(x.packs) ? x.packs : [];
      return '<div class="insp-row"><span class="insp-title"><strong>' + esc(x.class_type) + '</strong>' +
        (x.count > 1 ? ' <span class="insp-dim">×' + Number(x.count) + '</span>' : "") +
        (packs.length ? '<div class="insp-dim">节点包：' + packs.map((p) => esc(p.title || p.url || "未知")).join(" / ") + '</div>' : '<div class="insp-dim">未在 ComfyUI-Manager 映射中找到来源</div>') +
        '</span>' + badge("缺失", "miss") +
        packs.filter((p) => /^https?:\/\//i.test(p.url || "")).map((p) =>
          '<button class="btn insp-url" data-url="' + esc(p.url) + '" type="button">打开仓库</button>').join("") +
        '</div>';
    }).join("");
    const unknownRows = unknown.map((x) =>
      '<li>' + esc(x.class_type) + (x.count > 1 ? " ×" + Number(x.count) : "") + ' <span class="insp-dim">' + esc(x.reason || "") + '</span></li>').join("");
    return '<section class="insp-sec"><div class="insp-sec-h"><strong>自定义节点</strong>' +
      badge(n.mode === "object_info" ? "在线 /object_info" : n.mode === "manager-map" ? "离线映射" : "未知", n.mode === "object_info" ? "ok" : "warn") +
      (n.required != null ? '<span class="insp-dim">工作流 ' + Number(n.required) + ' 类节点</span>' : "") +
      badge("缺失 " + missing.length, missing.length ? "miss" : "ok") +
      (unknown.length ? badge("无法确认 " + Number(n.unknown_total || unknown.length), "warn") : "") +
      '</div>' + (rows || '<div class="insp-note">没有发现已知的缺失节点包。</div>') +
      (unknown.length ? '<details class="insp-collapse"><summary>无法确认的节点（' + Number(n.unknown_total || unknown.length) + '）</summary><ul class="insp-list">' + unknownRows + '</ul></details>' : "") +
      (n.mode !== "object_info" ? '<div class="insp-note">ComfyUI 未连接时，只能按已安装节点包和 ComfyUI-Manager 映射推断；无法证明的节点不会判成缺失。</div>' : "") +
      '</section>';
  }

  function baselineHtml(data) {
    const b = data.baseline || {};
    if (!b.configured) {
      return '<div class="insp-note">还没有节点基线；点「设为基线」记录当前已装包与 commit，之后可看出新增/移除/commit/禁用变化。' +
        ((b.warnings || []).length ? " " + esc((b.warnings || []).join("；")) : "") + '</div>';
    }
    const d = b.drift || {};
    const labels = {
      added: "新增", removed: "移除", commit_changed: "commit 变化",
      version_changed: "版本变化", disabled_changed: "禁用状态",
      requirements_changed: "依赖状态",
    };
    const rows = [];
    for (const key of Object.keys(labels)) {
      (d[key] || []).forEach((item) => {
        const detail = item.from != null || item.to != null
          ? "（" + String(item.from) + " → " + String(item.to) + "）" : "";
        rows.push('<li><strong>' + esc(labels[key]) + '</strong> ' + esc(item.title || item.key || "") +
          esc(detail) + '</li>');
      });
    }
    const savedAt = b.saved_at ? new Date(b.saved_at * 1000).toLocaleString() : "未知";
    return '<details class="insp-collapse"' + (Number(d.changed || 0) ? " open" : "") + '><summary>节点基线与漂移 ' +
      (Number(d.changed || 0) ? "（" + Number(d.changed) + " 项变化）" : "（与基线一致）") + '</summary>' +
      '<div class="insp-note">基线 ' + esc(savedAt) + " · 当时 " + Number(d.baseline_count || 0) +
      " 个包 · 现在 " + Number(d.current_count || 0) + " 个包" +
      ((b.warnings || []).length ? "；" + esc((b.warnings || []).join("；")) : "") + '</div>' +
      (rows.length ? '<ul class="insp-list">' + rows.join("") + '</ul>'
        : '<div class="insp-note">与基线相比没有可见变化。</div>') + '</details>';
  }

  function environmentHtml(data) {
    const e = data.environment;
    if (!e) return "";
    const s = e.summary || {}, c = e.coverage || {};
    const missing = Array.isArray(e.missing_packs) ? e.missing_packs : [];
    const conflicts = Array.isArray(e.conflicts) ? e.conflicts : [];
    const disabled = Array.isArray(e.disabled_classes) ? e.disabled_classes : [];
    const errors = Array.isArray(e.load_errors) ? e.load_errors : [];
    const packs = Array.isArray(e.packs) ? e.packs : [];
    const declared = packs.filter((p) => !p.disabled && (p.requirements || []).length).length;
    const missingRows = missing.map((p) => {
      const req = Array.isArray(p.requirements) ? p.requirements : [];
      const classes = Array.isArray(p.classes) ? p.classes : [];
      return '<div class="insp-row"><span class="insp-title"><strong>' + esc(p.title || p.repo || "未知节点包") + '</strong>' +
        '<div class="insp-dim">class：' + esc(classes.join(", ") || "未知") +
        (p.required_by ? " · 被引用 " + Number(p.required_by) + " 次" : "") + '</div>' +
        (req.length ? '<div class="insp-dim">声明依赖：' + esc(req.join(", ")) + '</div>' :
          '<div class="insp-dim">依赖：未读取（仓库尚未安装）</div>') +
        (p.install_hint ? '<code class="insp-code">' + esc(p.install_hint) + '</code>' : "") +
        '</span>' + badge("缺失", "miss") +
        (p.repo ? '<button class="btn insp-url" data-url="' + esc(p.repo) + '" type="button">打开仓库</button>' : "") +
        (p.install_hint ? '<button class="btn insp-copy" data-copy="' + esc(p.install_hint) + '" type="button">复制命令</button>' : "") +
        '</div>';
    }).join("");
    const conflictRows = conflicts.map((x) =>
      '<li><strong>' + esc(x.class_type) + '</strong> <span class="insp-dim">' +
      esc((x.packs || []).map((p) => p.title || p.repo || "未知").join(" / ")) + '</span></li>').join("");
    const disabledRows = disabled.map((x) =>
      '<li><strong>' + esc(x.class_type) + '</strong> <span class="insp-dim">' +
      esc((x.packs || []).map((p) => p.title || p.name || "").join(" / ")) + " · " + esc(x.reason || "") + '</span></li>').join("");
    const errorRows = errors.map((x) =>
      '<li>' + (x.pack_title || x.pack ? '<strong>' + esc(x.pack_title || x.pack) + '</strong> ' : "") +
      '<span class="insp-dim">' + esc(x.reason || x.line || "") + '</span></li>').join("");
    return '<section class="insp-sec"><div class="insp-sec-h"><strong>节点环境</strong>' +
      badge(c.mode === "object_info" ? "在线 /object_info" : c.mode === "manager-map" ? "离线映射" : "未知",
        c.mode === "object_info" ? "ok" : "warn") +
      badge("已装 " + Number(s.installed || 0), "ok") +
      (s.disabled ? badge("禁用 " + Number(s.disabled), "warn") : "") +
      badge("缺包 " + Number(s.missing_packs || 0), s.missing_packs ? "miss" : "ok") +
      (s.disabled_classes ? badge("禁用节点 " + Number(s.disabled_classes), "warn") : "") +
      (s.conflicts ? badge("冲突 " + Number(s.conflicts), "warn") : "") +
      (s.load_errors ? badge("日志错误 " + Number(s.load_errors), "miss") : "") +
      (declared ? badge("依赖声明 " + declared + " 包", "info") : "") +
      '</div>' +
      (missingRows || '<div class="insp-note">没有发现缺失节点包。</div>') +
      (conflictRows ? '<details class="insp-collapse"><summary>重复 class 冲突（' + conflicts.length + '）</summary><ul class="insp-list">' + conflictRows + '</ul></details>' : "") +
      (disabledRows ? '<details class="insp-collapse"><summary>已安装但被禁用的节点（' + disabled.length + '）</summary><ul class="insp-list">' + disabledRows + '</ul></details>' : "") +
      (errorRows ? '<details class="insp-collapse"><summary>ComfyUI 日志加载失败（' + errors.length + '）</summary><ul class="insp-list">' + errorRows + '</ul></details>' : "") +
      baselineHtml(data) +
      '<div class="insp-actions"><button class="btn" id="rtNodePlan" type="button">复制安装清单</button>' +
      '<button class="btn" id="rtNodeBaseline" type="button">设为基线</button>' +
      (data.baseline && data.baseline.configured
        ? '<button class="btn" id="rtNodeBaselineClear" type="button">清除基线</button>' : "") +
      '<button class="btn" id="rtNodeRefresh" type="button">安装后复检</button></div>' +
      '<div class="insp-note">' + (c.log_found ? "日志：" + esc(c.log || "") :
        "未找到 ComfyUI 日志；加载失败原因只能按节点包清单推断。") +
      " 只读诊断，不执行节点代码、不运行 pip、不自动安装。</div></section>";
  }

  function pathsHtml(data) {
    const p = data.paths || {};
    const c = data.comfyui || {};
    const missing = Array.isArray(p.type_dirs_missing) ? p.type_dirs_missing : [];
    return '<section class="insp-sec"><div class="insp-sec-h"><strong>路径与环境</strong>' +
      badge(c.reachable ? "ComfyUI 在线" : "ComfyUI 离线", c.reachable ? "ok" : "warn") + '</div>' +
      '<div class="insp-kv">' +
      '<span>ComfyUI 根</span><span>' + esc(c.root || "未找到") + '</span>' +
      '<span>接口</span><span>' + esc(c.url || "未配置") + '</span>' +
      '<span>models 根</span><span>' + esc(p.models_root || "未找到") + '</span>' +
      '<span>存在 / 可写</span><span>' + (p.exists ? "是" : "否") + " / " + (p.writable ? "是" : "否") + '</span>' +
      '<span>类型目录</span><span>' + esc((p.type_dirs || []).join(", ") || "—") + '</span>' +
      (missing.length ? '<span>缺少类型目录</span><span>' + esc(missing.join(", ")) + '</span>' : "") +
      '</div></section>';
  }

  function bodyHtml(data) {
    if (data.loading) return '<div class="insp-note">正在检查 ComfyUI、节点与模型库…</div>';
    if (data.error) return '<div class="insp-error">' + esc(data.error) + '</div>';
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    return modelsHtml(data) + nodesHtml(data) + environmentHtml(data) + pathsHtml(data) +
      (warnings.length ? '<section class="insp-sec"><div class="insp-sec-h"><strong>提示</strong></div><ul class="insp-list">' +
        warnings.map((w) => '<li>' + esc(w) + '</li>').join("") + '</ul></section>' : "");
  }

  function nodePlanText(env) {
    const e = env || {};
    const s = e.summary || {};
    const lines = ["节点安装清单",
      "已装 " + Number(s.installed || 0) + " / 禁用 " + Number(s.disabled || 0) +
      " / 缺包 " + Number(s.missing_packs || 0) + " / 冲突 " + Number(s.conflicts || 0) +
      " / 日志错误 " + Number(s.load_errors || 0)];
    (e.missing_packs || []).forEach((p, i) => {
      lines.push("");
      lines.push((i + 1) + ". " + (p.title || p.repo || "未知节点包"));
      lines.push("   class：" + ((p.classes || []).join(", ") || "未知") +
        (p.required_by ? "（引用 " + Number(p.required_by) + " 次）" : ""));
      if (p.repo) lines.push("   仓库：" + p.repo);
      if ((p.requirements || []).length) lines.push("   声明依赖：" + p.requirements.join(", "));
      else lines.push("   依赖：未读取（仓库尚未安装）");
      if (p.install_hint) lines.push("   命令：" + p.install_hint);
    });
    (e.conflicts || []).forEach((x) => lines.push("冲突：" + x.class_type + " → " +
      (x.packs || []).map((p) => p.title || p.repo).join(" / ")));
    (e.disabled_classes || []).forEach((x) => lines.push("禁用节点：" + x.class_type +
      "（" + (x.packs || []).map((p) => p.title || p.name).join(" / ") + "）"));
    (e.load_errors || []).forEach((x) => lines.push("加载失败：" +
      (x.pack_title || x.pack || "未知包") + " · " + (x.reason || x.line || "")));
    lines.push("");
    lines.push("说明：只读诊断，不执行节点代码、不运行 pip；安装后请在体检面板点「安装后复检」。");
    return lines.join("\n");
  }

  function reportText(data) {
    const lines = ["运行体检：" + ((data.workflow || {}).file || "工作流")];
    const m = data.models || {};
    lines.push("模型：本地 " + (m.local || 0) + " / 缺失 " + (m.candidate || 0) + " / 可精确补齐 " + (m.exact || 0) + " / 本地多份 " + (m.ambiguous || 0));
    (m.items || []).filter((x) => !x.local || x.ambiguous).forEach((x) => lines.push("  - " + (x.name || x.ref) + (x.ambiguous ? "（本地多份）" : "（缺失）")));
    const n = data.nodes || {};
    lines.push("节点：" + (n.mode || "unknown") + " / 缺失 " + ((n.missing || []).length) + " / 无法确认 " + (n.unknown_total || 0));
    (n.missing || []).forEach((x) => lines.push("  - " + x.class_type + ((x.packs || []).length ? " → " + x.packs.map((p) => p.title || p.url).join(" / ") : "")));
    const e = data.environment || {};
    if (e.summary) {
      const s = e.summary;
      lines.push("节点环境：已装 " + Number(s.installed || 0) + " / 禁用 " + Number(s.disabled || 0) +
        " / 缺包 " + Number(s.missing_packs || 0) + " / 冲突 " + Number(s.conflicts || 0) +
        " / 日志错误 " + Number(s.load_errors || 0));
      (e.missing_packs || []).forEach((p) => lines.push("  - 缺包 " + (p.title || p.repo) +
        "：" + ((p.classes || []).join(", ") || "") + (p.install_hint ? " → " + p.install_hint : "")));
      (e.load_errors || []).forEach((x) => lines.push("  - 加载失败 " + (x.pack_title || x.pack || "未知包") +
        "：" + (x.reason || x.line || "")));
    }
    const p = data.paths || {};
    lines.push("models 根：" + (p.models_root || "未找到") + "（" + (p.exists ? "存在" : "不存在") + (p.writable ? "，可写" : "，不可写") + "）");
    (data.warnings || []).forEach((w) => lines.push("提示：" + w));
    return lines.join("\n");
  }

  function render() {
    const st = current;
    if (!st) return;
    const data = st.data || {};
    st.dlg.innerHTML =
      '<div class="insp-head"><div><h3>运行体检</h3><div class="insp-sub">' +
      esc((data.workflow || {}).file || st.path || "") +
      '</div></div><button class="icon-btn insp-close" type="button" aria-label="关闭"><svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<div class="insp-body">' + bodyHtml({ ...data, loading: st.loading }) + '</div>' +
      '<div class="rd-actions"><button class="btn" id="rtCopy" type="button">复制缺失清单</button><button class="btn insp-close" type="button">关闭</button></div>';
  }

  function copy(value, okMsg) {
    const text = String(value || "");
    return Promise.resolve(window.__copyText ? window.__copyText(text) : navigator.clipboard.writeText(text))
      .then((ok) => { if (typeof window.showToast === "function") window.showToast(ok === false ? "复制失败" : okMsg); })
      .catch(() => { if (typeof window.showToast === "function") window.showToast("复制失败"); });
  }

  function load(st, refresh) {
    st.loading = true;
    st.error = "";
    render();
    Promise.resolve(api.call("workflow_runtime_check", st.path, !!refresh)).then((raw) => {
      if (current !== st) return;
      const data = asJson(raw);
      if (!data.ok) { st.loading = false; st.error = data.msg || "运行体检失败"; }
      else st.data = data;
      st.loading = false;
      render();
    }).catch((err) => {
      if (current !== st) return;
      st.loading = false;
      st.error = String(err && err.message || err);
      render();
    });
  }

  async function setBaseline(st, save) {
    const msg = save
      ? "把当前已装节点包、commit 与依赖声明记为基线？"
      : "清除节点基线？不会改动任何节点包文件。";
    const ok = typeof window.confirmBox === "function" ? await window.confirmBox(msg) : false;
    if (!ok) return;
    let res;
    try {
      res = asJson(await api.call("node_environment_baseline", save ? "save" : "clear", false));
    } catch (e) {
      res = { ok: false, msg: "节点基线操作失败：" + String((e && e.message) || e) };
    }
    if (typeof window.showToast === "function") {
      window.showToast(res.msg || (res.ok ? "节点基线已更新" : "节点基线操作失败"));
    }
    if (res.ok) load(st, true);
  }

  function open(path, preset) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "工作流运行体检");
    const st = { path: path || "", data: preset || null, loading: !preset, error: "", mask, dlg, aiOff: null };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("runtime_check", close,
        { group: "dialogs", kind: "info", title: "工作流运行体检", el: mask })
      : null;
    mask.addEventListener("click", (e) => { if (e.target === mask && Date.now() - openedAt > 250) close(); });
    dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } });
    dlg.addEventListener("click", (e) => {
      if (e.target.closest(".insp-close")) { close(); return; }
      if (e.target.closest("#rtCopy")) {
        copy(reportText(st.data || {}), "缺失清单已复制");
        return;
      }
      if (e.target.closest("#rtNodePlan")) {
        copy(nodePlanText((st.data || {}).environment || {}), "节点安装清单已复制");
        return;
      }
      if (e.target.closest("#rtNodeBaseline")) { setBaseline(st, true); return; }
      if (e.target.closest("#rtNodeBaselineClear")) { setBaseline(st, false); return; }
      if (e.target.closest("#rtNodeRefresh")) {
        load(st, true);
        return;
      }
      const cp = e.target.closest(".insp-copy");
      if (cp) {
        copy(cp.dataset.copy || "", "安装命令已复制");
        return;
      }
      const one = e.target.closest(".insp-one");
      if (one) {
        let ref = null;
        try { ref = JSON.parse(one.dataset.ref || "null"); } catch (_) { }
        if (ref && window.CftModelDeps) window.CftModelDeps.open({ refs: [ref], title: "补齐运行所需模型" });
        return;
      }
      if (e.target.closest("#rtModels")) {
        const items = ((st.data || {}).models || {}).items || [];
        const refs = items.filter((x) => !x.local || x.ambiguous).map(modelRef);
        if (refs.length && window.CftModelDeps) window.CftModelDeps.open({ refs, title: "补齐运行所需模型" });
        else if (typeof window.showToast === "function") window.showToast("没有缺失模型");
        return;
      }
      const u = e.target.closest(".insp-url");
      if (u && /^https?:\/\//i.test(u.dataset.url || "")) api.call("open_url", u.dataset.url);
    });
    render();
    if (preset) return;
    load(st, false);
  }

  window.CftRuntime = { open, close };
})();
