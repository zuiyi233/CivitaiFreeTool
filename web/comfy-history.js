/* ComfyUI 生成历史：只读展示最近运行状态、模型与输出；不重跑、不提交队列。 */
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
  const num = (v) => Number(v || 0) || 0;
  const STATUS = {
    success: { label: "成功", cls: "ok" },
    error: { label: "失败", cls: "bad" },
    interrupted: { label: "中断", cls: "warn" },
    unknown: { label: "未知", cls: "dim" },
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

  function clock(seconds) {
    const n = num(seconds);
    if (!n) return "时间未知";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "时间未知"; }
  }

  function duration(ms) {
    if (ms == null) return "耗时未知";
    const value = num(ms);
    if (value >= 1000) return (value / 1000).toFixed(1) + " 秒";
    return value + " 毫秒";
  }

  function outputHtml(item, withThumb) {
    const thumb = withThumb && item.path && current && current.thumbs[item.path]
      ? '<img class="ch-thumb" src="' + escText(current.thumbs[item.path]) + '" alt=""/>'
      : '<span class="ch-thumb ch-thumb-empty" aria-hidden="true"></span>';
    const bits = [];
    if (item.subfolder) bits.push(item.subfolder);
    if (item.exists === false) bits.push("文件不在了");
    if (item.media_id) bits.push("已在资源库 #" + Number(item.media_id));
    return '<div class="ch-output">' + thumb +
      '<div class="ch-output-meta"><strong title="' + escText(item.path || item.filename || "") + '">' +
        escText(item.filename || "未命名") + "</strong>" +
        '<span class="appst-dim">' + escText(bits.join(" · ") || "—") + "</span></div></div>";
  }

  function runHtml(run, index) {
    const meta = STATUS[run.status] || STATUS.unknown;
    const outputs = list(run.outputs);
    const withThumb = outputs.slice(0, 6);
    const rest = outputs.slice(6);
    return '<article class="ch-run">' +
      '<div class="ch-run-head"><div><span class="appst-badge ' + meta.cls + '">' + meta.label +
        "</span> <strong>" + escText(clock(run.started_at)) + "</strong>" +
        '<span class="appst-dim"> · ' + escText(duration(run.duration_ms)) +
        " · 输出 " + num(run.output_count) + "</span></div>" +
        '<span class="appst-dim">#' + escText(String(run.id || "").slice(0, 12)) + "</span></div>" +
      (list(run.models).length ? '<div class="ch-models">' +
        list(run.models).map((model) => '<span class="ch-model">' + escText(model) + "</span>").join("") +
        "</div>" : "") +
      (run.error ? '<div class="appst-warn">' + escText(run.error) + "</div>" : "") +
      (outputs.length ? '<div class="ch-outputs">' +
        withThumb.map((item) => outputHtml(item, true)).join("") +
        rest.map((item) => outputHtml(item, false)).join("") + "</div>"
        : '<div class="appst-dim">这次运行没有输出文件</div>') +
      "</article>";
  }

  function summaryHtml(st) {
    const data = st.data;
    if (!data) return "";
    if (!data.ok || data.reachable === false) {
      return '<div class="appst-error">' + escText(data.msg || "ComfyUI 未连接") + "</div>" +
        '<div class="appst-dim">只读请求 /history；不会自动重试、不会提交任务。启动 ComfyUI 后可点「刷新」。</div>';
    }
    const totals = data.totals || {};
    return '<div class="appst-summary">' +
        '<span class="appst-stat">最近运行 <b>' + num(totals.runs) + "</b></span>" +
        '<span class="appst-stat ok">成功 <b>' + num(totals.success) + "</b></span>" +
        '<span class="appst-stat bad">失败 <b>' + num(totals.error) + "</b></span>" +
        '<span class="appst-stat warn">中断 <b>' + num(totals.interrupted) + "</b></span>" +
        '<span class="appst-stat">输出 <b>' + num(totals.outputs) + "</b></span>" +
        '<span class="appst-stat warn">未入库 <b>' + num(totals.unmatched_outputs) + "</b></span>" +
      "</div>" +
      '<div class="appst-dim">ComfyUI：' + escText(data.url || "未配置") +
        " · 只读最近 " + list(data.runs).length + " 次运行" +
        (data.output_dir ? "" : " · 未找到 output 目录") + "</div>" +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    const runs = list((st.data || {}).runs);
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>ComfyUI 生成历史</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">只读读取本机 ComfyUI 的 /history：状态、耗时、模型与输出文件，' +
        "并标出哪些输出已经在资源库。不会重跑、取消队列或执行任何节点。</p>" +
      '<div class="appst-body">' + (st.error
        ? '<div class="appst-error">' + escText(st.error) + "</div>"
        : summaryHtml(st) + (runs.length
          ? runs.map((run, index) => runHtml(run, index)).join("")
          : (st.data ? '<div class="appst-note">ComfyUI 还没有运行历史。</div>' : '<div class="appst-note">正在读取运行历史…</div>'))) +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn" type="button" data-ch-act="refresh"' +
        (st.busy ? " disabled" : "") + ">刷新</button>" +
        '<button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    const refresh = st.dlg.querySelector('[data-ch-act="refresh"]');
    if (refresh) refresh.addEventListener("click", () => load(st));
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
  }

  async function loadThumbs(st) {
    if (!st || current !== st) return;
    const paths = [];
    for (const run of list((st.data || {}).runs)) {
      for (const item of list(run.outputs).slice(0, 6)) {
        if (item.path && item.exists && !st.thumbs[item.path] && !st.thumbTried.has(item.path)) {
          st.thumbTried.add(item.path);
          paths.push(item.path);
        }
      }
    }
    const token = ++st.thumbToken;
    for (let i = 0; i < paths.length; i += 20) {
      const chunk = paths.slice(i, i + 20);
      try {
        const raw = asJson(await api.call("lib_get_thumbs", JSON.stringify(chunk), 200));
        if (current !== st || token !== st.thumbToken) return;
        for (const key of Object.keys(raw || {})) if (raw[key]) st.thumbs[key] = raw[key];
      } catch (_) { /* 缩略图失败不影响运行列表 */ }
    }
    if (current === st && token === st.thumbToken) render();
  }

  async function load(st) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("comfy_history", 10));
      if (current !== st) return;
      st.data = raw;
      if (!raw.ok) st.error = "";
    } catch (e) {
      if (current !== st) return;
      st.data = null;
      st.error = "读取运行历史失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
    loadThumbs(st);
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog ch-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "ComfyUI 生成历史");
    const st = {
      mask, dlg, data: null, error: "", busy: false, message: "",
      thumbs: {}, thumbTried: new Set(), thumbToken: 0, aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("comfy_history", close,
        { group: "dialogs", kind: "info", title: "ComfyUI 生成历史", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    load(st);
  }

  window.CftComfyHistory = { open, close };
})();
