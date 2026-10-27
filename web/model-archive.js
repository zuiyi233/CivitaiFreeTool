/* 模型归档计划：只移动、不删除；默认不勾选，确认后才执行。 */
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
  const fmtBytes = (n) => {
    const value = Number(n || 0);
    if (!value) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = value;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : Math.round(v)) + " " + units[i];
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

  function head(st) {
    return '<div class="insp-head"><div><h3>模型归档</h3>' +
      '<div class="insp-sub">把未使用的模型权重与已知侧车移到独立归档根；可随时恢复，不删除文件。</div>' +
      '</div><button class="icon-btn arc-close" type="button" aria-label="关闭">' +
      '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>';
  }

  function itemHtml(st, item) {
    const picked = st.sel.has(item.path);
    const sha = item.sha_state === "known"
      ? '<span class="insp-badge ok">SHA256 已知</span>'
      : '<span class="insp-badge warn">SHA256 unknown</span>';
    const sides = list(item.sidecars).length
      ? '<div class="insp-dim">侧车 ' + list(item.sidecars).length + ' 项：' +
        escText(list(item.sidecars).map((s) => s.suffix).join(" ")) + '</div>' : "";
    return '<label class="insp-row arc-row">' +
      '<input type="checkbox" data-arc-pick="' + escText(item.path) + '"' +
      (picked ? " checked" : "") + (st.busy ? " disabled" : "") + '/>' +
      '<div class="arc-main"><div class="arc-title"><strong>' + escText(item.name) + '</strong>' + sha +
        (item.type ? '<span class="insp-badge">' + escText(item.type) + '</span>' : "") + '</div>' +
        '<div class="insp-path" title="' + escText(item.path) + '">' + escText(item.path) + '</div>' +
        '<div class="insp-dim">→ ' + escText(item.target) + '</div>' + sides + '</div>' +
      '<div class="arc-size">' + escText(fmtBytes(item.bundle_bytes || item.size)) + '</div></label>';
  }

  function planHtml(st) {
    if (st.error) {
      return head(st) + '<div class="insp-body"><div class="insp-error">' + escText(st.error) + '</div></div>' +
        '<div class="rd-actions"><button class="btn arc-close" type="button">关闭</button></div>';
    }
    if (st.busy && !st.data) {
      return head(st) + '<div class="insp-body"><div class="insp-note">正在生成归档计划…</div></div>';
    }
    const data = st.data || {};
    const archive = data.archive || {};
    const items = list(data.items);
    const rejected = list(data.rejected);
    const totals = data.totals || {};
    const chosen = items.filter((item) => st.sel.has(item.path));
    const chosenBytes = chosen.reduce((sum, item) => sum + Number(item.bundle_bytes || item.size || 0), 0);
    const dirBlock = archive.valid
      ? '<div class="insp-note">归档目录：' + escText(archive.dir) + '</div>'
      : '<div class="insp-error">' + escText(archive.reason || "归档目录不可用") +
        '；请先在「数据与备份 → 模型归档」设置目录。</div>';
    const rows = items.map((item) => itemHtml(st, item)).join("");
    const rejectedRows = rejected.length
      ? '<div class="insp-sec"><div class="insp-sec-h"><strong>未列入</strong>' +
        '<span class="insp-badge warn">' + rejected.length + '</span></div>' +
        '<ul class="insp-list">' + rejected.slice(0, 100).map((item) =>
          '<li><span class="insp-path">' + escText(item.path || "—") + '</span>：' +
          escText(item.reason) + '</li>').join("") + '</ul>' +
        (rejected.length > 100 ? '<div class="insp-note">只显示前 100 条。</div>' : "") + '</div>' : "";
    const notes = list(data.notes).map((n) => '<li>' + escText(n) + '</li>').join("");
    const warnings = list(data.warnings).map((n) => '<li>' + escText(n) + '</li>').join("");
    return head(st) + '<div class="insp-body">' +
      dirBlock +
      '<div class="insp-sec"><div class="insp-sec-h">' +
        '<span class="insp-badge">候选 ' + Number(totals.count || items.length) + '</span>' +
        '<span class="insp-badge">体积 ' + escText(fmtBytes(totals.bundle_bytes || totals.bytes)) + '</span>' +
        '<span class="insp-badge">侧车 ' + Number(totals.sidecars || 0) + '</span>' +
        (data.explicit === false && data.reliable === false
          ? '<span class="insp-badge warn">未引用结论不完整</span>' : "") +
      '</div>' +
      (notes ? '<ul class="insp-list insp-warn">' + notes + '</ul>' : "") +
      (data.explicit === false && data.reliable
        ? '<div class="insp-note">默认列出使用画像中的未引用模型；请逐项核对后再勾选。</div>' : "") +
      (rows || '<div class="insp-note">没有可归档的模型。</div>') + '</div>' +
      rejectedRows +
      (warnings ? '<div class="insp-sec"><div class="insp-sec-h"><strong>提示</strong></div>' +
        '<ul class="insp-list">' + warnings + '</ul></div>' : "") +
      '<div class="insp-dim">已选 ' + chosen.length + ' 个 · 预计移动 ' + escText(fmtBytes(chosenBytes)) +
        '；移动后可在「数据与备份 → 模型归档」恢复。</div>' +
      (st.message ? '<div class="insp-note">' + escText(st.message) + '</div>' : "") +
      '</div>' +
      '<div class="rd-actions">' +
      '<button class="btn" type="button" data-act="reload"' + (st.busy ? " disabled" : "") + '>重新生成计划</button>' +
      '<button class="btn btn-danger" type="button" data-act="apply"' +
        ((st.busy || !chosen.length) ? " disabled" : "") + '>归档所选（' + chosen.length + '）</button>' +
      '<button class="btn arc-close" type="button">关闭</button></div>';
  }

  function render() {
    const st = current;
    if (!st) return;
    const body = st.dlg.querySelector(".insp-body");
    const top = body ? body.scrollTop : 0;
    st.dlg.innerHTML = planHtml(st);
    const next = st.dlg.querySelector(".insp-body");
    if (next) next.scrollTop = top;
  }

  async function loadPlan(st) {
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("model_archive_plan", st.paths));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) throw new Error(raw.msg || "归档计划生成失败");
      st.data = raw;
      st.sel = new Set();
      render();
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.error = String((e && e.message) || e);
      render();
    }
  }

  async function applyPlan(st) {
    const items = list((st.data || {}).items).filter((item) => st.sel.has(item.path));
    if (!items.length) { st.message = "请先勾选要归档的模型"; render(); return; }
    const bytes = items.reduce((sum, item) => sum + Number(item.bundle_bytes || item.size || 0), 0);
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("将把 " + items.length + " 个模型（" + fmtBytes(bytes) +
          "）及已知侧车移到归档目录，可随时恢复；不会删除文件。确认？")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在移动模型…";
    render();
    try {
      const raw = asJson(await api.call("model_archive_apply",
        items.map((item) => item.path), true));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "归档失败";
        render();
        return;
      }
      st.message = raw.msg || "已归档";
      st.data = { ok: true, archive: (raw.state || {}).archive || (st.data || {}).archive,
                  items: [], rejected: [], totals: { count: 0 }, warnings: [] };
      st.sel = new Set();
      render();
      try { window.dispatchEvent(new CustomEvent("cft-archive-changed")); } catch (_) { }
      if (typeof window.mmScan === "function") { try { window.mmScan(); } catch (_) { } }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = String((e && e.message) || e);
      render();
    }
  }

  function shell(paths) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog arc-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "模型归档");
    const st = {
      mask, dlg, paths: Array.isArray(paths) ? paths.filter(Boolean) : [],
      data: null, sel: new Set(), busy: true, error: "", message: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("model_archive", close,
        { group: "dialogs", kind: "info", title: "模型归档", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", (e) => {
      if (e.target.closest(".arc-close")) { close(); return; }
      const act = e.target.closest("[data-act]");
      if (act) {
        if (act.dataset.act === "reload") loadPlan(st);
        if (act.dataset.act === "apply") applyPlan(st);
      }
    });
    dlg.addEventListener("change", (e) => {
      const box = e.target.closest("[data-arc-pick]");
      if (!box) return;
      const path = box.dataset.arcPick || "";
      if (box.checked) st.sel.add(path); else st.sel.delete(path);
      render();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    return st;
  }

  function openPlan(paths) {
    const st = shell(paths);
    loadPlan(st);
  }

  window.CftModelArchive = { openPlan, close };
})();
