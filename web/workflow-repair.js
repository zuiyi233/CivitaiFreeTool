/* 工作流修复计划：把 prepare 的缺节点/缺模型整理成可复制步骤；不安装、不下载。 */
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
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  let dlg = null, mask = null, body = null, noteEl = null, current = null, currentPath = "", opener = null;
  let session = {};
  let journal = [];
  let installArmed = false;

  function close() {
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null; current = null; currentPath = ""; session = {}; journal = []; installArmed = false;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }
  function note(text, isError) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = isError ? "var(--danger, #d9534f)" : "var(--text-dim)";
  }

  function open(path, from) {
    const target = String(path || "").trim();
    if (!target) { say(t("repair.needWorkflow")); return; }
    if (dlg) { dlg.scrollIntoView(); return; }
    currentPath = target;
    opener = from || document.activeElement;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog workflow-repair";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.style.width = "780px";
    dlg.style.maxWidth = "calc(100vw - 32px)";
    dlg.innerHTML =
      '<div class="rd-title">' + escText(t("repair.title")) + "</div>" +
      '<div class="wr-body" style="max-height:60vh;overflow:auto;padding:2px 2px 8px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px;flex-wrap:wrap">' +
      '<span class="wr-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn" type="button" data-wr="reset">' + escText(t("repair.sessionReset")) + "</button>" +
      '<button class="btn" type="button" data-wr="copy">' + escText(t("repair.copyAll")) + "</button>" +
      '<button class="btn btn-primary" type="button" data-wr="close">' + escText(t("common.close")) + "</button></div>";
    if (!document.getElementById("wrStyle")) {
      const css = document.createElement("style");
      css.id = "wrStyle";
      css.textContent = ".wr-step{display:flex;gap:10px;padding:8px 0;border-bottom:1px solid var(--border)}" +
        ".wr-step .grow{flex:1;min-width:0;word-break:break-all}" +
        ".wr-kind{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--border);font-size:calc(11px * var(--type-scale,1))}" +
        ".wr-cmd{font-family:ui-monospace,Consolas,monospace;font-size:calc(12px * var(--type-scale,1));background:var(--bg-soft,rgba(127,127,127,.08));padding:4px 6px;margin-top:4px;border-radius:6px;white-space:pre-wrap;word-break:break-all}" +
        ".wr-dim{color:var(--text-dim)}.wr-low{color:var(--danger,#d9534f)}.wr-ok{color:var(--ok,#3a9b5c)}" +
        "@media (max-width:520px){.workflow-repair .wr-step{flex-wrap:wrap}}";
      document.head.appendChild(css);
    }
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    body = dlg.querySelector(".wr-body");
    noteEl = dlg.querySelector(".wr-note");
    mask.addEventListener("click", close);
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    });
    dlg.querySelector('[data-wr="close"]').onclick = close;
    dlg.querySelector('[data-wr="reset"]').onclick = async () => {
      const res = asJson(await api.call("repair_session_clear", currentPath).catch(() => ({ ok: false })));
      if (!res.ok) { note(res.msg || t("repair.sessionFailed"), true); return; }
      session = {};
      say(t("repair.sessionReset"));
      await load(currentPath);
    };
    dlg.querySelector('[data-wr="copy"]').onclick = async () => {
      const commands = ((current && current.steps) || [])
        .filter((step) => session[step.id] !== "skipped")
        .map((step) => step.command).filter(Boolean);
      if (!commands.length) { note(t("repair.noCommands"), true); return; }
      try {
        await window.__copyText(commands.join("\n"));
        say(t("repair.copied", { count: commands.length }));
      } catch (_) { note(t("common.copyFailed"), true); }
    };
    load(target);
  }

  function stepHtml(step) {
    const kind = { node_pack: "repair.kindNodePack", node_classes: "repair.kindNodeClasses",
      model: "repair.kindModel" }[step.kind];
    const skipped = session[step.id] === "skipped";
    return '<div class="wr-step" data-wr-row="' + escText(step.id) + '">' +
      '<input type="checkbox" data-wr-step="' + escText(step.id) + '"' +
      (skipped ? "" : " checked") + ' aria-label="' + escText(step.title || t("common.untitled")) + '">' +
      '<div class="grow"><b' + (skipped ? ' class="wr-dim"' : "") + ">" +
      escText(step.title || t("common.untitled")) + "</b>" +
      (kind ? ' <span class="wr-kind">' + escText(t(kind)) + "</span>" : "") +
      ((step.classes || []).length ? '<div class="wr-dim">' +
        escText(t("repair.nodes", { list: step.classes.join("、") })) + "</div>" : "") +
      (step.repo ? '<div class="wr-dim">' + escText(t("repair.repo", { repo: step.repo })) + "</div>" : "") +
      (step.hint ? '<div class="wr-dim">' + escText(step.hint) + "</div>" : "") +
      (step.command ? '<div class="wr-cmd">' + escText(step.command) + "</div>" : "") +
      (step.version_id ? '<div class="wr-dim">' + escText(t("repair.modelVersion", {
        model: step.model_id || "—", version: step.version_id,
        files: (step.file_ids || []).join(",") || "—",
      })) + "</div>" : "") + "</div></div>";
  }

  function journalHtml() {
    const rows = journal.filter((row) => row && (row.new_dirs || []).length &&
      row.status !== "rolled_back").slice(-3).reverse();
    if (!rows.length) return "";
    const when = (ts) => {
      const n = Number(ts || 0);
      if (!n) return "—";
      try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
    };
    return '<div style="margin-top:10px"><b>' + escText(t("repair.installJournal")) + "</b>" +
      rows.map((row) => '<div class="wr-step"><div class="grow"><div class="wr-dim">' +
        escText(String(row.id || "")) + " · " + escText(when(row.at)) + "</div>" +
        '<div class="wr-dim">' + escText(t("repair.installNewDirs", {
          count: (row.new_dirs || []).length})) + "</div></div>" +
        '<button class="btn" type="button" data-wr-rollback="' + escText(String(row.id || "")) +
        '">' + escText(t("repair.installRollback")) + "</button></div>").join("") + "</div>";
  }

  async function load(path) {
    body.innerHTML = '<div class="wr-dim" style="padding:10px">' + escText(t("common.loading")) + "</div>";
    let data = {}, saved = {}, journalRaw = {};
    try {
      const [planRaw, sessionRaw, installRaw] = await Promise.all([
        api.call("comfy_repair_plan", path),
        api.call("repair_session_get", path).catch(() => ({ ok: false, steps: {} })),
        api.call("comfy_install_journal").catch(() => ({ ok: false, entries: [] })),
      ]);
      data = asJson(planRaw);
      saved = asJson(sessionRaw);
      journalRaw = asJson(installRaw);
    } catch (e) { data = { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
    if (!dlg) return;
    session = (saved && saved.steps) || {};
    journal = Array.isArray(journalRaw.entries) ? journalRaw.entries : [];
    if (!data.ok) {
      body.innerHTML = '<div class="wr-low">' + escText(data.msg || t("repair.failed")) + "</div>";
      return;
    }
    current = data;
    const steps = data.steps || [];
    const blockers = data.blockers || [];
    body.innerHTML =
      '<div class="wr-dim wr-cmd">' + escText(data.path || path) + "</div>" +
      '<div style="margin:8px 0">' + (data.ready
        ? '<span class="wr-ok">' + escText(t("repair.ready")) + "</span>"
        : escText(t("repair.needs", { count: steps.length + blockers.length }))) + "</div>" +
      (blockers.length ? '<div style="margin-top:6px"><b>' + escText(t("repair.blockers")) + "</b>" +
        blockers.map((item) => '<div class="wr-step"><div class="grow"><div class="wr-low">' +
          escText(item.msg || item.kind) + '</div><div class="wr-dim">' +
          escText(item.hint || "") + "</div></div></div>").join("") + "</div>" : "") +
      (steps.length ? '<div style="margin-top:10px"><b>' + escText(t("repair.steps")) + "</b>" +
        steps.map(stepHtml).join("") +
        (steps.some((step) => (step.kind === "node_pack" && step.repo) ||
          (step.kind === "model" && step.version_id))
          ? '<div style="margin-top:8px"><button class="btn" type="button" data-wr-install>' +
            escText(installArmed ? t("repair.installConfirm") : t("repair.install")) +
            "</button></div>" : "") + "</div>" : "") +
      ((data.warnings || []).length ? '<div class="wr-dim" style="margin-top:8px">' +
        data.warnings.map((item) => "· " + escText(item)).join("<br>") + "</div>" : "") +
      journalHtml();
    const install = body.querySelector("[data-wr-install]");
    if (install) install.addEventListener("click", async () => {
      install.disabled = true;
      try {
        const preview = asJson(await api.call("comfy_install_preview", currentPath));
        if (!preview.ok) { note(preview.msg || t("repair.installFailed"), true); return; }
        const count = (preview.executable || []).length;
        if (!count) { note(t("repair.installNone"), true); return; }
        if (!installArmed) {
          installArmed = true;
          install.textContent = t("repair.installConfirm");
          note(t("repair.installPreview", { count }));
          return;
        }
        const raw = asJson(await api.call("comfy_install_execute", currentPath, null, true));
        installArmed = false;
        note(raw.ok ? t("repair.installDone", { count }) : (raw.msg || t("repair.installFailed")), !raw.ok);
        await load(currentPath);
        if (raw.ok && raw.id) {
          body.querySelectorAll("[data-wr-install-tools]").forEach((node) => node.remove());
          const tools = document.createElement("div");
          tools.dataset.wrInstallTools = "1";
          tools.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
          tools.innerHTML = '<button class="btn" type="button" data-wr-install-check>' +
            escText(t("repair.installCheck")) + '</button><button class="btn" type="button" data-wr-install-verify>' +
            escText(t("repair.installVerify")) + "</button>";
          body.appendChild(tools);
          tools.querySelector("[data-wr-install-check]").onclick = async () => {
            const res = asJson(await api.call("comfy_install_status", raw.id));
            note(res.msg || res.status || t("repair.installFailed"), !res.ok);
          };
          tools.querySelector("[data-wr-install-verify]").onclick = async () => {
            const res = asJson(await api.call("comfy_install_verify", raw.id));
            note(res.msg || (res.ok ? t("repair.installDone", { count: 0 }) : t("repair.installFailed")), !res.ok);
          };
        }
      } catch (e) {
        note(t("common.backendDown", { msg: (e && e.message) || e }), true);
      } finally {
        install.disabled = false;
      }
    });
    body.querySelectorAll("[data-wr-rollback]").forEach((btn) => {
      btn.onclick = async () => {
        if (btn.dataset.armed !== "1") {
          btn.dataset.armed = "1";
          btn.textContent = t("repair.installRollbackConfirm");
          return;
        }
        btn.disabled = true;
        try {
          const res = asJson(await api.call("comfy_install_rollback", btn.dataset.wrRollback, true));
          note(res.msg || (res.ok ? t("repair.installRollbackDone") : t("repair.installFailed")), !res.ok);
          if (res.ok) await load(currentPath);
        } catch (e) {
          note(t("common.backendDown", { msg: (e && e.message) || e }), true);
        } finally {
          btn.disabled = false;
        }
      };
    });
    body.querySelectorAll("[data-wr-step]").forEach((box) => {
      box.addEventListener("change", async () => {
        const stepId = box.dataset.wrStep;
        const status = box.checked ? "done" : "skipped";
        session[stepId] = status;
        const row = box.closest("[data-wr-row]");
        const title = row && row.querySelector("b");
        if (title) title.classList.toggle("wr-dim", !box.checked);
        try {
          const res = asJson(await api.call("repair_session_set", currentPath, stepId, status));
          if (!res.ok) note(res.msg || t("repair.sessionFailed"), true);
        } catch (e) {
          note(t("common.backendDown", { msg: (e && e.message) || e }), true);
        }
      });
    });
    note(t("repair.note"));
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("#wfRepair");
    if (!button) return;
    let path = "";
    try { path = typeof wfLastPath !== "undefined" ? wfLastPath : ""; } catch (_) { path = ""; }
    open(path, button);
  });
  window.addEventListener("cft:language-changed", () => { if (dlg) load(currentPath); });
  window.CFTWorkflowRepair = { open, close };
})();
