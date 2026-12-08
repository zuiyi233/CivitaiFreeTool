/* 媒体健康：缺失行、根目录重链与孤儿海报回收；只读报告，清理只走回收站。 */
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
  const tr = (key, fallback) => {
    const value = window.CFTI18n && typeof window.CFTI18n.t === "function"
      ? window.CFTI18n.t(key) : "";
    return value && value !== key ? value : (fallback || key);
  };
  const fmtBytes = (n) => {
    const value = Number(n || 0);
    if (!value) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = value;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : Math.round(v)) + " " + units[i];
  };
  let current = null;

  function trapFocus(dlg, event) {
    if (event.key !== "Tab") return;
    const nodes = Array.from(dlg.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'))
      .filter((node) => node.offsetParent !== null);
    if (!nodes.length) return;
    const first = nodes[0], last = nodes[nodes.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first.focus();
    }
  }

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function summaryHtml(st) {
    if (st.error) return '<div class="appst-error">' + escText(st.error) + "</div>";
    if (!st.report) return '<div class="appst-note">' + escText(tr("mediaHealth.loading", "正在读取媒体健康…")) + "</div>";
    const r = st.report;
    const stats = r.stats || {};
    const cache = r.cache || {};
    const totals = cache.totals || {};
    const missing = r.missing || {};
    const roots = Array.isArray(r.roots) ? r.roots : [];
    const rootRows = roots.map((root) => '<div class="appst-row"><span class="appst-name">' +
      escText(root.path) + "<small>" + escText(root.id) + "</small></span></div>").join("");
    return '<div class="appst-summary">' +
        '<span class="appst-stat">' + escText(tr("mediaHealth.total", "媒体")) + " <b>" +
          Number(stats.total || 0) + "</b></span>" +
        '<span class="appst-stat bad">' + escText(tr("mediaHealth.missing", "缺失")) + " <b>" +
          Number(stats.missing || 0) + "</b></span>" +
        '<span class="appst-stat warn">' + escText(tr("mediaHealth.reclaim", "可回收")) + " <b>" +
          fmtBytes(r.reclaim_bytes || 0) + "</b></span>" +
        '<span class="appst-stat">' + escText(tr("mediaHealth.duplicates", "重复组")) + " <b>" +
          Number((r.duplicates || {}).groups || 0) + "</b></span>" +
      "</div>" +
      '<p class="appst-note">' + escText(tr("mediaHealth.missingHint",
        "缺失只统计索引行；重链会把旧行的收藏与标签复制到当前根里一一对应的新行，不删除旧行。")) + "</p>" +
      '<div class="appst-dim">' + escText(tr("mediaHealth.missingDetail",
        "可重链 {a} · 歧义 {b} · 无匹配 {c}").replace("{a}", String((missing.stats || {}).relinkable || 0))
        .replace("{b}", String((missing.stats || {}).ambiguous || 0))
        .replace("{c}", String((missing.stats || {}).none || 0))) + "</div>" +
      '<div class="appst-dim">' + escText(tr("mediaHealth.cacheHint",
        "孤儿海报与无主缓存只属于应用创建的缓存；媒体原文件不会被删除。")) +
        " · " + escText(tr("mediaHealth.cacheCount", "孤儿海报 {n} 个").replace("{n}",
          String(totals.posters == null ? 0 : totals.posters))) + "</div>" +
      '<div class="appst-list">' + (rootRows || '<div class="appst-dim">' +
        escText(tr("mediaHealth.empty", "还没有配置资源库根目录")) + "</div>") + "</div>" +
      (Array.isArray(r.warnings) && r.warnings.length
        ? '<div class="appst-warn">' + r.warnings.slice(0, 8).map(escText).join("<br/>") + "</div>" : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>' + escText(tr("mediaHealth.title", "媒体健康")) + "</span>" +
        '<button class="icon-btn appst-close" type="button" aria-label="' +
        escText(tr("mediaHealth.close", "关闭")) + '"><svg class="ic" viewBox="0 0 24 24">' +
        '<use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">' + escText(tr("mediaHealth.lead",
        "检查缺失、断链候选与孤儿缓存；清理只把应用缓存移入回收站，不改媒体内容。")) + "</p>" +
      '<div class="appst-body">' + summaryHtml(st) + "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn" type="button" data-mh-act="refresh"' +
        (st.busy ? " disabled" : "") + ">" + escText(tr("mediaHealth.refresh", "刷新")) + "</button>" +
        '<button class="btn" type="button" data-mh-act="relink"' + (st.busy || !st.report ? " disabled" : "") +
        ">" + escText(tr("mediaHealth.relink", "重链根目录")) + "</button>" +
        '<button class="btn ' + (st.confirmCleanup ? "btn-danger" : "") + '" type="button" data-mh-act="cleanup"' +
        (st.busy || !st.report ? " disabled" : "") + ">" +
        escText(st.confirmCleanup ? tr("mediaHealth.confirm", "再次点击确认回收")
          : tr("mediaHealth.cleanup", "回收孤儿海报")) + "</button>" +
        '<button class="btn appst-close" type="button">' + escText(tr("mediaHealth.close", "关闭")) + "</button></div>";
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    st.dlg.querySelectorAll("[data-mh-act]").forEach((btn) => {
      btn.addEventListener("click", () => onAction(btn.dataset.mhAct));
    });
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
  }

  async function load(st) {
    st.busy = true;
    st.error = "";
    render();
    try {
      const raw = asJson(await api.call("media_health_report"));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) st.error = raw.msg || tr("mediaHealth.failed", "媒体健康检查失败");
      else st.report = raw;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.error = tr("mediaHealth.failed", "媒体健康检查失败") + "：" + String((e && e.message) || e);
    }
    render();
  }

  async function onAction(action) {
    const st = current;
    if (!st) return;
    if (action === "refresh") {
      st.confirmCleanup = false;
      st.message = "";
      await load(st);
      return;
    }
    if (action === "relink") {
      const ids = (st.report && Array.isArray(st.report.roots) ? st.report.roots : [])
        .map((root) => root.id).filter(Boolean);
      if (!ids.length) { st.message = tr("mediaHealth.noRoot", "没有可用的资源库根目录"); render(); return; }
      st.busy = true;
      render();
      try {
        const raw = asJson(await api.call("media_health_relink", ids));
        if (current !== st) return;
        st.busy = false;
        st.message = raw.ok
          ? tr("mediaHealth.relinkDone", "已重链 {n} 条").replace("{n}", String(raw.moved || 0))
          : (raw.msg || tr("mediaHealth.failed", "媒体健康检查失败"));
        await load(st);
      } catch (e) {
        if (current !== st) return;
        st.busy = false;
        st.message = tr("mediaHealth.failed", "媒体健康检查失败") + "：" + String((e && e.message) || e);
        render();
      }
      return;
    }
    if (action === "cleanup") {
      if (!st.confirmCleanup) {
        st.busy = true;
        render();
        try {
          const raw = asJson(await api.call("media_health_cleanup", [], false));
          if (current !== st) return;
          st.busy = false;
          const count = raw.need_confirm ? (Array.isArray(raw.paths) ? raw.paths.length : 0) : 0;
          if (!raw.ok && !raw.need_confirm) {
            st.message = raw.msg || tr("mediaHealth.failed", "媒体健康检查失败");
          } else {
            st.confirmCleanup = count > 0;
            st.message = count
              ? tr("mediaHealth.preview", "将回收 {n} 个孤儿海报，再点一次确认").replace("{n}", String(count))
              : tr("mediaHealth.nothing", "没有可回收的孤儿海报");
          }
        } catch (e) {
          if (current !== st) return;
          st.busy = false;
          st.message = String((e && e.message) || e);
        }
        render();
        return;
      }
      st.busy = true;
      render();
      try {
        const raw = asJson(await api.call("media_health_cleanup", [], true));
        if (current !== st) return;
        st.busy = false;
        st.confirmCleanup = false;
        const moved = Array.isArray(raw.removed) ? raw.removed.length : Number(raw.moved || 0);
        st.message = raw.ok
          ? tr("mediaHealth.cleanupDone", "已回收 {n} 个孤儿海报").replace("{n}", String(moved))
          : (raw.msg || tr("mediaHealth.failed", "媒体健康检查失败"));
        await load(st);
      } catch (e) {
        if (current !== st) return;
        st.busy = false;
        st.confirmCleanup = false;
        st.message = tr("mediaHealth.failed", "媒体健康检查失败") + "：" + String((e && e.message) || e);
        render();
      }
    }
  }

  function open() {
    if (current) return;
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog mh-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", tr("mediaHealth.title", "媒体健康"));
    const st = { mask, dlg, report: null, error: "", busy: false, message: "",
      confirmCleanup: false, aiOff: null };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("media_health", close,
        { group: "dialogs", kind: "info", title: "媒体健康", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      else trapFocus(dlg, e);
    });
    render();
    load(st);
  }

  window.CftMediaHealth = { open, close };
})();
