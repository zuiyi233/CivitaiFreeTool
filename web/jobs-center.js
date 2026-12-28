/* 作业中心：最近 200 条长任务（扫描/存储/迁移/补全/试跑），关闭页面后仍可回来查看。 */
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
  let dlg = null, mask = null, body = null, noteEl = null, timer = 0, opener = null, busy = false;

  const kinds = () => ({
    scan_models: t("jobs.kind.scan"), storage_scan: t("jobs.kind.storage"),
    storage_move: t("jobs.kind.move"), enrich: t("jobs.kind.enrich"),
    trial: t("jobs.kind.trial"),
    reference_import: t("jobs.kind.referenceImport"),
  });
  const statusLabel = (s) => t("jobs.status." + (["queued", "running", "paused", "done", "failed", "cancelled", "interrupted"].includes(s) ? s : "failed"));
  const fmtTime = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };

  function stopPoll() { if (timer) { clearInterval(timer); timer = 0; } }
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
    stopPoll();
    busy = false;
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }

  function row(job) {
    const status = String(job.status || "failed");
    const total = Number(job.total || 0), done = Number(job.done || 0);
    const percent = total > 0 ? Math.max(0, Math.min(100, done / total * 100)) : (status === "done" ? 100 : 0);
    const label = kinds()[job.kind] || job.label || job.kind || "";
    const time = fmtTime(job.finished_at || job.created_at);
    const actions = [];
    if (status === "running" || status === "queued") {
      actions.push('<button class="btn" data-job-pause="' + esc(job.id) + '">' +
        esc(t("jobs.pause")) + "</button>");
    }
    if (status === "paused") {
      actions.push('<button class="btn" data-job-resume="' + esc(job.id) + '">' +
        esc(t("jobs.resume")) + "</button>");
    }
    if (status === "running" || status === "queued" || status === "paused") {
      actions.push('<button class="btn" data-job-cancel="' + esc(job.id) + '">' +
        esc(t("jobs.cancel")) + "</button>");
    } else if (status === "interrupted") {
      if (job.meta && job.meta.resumable) {
        actions.push('<button class="btn" data-job-restart="' + esc(job.id) + '">' +
          esc(t("jobs.restart")) + "</button>");
      }
      actions.push('<button class="btn" data-job-discard="' + esc(job.id) + '">' +
        esc(t("jobs.discard")) + "</button>");
    } else if (status === "failed") {
      const canRetry = (job.meta && job.meta.resumable) ||
        (["scan_models", "storage_scan", "enrich", "trial", "storage_move"].includes(job.kind) &&
         (!job.meta || job.meta.resumable !== false));
      if (canRetry) actions.push('<button class="btn" data-job-retry="' + esc(job.id) + '">' +
        esc(t("jobs.retry")) + "</button>");
    }
    const hint = job.meta && job.meta.resume_hint ? String(job.meta.resume_hint) : "";
    return '<div class="jc-row" data-job-status="' + esc(status) + '">' +
      '<div class="jc-head"><b>' + esc(label) + "</b>" +
      '<span class="jc-badge jc-' + esc(status) + '">' + esc(statusLabel(status)) + "</span></div>" +
      '<div class="jc-meta">' + (total ? done + " / " + total + " · " : "") + esc(time) +
      (job.queue_position ? " · " + esc(t("jobs.queuePosition", { position: job.queue_position })) : "") +
      (job.message ? " · " + esc(job.message) : "") +
      (job.error ? " · " + esc(job.error) : "") + "</div>" +
      (hint && status === "interrupted" ? '<div class="jc-dim">' + esc(hint) + "</div>" : "") +
      (total ? '<div class="jc-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' +
        Math.round(percent) + '"><i style="width:' + percent.toFixed(1) + '%"></i></div>' : "") +
      (actions.length ? '<div class="jc-actions">' + actions.join("") + "</div>" : "") +
      "</div>";
  }

  async function render() {
    if (!dlg) return;
    const out = await call("jobs_list", 100);
    if (!dlg) return;
    if (!out.ok) {
      body.innerHTML = '<div class="jc-error">' + esc(out.msg || t("jobs.failed")) + "</div>";
      return;
    }
    const jobs = out.jobs || [];
    const finished = jobs.filter((job) => job.status !== "running").length;
    body.innerHTML = (jobs.length
      ? jobs.map(row).join("")
      : '<div class="jc-empty">' + esc(t("jobs.empty")) + "</div>") +
      '<div class="jc-footer"><span class="jc-dim">' + esc(t("jobs.count", { count: jobs.length })) +
      '</span><button class="btn" type="button" data-jobs-clear' +
      (finished ? "" : " disabled") + ">" + esc(t("jobs.clear")) + "</button></div>";
    body.querySelectorAll("[data-job-cancel]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_cancel", btn.dataset.jobCancel);
        note(res.msg || (res.ok ? t("jobs.cancelRequested") : t("jobs.failed")), !res.ok);
        render();
      };
    });
    body.querySelectorAll("[data-job-pause]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_pause", btn.dataset.jobPause);
        note(res.msg || (res.ok ? t("jobs.paused") : t("jobs.failed")), !res.ok);
        render();
      };
    });
    body.querySelectorAll("[data-job-resume]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_resume", btn.dataset.jobResume);
        note(res.msg || (res.ok ? t("jobs.resumed") : t("jobs.failed")), !res.ok);
        render();
      };
    });
    body.querySelectorAll("[data-job-restart]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_restart", btn.dataset.jobRestart);
        note(res.msg || (res.ok ? t("jobs.restarted") : t("jobs.failed")), !res.ok);
        render();
      };
    });
    body.querySelectorAll("[data-job-discard]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_discard", btn.dataset.jobDiscard);
        note(res.msg || (res.ok ? t("jobs.discarded") : t("jobs.failed")), !res.ok);
        render();
      };
    });
    body.querySelectorAll("[data-job-retry]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        const res = await call("job_retry", btn.dataset.jobRetry);
        note(res.msg || (res.ok ? t("jobs.retried") : t("jobs.failed")), !res.ok);
        say(res.msg || (res.ok ? t("jobs.retried") : t("jobs.failed")));
        render();
      };
    });
    const clear = body.querySelector("[data-jobs-clear]");
    if (clear) {
      clear.onclick = async () => {
        if (clear.dataset.armed !== "1") {
          clear.dataset.armed = "1";
          clear.textContent = t("jobs.clearConfirm");
          return;
        }
        const res = await call("jobs_clear");
        note(res.msg || t("jobs.cleared"), !res.ok);
        render();
      };
    }
  }

  function open(from) {
    if (dlg) return;
    opener = from || document.activeElement;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog jobs-center";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", t("jobs.title"));
    dlg.style.width = "720px";
    dlg.style.maxWidth = "calc(100vw - 24px)";

    dlg.innerHTML = '<div class="rd-title">' + esc(t("jobs.title")) + "</div>" +
      '<div class="jc-body" style="max-height:60vh;overflow:auto;padding:2px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px">' +
      '<span class="jc-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn btn-primary" type="button" data-jobs-close>' +
      esc(t("common.close")) + "</button></div>";
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    body = dlg.querySelector(".jc-body");
    noteEl = dlg.querySelector(".jc-note");
    mask.addEventListener("click", close);
    dlg.querySelector("[data-jobs-close]").onclick = close;
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    });
    body.innerHTML = '<div class="jc-dim">' + esc(t("common.loading")) + "</div>";
    render();
    stopPoll();
    timer = setInterval(() => { if (dlg && !busy) render(); }, 1500);
  }

  window.CFTJobsCenter = { open, close };
  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("jobsBtn");
    if (btn) btn.addEventListener("click", () => open(btn));
  });
})();
