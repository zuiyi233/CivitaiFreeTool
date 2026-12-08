/* 模型档案：版本谱系 / 使用画像 / 风险 / 缺件提示；只读，不改文件。 */
(() => {
  "use strict";
  const t = (key, params) => (window.CFTI18n ? window.CFTI18n.t(key, params || {}) : key);
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const escText = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const fmtSize = (n) => (typeof window.fmtSize === "function" ? window.fmtSize(Number(n || 0))
    : (Number(n || 0) ? (Number(n) / 1048576).toFixed(1) + " MB" : "0 B"));
  const fmtTime = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  let dlg = null, mask = null, body = null, noteEl = null, currentPath = "", opener = null;

  function close() {
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null; currentPath = "";
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }
  function note(text, isError) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = isError ? "var(--danger, #d9534f)" : "var(--text-dim)";
  }

  function open(path, from) {
    currentPath = String(path || "");
    if (dlg) { dlg.scrollIntoView(); return; }
    opener = from || document.activeElement;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog model-dossier";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.style.width = "760px";
    dlg.style.maxWidth = "calc(100vw - 32px)";
    dlg.innerHTML =
      '<div class="rd-title">' + escText(t("dossier.title")) + "</div>" +
      '<div class="md-body" style="max-height:60vh;overflow:auto;padding:2px 2px 8px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px;flex-wrap:wrap">' +
      '<span class="md-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn" type="button" data-md="folder">' + escText(t("common.openFolder")) + "</button>" +
      '<button class="btn" type="button" data-md="copy">' + escText(t("common.copyPath")) + "</button>" +
      '<button class="btn" type="button" data-md="export-json">' + escText(t("dossier.exportJson")) + "</button>" +
      '<button class="btn" type="button" data-md="export-md">' + escText(t("dossier.exportMarkdown")) + "</button>" +
      '<button class="btn btn-primary" type="button" data-md="close">' + escText(t("common.close")) + "</button></div>";
    if (!document.getElementById("mdStyle")) {
      const css = document.createElement("style");
      css.id = "mdStyle";
      css.textContent = ".md-row{display:flex;gap:10px;padding:6px 0;border-bottom:1px solid var(--border)}" +
        ".md-row .grow{flex:1;min-width:0;word-break:break-all}" +
        ".md-dim{color:var(--text-dim)}.md-low{color:var(--danger,#d9534f);font-weight:600}" +
        ".md-risk{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--border);font-size:calc(11px * var(--type-scale,1))}" +
        ".md-risk.high,.md-risk.bad{color:var(--danger,#d9534f);border-color:currentColor}" +
        ".md-section{margin-top:12px;font-weight:600}" +
        ".md-code{font-family:ui-monospace,Consolas,monospace;font-size:calc(12px * var(--type-scale,1))}" +
        "@media (max-width:520px){.model-dossier .md-row{flex-wrap:wrap}}";
      document.head.appendChild(css);
    }
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    body = dlg.querySelector(".md-body");
    noteEl = dlg.querySelector(".md-note");
    mask.addEventListener("click", close);
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    });
    dlg.querySelector('[data-md="close"]').onclick = close;
    dlg.querySelector('[data-md="folder"]').onclick = () => {
      if (currentPath && typeof api !== "undefined") api.call("open_in_folder", currentPath);
    };
    dlg.querySelector('[data-md="copy"]').onclick = async () => {
      if (!currentPath) return;
      try { await window.__copyText(currentPath); say(t("dossier.copiedPath")); }
      catch (_) { note(t("common.copyFailed"), true); }
    };
    load();
  }

  function riskLabel(risk) {
    const key = { good: "dossier.riskGood", warn: "dossier.riskWarn", bad: "dossier.riskBad",
      high: "dossier.riskHigh" }[risk] || "dossier.riskUnknown";
    return t(key);
  }

  async function load() {
    body.innerHTML = '<div class="md-dim" style="padding:10px">' + escText(t("dossier.loading")) + "</div>";
    let data = {};
    try { data = asJson(await api.call("model_dossier", currentPath)); }
    catch (e) { data = { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
    if (!dlg) return;
    if (!data.ok) {
      body.innerHTML = '<div class="md-low">' + escText(data.msg || t("dossier.loadFailed")) + "</div>";
      return;
    }
    const model = data.model || {};
    const usage = data.usage || {};
    const risk = String(data.risk || "");
    const ids = [model.model_id ? "model " + model.model_id : "",
      model.version_id ? "version " + model.version_id : ""].filter(Boolean).join(" / ");
    body.innerHTML =
      '<div class="md-row"><div class="grow"><b>' +
      escText(model.name || t("common.untitled")) + "</b>" +
      '<div class="md-dim">' + escText([model.type, model.base, fmtSize(model.size)].filter(Boolean).join(" · ")) + "</div>" +
      '<div class="md-dim md-code">' + escText(model.path || "") + "</div></div>" +
      '<span class="md-risk ' + escText(risk) + '">' + escText(riskLabel(risk)) + "</span></div>" +
      '<div style="margin-top:8px">' + (ids ? '<span class="md-dim">' + escText(ids) + "</span> " : "") +
      (model.version_name ? '<span class="md-dim">· ' + escText(model.version_name) + "</span>" : "") +
      (model.author ? '<span class="md-dim">· ' + escText(model.author) + "</span>" : "") +
      (model.url ? ' <button class="btn" type="button" data-md="site">' +
        escText(t("dossier.site")) + "</button>" : "") + "</div>" +
      ((model.trained_words || []).length ? '<div class="md-dim" style="margin-top:6px">' +
        escText(t("dossier.triggers")) + "：" + model.trained_words.map(escText).join("、") + "</div>" : "") +
      ((model.tags || []).length ? '<div class="md-dim">' + escText(t("common.tags")) + "：" +
        model.tags.slice(0, 24).map(escText).join("、") + "</div>" : "") +
      '<div class="md-section">' + escText(t("dossier.hashTitle")) + "</div>" +
      (() => {
        const hash = data.hash || {};
        const totals = data.totals || {};
        const dup = hash.duplicate_paths || [];
        return (hash.sha256
          ? '<div class="md-code" title="' + escText(hash.sha256) + '">sha256 · ' +
            escText(String(hash.sha256).slice(0, 20)) + "…</div>" +
            '<div class="md-dim">' + escText(t("dossier.hashVerifiedAt", {
              time: fmtTime(hash.verified_at) })) + "</div>"
          : '<div class="md-low">' + escText(t("dossier.hashUnverified")) + "</div>") +
          (hash.original_sha256 ? '<div class="md-dim md-code">original_sha256 · ' +
            escText(String(hash.original_sha256).slice(0, 20)) + "…</div>" : "") +
          '<div class="md-dim">' + escText(t("dossier.totals", {
            size: fmtSize(totals.lineage_bytes), versions: totals.versions || 0 })) + "</div>" +
          (dup.length ? '<div class="md-dim">' + escText(t("dossier.duplicateGroup", {
            count: dup.length, bytes: fmtSize(hash.duplicate_bytes) })) + "</div>" +
            dup.map((item) => '<div class="md-dim md-code">· ' + escText(item) + "</div>").join("")
            : "");
      })() +
      '<div class="md-section">' +
      escText(t("dossier.lineage", { count: (data.lineage || []).length })) + "</div>" +
      ((data.lineage || []).length ? data.lineage.map((item) =>
        '<div class="md-row"><div class="grow">' + escText(item.name || item.path) +
        '<div class="md-dim">' + escText([item.version_name || ("version " + (item.version_id || "—")),
          fmtSize(item.size), fmtTime(item.mtime)].filter(Boolean).join(" · ")) + "</div></div>" +
        (String(item.path) === String(model.path) ? '<span class="md-dim">' +
          escText(t("dossier.current")) + "</span>" : "") + "</div>").join("")
        : '<div class="md-dim">' + escText(t("dossier.lineageEmpty")) + "</div>") +
      '<div class="md-section">' + escText(t("dossier.usage")) + "</div>" +
      '<div class="md-dim">' + escText(t("dossier.usageLine", {
        usage: Number(usage.usage_count || 0), media: Number(usage.media_count || 0),
        workflows: Number(usage.workflow_count || 0), time: fmtTime(usage.last_used),
      })) + "</div>" +
      ((usage.media || []).length ? (usage.media || []).map((item) =>
        '<div class="md-row"><div class="grow md-dim md-code">' + escText(item.path || item.name || "") +
        "</div></div>").join("") : "") +
      ((usage.workflows || []).length ? (usage.workflows || []).map((item) =>
        '<div class="md-row"><div class="grow md-dim md-code">' + escText(item.path || item.name || "") +
        "</div></div>").join("") : "") +
      ((data.missing || []).length ? '<div class="md-section">' + escText(t("dossier.missing")) + "</div>" +
        data.missing.map((item) => '<div class="md-low">· ' + escText(item) + "</div>").join("") : "") +
      ((data.warnings || []).length ? '<div class="md-dim" style="margin-top:8px">' +
        data.warnings.map((item) => "· " + escText(item)).join("<br>") + "</div>" : "");
    const site = body.querySelector('[data-md="site"]');
    if (site) site.onclick = () => api.call("open_url", model.url);
    const exportAs = async (format) => {
      let res = {};
      try { res = asJson(await api.call("model_dossier_export", currentPath, format)); }
      catch (e) { res = { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
      if (!res.ok) { note(res.msg || t("dossier.exportFailed"), true); return; }
      try {
        await window.__copyText(res.text || "");
        note(t("dossier.exportCopied", { name: res.filename || format }));
        say(t("dossier.exportCopied", { name: res.filename || format }));
      } catch (_) { note(t("common.copyFailed"), true); }
    };
    const jsonBtn = dlg.querySelector('[data-md="export-json"]');
    const mdBtn = dlg.querySelector('[data-md="export-md"]');
    if (jsonBtn) jsonBtn.onclick = () => exportAs("json");
    if (mdBtn) mdBtn.onclick = () => exportAs("markdown");
    note(t("dossier.note"));
  }

  window.addEventListener("cft:language-changed", () => { if (dlg) load(); });
  window.CFTModelDossier = { open, close };
})();
