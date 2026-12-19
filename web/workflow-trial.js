/* 工作流试跑对照台：标准 txt2img A/B 参数提交本机 ComfyUI，取回两张图对照。
 * 只调用 trial_start / trial_status / trial_cancel / trial_image；不写 ComfyUI 安装目录。 */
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
  let dlg = null, mask = null, form = null, out = null, noteEl = null, runsEl = null;
  let timer = 0, token = 0, trialId = "", busy = false, opener = null, activeTrialPath = "", runningTrialPath = "";

  function stopPoll() { if (timer) { clearInterval(timer); timer = 0; } }
  function close() {
    stopPoll();
    token += 1;
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    form = null; out = null; noteEl = null; runsEl = null; trialId = ""; busy = false;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }
  function note(text, isError) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = isError ? "var(--danger, #d9534f)" : "var(--text-dim)";
  }
  const field = (key, label, value, extra = "") =>
    '<label class="wt-field"><span>' + escText(label) + "</span>" +
    '<input class="input" data-wt="' + key + '" value="' + escText(value == null ? "" : value) + '" ' + extra + "></label>";
  const numberField = (group, key, label, value, min, max, step = "1") =>
    '<label class="wt-field"><span>' + escText(label) + "</span>" +
    '<input class="input" type="number" data-wt="' + group + "." + key + '" value="' +
    escText(value) + '" min="' + min + '" max="' + max + '" step="' + step + '"></label>';

  function open(path, from) {
    if (dlg) { dlg.scrollIntoView(); return; }
    opener = from || document.activeElement;
    token += 1;
    const cfg = (typeof state !== "undefined" && state.cfg) || {};
    const modelPath = String(path || "");
    activeTrialPath = modelPath;
    runningTrialPath = "";
    const base = modelPath.split(/[\\/]/).pop() || "";
    const isCheckpoint = /\.(safetensors|ckpt)$/i.test(base) && /checkpoints?|checkpoint/i.test(modelPath);
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog workflow-trial";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.style.width = "880px";
    dlg.style.maxWidth = "calc(100vw - 32px)";
    dlg.innerHTML =
      '<div class="rd-title">' + escText(t("trial.title")) + "</div>" +
      '<div class="wt-scroll" style="max-height:64vh;overflow:auto;padding:2px 2px 8px">' +
      '<details class="wt-runs" data-wt="runs" open><summary>' + escText(t("trial.recent")) +
      '</summary><div class="wt-dim wt-runs-hint">' + escText(t("trial.resumeHint")) +
      '</div><div data-wt="runs-list"></div></details>' +
      '<div class="wt-grid">' +
      field("path", t("trial.modelPath"), modelPath) +
      field("checkpoint", t("trial.checkpoint"), isCheckpoint ? base : "", 'placeholder="' + escText(t("trial.checkpointPlaceholder")) + '"') +
      field("lora_name", t("trial.lora"), isCheckpoint ? "" : base.replace(/\.(safetensors|ckpt)$/i, ""), 'placeholder="' + escText(t("trial.loraPlaceholder")) + '"') +
      field("base_url", t("trial.baseUrl"), cfg.comfyui_url || "http://127.0.0.1:8188") +
      field("sampler", t("trial.sampler"), "euler") +
      field("scheduler", t("trial.scheduler"), "normal") +
      field("width", t("trial.width"), "512", 'type="number" min="64" max="2048" step="8"') +
      field("height", t("trial.height"), "512", 'type="number" min="64" max="2048" step="8"') +
      '<label class="wt-field"><span>' + escText(t("trial.groupCount")) + '</span>' +
      '<select class="input" data-wt="group_count"><option value="2" selected>2</option>' +
      '<option value="3">3</option><option value="4">4</option></select></label>' +
      "</div>" +
      '<label class="wt-field wt-wide"><span>' + escText(t("trial.positive")) +
      '</span><textarea class="input" data-wt="positive" rows="2" style="resize:vertical"></textarea></label>' +
      '<label class="wt-field wt-wide"><span>' + escText(t("trial.negative")) +
      '</span><textarea class="input" data-wt="negative" rows="2" style="resize:vertical"></textarea></label>' +
      '<div class="wt-ab">' +
      '<div class="wt-ab-col"><b>' + escText(t("trial.groupA")) + '</b><div class="wt-grid">' +
      numberField("a", "seed", t("trial.seed"), 1, 0, 9007199254740991) +
      numberField("a", "steps", t("trial.steps"), 20, 1, 150) +
      numberField("a", "cfg", t("trial.cfg"), 7, 0, 30, "0.1") +
      numberField("a", "lora_strength", t("trial.loraStrength"), 1, -4, 4, "0.05") +
      "</div></div>" +
      '<div class="wt-ab-col"><b>' + escText(t("trial.groupB")) + '</b><div class="wt-grid">' +
      numberField("b", "seed", t("trial.seed"), 2, 0, 9007199254740991) +
      numberField("b", "steps", t("trial.steps"), 20, 1, 150) +
      numberField("b", "cfg", t("trial.cfg"), 7, 0, 30, "0.1") +
      numberField("b", "lora_strength", t("trial.loraStrength"), 0.6, -4, 4, "0.05") +
      "</div></div></div></div>" +
      '<div data-wt="out" style="margin-top:10px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px;flex-wrap:wrap">' +
      '<span class="wt-note" role="status" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn" type="button" data-wt="cancel" disabled>' + escText(t("trial.cancel")) + "</button>" +
      '<button class="btn btn-primary" type="button" data-wt="start">' + escText(t("trial.start")) + "</button>" +
      '<button class="btn" type="button" data-wt="close">' + escText(t("common.close")) + "</button></div>";
    if (!document.getElementById("wtStyle")) {
      const css = document.createElement("style");
      css.id = "wtStyle";
      css.textContent = ".wt-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}" +
        ".wt-field{display:flex;flex-direction:column;gap:3px;margin-bottom:6px;font-size:calc(12px * var(--type-scale,1))}" +
        ".wt-field span{color:var(--text-dim)}" +
        ".wt-wide{display:flex}.wt-ab{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:6px}" +
        ".wt-ab-col{border:1px solid var(--border);border-radius:8px;padding:8px}" +
        ".wt-imgs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:8px}" +
        ".wt-img{width:100%;border-radius:8px;border:1px solid var(--border);background:var(--bg-soft,rgba(127,127,127,.08));min-height:80px}" +
        ".wt-dim{color:var(--text-dim)}.wt-low{color:var(--danger,#d9534f)}" +
        ".wt-runs{border:1px solid var(--border);border-radius:8px;padding:7px 9px;margin-bottom:9px}" +
        ".wt-runs summary{cursor:pointer;font-weight:600;font-size:calc(12px * var(--type-scale,1))}" +
        ".wt-runs-hint{font-size:calc(11px * var(--type-scale,1));margin:5px 0 6px}" +
        ".wt-run{display:flex;align-items:center;gap:8px;padding:5px 0;border-top:1px solid var(--border);font-size:calc(12px * var(--type-scale,1))}" +
        ".wt-run:first-child{border-top:0}.wt-run-main{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" +
        ".wt-run .btn{padding:2px 9px;font-size:calc(11px * var(--type-scale,1))}" +
        "@media (max-width:640px){.wt-grid,.wt-ab{grid-template-columns:1fr}}";
      document.head.appendChild(css);
    }
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    form = dlg.querySelector(".wt-scroll");
    out = dlg.querySelector('[data-wt="out"]');
    noteEl = dlg.querySelector(".wt-note");
    runsEl = dlg.querySelector('[data-wt="runs"]');
    mask.addEventListener("click", close);
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
    });
    dlg.querySelector('[data-wt="close"]').onclick = close;
    const startBtn = dlg.querySelector('[data-wt="start"]');
    const cancelBtn = dlg.querySelector('[data-wt="cancel"]');
    startBtn.onclick = () => start(startBtn, cancelBtn);
    cancelBtn.onclick = async () => {
      let res = {};
      try { res = asJson(await api.call("trial_cancel")); } catch (_) {}
      note(res.msg || t("trial.finished"), !res.ok);
    };
    note(t("trial.note"));
    loadRuns();
  }

  function statusLabel(status, active) {
    if (status === "running" && !active) return t("trial.interrupted");
    return t({ running: "trial.stateRunning", done: "trial.stateDone",
      failed: "trial.stateFailed", cancelled: "trial.stateCancelled" }[status] ||
      "trial.stateRunning");
  }

  async function loadRuns() {
    if (!runsEl) return;
    const listEl = runsEl.querySelector('[data-wt="runs-list"]');
    if (!listEl) return;
    let data = {};
    try { data = asJson(await api.call("trial_runs")); }
    catch (e) { data = { ok: false, msg: String((e && e.message) || e) }; }
    if (!runsEl) return;
    if (!data.ok) {
      listEl.innerHTML = '<div class="wt-low">' +
        escText(data.msg || t("trial.loadRunsFailed")) + "</div>";
      return;
    }
    const rows = Array.isArray(data.rows) ? data.rows.slice(0, 6) : [];
    if (!rows.length) {
      listEl.innerHTML = '<div class="wt-dim">' + escText(t("trial.noRuns")) + "</div>";
      return;
    }
    listEl.innerHTML = rows.map((row) => {
      const id = String(row.id || "");
      const status = String(row.status || "running");
      const active = !!data.running;
      const canResume = status !== "done" && !active;
      const shared = row.shared || {};
      const checkpoint = String(shared.checkpoint || row.model || "");
      const when = row.created_at ? new Date(Number(row.created_at) * 1000).toLocaleString() : "";
      const badge = status === "done" ? "ok" : (status === "failed" ? "warn" : "dim");
      return '<div class="wt-run"><span class="appst-badge ' + badge + '">' +
        escText(statusLabel(status, active)) + '</span><span class="wt-run-main" title="' +
        escText(checkpoint) + '">' + escText(checkpoint || id) +
        (when ? ' · <span class="wt-dim">' + escText(when) + "</span>" : "") +
        "</span>" + (canResume ? '<button class="btn" type="button" data-wt-resume="' +
          escText(id) + '">' + escText(t("trial.resume")) + "</button>" : "") + "</div>";
    }).join("");
    listEl.querySelectorAll("[data-wt-resume]").forEach((btn) => {
      btn.onclick = () => resume(btn.dataset.wtResume, btn);
    });
  }

  async function resume(id, btn) {
    if (busy || !dlg) return;
    const startBtn = dlg.querySelector('[data-wt="start"]');
    const cancelBtn = dlg.querySelector('[data-wt="cancel"]');
    busy = true;
    if (btn) btn.disabled = true;
    if (startBtn) startBtn.disabled = true;
    out.innerHTML = '<div class="wt-dim">' + escText(t("trial.starting")) + "</div>";
    let started = {};
    try { started = asJson(await api.call("trial_resume", id)); }
    catch (e) { started = { ok: false, msg: String((e && e.message) || e) }; }
    if (!started.ok) {
      busy = false;
      if (startBtn) startBtn.disabled = false;
      note(started.msg || t("trial.resumeFailed"), true);
      out.innerHTML = '<div class="wt-low">' +
        escText(started.msg || t("trial.resumeFailed")) + "</div>";
      loadRuns();
      return;
    }
    trialId = started.id || id;
    if (cancelBtn) cancelBtn.disabled = false;
    note(t("trial.resumed", { id: trialId }));
    poll(started);
    loadRuns();
  }

  function value(key) {
    const el = form && form.querySelector('[data-wt="' + key + '"]');
    return el ? String(el.value || "").trim() : "";
  }
  function intValue(key, fallback) {
    const n = Number(value(key));
    return Number.isFinite(n) ? n : fallback;
  }
  function variantPayload(a, b, count) {
    if (count <= 2) return undefined;
    const labels = ["a", "b", "c", "d"];
    const out = [];
    for (let index = 0; index < count; index++) {
      const frac = index / (count - 1);
      out.push({
        label: labels[index],
        seed: index === 0 ? a.seed : (index === count - 1 ? b.seed : a.seed + index),
        steps: Math.round(a.steps + (b.steps - a.steps) * frac),
        cfg: Math.round((a.cfg + (b.cfg - a.cfg) * frac) * 100) / 100,
        lora_strength: Math.round((a.lora_strength + (b.lora_strength - a.lora_strength) * frac) * 1000) / 1000,
      });
    }
    return out;
  }

  async function start(btn, cancelBtn) {
    if (busy) return;
    const a = { seed: intValue("a.seed", 1), steps: intValue("a.steps", 20),
                cfg: intValue("a.cfg", 7), lora_strength: intValue("a.lora_strength", 1) };
    const b = { seed: intValue("b.seed", 2), steps: intValue("b.steps", 20),
                cfg: intValue("b.cfg", 7), lora_strength: intValue("b.lora_strength", 0.6) };
    const count = Math.max(2, Math.min(4, intValue("group_count", 2)));
    const payload = {
      path: value("path"), checkpoint: value("checkpoint"), lora_name: value("lora_name"),
      base_url: value("base_url"), sampler: value("sampler") || "euler",
      scheduler: value("scheduler") || "normal",
      positive: value("positive"), negative: value("negative"),
      width: intValue("width", 512), height: intValue("height", 512),
      a, b,
    };
    const variants = variantPayload(a, b, count);
    if (variants) payload.variants = variants;
    if (!payload.checkpoint) { note(t("trial.checkpointRequired"), true); return; }
    runningTrialPath = activeTrialPath = payload.path || activeTrialPath;
    busy = true;
    btn.disabled = true;
    cancelBtn.disabled = false;
    out.innerHTML = '<div class="wt-dim">' + escText(t("trial.starting")) + "</div>";
    let started = {};
    try { started = asJson(await api.call("trial_start", payload)); }
    catch (e) { started = { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
    if (!started.ok) {
      busy = false; btn.disabled = false; cancelBtn.disabled = true;
      out.innerHTML = '<div class="wt-low">' + escText(started.msg || t("trial.startFailed")) + "</div>";
      return;
    }
    trialId = started.id;
    note(t("trial.submitted", { id: trialId }) +
      (started.devices && started.devices.length ? " · " + started.devices.join(" / ") : ""));
    poll(started);
  }

  function poll(started) {
    stopPoll();
    const mine = token;
    const tick = async () => {
      if (mine !== token || !dlg) { stopPoll(); return; }
      let data = {};
      try { data = asJson(await api.call("trial_status", trialId)); } catch (_) { return; }
      if (mine !== token || !dlg) { stopPoll(); return; }
      if (!data.ok) {
        stopPoll();
        out.innerHTML = '<div class="wt-low">' + escText(data.msg || t("trial.statusFailed")) + "</div>";
        return;
      }
      render(data);
      if (!data.running) {
        stopPoll();
        busy = false;
        const startBtn = dlg && dlg.querySelector('[data-wt="start"]');
        const cancelBtn = dlg && dlg.querySelector('[data-wt="cancel"]');
        if (startBtn) startBtn.disabled = false;
        if (cancelBtn) cancelBtn.disabled = true;
        const record = data.record || {};
        note(record.status === "done" ? t("trial.completed") : (record.error || t("trial.finished")),
          record.status !== "done");
        if (record.status === "done") {
          const donePath = record.model || runningTrialPath || activeTrialPath;
          if (donePath && window.CFTModelTrial) window.CFTModelTrial.markDone(donePath);
          say(t("trial.doneToast"));
        }
        loadRuns();
      }
    };
    timer = setInterval(tick, 900);
    tick();
  }

  function paramsText(params) {
    if (!params) return "";
    return [t("trial.seed") + " " + params.seed, t("trial.steps") + " " + params.steps,
      t("trial.cfg") + " " + params.cfg, t("trial.loraStrength") + " " + params.lora_strength].join(" · ");
  }

  function render(data) {
    const record = data.record || {};
    const params = record.params || {};
    const shared = record.shared || {};
    const status = record.status || "running";
    const stateKey = { running: "trial.stateRunning", done: "trial.stateDone",
      failed: "trial.stateFailed", cancelled: "trial.stateCancelled" }[status];
    out.innerHTML =
      '<div class="wt-row" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
      "<b>" + escText(t("trial.status", { status: stateKey ? t(stateKey) : status })) + "</b>" +
      '<span class="wt-dim">' + escText(t("trial.stageLine", { stage: record.stage || "—" })) + "</span>" +
      (record.error ? '<span class="wt-low">' + escText(record.error) + "</span>" : "") + "</div>" +
      '<div class="wt-dim">' + escText([shared.checkpoint, shared.lora_name].filter(Boolean).join(" + ")) + "</div>" +
      (() => {
        const labels = ((record.variants || []).map((item) => item.label).filter(Boolean));
        const cols = labels.length ? labels : ["a", "b"];
        return '<div class="wt-imgs" style="grid-template-columns:repeat(' + cols.length +
          ',minmax(0,1fr))">' + cols.map((label) => {
            const names = (record.images || {})[label] || [];
            const group = t("trial.group" + label.toUpperCase());
            return "<div><div><b>" + escText(group) + "</b> · " +
              escText(paramsText(params[label])) + "</div>" +
              (names.length ? names.map((name) =>
                '<img class="wt-img" data-wt-img="' + escText(label + "/" + name) + '" alt="' +
                escText(t("trial.outputAlt", { group })) + '">').join("")
                : '<div class="wt-dim" style="min-height:80px">' + escText(t("trial.waiting")) + "</div>") + "</div>";
          }).join("") + "</div>";
      })();
    out.querySelectorAll("[data-wt-img]").forEach((img) => {
      const [label, name] = img.dataset.wtImg.split("/");
      loadImage(img, label, name);
    });
  }

  async function loadImage(img, label, name) {
    if (img.dataset.loaded === "1") return;
    img.dataset.loaded = "1";
    let data = {};
    try { data = asJson(await api.call("trial_image", trialId, name)); } catch (_) {}
    if (data.ok && data.dataUri) img.src = data.dataUri;
    else img.dataset.loaded = "";
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("#mmTrial");
    if (!button) return;
    const row = (typeof state !== "undefined" && Array.isArray(state.display) && state.display[0]) || null;
    open(row && row.path, button);
  });
  window.CFTWorkflowTrial = { open, close };
})();
