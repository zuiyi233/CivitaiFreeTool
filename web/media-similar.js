/* 以图找相似：按 dHash 感知哈希找缩放/重编码/轻微调整后的图片；只读，不删除。 */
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

  function dims(item) {
    return item.width && item.height ? item.width + " × " + item.height : "";
  }

  function thumbUrl(st, path) {
    return path && st.thumbs[path] ? st.thumbs[path] : "";
  }

  function targetHtml(st) {
    const target = (st.data || {}).target;
    if (!target) return "";
    const thumb = thumbUrl(st, target.path);
    return '<div class="msim-target">' +
      (thumb ? '<img class="msim-target-thumb" src="' + escText(thumb) + '" alt=""/>'
        : '<span class="msim-target-thumb msim-thumb-empty">无缩略图</span>') +
      '<div class="msim-target-meta"><strong>' + escText(target.name || "目标图片") + "</strong>" +
        '<span class="appst-dim">' + escText([dims(target), fmtSize(target.size),
          target.relpath || ""].filter(Boolean).join(" · ")) + "</span>" +
        '<span class="appst-dim">指纹 ' + escText(target.dhash || "未知") + "</span></div></div>";
  }

  function cardHtml(st, item) {
    const thumb = thumbUrl(st, item.path);
    const level = item.level === "very_close" ? "很接近" : "接近";
    return '<button class="msim-card" type="button" data-sim-id="' + num(item.id) + '" title="打开详情">' +
      (thumb ? '<img class="msim-thumb" src="' + escText(thumb) + '" alt=""/>'
        : '<span class="msim-thumb msim-thumb-empty">无缩略图</span>') +
      '<span class="msim-card-body"><span class="msim-card-name" title="' +
        escText(item.name || "") + '">' + escText(item.name || "未命名") + "</span>" +
        '<span class="msim-badge' + (item.level === "close" ? " close" : "") + '">距离 ' +
        num(item.distance) + " · " + level + "</span>" +
        '<span class="appst-dim">' + escText([dims(item), fmtSize(item.size)].filter(Boolean).join(" · ")) +
        "</span></span></button>";
  }

  function summaryHtml(st) {
    const data = st.data;
    if (!data) return "";
    if (!data.ok) {
      return '<div class="appst-error">' + escText(data.msg || "相似图片检测失败") + "</div>" +
        '<div class="appst-dim">只读比较本机图片指纹；不会修改、移动或删除任何文件。</div>';
    }
    const totals = data.totals || {};
    const matches = list(data.matches);
    return '<div class="appst-summary">' +
        '<span class="appst-stat">图片 <b>' + num(totals.images) + "</b></span>" +
        '<span class="appst-stat ok">已指纹 <b>' + num(totals.hashed) + "</b></span>" +
        '<span class="appst-stat">本次补算 <b>' + num(totals.computed) + "</b></span>" +
        '<span class="appst-stat">匹配 <b>' + num(totals.matches) + "</b></span>" +
      "</div>" +
      targetHtml(st) +
      (matches.length ? '<div class="msim-grid">' + matches.map((item) => cardHtml(st, item)).join("") + "</div>"
        : '<div class="appst-note">没有找到距离 ≤16 的相似图片。感知哈希主要识别缩放、重编码与轻微调整；' +
          "完全不同构图的图片不会出现在这里。</div>") +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "") +
      '<div class="appst-dim msim-toolbar-note">按 dHash 8×8 感知哈希比较，找的是缩放/重编码/轻微调整，' +
        "不是语义相似。点击匹配项打开既有详情；本面板不提供删除。</div>";
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>找相似图片</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">从当前图片出发，在已入库图片里按 dHash 指纹找最接近的结果。' +
        "只读比较；不会修改、移动或删除任何文件。</p>" +
      '<div class="appst-body">' + (st.error
        ? '<div class="appst-error">' + escText(st.error) + "</div>"
        : (st.data ? summaryHtml(st) : '<div class="appst-note">正在计算图片指纹…</div>')) +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn" type="button" data-sim-act="refresh"' +
        (st.busy ? " disabled" : "") + ">重新检测</button>" +
        '<button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    const refresh = st.dlg.querySelector('[data-sim-act="refresh"]');
    if (refresh) refresh.addEventListener("click", () => load(st, true));
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
    st.dlg.querySelectorAll("[data-sim-id]").forEach((el) => el.addEventListener("click", () => {
      const id = Number(el.dataset.simId || 0);
      if (!id) return;
      close();
      if (typeof window.libShowDetail === "function") window.libShowDetail(id);
    }));
  }

  async function loadThumbs(st) {
    if (!st || current !== st || !st.data) return;
    const paths = [];
    const target = st.data.target;
    if (target && target.path && !st.thumbs[target.path] && !st.thumbTried.has(target.path)) {
      st.thumbTried.add(target.path);
      paths.push(target.path);
    }
    for (const item of list(st.data.matches)) {
      if (item.path && !st.thumbs[item.path] && !st.thumbTried.has(item.path)) {
        st.thumbTried.add(item.path);
        paths.push(item.path);
      }
    }
    const token = ++st.thumbToken;
    for (let i = 0; i < paths.length; i += 20) {
      const chunk = paths.slice(i, i + 20);
      try {
        const raw = asJson(await api.call("lib_get_thumbs", JSON.stringify(chunk), 240));
        if (current !== st || token !== st.thumbToken) return;
        for (const key of Object.keys(raw || {})) if (raw[key]) st.thumbs[key] = raw[key];
      } catch (_) { /* 缩略图失败不影响匹配列表 */ }
    }
    if (current === st && token === st.thumbToken) render();
  }

  async function load(st, refresh) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("lib_similar", st.itemId, 20, !!refresh));
      if (current !== st) return;
      st.data = raw;
    } catch (e) {
      if (current !== st) return;
      st.data = null;
      st.error = "相似图片检测失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
    loadThumbs(st);
  }

  function open(itemId) {
    const id = Number(itemId || 0);
    if (!id) return;
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog msim-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "找相似图片");
    const st = {
      mask, dlg, itemId: id, data: null, error: "", busy: false, message: "",
      thumbs: {}, thumbTried: new Set(), thumbToken: 0, aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("media_similar", close,
        { group: "dialogs", kind: "info", title: "找相似图片", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    load(st, false);
  }

  window.CftSimilar = { open, close };
})();
