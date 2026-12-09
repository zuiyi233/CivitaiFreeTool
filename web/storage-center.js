/* 存储中心：多根目录占用、Top 文件、重复浪费、迁移计划与模型索引。
 * 扫描/移动走 mm_storage + mm_progress；移动前必须先生成计划，勾选后二次确认。 */
(() => {
  "use strict";
  const q = (s) => document.querySelector(s);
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
  const rootPath = (root) => (root && typeof root === "object" ? root.path : root) || "";
  let dlg = null, mask = null, body = null, noteEl = null, active = "storage";
  let timer = 0, token = 0, lastScan = null, plan = null, opener = null;

  function stopPoll() { if (timer) { clearInterval(timer); timer = 0; } }
  function poll(onTick, onDone) {
    stopPoll();
    const mine = token;
    timer = setInterval(async () => {
      if (mine !== token || !dlg) { stopPoll(); return; }
      let p = null;
      try { p = asJson(await api.call("get_mm_progress")); } catch (_) { return; }
      if (mine !== token || !dlg) { stopPoll(); return; }
      if (p && p.running) { onTick(p); return; }
      stopPoll();
      onDone(p || {});
    }, 600);
  }
  async function call(action, payload) {
    try { return asJson(await api.call("mm_storage", action, payload || {})); }
    catch (e) { return { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
  }
  function note(text, isError) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = isError ? "var(--danger, #d9534f)" : "var(--text-dim)";
  }
  const shell = (inner) => '<div class="stc-inner">' + inner + "</div>";

  function close() {
    stopPoll();
    token += 1;
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null; lastScan = null; plan = null;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }

  function tabsHtml() {
    return '<div class="stc-tabs" role="tablist" aria-label="' + escText(t("storage.title")) + '">' +
      '<button class="btn btn-primary" type="button" role="tab" data-stc-tab="storage">' +
      escText(t("storage.tabStorage")) + "</button>" +
      '<button class="btn" type="button" role="tab" data-stc-tab="index">' +
      escText(t("storage.tabIndex")) + "</button></div>";
  }

  function open(from) {
    if (dlg) { dlg.scrollIntoView(); return; }
    opener = from || document.activeElement;
    token += 1;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog storage-center";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.style.width = "820px";
    dlg.style.maxWidth = "calc(100vw - 32px)";
    dlg.innerHTML =
      '<div class="rd-title">' + escText(t("storage.title")) + "</div>" +
      tabsHtml() +
      '<div class="stc-body" style="max-height:58vh;overflow:auto;padding:2px 2px 8px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px">' +
      '<span class="stc-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn btn-primary" type="button" data-stc-close>' + escText(t("common.close")) + "</button></div>";
    if (!document.getElementById("stcStyle")) {
      const css = document.createElement("style");
      css.id = "stcStyle";
      css.textContent = ".stc-tabs{display:flex;gap:6px;margin:6px 0 10px}" +
        ".stc-tabs .btn{font-size:calc(12px * var(--type-scale,1));padding:4px 12px}" +
        ".stc-row{display:flex;gap:10px;padding:5px 0;border-bottom:1px solid var(--border);align-items:flex-start}" +
        ".stc-row .grow{flex:1;min-width:0;word-break:break-all}" +
        ".stc-dim{color:var(--text-dim)}.stc-low{color:var(--danger,#d9534f);font-weight:600}" +
        ".stc-error{color:var(--danger,#d9534f)}" +
        ".storage-center .stc-body input.input{width:100%;margin-top:4px}" +
        "@media (max-width:560px){.storage-center .stc-row{flex-wrap:wrap}.storage-center .stc-tabs{flex-wrap:wrap}}";
      document.head.appendChild(css);
    }
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    body = dlg.querySelector(".stc-body");
    noteEl = dlg.querySelector(".stc-note");
    mask.addEventListener("click", close);
    dlg.querySelector("[data-stc-close]").onclick = close;
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); return; }
      const tabs = [...dlg.querySelectorAll("[data-stc-tab]")];
      const index = tabs.indexOf(document.activeElement);
      if (index < 0) return;
      let next = -1;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        event.preventDefault();
        show(tabs[next].dataset.stcTab);
        const target = dlg && dlg.querySelector('[data-stc-tab="' + tabs[next].dataset.stcTab + '"]');
        if (target) target.focus();
      }
    });
    dlg.querySelectorAll("[data-stc-tab]").forEach((btn) => {
      btn.addEventListener("click", () => show(btn.dataset.stcTab));
    });
    show("storage");
  }

  function show(key) {
    if (!dlg) return;
    active = key === "index" ? "index" : "storage";
    stopPoll();
    dlg.querySelectorAll("[data-stc-tab]").forEach((btn) => {
      const on = btn.dataset.stcTab === active;
      btn.classList.toggle("btn-primary", on);
      btn.setAttribute("aria-selected", String(on));
      btn.setAttribute("tabindex", on ? "0" : "-1");
    });
    body.innerHTML = '<div class="stc-dim" style="padding:10px">' + escText(t("common.loading")) + "</div>";
    note("");
    if (active === "index") renderIndex(); else renderStorage();
  }

  function renderStorage() {
    call("status").then((status) => {
      if (!dlg) return;
      if (!status.ok) {
        body.innerHTML = shell('<div class="stc-error">' +
          escText(status.msg || t("storage.statusFailed")) + "</div>");
        return;
      }
      const roots = status.roots || [];
      const schedule = status.schedule || {};
      const windowText = schedule.window || t("storage.noWindow");
      body.innerHTML = shell(
        '<div class="stc-row"><div class="grow"><b>' + escText(t("storage.schedule")) + "</b><div class=\"stc-dim\">" +
        escText(t("storage.rateWindow", { rate: Number(schedule.rate_kb || 0), window: windowText })) +
        (schedule.enabled && !schedule.allowed
          ? ' · <span class="stc-low">' + escText(t("storage.outsideWindow")) + "</span>" : "") +
        "</div></div></div>" +
        '<div style="display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap">' +
        '<button class="btn btn-primary" data-stc="scan">' + escText(t("storage.scan")) + "</button>" +
        '<span class="stc-dim">' + escText(t("storage.scanHint")) + "</span></div>" +
        '<div data-stc="out" style="margin-top:10px"></div>');
      const out = body.querySelector('[data-stc="out"]');
      const renderResult = (result) => {
        if (!result || !result.ok) {
          out.innerHTML = '<div class="stc-error">' +
            escText((result || {}).msg || t("storage.scanFailed")) + "</div>";
          return;
        }
        lastScan = result;
        const totals = result.totals || {};
        out.innerHTML = "<div>" + t("storage.total", {
          size: '<b>' + fmtSize(totals.bytes) + "</b>", files: totals.files || 0,
          dup: "<b>" + fmtSize(totals.duplicate_bytes) + "</b>",
        }) + "</div>" +
          ((result.forecast && result.forecast.available) ? '<div class="stc-dim">' +
            (result.forecast.roots || []).map((row) => escText(row.path) + " · " +
              (row.days_left != null ? t("storage.forecastDays", { days: row.days_left }) :
                t("storage.forecastStable")) + " · " +
              t("storage.forecastGrowth", { size: fmtSize(row.growth_bytes_per_day) })).join("<br>") +
            "</div>" : "") +
          (result.roots || []).map((root) => {
            const path = rootPath(root);
            return '<div class="stc-row"><div class="grow"><b>' + escText(path) + "</b>" +
              '<div class="stc-dim">' + fmtSize(root.bytes) + " · " + (root.files || 0) + " · " +
              escText(t("storage.free", { size: fmtSize(root.free_bytes) })) + "</div></div>" +
              (root.low_free ? '<span class="stc-low">' + escText(t("storage.lowFree")) + "</span>" : "") + "</div>";
          }).join("") +
          ((result.top || []).length ? '<div style="margin-top:10px"><b>' +
            escText(t("storage.topFiles")) + "</b>" +
            result.top.map((item) => '<div class="stc-row"><div class="grow">' +
              escText(item.name || item.path) + '<div class="stc-dim">' + escText(item.path) +
              "</div></div><span>" + fmtSize(item.size) + "</span></div>").join("") + "</div>" : "") +
          ((result.duplicates || {}).group_count ? '<div style="margin-top:10px"><b>' +
            escText(t("storage.duplicatesTitle")) + "</b>" +
            result.duplicates.groups.map((group) => '<div class="stc-row"><div class="grow">' +
              (group.paths || []).map(escText).join("<br>") + '<div class="stc-dim">' +
              escText(t("storage.duplicatesLine", { count: group.count, size: fmtSize(group.bytes) })) +
              "</div></div></div>").join("") + "</div>" : "") +
          ((result.warnings || []).length ? '<div style="margin-top:10px" class="stc-dim">' +
            result.warnings.map((w) => "· " + escText(w)).join("<br>") + "</div>" : "") +
          '<div style="margin-top:10px"><button class="btn" data-stc="tier">' +
            escText(t("storage.tierPlan")) + "</button>" +
            '<button class="btn" data-stc="reclaim" style="margin-left:8px">' +
            escText(t("storage.reclaim")) + "</button></div>" +
          '<div data-stc="tier-out" style="margin-top:6px"></div>' +
          '<div data-stc="reclaim-out" style="margin-top:10px"></div>' +
          renderMovePanel(result.roots || []);
        bindMove(out);
        const tierBtn = out.querySelector('[data-stc="tier"]');
        const tierOut = out.querySelector('[data-stc="tier-out"]');
        if (tierBtn) tierBtn.onclick = async () => {
          tierBtn.disabled = true;
          tierOut.innerHTML = '<div class="stc-dim">' + escText(t("common.loading")) + "</div>";
          const tier = await call("tier_plan");
          tierBtn.disabled = false;
          if (!tier.ok) {
            tierOut.innerHTML = '<div class="stc-error">' + escText(tier.msg || t("storage.tierFailed")) + "</div>";
            return;
          }
          tierOut.innerHTML = '<div class="stc-dim">' + escText(t("storage.tierHint", {
            count: tier.total || 0, size: fmtSize(tier.bytes) })) + "</div>" +
            (tier.items || []).map((item) => '<div class="stc-row"><div class="grow">' +
              escText(item.name || item.path) + '<div class="stc-dim">' + escText(item.path) +
              " · " + escText(item.reason) + "</div></div><span>" + fmtSize(item.size) +
              "</span></div>").join("");
        };
        bindReclaim(out, result.roots || []);
      };
      const scanBtn = body.querySelector('[data-stc="scan"]');
      scanBtn.onclick = async () => {
        scanBtn.disabled = true;
        out.innerHTML = '<div class="stc-dim">' + escText(t("storage.scanning")) + "</div>";
        const started = await call("scan");
        if (!started.ok) { scanBtn.disabled = false; renderResult(started); return; }
        poll((p) => { out.innerHTML = '<div class="stc-dim">' +
          escText(p.msg || t("storage.scanning")) + "</div>"; },
          (p) => { scanBtn.disabled = false; renderResult(p.result); note(t("storage.scanDone")); });
      };
    });
  }

  function bindReclaim(out, roots) {
    const btn = out.querySelector('[data-stc="reclaim"]');
    const box = out.querySelector('[data-stc="reclaim-out"]');
    if (!btn || !box) return;
    let plan = null;
    let armed = false;
    let lastBatch = "";
    const renderPlan = (data) => {
      plan = data;
      if (!data || !data.ok) {
        box.innerHTML = '<div class="stc-error">' + escText((data && data.msg) || t("storage.scanFailed")) + "</div>";
        return;
      }
      const groups = data.groups || [];
      const totals = data.totals || {};
      if (!groups.length) {
        box.innerHTML = '<div class="stc-dim">' + escText(t("storage.reclaimEmpty")) +
          (totals.unknown ? " · " + escText(String(totals.unknown)) + " " + escText(t("common.unknown")) : "") + "</div>" +
          (lastBatch ? '<button class="btn" data-stc-reclaim="undo">' + escText(t("storage.reclaimUndo")) + "</button>" : "");
        bindUndo();
        return;
      }
      const rows = groups.map((group, index) => {
        const keep = group.keep || {};
        return '<div class="stc-row" style="align-items:flex-start"><div class="grow">' +
          '<b>' + escText(keep.path || keep.name || "") + "</b>" +
          '<div class="stc-dim">' + escText(t("storage.reclaimLine", {
            count: group.count || 0, size: fmtSize(group.bytes) })) + "</div>" +
          (group.duplicates || []).map((item, j) =>
            '<label style="display:block;margin-top:4px"><input type="checkbox" checked ' +
            'data-reclaim-group="' + index + '" data-reclaim-item="' + j + '"> ' +
            escText(item.path || "") + " · " + fmtSize(item.size) + "</label>").join("") +
          "</div></div>";
      }).join("");
      box.innerHTML = '<div class="stc-dim">' + escText(t("storage.reclaimHint")) +
        (totals.unknown ? "<br>" + escText(String(totals.unknown)) + " " +
          escText(t("common.unknown")) + " · " + fmtSize(totals.unknown_bytes) : "") + "</div>" + rows +
        '<button class="btn btn-primary" data-stc-reclaim="apply" style="margin-top:8px">' +
        escText(t("storage.reclaimApply")) + "</button>" +
        (lastBatch ? '<button class="btn" data-stc-reclaim="undo" style="margin-left:8px">' +
          escText(t("storage.reclaimUndo")) + "</button>" : "");
      bindActions();
    };
    const bindUndo = () => {
      const undo = box.querySelector('[data-stc-reclaim="undo"]');
      if (undo) undo.onclick = async () => {
        undo.disabled = true;
        const res = await call("reclaim_undo", lastBatch);
        undo.disabled = false;
        if (res.ok) {
          lastBatch = "";
          note(t("storage.reclaimUndone", { count: (res.restored || []).length }));
          renderPlan(plan);
        } else {
          note(res.msg || "undo failed");
        }
      };
    };
    const bindActions = () => {
      const applyBtn = box.querySelector('[data-stc-reclaim="apply"]');
      if (applyBtn) applyBtn.onclick = async () => {
        if (!armed) {
          armed = true;
          applyBtn.textContent = t("storage.reclaimApply") + " · " + t("common.confirm");
          return;
        }
        const paths = [];
        box.querySelectorAll("[data-reclaim-group]").forEach((input) => {
          if (!input.checked) return;
          const group = (plan.groups || [])[Number(input.dataset.reclaimGroup)] || {};
          const item = (group.duplicates || [])[Number(input.dataset.reclaimItem)] || {};
          if (item.path) paths.push(item.path);
        });
        if (!paths.length) { note(t("storage.reclaimEmpty")); return; }
        applyBtn.disabled = true;
        const res = await call("reclaim_apply", paths, true);
        applyBtn.disabled = false;
        armed = false;
        if (!res.ok) {
          note(t("storage.reclaimFailed", { msg: res.msg || "" }));
          return;
        }
        lastBatch = res.batch_id || "";
        note(t("storage.reclaimDone", { count: (res.trashed || []).length, size: fmtSize(res.bytes) }));
        renderPlan({ ok: true, groups: [], totals: {}, unknown: [], warnings: [] });
      };
      bindUndo();
    };
    btn.onclick = async () => {
      btn.disabled = true;
      box.innerHTML = '<div class="stc-dim">' + escText(t("common.loading")) + "</div>";
      const data = await call("reclaim_preview");
      btn.disabled = false;
      renderPlan(data);
    };
  }

  function renderMovePanel(roots) {
    const options = (roots || []).filter((r) => !r || r.exists !== false)
      .map((r) => '<option value="' + escText(rootPath(r)) + '">' + escText(rootPath(r)) + "</option>").join("");
    if (!options) {
      return '<div class="stc-dim" style="margin-top:10px">' + escText(t("storage.noRoots")) + "</div>";
    }
    return '<div style="margin-top:12px;padding-top:8px;border-top:1px solid var(--border)">' +
      "<b>" + escText(t("storage.moveTitle")) + '</b><div class="stc-dim">' +
      escText(t("storage.moveHint")) + "</div>" +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px">' +
      '<select class="input" data-stc="src" aria-label="' + escText(t("common.source")) +
      '" style="flex:1;min-width:180px">' + options + "</select>" +
      '<select class="input" data-stc="dst" aria-label="' + escText(t("common.target")) +
      '" style="flex:1;min-width:180px">' + options + "</select>" +
      '<button class="btn" data-stc="plan">' + escText(t("storage.plan")) + "</button></div>" +
      '<div data-stc="plan-out" style="margin-top:8px"></div>' +
      '<div data-stc="move-journal" style="margin-top:8px"></div></div>';
  }
  function bindMove(out) {
    const src = out.querySelector('[data-stc="src"]');
    const dst = out.querySelector('[data-stc="dst"]');
    const planBtn = out.querySelector('[data-stc="plan"]');
    if (!src || !dst || !planBtn) return;
    if (src.options.length > 1) dst.selectedIndex = 1;
    const journalBox = out.querySelector('[data-stc="move-journal"]');
    const loadJournal = async () => {
      if (!journalBox) return;
      const res = await call("move_status", {});
      const rows = (res.batches || []).filter((b) =>
        b.status === "partial" && (b.pending > 0 || b.verified > 0));
      if (!rows.length) { journalBox.innerHTML = ""; return; }
      journalBox.innerHTML = '<b>' + escText(t("storage.moveUnfinished")) + "</b>" +
        rows.map((b) => '<div class="stc-row"><div class="grow">' +
          escText(b.src || "") + " → " + escText(b.dst || "") +
          '<div class="stc-dim">' +
          escText(t("storage.moveUnfinishedHint", { count: b.pending || b.total })) +
          " · " + (b.verified || 0) + "/" + (b.total || 0) + "</div></div>" +
          '<button class="btn" data-stc-batch="' + escText(b.id) + '" data-stc-act="resume">' +
          escText(t("storage.moveResume")) + "</button>" +
          '<button class="btn" data-stc-batch="' + escText(b.id) + '" data-stc-act="rollback">' +
          escText(t("storage.moveRollback")) + "</button></div>").join("");
      journalBox.querySelectorAll("[data-stc-batch]").forEach((btn) => {
        btn.onclick = async () => {
          const act = btn.dataset.stcAct;
          if (btn.dataset.armed !== "1") {
            btn.dataset.armed = "1";
            btn.textContent = t(act === "resume"
              ? "storage.moveResumeConfirm" : "storage.moveRollbackConfirm");
            return;
          }
          btn.disabled = true;
          const res = await call(act === "resume" ? "move_resume" : "move_rollback",
            { batch_id: btn.dataset.stcBatch, confirm: true });
          if (!res.ok) {
            btn.disabled = false;
            note(res.msg || t("storage.moveNotStarted"), true);
            return;
          }
          note(t("storage.moving"));
          poll((p) => note(p.msg || t("storage.moving")),
            (p) => {
              const done = t(act === "resume" ? "storage.moveResumed" : "storage.moveRolledBack");
              note(done);
              say((p && p.msg) || done);
              show("storage");
            });
        };
      });
    };
    loadJournal();
    planBtn.onclick = async () => {
      const planOut = out.querySelector('[data-stc="plan-out"]');
      planOut.innerHTML = '<div class="stc-dim">' + escText(t("common.loading")) + "</div>";
      plan = await call("move_plan", { src: src.value, dst: dst.value });
      if (!plan.ok) {
        planOut.innerHTML = '<div class="stc-error">' +
          escText(plan.msg || t("storage.planFailed")) + "</div>";
        return;
      }
      planOut.innerHTML = "<div>" + t("storage.planSummary", {
        ready: "<b>" + plan.ready + "</b>", total: plan.total, size: fmtSize(plan.bytes),
      }) + "</div>" +
        (plan.items || []).map((item, i) => '<label class="stc-row"><input type="checkbox" data-stc-item="' + i + '">' +
          '<span class="grow">' + escText(item.path) + '<div class="stc-dim">→ ' + escText(item.target) + "</div></span>" +
          (item.ok ? "" : '<span class="stc-low">' + escText(item.reason) + "</span>") + "</label>").join("") +
        '<div style="margin-top:8px"><button class="btn" data-stc="move">' +
        escText(t("storage.moveSelected")) + "</button></div>";
      const moveBtn = planOut.querySelector('[data-stc="move"]');
      moveBtn.onclick = async () => {
        if (moveBtn.dataset.armed !== "1") {
          moveBtn.dataset.armed = "1";
          moveBtn.textContent = t("storage.confirmMove");
          return;
        }
        const paths = [...planOut.querySelectorAll("[data-stc-item]")].filter((box) => box.checked)
          .map((box) => plan.items[Number(box.dataset.stcItem)].path);
        if (!paths.length) { note(t("common.noSelection"), true); return; }
        moveBtn.disabled = true;
        const started = await call("move_apply", { src: src.value, dst: dst.value, paths });
        if (!started.ok) {
          moveBtn.disabled = false;
          note(started.msg || t("storage.moveNotStarted"), true);
          return;
        }
        note(t("storage.moving"));
        poll((p) => note(p.msg || t("storage.moving")),
          (p) => {
            note((p && p.msg) || t("storage.moveDone"));
            say((p && p.msg) || t("storage.moveDone"));
            show("storage");
          });
      };
    };
  }

  function renderIndex() {
    call("index_stats").then(async (stats) => {
      if (!dlg) return;
      const rows = (typeof state !== "undefined" && Array.isArray(state.models)) ? state.models : [];
      body.innerHTML = shell(
        '<div class="stc-row"><div class="grow"><b>' + escText(t("storage.indexTitle")) +
        '</b><div class="stc-dim">' +
        (stats.exists ? escText(t("storage.indexMeta", {
          count: stats.count, size: fmtSize(stats.bytes), time: fmtTime(stats.built_at),
        })) + (stats.tokenizer ? " · " + escText(stats.tokenizer) : "") : escText(t("storage.indexEmpty"))) +
        "</div></div><button class='btn' data-stc='rebuild'>" + escText(t("storage.rebuild")) +
        "</button></div>" +
        '<div class="stc-dim" style="margin-top:6px">' +
        escText(t("storage.memoryHint", { count: rows.length })) + "</div>" +
        '<div style="margin-top:12px"><input class="input" data-stc="q" placeholder="' +
        escText(t("storage.searchPlaceholder")) + '">' +
        '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px">' +
        '<input class="input" data-stc="f-type" placeholder="' + escText(t("common.type")) + '" style="flex:1;min-width:120px">' +
        '<input class="input" data-stc="f-base" placeholder="' + escText(t("common.base")) + '" style="flex:1;min-width:120px">' +
        '<input class="input" data-stc="f-author" placeholder="' + escText(t("common.author")) + '" style="flex:1;min-width:120px">' +
        '<button class="btn btn-primary" data-stc="search">' + escText(t("common.search")) + "</button></div></div>" +
        '<div data-stc="out" style="margin-top:10px"></div>');
      const out = body.querySelector('[data-stc="out"]');
      const input = body.querySelector('[data-stc="q"]');
      body.querySelector('[data-stc="rebuild"]').onclick = async (event) => {
        const btn = event.currentTarget;
        btn.disabled = true;
        out.innerHTML = '<div class="stc-dim">' + escText(t("storage.rebuilding")) + "</div>";
        const built = await call("index_rebuild");
        btn.disabled = false;
        out.innerHTML = built.ok
          ? "<div>" + t("storage.rebuilt", { count: "<b>" + built.count + "</b>" }) +
            (built.fts ? "（FTS）" : "（LIKE）") + "</div>"
          : '<div class="stc-error">' + escText(built.msg || t("storage.rebuildFailed")) + "</div>";
      };
      const search = async () => {
        out.innerHTML = '<div class="stc-dim">' + escText(t("storage.searching")) + "</div>";
        const result = await call("index_search", {
          query: input.value,
          filters: {
            type: body.querySelector('[data-stc="f-type"]').value.trim(),
            base: body.querySelector('[data-stc="f-base"]').value.trim(),
            author: body.querySelector('[data-stc="f-author"]').value.trim(),
          },
          limit: 50,
        });
        if (!result.ok) {
          out.innerHTML = '<div class="stc-error">' +
            escText(result.msg || t("storage.searchFailed")) + "</div>";
          return;
        }
        out.innerHTML = "<div>" + t("storage.hits", { count: "<b>" + result.total + "</b>", engine: result.engine }) + "</div>" +
          (result.rows || []).map((row) => '<div class="stc-row"><div class="grow"><b>' +
            escText(row.name) + "</b><div class='stc-dim'>" + escText(row.path) + "</div>" +
            '<div class="stc-dim">' + escText([row.base, row.type, row.author].filter(Boolean).join(" · ")) +
            "</div></div><span>" + fmtSize(row.size) + "</span></div>").join("") ||
          '<div class="stc-dim">' + escText(t("storage.noHits")) + "</div>";
      };
      body.querySelector('[data-stc="search"]').onclick = search;
      input.addEventListener("keydown", (event) => { if (event.key === "Enter") search(); });
    });
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("#mmStorage");
    if (button) open(button);
  });
  window.addEventListener("cft:language-changed", () => { if (dlg) show(active); });
  window.CFTStorageCenter = { open, close };
})();
