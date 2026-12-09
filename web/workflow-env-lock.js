/* 工作流环境锁：导出只读清单（复制/保存），导入只做差异预览；不安装、不下载、不执行。 */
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
  const packState = {
    same: ["一致", "ok"], changed: ["有差异", "warn"], missing: ["本机缺少", "miss"],
    disabled: ["已禁用", "warn"],
  };
  const modelState = {
    local: ["本机已有", "ok"], duplicate: ["同名多份", "warn"],
    exact: ["可精确补齐", "miss"], candidate: ["需选版本", "warn"],
  };
  const classState = { available: ["可用", "ok"], missing: ["不可用", "miss"],
                       unknown: ["未知", "warn"], frontend: ["前端节点", ""] };
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function badge(map, state) {
    const meta = map[state] || [state || "未知", "warn"];
    return '<span class="insp-badge ' + meta[1] + '">' + escText(meta[0]) + "</span>";
  }

  function head(st) {
    return '<div class="insp-head"><div><h3>' +
      (st.mode === "export" ? "工作流环境锁" : "导入环境锁") + "</h3>" +
      '<div class="insp-sub">' + (st.mode === "export"
        ? "导出可复现的模型/节点/节点包清单；只读，不执行工作流。"
        : "粘贴锁 JSON 只做差异预览；不安装、不下载、不执行。") +
      '</div></div><button class="icon-btn env-close" type="button" aria-label="关闭">' +
      '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>';
  }

  function exportSummary(st) {
    const lock = st.lock || {};
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>锁内容</strong>' +
      '<span class="insp-badge">工作流 ' + escText((lock.workflow || {}).name || "—") + '</span>' +
      '<span class="insp-badge">节点 ' + Number((lock.workflow || {}).node_count || 0) + '</span>' +
      '<span class="insp-badge">模型 ' + list(lock.models).length + '</span>' +
      '<span class="insp-badge">节点包 ' + list(lock.packs).length + '</span>' +
      '<span class="insp-badge ' + ((lock.comfyui || {}).reachable ? "ok" : "warn") + '">' +
        ((lock.comfyui || {}).reachable ? "ComfyUI 已连接" : "ComfyUI 离线") + '</span></div>' +
      '<div class="insp-dim">生成于 ' + escText(clock(lock.created_at)) + '</div>' +
      (list(lock.notes).length ? '<ul class="insp-list insp-warn">' +
        list(lock.notes).map((n) => "<li>" + escText(n) + "</li>").join("") + "</ul>" : "") +
      (list(lock.packs).length ? '<div class="insp-sec-h"><strong>节点包</strong></div>' +
        list(lock.packs).map((p) => '<div class="insp-row env-row">' +
          '<span class="env-main"><strong>' + escText(p.title || p.repo || "未命名") + "</strong>" +
          '<span class="insp-dim">' + escText(p.repo || "—") + " · " +
            escText(p.version || "版本 unknown") + " · " +
            escText(p.commit ? p.commit.slice(0, 12) : "commit unknown") + "</span></span>" +
          '<span class="insp-badge ' + (p.installed && !p.disabled ? "ok" : "warn") + '">' +
            (p.disabled ? "已禁用" : p.installed ? "已安装" : "本机缺少") + "</span></div>").join("") : "") +
      (list(lock.models).length ? '<div class="insp-sec-h"><strong>模型</strong></div>' +
        list(lock.models).map((m) => '<div class="insp-row env-row">' +
          '<span class="env-main"><strong>' + escText(m.name || "未命名") + "</strong>" +
          '<span class="insp-dim">' + escText([m.type, m.base, m.match].filter(Boolean).join(" · ") || "—") +
          "</span></span></div>").join("") : "") +
      '</div>' +
      '<details class="insp-collapse"><summary>查看锁 JSON</summary><pre class="insp-pre">' +
        escText(JSON.stringify(st.lock, null, 2)) + "</pre></details>";
  }

  function exportBody(st) {
    if (st.loading) return '<div class="insp-body"><div class="insp-note">正在生成环境锁…</div></div>';
    if (st.error) return '<div class="insp-body"><div class="insp-error">' + escText(st.error) + "</div></div>";
    return '<div class="insp-body">' + exportSummary(st) +
      (st.message ? '<div class="insp-note">' + escText(st.message) + "</div>" : "") + "</div>";
  }

  function importSummary(st) {
    const data = st.data || {};
    const summary = data.summary || {};
    const p = summary.packs || {}, m = summary.models || {}, c = summary.classes || {};
    const differences = Number(summary.differences || 0);
    const packRows = list(data.packs).filter((row) => row.state !== "same");
    const modelRows = list(data.models).filter((row) => row.state !== "local");
    const classRows = list(data.classes).filter((row) => row.state === "missing" || row.state === "unknown");
    return '<div class="insp-sec"><div class="insp-sec-h"><strong>差异</strong>' +
      '<span class="insp-badge">锁自 ' + escText((data.workflow || {}).name || "—") + '</span>' +
      '<span class="insp-badge ' + (differences ? "warn" : "ok") + '">' +
        (differences ? "差异 " + differences + " 项" : "没有差异") + '</span>' +
      '<span class="insp-badge">节点包 缺 ' + Number(p.missing || 0) + ' / 变 ' + Number(p.changed || 0) +
        ' / 禁 ' + Number(p.disabled || 0) + '</span>' +
      '<span class="insp-badge">模型 缺 ' + Number(m.exact || 0) + ' / 候选 ' + Number(m.candidate || 0) +
        ' / 多份 ' + Number(m.duplicate || 0) + '</span>' +
      '<span class="insp-badge">节点 不可用 ' + Number(c.missing || 0) + ' / 未知 ' + Number(c.unknown || 0) + '</span>' +
      '<span class="insp-badge ' + ((data.comfyui || {}).reachable ? "ok" : "warn") + '">' +
        ((data.comfyui || {}).reachable ? "ComfyUI 已连接" : "ComfyUI 离线（节点标 unknown）") + '</span></div>' +
      (differences ? "" : '<div class="insp-note">本机环境与该锁一致（模型名称、节点包与节点可用性）。</div>') +
      (packRows.length ? '<div class="insp-sec-h"><strong>节点包差异</strong></div>' +
        packRows.map((row) => '<div class="insp-row env-row">' +
          badge(packState, row.state) +
          '<span class="env-main"><strong>' + escText(row.title || row.repo || "未命名") + "</strong>" +
          '<span class="insp-dim">' + escText(row.repo || "—") +
            (list(row.problems).length ? " · " + escText(list(row.problems).join("；")) : "") +
          "</span></span></div>").join("") : "") +
      (modelRows.length ? '<div class="insp-sec-h"><strong>模型差异</strong></div>' +
        modelRows.map((row) => '<div class="insp-row env-row">' +
          badge(modelState, row.state) +
          '<span class="env-main"><strong>' + escText(row.name || "未命名") + "</strong>" +
          '<span class="insp-dim">' + escText([row.type, row.base].filter(Boolean).join(" · ") || "—") +
          "</span></span></div>").join("") : "") +
      (classRows.length ? '<div class="insp-sec-h"><strong>节点差异</strong></div>' +
        classRows.slice(0, 100).map((row) => '<div class="insp-row env-row">' +
          badge(classState, row.state) +
          '<span class="env-main"><strong>' + escText(row.class_type) + "</strong></span></div>").join("") +
        (classRows.length > 100 ? '<div class="insp-note">另有 ' + (classRows.length - 100) + " 类节点。</div>" : "") : "") +
      (list(data.suggestions).length ? '<div class="insp-sec-h"><strong>建议</strong></div>' +
        '<ul class="insp-list">' + list(data.suggestions).map((s) => "<li>" + escText(s) + "</li>").join("") +
        "</ul>" : "") +
      (list(data.notes).length ? '<ul class="insp-list insp-warn">' +
        list(data.notes).map((n) => "<li>" + escText(n) + "</li>").join("") + "</ul>" : "") +
      (list(data.warnings).length ? '<ul class="insp-list">' +
        list(data.warnings).map((n) => "<li>" + escText(n) + "</li>").join("") + "</ul>" : "") +
      "</div>";
  }

  function importBody(st) {
    return '<div class="insp-body">' +
      '<textarea class="insp-import-text" id="envLockText" aria-label="环境锁 JSON" ' +
        'placeholder="粘贴另一台机器导出的环境锁 JSON（format=cft-env-lock）">' +
        escText(st.text || "") + "</textarea>" +
      (st.error ? '<div class="insp-error">' + escText(st.error) + "</div>" : "") +
      (st.loading ? '<div class="insp-note">正在对比本机环境…</div>' : "") +
      (st.data ? importSummary(st) : '<div class="insp-note">预览只读：不安装节点包、不下载模型、不执行工作流。</div>') +
      (st.message ? '<div class="insp-note">' + escText(st.message) + "</div>" : "") +
      "</div>";
  }

  function render() {
    const st = current;
    if (!st) return;
    const body = st.dlg.querySelector(".insp-body");
    const top = body ? body.scrollTop : 0;
    const isExport = st.mode === "export";
    st.dlg.innerHTML = head(st) +
      '<div class="env-summary">' + (isExport ? exportBody(st) : importBody(st)) + "</div>" +
      '<div class="rd-actions">' +
      (isExport
        ? '<button class="btn" type="button" data-act="copy"' + (st.lock ? "" : " disabled") + ">复制 JSON</button>" +
          '<button class="btn" type="button" data-act="save"' + (st.lock ? "" : " disabled") + ">保存 JSON…</button>"
        : '<button class="btn btn-primary" type="button" data-act="diff"' + (st.loading ? " disabled" : "") + ">预览差异</button>" +
          '<button class="btn" type="button" data-act="clear">清空</button>') +
      '<button class="btn env-close" type="button">关闭</button></div>';
    const next = st.dlg.querySelector(".insp-body");
    if (next) next.scrollTop = top;
  }

  async function loadLock(st) {
    st.loading = true;
    st.error = "";
    render();
    try {
      const raw = asJson(await api.call("workflow_environment_lock", st.item.path));
      if (current !== st) return;
      st.loading = false;
      if (!raw.ok) throw new Error(raw.msg || "环境锁导出失败");
      st.lock = raw.lock || {};
      st.filename = raw.filename || "workflow.lock.json";
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String((e && e.message) || e);
      render();
    }
  }

  async function copyLock(st) {
    if (!st.lock) return;
    let ok = false;
    try { ok = await window.__copyText(JSON.stringify(st.lock, null, 2)); } catch (_) { ok = false; }
    st.message = ok ? "环境锁 JSON 已复制" : "复制失败";
    render();
  }

  async function saveLock(st) {
    if (!st.lock) return;
    const name = st.filename || "workflow.lock.json";
    st.message = "正在保存…";
    render();
    try {
      const raw = asJson(await api.call("save_recipe_file",
        JSON.stringify(st.lock, null, 2), name, "json"));
      if (current !== st) return;
      if (raw.browser) st.message = "浏览器模式没有保存对话框，请使用「复制 JSON」";
      else if (raw.canceled) st.message = "已取消保存";
      else st.message = raw.ok ? ((raw.msg || "已保存") + "：" + (raw.path || "")) : (raw.msg || "保存失败");
      render();
    } catch (e) {
      if (current !== st) return;
      st.message = "保存失败：" + String((e && e.message) || e);
      render();
    }
  }

  async function runDiff(st) {
    const box = st.dlg.querySelector("#envLockText");
    const text = box ? box.value.trim() : st.text;
    st.text = text;
    if (!text) { st.error = "请先粘贴环境锁 JSON"; render(); return; }
    st.loading = true;
    st.error = "";
    st.data = null;
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("workflow_environment_diff", text));
      if (current !== st) return;
      st.loading = false;
      if (!raw.ok) throw new Error(raw.msg || "环境锁对比失败");
      st.data = raw;
      st.message = Number((raw.summary || {}).differences || 0)
        ? "只显示差异；不会安装或下载任何东西。" : "本机环境与该锁一致。";
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String((e && e.message) || e);
      render();
    }
  }

  function shell(mode, title) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog env-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", title);
    const st = {
      mode, mask, dlg, item: null, lock: null, data: null, text: "",
      loading: mode === "export", error: "", message: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("workflow_env_lock", close,
        { group: "dialogs", kind: "info", title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", (e) => {
      if (e.target.closest(".env-close")) { close(); return; }
      const act = e.target.closest("[data-act]");
      if (!act) return;
      const name = act.dataset.act;
      if (name === "copy") copyLock(st);
      else if (name === "save") saveLock(st);
      else if (name === "diff") runDiff(st);
      else if (name === "clear") { st.text = ""; st.data = null; st.error = ""; st.message = ""; render(); }
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    return st;
  }

  function openExport(item) {
    if (!item || !item.path) return;
    const st = shell("export", "工作流环境锁");
    st.item = item;
    loadLock(st);
  }

  function openImport() {
    const st = shell("import", "导入环境锁");
    st.loading = false;
    render();
  }

  window.CftEnvLock = { openExport, openImport, close };
})();
