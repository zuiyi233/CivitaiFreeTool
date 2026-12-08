/* 最近操作：改名/移动/归档/删除的全局历史；可逆操作可一键撤销。 */
(() => {
  "use strict";
  const t = (key, params) => (window.CFTI18n ? window.CFTI18n.t(key, params || {}) : key);
  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const asJson = (raw) => {
    if (typeof raw === "string") { try { return JSON.parse(raw || "{}"); } catch (_) { return {}; } }
    return raw || {};
  };
  let dlg = null, mask = null, body = null, noteEl = null, opener = null;
  const fmtTime = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  const actionLabel = (action) => t("history.action." + action);
  function note(text, error) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = error ? "var(--danger,#d9534f)" : "var(--text-dim)";
  }
  async function call(method, ...args) {
    try { return asJson(await api.call(method, ...args)); }
    catch (e) { return { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
  }
  function close() {
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }
  function row(entry) {
    const undone = !!entry.undone;
    const undoable = !!entry.undoable && !undone;
    return '<div class="jc-row" data-history="' + esc(entry.id) + '">' +
      '<div class="jc-head"><b>' + esc(actionLabel(entry.action)) + "</b>" +
      '<span class="jc-badge ' + (undone ? "jc-done" : "jc-running") + '">' +
      esc(undone ? t("history.undone") : (entry.undoable ? "" : t("history.notUndoable"))) +
      "</span></div>" +
      '<div class="jc-meta">' + esc(entry.summary || "") + " · " + esc(fmtTime(entry.time)) +
      ((entry.items || []).length ? " · " + esc(t("history.files", { count: (entry.items || []).length })) : "") +
      (entry.error ? ' · <span style="color:var(--danger,#d9534f)">' + esc(entry.error) + "</span>" : "") +
      "</div>" +
      (undoable ? '<div class="jc-actions"><button class="btn" data-history-undo="' +
        esc(entry.id) + '">' + esc(t("history.undo")) + "</button></div>" : "") +
      "</div>";
  }
  async function render() {
    if (!dlg) return;
    const out = await call("operations_list", 100);
    if (!dlg) return;
    if (!out.ok) { body.innerHTML = '<div class="jc-error">' + esc(out.msg || t("history.loadFailed")) + "</div>"; return; }
    const rows = out.entries || [];
    body.innerHTML = (rows.length ? rows.map(row).join("")
      : '<div class="jc-empty">' + esc(t("history.empty")) + "</div>") +
      '<div class="jc-footer"><span class="jc-dim">' + esc(t("history.count", { count: rows.length })) +
      '</span><button class="btn" type="button" data-history-trash>' + esc(t("history.appTrash")) +
      '</button><button class="btn" type="button" data-history-clear>' + esc(t("history.clear")) +
      "</button></div>";
    body.querySelectorAll("[data-history-undo]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("operation_undo", btn.dataset.historyUndo);
        note(res.msg || (res.ok ? t("history.undoDone") : t("history.undoFailed")), !res.ok);
        if (res.ok) say(res.msg || t("history.undoDone"));
        render();
      };
    });
    const trash = body.querySelector("[data-history-trash]");
    if (trash) trash.onclick = () => renderTrash();
    const clear = body.querySelector("[data-history-clear]");
    if (clear) clear.onclick = async () => {
      if (clear.dataset.armed !== "1") {
        clear.dataset.armed = "1";
        clear.textContent = t("history.clearConfirm");
        return;
      }
      const res = await call("operations_clear");
      note(res.msg || t("history.cleared"), !res.ok);
      render();
    };
  }
  async function renderTrash() {
    const out = await call("trash_entries", 200);
    if (!out.ok) { body.innerHTML = '<div class="jc-error">' + esc(out.msg || t("history.loadFailed")) + "</div>"; return; }
    const rows = out.entries || [];
    body.innerHTML = '<div class="jc-dim" style="margin-bottom:6px">' + esc(t("history.trashHint")) + "</div>" +
      (rows.length ? rows.map((entry) => '<div class="jc-row"><div class="jc-head"><b>' +
        esc(entry.path) + '</b><span class="jc-badge">' + esc(entry.batch || "—") + "</span></div>" +
        '<div class="jc-meta">' + esc(fmtTime(entry.deleted_at)) + " · " + esc(entry.status || "") + "</div>" +
        (entry.status === "trashed" && entry.restorable
          ? '<div class="jc-actions"><button class="btn" data-trash-restore="' + esc(entry.path) + '">' +
            esc(t("history.restore")) + "</button></div>" : "") + "</div>").join("")
        : '<div class="jc-empty">' + esc(t("history.trashEmpty")) + "</div>") +
      '<div class="jc-footer"><button class="btn" type="button" data-history-back>' +
      esc(t("common.close")) + "</button>" +
      (out.available ? "" : '<span class="jc-dim">' +
        esc(t("history.notRestorable")) + "</span>") +
      '<button class="btn" type="button" data-trash-prune>' +
      esc(t("history.prune")) + "</button></div>";
    body.querySelector("[data-history-back]").onclick = () => render();
    body.querySelectorAll("[data-trash-restore]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("trash_restore_paths", [btn.dataset.trashRestore]);
        note(res.msg || (res.ok ? t("history.restore") : t("history.loadFailed")), !res.ok);
        renderTrash();
      };
    });
    const prune = body.querySelector("[data-trash-prune]");
    if (prune) prune.onclick = async () => {
      if (prune.dataset.armed !== "1") { prune.dataset.armed = "1"; note(t("history.prune")); return; }
      const res = await call("trash_prune", 90);
      note(res.msg || t("history.pruned", { count: res.removed || 0 }), !res.ok);
      renderTrash();
    };
  }
  function open(from) {
    if (dlg) return;
    opener = from || document.activeElement;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog jobs-center history-center";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", t("history.title"));
    dlg.style.width = "700px";
    dlg.style.maxWidth = "calc(100vw - 24px)";
    dlg.innerHTML = '<div class="rd-title">' + esc(t("history.title")) + "</div>" +
      '<div class="jc-body" style="max-height:60vh;overflow:auto;padding:2px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px">' +
      '<span class="jc-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn btn-primary" type="button" data-history-close>' + esc(t("common.close")) + "</button></div>";
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    body = dlg.querySelector(".jc-body");
    noteEl = dlg.querySelector(".jc-note");
    mask.addEventListener("click", close);
    dlg.querySelector("[data-history-close]").onclick = close;
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    });
    body.innerHTML = '<div class="jc-dim">' + esc(t("common.loading")) + "</div>";
    render();
  }
  window.CFTOperationHistory = { open, close };
  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("historyBtn");
    if (btn) btn.addEventListener("click", () => open(btn));
  });
})();
