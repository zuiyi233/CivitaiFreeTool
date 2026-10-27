/* 下载失败诊断：只读归类历史错误，给出原因与建议；不自动重试、不改任务。 */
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
  const ORDER = ["sha_mismatch", "restricted", "disk", "rename_failed", "http_401",
    "http_403", "http_404", "http_429", "http_5xx", "http_other", "network", "unknown"];
  const LABELS = {
    sha_mismatch: "SHA256 不一致", restricted: "下载受限", disk: "磁盘空间不足",
    rename_failed: "改名失败", http_401: "需要登录或 Key 失效", http_403: "无权限或被拒绝",
    http_404: "资源不存在", http_429: "请求过多", http_5xx: "服务端错误",
    http_other: "其他 HTTP 错误", network: "网络中断或超时", unknown: "未识别",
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

  function fmtSize(value) {
    const n = num(value);
    if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + " GB";
    if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(1) + " MB";
    if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
    return n + " B";
  }

  function clock(seconds) {
    const n = num(seconds);
    if (!n) return "";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return ""; }
  }

  function retryText(value) {
    if (value === true) return "可以稍后重试";
    if (value === false) return "不建议直接重试";
    return "无法判断是否可以重试";
  }

  function retryClass(value) {
    return value === true ? " yes" : (value === false ? " no" : "");
  }

  function summaryHtml(st) {
    const data = st.data;
    if (!data) return "";
    if (!data.ok) {
      return '<div class="appst-error">' + escText(data.msg || "失败诊断读取失败") + "</div>" +
        '<div class="appst-dim">只读分析本机下载历史；不会自动重试，也不会修改下载任务。</div>';
    }
    const summary = data.summary || {};
    const totals = data.totals || {};
    const chips = ORDER.filter((key) => num(summary[key]) > 0).map((key) =>
      '<span class="df-chip">' + escText(LABELS[key] || key) + ' <b>' + num(summary[key]) + "</b></span>");
    const failures = list(data.failures);
    return '<div class="appst-summary">' +
        '<span class="appst-stat bad">失败 <b>' + num(totals.failures) + "</b></span>" +
        '<span class="appst-stat">已分析 <b>' + num(totals.analyzed) + "</b></span>" +
        '<span class="appst-stat">显示 <b>' + num(totals.returned) + "</b></span>" +
      "</div>" +
      (chips.length ? '<div class="df-chips">' + chips.join("") + "</div>" : "") +
      (failures.length ? failures.map(cardHtml).join("")
        : '<div class="appst-note">下载历史里没有失败记录。</div>') +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "") +
      '<div class="appst-dim" style="margin-top:8px">本面板不会自动重试，也不会修改下载任务；' +
        "需要重试时请回到下载列表按既有流程操作。</div>";
  }

  function cardHtml(item) {
    const meta = [];
    if (item.model_name) meta.push(item.model_name);
    if (item.version_name) meta.push(item.version_name);
    if (item.model_id) meta.push("#" + item.model_id + (item.version_id ? " / v" + item.version_id : ""));
    if (item.size) meta.push(fmtSize(item.size));
    if (item.finished_at) meta.push(clock(item.finished_at));
    return '<article class="df-card"><div class="df-head"><span class="df-name">' +
      escText(item.filename || "未命名文件") + '</span><span class="appst-badge bad">' +
      escText(item.label || LABELS[item.category] || item.category || "失败") + "</span></div>" +
      (meta.length ? '<div class="appst-dim">' + escText(meta.join(" · ")) + "</div>" : "") +
      (item.error ? '<div class="df-error">' + escText(item.error) + "</div>" : "") +
      '<div class="df-line"><b>原因：</b>' + escText(item.cause || "未识别") + "</div>" +
      '<div class="df-line"><b>建议：</b>' + escText(item.suggestion || "请核对原始错误后再决定") + "</div>" +
      '<div class="df-retry' + retryClass(item.retryable) + '">' + escText(retryText(item.retryable)) +
      "</div></article>";
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>下载失败诊断</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">把下载历史里的失败任务按原因归类，并给出处理建议。' +
        "只读分析：不联网、不自动重试、不修改下载任务。</p>" +
      '<div class="appst-body">' + (st.error
        ? '<div class="appst-error">' + escText(st.error) + "</div>"
        : (st.data ? summaryHtml(st) : '<div class="appst-note">正在读取下载历史…</div>')) +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn" type="button" data-df-act="refresh"' +
        (st.busy ? " disabled" : "") + ">刷新</button>" +
        '<button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    const refresh = st.dlg.querySelector('[data-df-act="refresh"]');
    if (refresh) refresh.addEventListener("click", () => load(st));
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
  }

  async function load(st) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("dl_failure_report", 100));
      if (current !== st) return;
      st.data = raw;
    } catch (e) {
      if (current !== st) return;
      st.data = null;
      st.error = "读取下载失败诊断失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog df-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "下载失败诊断");
    const st = { mask, dlg, data: null, error: "", busy: false, message: "", aiOff: null };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("download_failure", close,
        { group: "dialogs", kind: "info", title: "下载失败诊断", el: mask })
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

  window.CftDlFailure = { open, close };
})();
