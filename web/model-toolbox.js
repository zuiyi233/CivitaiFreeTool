/* 模型工具箱：补全信息 / 安全扫描 / 冲突归一 / 版本谱系 / 冷热分层 / 兼容矩阵 / 模型包 / 对比。
 * 计划只读；回收站与归档复用既有确认链路（mm_dedupe_delete / model_archive_apply）。 */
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
    try { return new Date(n * 1000).toLocaleDateString(); } catch (_) { return String(n); }
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  const rows = () => (typeof state !== "undefined" && Array.isArray(state.models) ? state.models : []);
  const weights = () => rows().filter((r) => /\.(safetensors|ckpt|pt|pth|bin|gguf|sft)$/i.test(String(r.path || "")));

  const TABS = [
    ["enrich", "补全信息"], ["safety", "安全扫描"], ["conflicts", "冲突归一"],
    ["lineage", "版本谱系"], ["cold", "冷热分层"], ["compat", "兼容矩阵"],
    ["pack", "模型包"], ["compare", "对比"], ["identify", "反查"], ["rules", "规则整理"],
    ["automation", "自动化"], ["consistency", "一致性"],
  ];

  let dlg = null, mask = null, body = null, noteEl = null, active = "enrich", opener = null;
  let timer = 0, token = 0;

  function stopPoll() {
    if (timer) { clearInterval(timer); timer = 0; }
  }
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
    try { return asJson(await api.call("mm_toolbox", action, payload || {})); }
    catch (e) { return { ok: false, msg: "后端未响应：" + ((e && e.message) || e) }; }
  }
  async function refreshRows() {
    try {
      const data = asJson(await api.call("get_scan_rows"));
      const list = Array.isArray(data) ? data : asJson(data);
      if (Array.isArray(list) && list.length && typeof state !== "undefined") {
        state.models = list;
        if (typeof window.applyMmFilter === "function") window.applyMmFilter();
      }
    } catch (_) { /* 列表刷新失败不影响结果展示 */ }
  }
  function note(text, isError) {
    if (!noteEl) return;
    noteEl.textContent = text || "";
    noteEl.style.color = isError ? "var(--danger, #d9534f)" : "var(--text-dim)";
  }
  const shell = (inner) => '<div class="mt-body-inner">' + inner + "</div>";

  function close() {
    stopPoll();
    token += 1;
    if (mask) { mask.remove(); mask = null; }
    if (dlg) { dlg.remove(); dlg = null; }
    body = null; noteEl = null;
    if (opener && typeof opener.focus === "function") { try { opener.focus(); } catch (_) {} }
    opener = null;
  }

  function open(from) {
    if (dlg) { dlg.scrollIntoView(); return; }
    opener = from || document.activeElement;
    token += 1;
    mask = document.createElement("div");
    mask.className = "rd-mask";
    mask.dataset.aiOverlay = "1";
    dlg = document.createElement("div");
    dlg.className = "rename-dialog model-toolbox";
    dlg.dataset.aiOverlay = "1";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.style.width = "760px";
    dlg.style.maxWidth = "calc(100vw - 32px)";
    dlg.innerHTML =
      '<div class="rd-title">模型工具箱</div>' +
      '<div class="mt-tabs" role="tablist" aria-label="模型工具箱">' + TABS.map(([key, label]) =>
        '<button class="btn mt-tab" type="button" role="tab" data-mt-tab="' + key + '">' +
        escText(key === "automation" ? t("toolbox.tabAutomation") : label) + "</button>").join("") +
      "</div>" +
      '<div class="mt-body" style="max-height:56vh;overflow:auto;padding:2px 2px 8px"></div>' +
      '<div class="rd-actions" style="align-items:center;gap:10px">' +
      '<span class="mt-note" style="flex:1;min-width:0;font-size:calc(12px * var(--type-scale,1));color:var(--text-dim)"></span>' +
      '<button class="btn btn-primary" type="button" data-mt-close>' + escText(t("common.close")) + '</button></div>';
    if (!document.getElementById("mtStyle")) {
      const css = document.createElement("style");
      css.id = "mtStyle";
      css.textContent = ".mt-tabs{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 10px}" +
        ".mt-tab{font-size:calc(12px * var(--type-scale,1));padding:4px 10px}" +
        ".mt-error{color:var(--danger,#d9534f)}.model-toolbox .rd-actions{border-top:1px solid var(--border);padding-top:10px}" +
        ".mt-badge{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--border);font-size:calc(11px * var(--type-scale,1))}" +
        ".mt-line{display:flex;gap:8px;align-items:flex-start;padding:4px 0;border-bottom:1px solid var(--border);word-break:break-all}" +
        ".mt-grow{flex:1;min-width:0}";
      document.head.appendChild(css);
    }
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    dlg.tabIndex = -1;
    try { dlg.focus(); } catch (_) {}
    body = dlg.querySelector(".mt-body");
    noteEl = dlg.querySelector(".mt-note");
    mask.addEventListener("click", close);
    dlg.querySelector("[data-mt-close]").onclick = close;
    dlg.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); return; }
      const tabs = [...dlg.querySelectorAll("[data-mt-tab]")];
      const index = tabs.indexOf(document.activeElement);
      if (index < 0) return;
      let next = -1;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        event.preventDefault();
        show(tabs[next].dataset.mtTab);
        const target = dlg && dlg.querySelector('[data-mt-tab="' + tabs[next].dataset.mtTab + '"]');
        if (target) target.focus();
      }
    });
    dlg.querySelectorAll("[data-mt-tab]").forEach((btn) => {
      btn.addEventListener("click", () => show(btn.dataset.mtTab));
    });
    show("enrich");
  }

  function show(key) {
    if (!dlg) return;
    active = TABS.some(([k]) => k === key) ? key : "enrich";
    stopPoll();
    dlg.querySelectorAll("[data-mt-tab]").forEach((btn) => {
      const on = btn.dataset.mtTab === active;
      btn.classList.toggle("btn-primary", on);
      btn.setAttribute("aria-selected", String(on));
      btn.setAttribute("tabindex", on ? "0" : "-1");
    });
    body.innerHTML = '<div style="color:var(--text-dim);padding:10px">' + escText(t("common.loading")) + '</div>';
    note("");
    const render = {
      enrich: renderEnrich, safety: renderSafety, conflicts: renderConflicts,
      lineage: renderLineage, cold: renderCold, compat: renderCompat,
      pack: renderPack, compare: renderCompare, identify: renderIdentify, rules: renderRules,
      automation: renderAutomation, consistency: renderConsistency,
    }[active];
    if (render) render();
  }

  function progressLine(p) {
    const total = Number(p.total || 0), done = Number(p.done || 0);
    const pct = total ? Math.min(100, Math.round(100 * done / total)) : 0;
    return '<div style="margin-top:10px"><b>' + escText(p.msg || "处理中…") +
      "</b> <span style='color:var(--text-dim)'>" + done + " / " + total + "（" + pct + "%）</span>" +
      '<div style="height:6px;border-radius:3px;background:var(--surface2);margin-top:6px;overflow:hidden">' +
      '<div style="height:100%;width:' + pct + '%;background:var(--ef-yellow,#e8c34a);transition:width .2s"></div></div></div>';
  }

  /* ---------------- 补全信息 ---------------- */
  async function renderEnrich() {
    const mine = token;
    const st = await call("status");
    if (mine !== token || !dlg) return;
    if (!st.ok) { body.innerHTML = shell('<div class="mt-error">' + escText(st.msg || "状态读取失败") + "</div>"); return; }
    body.innerHTML = shell(
      "<div>权重 <b>" + st.weights + "</b> 个 · 已有元数据 <b>" + st.with_metadata +
      "</b> · 待补全 <b>" + st.missing_metadata + "</b> · 内容哈希 <b>" + st.hashed + "</b></div>" +
      '<div style="color:var(--text-dim);margin-top:6px">只写侧车（.civitai.info），不改模型字节；需要能连 C 站。</div>' +
      '<div style="display:flex;gap:8px;margin-top:12px"><button class="btn btn-primary" data-en="start">开始补全</button>' +
      '<button class="btn" data-en="stop" hidden>停止</button></div>' +
      '<div data-en="progress"></div>');
    const prog = body.querySelector('[data-en="progress"]');
    const startBtn = body.querySelector('[data-en="start"]');
    const stopBtn = body.querySelector('[data-en="stop"]');
    const showResult = (result) => {
      if (!result) return;
      const errs = (result.errors || []).slice(0, 10).map((e) =>
        '<div style="color:var(--text-dim)">· ' + escText(e.file) + "：" + escText(e.msg) + "</div>").join("");
      prog.innerHTML = '<div style="margin-top:10px">已补全 <b>' + (result.found || 0) +
        "</b> · 未收录 <b>" + (result.missing || 0) + "</b> · 失败 <b>" + (result.failed || 0) +
        "</b>" + (result.cancelled ? " · 已停止" : "") + "</div>" + errs;
    };
    const beginPoll = () => {
      poll((p) => { prog.innerHTML = progressLine(p); },
        (p) => {
          if (mine !== token || !dlg) return;
          startBtn.hidden = false; stopBtn.hidden = true;
          showResult(p.result);
          note("补全结束");
          refreshRows();
        });
    };
    startBtn.onclick = async () => {
      startBtn.hidden = true; stopBtn.hidden = false;
      note("正在补全…");
      const targets = await call("enrich_targets", { only_missing: true });
      if (!targets.ok) { startBtn.hidden = false; stopBtn.hidden = true; note(targets.msg, true); return; }
      if (!targets.total) { startBtn.hidden = false; stopBtn.hidden = true; note("没有待补全的模型"); return; }
      const started = await call("enrich_start", { only_missing: true });
      if (!started.ok) { startBtn.hidden = false; stopBtn.hidden = true; note(started.msg, true); return; }
      beginPoll();
    };
    stopBtn.onclick = async () => { await call("enrich_stop"); note("已请求停止，当前文件处理完后结束"); };
    let p = null;
    try { p = asJson(await api.call("get_mm_progress")); } catch (_) { p = null; }
    if (p && p.running && p.operation === "enrich") {
      startBtn.hidden = true; stopBtn.hidden = false;
      prog.innerHTML = progressLine(p);
      beginPoll();
    }
  }

  /* ---------------- 安全扫描 ---------------- */
  async function renderSafety() {
    body.innerHTML = shell(
      '<div style="color:var(--text-dim)">只读 safetensors 头与 pickle 前缀；不算哈希、不联网、不自动删除。</div>' +
      '<div style="margin-top:12px"><button class="btn btn-primary" data-sf="scan">开始扫描</button></div>' +
      '<div data-sf="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-sf="out"]');
    const scanBtn = body.querySelector('[data-sf="scan"]');
    const renderResult = (result) => {
      if (!result || !result.ok) { out.innerHTML = '<div class="mt-error">' + escText((result || {}).msg || "扫描失败") + "</div>"; return; }
      const c = result.counts || {};
      const bad = (result.files || []).filter((f) => f.level === "bad" || f.level === "warn");
      const list = bad.slice(0, 80).map((f) =>
        '<div style="display:flex;gap:8px;padding:4px 0;border-bottom:1px solid var(--border)">' +
        '<b style="flex:0 0 46px;color:' + (f.level === "bad" ? "var(--danger,#d9534f)" : "var(--ef-yellow,#e8c34a)") + '">' +
        escText(f.level) + "</b><span style='flex:1;min-width:0;word-break:break-all'>" + escText(f.path) +
        '<div style="color:var(--text-dim)">' + escText((f.issues || [])[0] || "") + "</div></span></div>").join("");
      const marks = {};
      (result.files || []).forEach((f) => {
        marks[String(f.path || "").replace(/\\/g, "/").toLowerCase()] = f.level;
      });
      let changed = false;
      if (typeof state !== "undefined" && Array.isArray(state.models)) {
        state.models.forEach((r) => {
          const lv = marks[String(r.path || "").replace(/\\/g, "/").toLowerCase()];
          if (lv === "bad" || lv === "warn") { if (r.risk !== lv) { r.risk = lv; changed = true; } }
          else if (r.risk) { delete r.risk; changed = true; }
        });
      }
      if (changed && typeof window.applyMmFilter === "function") window.applyMmFilter();
      out.innerHTML = "<div>正常 <b>" + (c.good || 0) + "</b> · 注意 <b>" + (c.warn || 0) +
        "</b> · 异常 <b>" + (c.bad || 0) + "</b> · 未知 <b>" + (c.unknown || 0) + "</b>（共检查 " +
        (result.checked || 0) + " 个）</div>" +
        (list || '<div style="color:var(--text-dim);margin-top:8px">没有发现需要注意的项。</div>') +
        (bad.length > 80 ? '<div style="color:var(--text-dim)">……共 ' + bad.length + " 条</div>" : "");
    };
    scanBtn.onclick = async () => {
      scanBtn.disabled = true;
      out.innerHTML = '<div style="color:var(--text-dim)">扫描中…</div>';
      const started = await call("risk_scan");
      if (!started.ok) { scanBtn.disabled = false; renderResult(started); return; }
      poll((p) => { out.innerHTML = progressLine(p); },
        (p) => { scanBtn.disabled = false; renderResult(p.result); note("扫描结束"); });
    };
    let p = null;
    try { p = asJson(await api.call("get_mm_progress")); } catch (_) { p = null; }
    if (p && p.running && p.operation === "risk") {
      scanBtn.disabled = true;
      out.innerHTML = progressLine(p);
      poll((x) => { out.innerHTML = progressLine(x); },
        (x) => { scanBtn.disabled = false; renderResult(x.result); note("扫描结束"); });
    }
  }

  /* ---------------- 冲突归一 ---------------- */
  async function renderConflicts() {
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<span>保留策略</span><select class="input" data-cf="strategy" style="width:180px">' +
      '<option value="keep_shallow">路径最浅</option><option value="keep_largest">体积最大</option>' +
      '<option value="keep_newest">修改时间最新</option></select>' +
      '<button class="btn btn-primary" data-cf="plan">生成计划</button></div>' +
      '<div data-cf="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-cf="out"]');
    const strategy = body.querySelector('[data-cf="strategy"]');
    const planBtn = body.querySelector('[data-cf="plan"]');
    let plan = null;
    planBtn.onclick = async () => {
      planBtn.disabled = true;
      out.innerHTML = '<div style="color:var(--text-dim)">正在比较同名冲突…</div>';
      plan = await call("conflicts_plan", { strategy: strategy.value });
      planBtn.disabled = false;
      if (!plan.ok) { out.innerHTML = '<div class="mt-error">' + escText(plan.msg || "计划失败") + "</div>"; return; }
      if (!(plan.groups || []).length) {
        out.innerHTML = '<div style="color:var(--text-dim)">没有可归一的冲突组。' +
          ((plan.warnings || [])[0] ? escText(plan.warnings[0]) : "") + "</div>";
        return;
      }
      out.innerHTML = (plan.warnings || []).map((w) => '<div style="color:var(--text-dim)">' + escText(w) + "</div>").join("") +
        plan.groups.map((g, i) =>
          '<div style="padding:8px 0;border-bottom:1px solid var(--border)">' +
          '<label style="display:flex;gap:8px;align-items:flex-start"><input type="checkbox" data-cf-group="' + i + '">' +
          "<span style='flex:1;min-width:0'><b>" + escText(g.label) + "</b> · " + escText(g.kind) + " · " +
          escText(g.severity) + (g.need_review ? ' <span style="color:var(--danger,#d9534f)">需逐组确认</span>' : "") +
          '<div style="color:var(--text-dim)">保留：' + escText(g.keep.path) + "</div>" +
          '<div style="color:var(--text-dim)">移入回收站 ' + (g.remove || []).length + " 个 · " +
          fmtSize(g.bytes) + "</div></span></label></div>").join("") +
        '<div style="display:flex;gap:8px;margin-top:12px"><button class="btn" data-cf="trash">移入回收站…</button></div>';
      const trashBtn = out.querySelector('[data-cf="trash"]');
      trashBtn.onclick = async () => {
        if (trashBtn.dataset.armed !== "1") {
          trashBtn.dataset.armed = "1";
          trashBtn.textContent = "再次点击确认清理";
          return;
        }
        const paths = [];
        out.querySelectorAll("[data-cf-group]").forEach((box) => {
          if (box.checked) (plan.groups[Number(box.dataset.cfGroup)].remove || []).forEach((p) => paths.push(p.path));
        });
        if (!paths.length) { note("没有勾选任何组", true); return; }
        trashBtn.disabled = true;
        const started = asJson(await api.call("mm_dedupe_delete", paths));
        if (!started.ok) { trashBtn.disabled = false; note(started.msg || "清理未开始", true); return; }
        note("正在移入回收站…");
        poll((p) => note(p.msg || "正在移入回收站…"),
          (p) => { note((p && p.msg) || "清理结束"); refreshRows(); show("conflicts"); });
      };
    };
  }

  /* ---------------- 版本谱系 ---------------- */
  async function renderLineage() {
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span>保留最新</span>' +
      '<input class="input" type="number" min="0" max="50" value="2" data-lg="keep" style="width:90px">' +
      '<span>个版本</span><button class="btn btn-primary" data-lg="plan">生成谱系</button></div>' +
      '<div style="color:var(--text-dim);margin-top:6px">候选项默认不勾选；归档只移动、可在归档清单恢复。</div>' +
      '<div data-lg="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-lg="out"]');
    const keep = body.querySelector('[data-lg="keep"]');
    const planBtn = body.querySelector('[data-lg="plan"]');
    let plan = null;
    planBtn.onclick = async () => {
      planBtn.disabled = true;
      out.innerHTML = '<div style="color:var(--text-dim)">正在归并版本…</div>';
      plan = await call("lineage", { keep: Number(keep.value || 2), mode: "archive" });
      planBtn.disabled = false;
      if (!plan.ok) { out.innerHTML = '<div class="mt-error">' + escText(plan.msg || "谱系生成失败") + "</div>"; return; }
      if (!(plan.groups || []).length) {
        out.innerHTML = '<div style="color:var(--text-dim)">' + escText((plan.warnings || [])[0] || "没有可整理的谱系") + "</div>";
        return;
      }
      out.innerHTML = plan.groups.map((g, i) =>
        '<div style="padding:8px 0;border-bottom:1px solid var(--border)"><b>' + escText(g.name) +
        "</b> <span style='color:var(--text-dim)'>model " + escText(g.model_id) + " · " + fmtSize(g.bytes) + "</span>" +
        (g.versions || []).map((v) => '<div style="color:var(--text-dim);margin-left:10px">' +
          (v.keep ? "保留 " : "候选 ") + escText(v.version_name || ("version " + v.version_id)) +
          " · " + fmtSize(v.size) + "</div>").join("") +
        '<div style="margin-left:10px;margin-top:4px">' + (g.candidates || []).map((c) =>
          '<label style="display:block;color:var(--text-dim)"><input type="checkbox" data-lg-file="' +
          i + '|' + escText(c.path) + '"> ' + escText(c.name) + " · " + fmtSize(c.size) + "</label>").join("") +
        "</div></div>").join("") +
        '<div style="margin-top:12px"><button class="btn" data-lg="archive">归档勾选的旧版本…</button></div>';
      const archiveBtn = out.querySelector('[data-lg="archive"]');
      archiveBtn.onclick = async () => {
        if (archiveBtn.dataset.armed !== "1") {
          archiveBtn.dataset.armed = "1";
          archiveBtn.textContent = "再次点击确认归档";
          return;
        }
        const paths = [];
        out.querySelectorAll("[data-lg-file]").forEach((box) => {
          if (box.checked) paths.push(box.dataset.lgFile.split("|").slice(1).join("|"));
        });
        if (!paths.length) { note("没有勾选旧版本", true); return; }
        archiveBtn.disabled = true;
        const result = asJson(await api.call("model_archive_apply", paths, true));
        if (!result.ok) { archiveBtn.disabled = false; note(result.msg || "归档失败", true); return; }
        say(result.msg || "已归档");
        refreshRows();
        show("lineage");
      };
    };
  }

  /* ---------------- 冷热分层 ---------------- */
  async function renderCold() {
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<span>超过</span><input class="input" type="number" min="0" value="180" data-cl="days" style="width:90px">' +
      '<span>天未用且大于</span><input class="input" type="number" min="0" step="0.5" value="1" data-cl="gb" style="width:90px">' +
      '<span>GB</span><button class="btn btn-primary" data-cl="plan">分析</button></div>' +
      '<div style="color:var(--text-dim);margin-top:6px">有引用但无时间的模型视为热模型，不进入候选；归档走归档目录，可恢复。</div>' +
      '<div data-cl="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-cl="out"]');
    const planBtn = body.querySelector('[data-cl="plan"]');
    let plan = null;
    planBtn.onclick = async () => {
      planBtn.disabled = true;
      out.innerHTML = '<div style="color:var(--text-dim)">正在统计使用画像…</div>';
      plan = await call("cold", {
        days: Number(body.querySelector('[data-cl="days"]').value || 180),
        min_size_gb: Number(body.querySelector('[data-cl="gb"]').value || 1),
      });
      planBtn.disabled = false;
      if (!plan.ok) { out.innerHTML = '<div class="mt-error">' + escText(plan.msg || "分析失败") + "</div>"; return; }
      if (!(plan.items || []).length) {
        out.innerHTML = '<div style="color:var(--text-dim)">' + escText((plan.warnings || [])[0] || "没有冷模型") + "</div>";
        return;
      }
      out.innerHTML = '<div>候选 <b>' + plan.count + "</b> 个 · 可释放 <b>" + fmtSize(plan.bytes) + "</b></div>" +
        plan.items.map((item, i) => '<label style="display:flex;gap:8px;padding:5px 0;border-bottom:1px solid var(--border)">' +
          '<input type="checkbox" data-cl-item="' + escText(item.path) + '">' +
          "<span style='flex:1;min-width:0;word-break:break-all'>" + escText(item.name) +
          '<span style="color:var(--text-dim)"> · ' + fmtSize(item.size) + " · " + item.days + " 天前</span></span></label>").join("") +
        '<div style="margin-top:12px"><button class="btn" data-cl="archive">归档勾选的冷模型…</button></div>';
      const archiveBtn = out.querySelector('[data-cl="archive"]');
      archiveBtn.onclick = async () => {
        if (archiveBtn.dataset.armed !== "1") {
          archiveBtn.dataset.armed = "1";
          archiveBtn.textContent = "再次点击确认归档";
          return;
        }
        const paths = [...out.querySelectorAll("[data-cl-item]")].filter((b) => b.checked)
          .map((b) => b.dataset.clItem);
        if (!paths.length) { note("没有勾选冷模型", true); return; }
        archiveBtn.disabled = true;
        const result = asJson(await api.call("model_archive_apply", paths, true));
        if (!result.ok) { archiveBtn.disabled = false; note(result.msg || "归档失败", true); return; }
        say(result.msg || "已归档");
        refreshRows();
        show("cold");
      };
    };
  }

  /* ---------------- 兼容矩阵 ---------------- */
  async function renderCompat() {
    body.innerHTML = shell(
      '<div style="color:var(--text-dim)">按底模家族统计库内分布；目录名显式写了别的家族才提示，不移动文件。</div>' +
      '<div style="margin-top:12px"><button class="btn btn-primary" data-mx="run">生成矩阵</button></div>' +
      '<div data-mx="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-mx="out"]');
    body.querySelector('[data-mx="run"]').onclick = async () => {
      out.innerHTML = '<div style="color:var(--text-dim)">统计中…</div>';
      const r = await call("compat");
      if (!r.ok) { out.innerHTML = '<div class="mt-error">' + escText(r.msg || "矩阵生成失败") + "</div>"; return; }
      out.innerHTML = (r.families || []).map((f) =>
        '<div style="display:flex;gap:10px;padding:6px 0;border-bottom:1px solid var(--border)">' +
        '<b style="flex:0 0 110px">' + escText(f.family) + "</b><span style='flex:1'>" + f.count +
        ' 个 · ' + fmtSize(f.bytes) + '<span style="color:var(--text-dim)">' +
        (f.dirs || []).slice(0, 4).map((d) => " " + escText(d.dir) + "(" + d.count + ")").join("") +
        "</span></span></div>").join("") +
        ((r.mismatches || []).length ? '<div style="margin-top:10px"><b>目录家族不一致</b>' +
          r.mismatches.map((m) => '<div style="color:var(--text-dim);word-break:break-all">· ' +
            escText(m.name) + "：" + escText(m.reason) + "</div>").join("") + "</div>" : "");
      if (!(r.families || []).length) out.innerHTML = '<div style="color:var(--text-dim)">没有权重文件。</div>';
    };
  }

  /* ---------------- 模型包 ---------------- */
  function browserDownload(text, filename) {
    const blob = new Blob([text], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = filename || "model-pack.json";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }
  async function renderPack() {
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn btn-primary" data-pk="export">导出当前库清单</button>' +
      '<button class="btn" data-pk="import">导入清单…</button><input type="file" accept=".json" data-pk="file" hidden></div>' +
      '<div style="color:var(--text-dim);margin-top:6px">清单只含文件名/SHA256/C 站 ID 与触发词，不含本机路径；导入只匹配，不下载。</div>' +
      '<div data-pk="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-pk="out"]');
    const file = body.querySelector('[data-pk="file"]');
    body.querySelector('[data-pk="export"]').onclick = async () => {
      out.innerHTML = '<div style="color:var(--text-dim)">正在生成…</div>';
      const exported = await call("pack_export", {});
      if (!exported.ok) { out.innerHTML = '<div class="mt-error">' + escText(exported.msg || "导出失败") + "</div>"; return; }
      let saved = null;
      try { saved = asJson(await api.call("save_recipe_file", exported.json_text, exported.filename, "json")); }
      catch (_) { saved = { browser: true }; }
      if (saved && saved.ok) { out.innerHTML = '<div>已保存：' + escText(saved.path || saved.msg || "") + "</div>"; return; }
      if (saved && saved.browser) { browserDownload(exported.json_text, exported.filename); out.innerHTML = '<div>浏览器模式：已交给浏览器下载。</div>'; return; }
      out.innerHTML = '<div style="color:var(--text-dim)">' + escText((saved && saved.msg) || "已取消保存") + "</div>";
    };
    body.querySelector('[data-pk="import"]').onclick = () => file.click();
    file.onchange = async () => {
      const picked = file.files && file.files[0];
      if (!picked) return;
      const text = await picked.text();
      const plan = await call("pack_import", { text });
      if (!plan.ok) { out.innerHTML = '<div class="mt-error">' + escText(plan.msg || "清单无效") + "</div>"; return; }
      out.innerHTML = "<div>匹配 <b>" + (plan.matched || []).length + "</b> · 缺失 <b>" +
        (plan.missing || []).length + "</b> · 歧义 <b>" + (plan.conflicts || []).length + "</b></div>" +
        (plan.matched || []).map((m) => '<div style="color:var(--text-dim);word-break:break-all">· 已匹配 ' +
          escText(m.name) + "（" + escText(m.match) + "）</div>").join("") +
        (plan.missing || []).map((m) => '<div style="color:var(--text-dim);word-break:break-all">· 缺失 ' +
          escText(m.name) + (m.url ? ' <a href="' + escText(m.url) + '" target="_blank" rel="noreferrer">C 站</a>' : "") + "</div>").join("") +
        (plan.conflicts || []).map((m) => '<div style="color:var(--text-dim);word-break:break-all">· 多个本地匹配 ' +
          escText(m.name) + "</div>").join("");
    };
  }

  /* ---------------- 对比 ---------------- */
  async function renderCompare() {
    const list = weights().slice(0, 2000);
    if (list.length < 2) {
      body.innerHTML = shell('<div style="color:var(--text-dim)">需要至少两个模型才能对比。</div>');
      return;
    }
    const options = list.map((r) => '<option value="' + escText(r.path) + '">' +
      escText(r.civitai_name || r.name) + "</option>").join("");
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<select class="input" data-cp="a" style="flex:1;min-width:200px">' + options + "</select>" +
      '<span style="color:var(--text-dim)">vs</span>' +
      '<select class="input" data-cp="b" style="flex:1;min-width:200px">' + options + "</select>" +
      '<button class="btn btn-primary" data-cp="run">对比</button></div>' +
      '<div data-cp="out" style="margin-top:10px"></div>');
    const aSel = body.querySelector('[data-cp="a"]');
    const bSel = body.querySelector('[data-cp="b"]');
    bSel.selectedIndex = 1;
    const out = body.querySelector('[data-cp="out"]');
    body.querySelector('[data-cp="run"]').onclick = async () => {
      if (aSel.value === bSel.value) { note("请选择两个不同的模型", true); return; }
      out.innerHTML = '<div style="color:var(--text-dim)">对比中…</div>';
      const r = await call("compare", { paths: [aSel.value, bSel.value] });
      if (!r.ok) { out.innerHTML = '<div class="mt-error">' + escText(r.msg || "对比失败") + "</div>"; return; }
      out.innerHTML = (r.fields || []).map((f) =>
        '<div style="display:flex;gap:8px;padding:4px 0;border-bottom:1px solid var(--border)' +
        (f.same ? ";opacity:.7" : "") + '"><b style="flex:0 0 86px">' + escText(f.label) + "</b>" +
        '<span style="flex:1;min-width:0;word-break:break-all">' + escText(f.a || "—") +
        ' <span style="color:var(--text-dim)">vs</span> ' + escText(f.b || "—") + "</span></div>").join("") +
        '<div style="margin-top:10px">' + (r.notes || []).map((n) => '<div style="color:var(--text-dim)">· ' + escText(n) + "</div>").join("") + "</div>";
    };
  }

  /* ---------------- 反查 ---------------- */
  async function renderIdentify() {
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<button class="btn btn-primary" data-id="pick">选择文件…</button>' +
      '<span style="color:var(--text-dim)">模型文件，或带 Comfy 生成信息的图片/视频</span></div>' +
      '<div style="color:var(--text-dim);margin-top:6px">模型按「侧车 → 新鲜 SHA256 → 文件名」识别；图片读取内嵌模型引用并与本地库匹配。只读，不联网。</div>' +
      '<div data-id="out" style="margin-top:10px"></div>');
    const out = body.querySelector('[data-id="out"]');
    const sourceLabel = { sidecar: "侧车元数据", hash: "内容哈希", name: "文件名", unknown: "无依据" };
    const confLabel = { high: "高", medium: "中", low: "低", unknown: "无" };
    body.querySelector('[data-id="pick"]').onclick = async () => {
      let picked = "";
      try { picked = await api.call("pick_file"); } catch (_) { picked = ""; }
      if (Array.isArray(picked)) picked = picked[0] || "";
      if (!picked) return;
      out.innerHTML = '<div style="color:var(--text-dim)">识别中…</div>';
      const result = await call("identify", { paths: [picked] });
      if (!result.ok) { out.innerHTML = '<div class="mt-error">' + escText(result.msg || "识别失败") + "</div>"; return; }
      const item = (result.items || [])[0] || {};
      if (!item.ok && item.msg) { out.innerHTML = '<div class="mt-error">' + escText(item.msg) + "</div>"; return; }
      if (item.kind === "image") {
        const refs = item.refs || [];
        out.innerHTML = '<div style="word-break:break-all"><b>图片</b> ' + escText(item.path) + "</div>" +
          (refs.length ? refs.map((ref) => '<div style="margin-top:8px"><b>' + escText(ref.ref) +
            "</b>" + (ref.kind ? "（" + escText(ref.kind) + "）" : "") +
            ((ref.matches || []).length ? ref.matches.map((m) =>
              '<div style="color:var(--text-dim);word-break:break-all">· ' + escText(m.name) +
              "（" + escText(m.score) + "）" + escText(m.path) + "</div>").join("")
              : '<div style="color:var(--text-dim)">本地库没有匹配</div>') + "</div>").join("")
            : '<div style="color:var(--text-dim);margin-top:6px">没有读到内嵌模型引用。</div>');
        return;
      }
      out.innerHTML = '<div style="word-break:break-all"><b>' + escText(item.name || "") + "</b><br>" +
        '<span style="color:var(--text-dim)">' + escText(item.path) + "</span></div>" +
        "<div style='margin-top:8px'>依据：<b>" + escText(sourceLabel[item.source] || item.source || "—") +
        "</b> · 置信度 <b>" + escText(confLabel[item.confidence] || item.confidence || "—") + "</b></div>" +
        (item.model_id ? "<div>model " + escText(item.model_id) + " / version " + escText(item.version_id || "—") + "</div>" : "") +
        ((item.matches || []).length ? '<div style="margin-top:8px">同名/同哈希匹配</div>' +
          item.matches.map((m) => '<div style="color:var(--text-dim);word-break:break-all">· ' +
            escText(m.name) + "：" + escText(m.path) + "</div>").join("") : "");
    };
  }

  /* ---------------- 规则整理 ---------------- */
  const RULE_SAMPLE = JSON.stringify({
    version: 1,
    rules: [
      { name: "SDXL LoRA 归到 SDXL 子目录", when: { base: "SDXL", type: "LORA" }, then: { move_to: "Lora/SDXL" } },
      { name: "两年未用的大检查点归档", when: { type: "Checkpoint", unused_days: 730, min_size_gb: 2 }, then: { archive: true } },
    ],
  }, null, 2);

  function renderRuleActions(plan) {
    if (!plan.ok) {
      return '<div class="mt-error">' + (plan.errors || [plan.msg || "规则无效"]).map(escText).join("<br>") + "</div>";
    }
    const labels = { move: "移动", archive: "归档" };
    const actions = plan.actions || [];
    return "<div>命中 <b>" + (plan.matched || 0) + "</b> · 未命中 <b>" + (plan.unmatched || 0) + "</b></div>" +
      actions.slice(0, 200).map((a) => '<div style="padding:4px 0;border-bottom:1px solid var(--border);word-break:break-all">' +
        '<b>' + escText(labels[a.action] || a.action || "跳过") + "</b> · " + escText(a.name) +
        '<div style="color:var(--text-dim)">' + escText(a.rule || "") +
        (a.target ? " → " + escText(a.target) : "") + (a.reason ? "：" + escText(a.reason) : "") + "</div></div>").join("") +
      (actions.length > 200 ? '<div style="color:var(--text-dim)">……共 ' + actions.length + " 条</div>" : "");
  }

  async function renderRules() {
    const loaded = await call("rules_load");
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">' +
      '<button class="btn" data-rl="sample">填入示例</button>' +
      '<button class="btn" data-rl="save">保存</button>' +
      '<button class="btn btn-primary" data-rl="preview">预览命中</button>' +
      '<button class="btn" data-rl="apply">应用命中…</button></div>' +
      '<textarea class="input" data-rl="text" spellcheck="false" ' +
      'style="width:100%;height:190px;font-family:ui-monospace,Consolas,monospace;line-height:1.45;resize:vertical"></textarea>' +
      '<div style="color:var(--text-dim);margin-top:6px">条件：name_contains / name_regex / base / type / tag / min_size_gb / unused_days；动作：move_to 或 archive（二选一）。按顺序首个命中生效；目标必须在模型根内。</div>' +
      '<div data-rl="out" style="margin-top:10px"></div>');
    const area = body.querySelector('[data-rl="text"]');
    const out = body.querySelector('[data-rl="out"]');
    area.value = loaded.text || "";
    const rulesText = () => area.value;
    body.querySelector('[data-rl="sample"]').onclick = () => {
      area.value = RULE_SAMPLE;
      note("已填入示例，预览后再保存");
    };
    body.querySelector('[data-rl="save"]').onclick = async () => {
      const saved = await call("rules_save", { rules: rulesText() });
      if (!saved.ok) {
        out.innerHTML = '<div class="mt-error">' + (saved.errors || [saved.msg]).map(escText).join("<br>") + "</div>";
        return;
      }
      out.innerHTML = "<div>已保存 " + saved.count + " 条规则。</div>";
      say("规则已保存");
    };
    body.querySelector('[data-rl="preview"]').onclick = async () => {
      out.innerHTML = '<div style="color:var(--text-dim)">计算命中…</div>';
      const plan = await call("rules_plan", { rules: rulesText() });
      out.innerHTML = renderRuleActions(plan);
    };
    const applyBtn = body.querySelector('[data-rl="apply"]');
    applyBtn.onclick = async () => {
      if (applyBtn.dataset.armed !== "1") {
        applyBtn.dataset.armed = "1";
        applyBtn.textContent = "再次点击确认应用";
        return;
      }
      applyBtn.disabled = true;
      const result = await call("rules_apply", { rules: rulesText(), dry_run: false });
      applyBtn.disabled = false;
      applyBtn.dataset.armed = "";
      applyBtn.textContent = "应用命中…";
      if (!result.ok) {
        out.innerHTML = '<div class="mt-error">' + escText(result.msg || (result.errors || []).join("；") || "应用失败") + "</div>";
        return;
      }
      out.innerHTML = "<div>" + escText(result.msg || "已应用") + "</div>" +
        (result.failed || []).map((f) => '<div style="color:var(--text-dim)">· ' +
          escText(f.path) + "：" + escText(f.msg) + "</div>").join("");
      refreshRows();
    };
  }

  /* ---------------- 自动化规则 ---------------- */
  const AUTOMATION_SAMPLE = JSON.stringify({
    version: 1,
    rules: [
      { name: "新 LoRA 自动补全信息", on: "download.completed",
        when: { type: "LORA" }, then: { action: "enrich" }, enabled: true },
      { name: "扫描完成提醒", on: "scan.finished",
        when: {}, then: { action: "notify", message: "模型库扫描完成" }, enabled: true },
    ],
  }, null, 2);
  const ACTION_LABEL = { enrich: "automation.actionEnrich", archive: "automation.actionArchive",
    notify: "automation.actionNotify", move_to: "automation.actionMoveTo" };

  async function automationCall(action, payload) {
    try { return asJson(await api.call("mm_automation", action, payload || {})); }
    catch (e) { return { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
  }

  function actionLabel(action) {
    const key = ACTION_LABEL[action];
    return key ? t(key) : String(action || "");
  }

  function automationActionsHtml(plan) {
    if (!plan.ok && !(plan.actions || []).length) {
      return '<div class="mt-error">' + ((plan.errors || [plan.msg || t("automation.noHit")]).map(escText).join("<br>")) + "</div>";
    }
    const actions = plan.actions || [];
    return "<div>" + t("automation.hits", { count: "<b>" + actions.length + "</b>" }) +
      (plan.truncated ? " · " + escText(t("automation.truncated")) : "") + "</div>" +
      actions.slice(0, 100).map((item) =>
        '<div style="padding:4px 0;border-bottom:1px solid var(--border);word-break:break-all">' +
        "<b>" + escText(actionLabel(item.action)) + "</b> · " + escText(item.rule || "") +
        '<div style="color:var(--text-dim)">' +
        escText(item.path || t("automation.noPath")) + "</div></div>").join("");
  }

  function automationAuditHtml(rows) {
    const list = rows || [];
    if (!list.length) return '<div style="color:var(--text-dim)">' + escText(t("automation.auditEmpty")) + "</div>";
    return list.map((row) =>
      '<div style="padding:3px 0;border-bottom:1px solid var(--border);word-break:break-all">' +
      '<span style="color:var(--text-dim)">' + escText(fmtTime(row.time)) + "</span> · " +
      escText(row.event || "") + " · " + escText(actionLabel(row.action)) +
      " · " + (row.ok ? '<span style="color:var(--ok,#3a9b5c)">' + escText(t("common.success")) + "</span>"
        : '<span class="mt-error">' + escText(t("common.failed")) + "</span>") +
      (row.msg ? '<div style="color:var(--text-dim)">' + escText(row.msg) + "</div>" : "") + "</div>").join("");
  }

  async function renderAutomation() {
    const status = await automationCall("status");
    if (!dlg) return;
    if (!status.ok) {
      body.innerHTML = '<div class="mt-error">' + escText(status.msg || t("automation.loadFailed")) + "</div>";
      return;
    }
    body.innerHTML = shell(
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">' +
      '<button class="btn" data-au="sample">' + escText(t("automation.sample")) + "</button>" +
      '<button class="btn" data-au="save">' + escText(t("common.save")) + "</button>" +
      '<button class="btn" data-au="export">' + escText(t("automation.export")) + "</button>" +
      '<button class="btn" data-au="import">' + escText(t("automation.import")) + "</button>" +
      '<button class="btn btn-primary" data-au="plan">' + escText(t("automation.dryRun")) + "</button>" +
      '<button class="btn" data-au="run">' + escText(t("automation.run")) + "</button></div>" +
      '<textarea class="input" data-au="text" spellcheck="false" ' +
      'style="width:100%;height:170px;font-family:ui-monospace,Consolas,monospace;line-height:1.45;resize:vertical"></textarea>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px">' +
      '<select class="input" data-au="event" aria-label="' + escText(t("automation.audit")) + '">' +
      (status.events || []).map((key) =>
        '<option value="' + escText(key) + '">' + escText(key) + "</option>").join("") + "</select>" +
      '<input class="input" data-au="path" placeholder="' + escText(t("automation.pathPlaceholder")) +
      '" style="flex:1;min-width:220px">' +
      "</div>" +
      '<div style="color:var(--text-dim);margin-top:6px">' +
      escText(t("automation.hint", { keys: (status.when_keys || []).join(" / ") })) + "</div>" +
      '<div data-au="out" style="margin-top:10px"></div>' +
      '<div style="margin-top:12px"><b>' + escText(t("automation.savedRules")) + '</b><div data-au="rules"></div></div>' +
      '<div style="margin-top:12px"><b>' + escText(t("automation.notifications")) + '</b><div data-au="notifications">' +
      automationAuditHtml(status.notifications) + "</div></div>" +
      '<div style="margin-top:12px"><b>' + escText(t("automation.audit")) + '</b><div data-au="audit">' +
      automationAuditHtml(status.audit) + "</div></div>");
    const area = body.querySelector('[data-au="text"]');
    const out = body.querySelector('[data-au="out"]');
    const audit = body.querySelector('[data-au="audit"]');
    const rulesBox = body.querySelector('[data-au="rules"]');
    const eventSel = body.querySelector('[data-au="event"]');
    const pathInput = body.querySelector('[data-au="path"]');
    area.value = JSON.stringify({ version: status.version || 1, rules: status.rules || [] }, null, 2);
    const renderRules = () => {
      const rules = status.rules || [];
      rulesBox.innerHTML = rules.length ? rules.map((rule, index) =>
        '<label class="stc-row" style="display:flex;gap:8px;align-items:center;padding:4px 0;border-bottom:1px solid var(--border)">' +
        '<input type="checkbox" data-au-rule="' + index + '"' + (rule.enabled ? " checked" : "") + ' aria-label="' +
        escText(rule.name || t("automation.tab")) + '">' +
        '<span class="grow" style="flex:1;min-width:0;word-break:break-all">' +
        escText(rule.name || t("automation.tab")) + '<span style="color:var(--text-dim)"> · ' +
        escText(rule.on || "") + " · " + escText(actionLabel(rule.then && rule.then.action)) +
        "</span></span></label>").join("")
        : '<div style="color:var(--text-dim)">' + escText(t("automation.auditEmpty")) + "</div>";
      rulesBox.querySelectorAll("[data-au-rule]").forEach((box) => {
        box.onchange = async () => {
          const index = Number(box.dataset.auRule);
          const doc = { version: status.version || 1, rules: (status.rules || []).map((item) => Object.assign({}, item)) };
          if (!doc.rules[index]) { box.checked = !box.checked; return; }
          doc.rules[index].enabled = box.checked;
          const saved = await automationCall("save", { rules: doc });
          if (!saved.ok) {
            box.checked = !box.checked;
            note(saved.msg || t("automation.saveFailed"), true);
            return;
          }
          status.rules = doc.rules;
          area.value = JSON.stringify(doc, null, 2);
          note(t("automation.savedToast"));
        };
      });
    };
    renderRules();
    body.querySelector('[data-au="sample"]').onclick = () => {
      area.value = AUTOMATION_SAMPLE;
      note(t("automation.sampleHint"));
    };
    const parsed = () => {
      try { return JSON.parse(area.value || "{}"); }
      catch (e) {
        out.innerHTML = '<div class="mt-error">' +
          escText(t("automation.invalidJson", { msg: e.message })) + "</div>";
        return null;
      }
    };
    body.querySelector('[data-au="save"]').onclick = async () => {
      const doc = parsed();
      if (!doc) return;
      const saved = await automationCall("save", { rules: doc });
      if (!saved.ok) {
        out.innerHTML = '<div class="mt-error">' +
          ((saved.errors || [saved.msg || t("automation.saveFailed")]).map(escText).join("<br>")) + "</div>";
        return;
      }
      note(t("automation.saved", { count: saved.count }));
      say(t("automation.savedToast"));
    };
    body.querySelector('[data-au="export"]').onclick = async () => {
      const doc = parsed();
      if (!doc) return;
      const outData = await automationCall("export", { rules: doc });
      if (!outData.ok) {
        out.innerHTML = '<div class="mt-error">' +
          ((outData.errors || [outData.msg || t("automation.exportFailed")]).map(escText).join("<br>")) + "</div>";
        return;
      }
      try {
        await window.__copyText(outData.text || "");
        note(t("automation.exported", { count: outData.count || 0 }));
      } catch (_) { note(t("common.copyFailed"), true); }
    };
    body.querySelector('[data-au="import"]').onclick = async () => {
      const doc = parsed();
      if (!doc) return;
      const imported = await automationCall("import", { text: JSON.stringify(doc) });
      if (!imported.ok) {
        out.innerHTML = '<div class="mt-error">' +
          ((imported.errors || [imported.msg || t("automation.importFailed")]).map(escText).join("<br>")) + "</div>";
        return;
      }
      note(t("automation.imported", { count: imported.count || 0 }));
      show("automation");
    };
    body.querySelector('[data-au="plan"]').onclick = async () => {
      const doc = parsed();
      if (!doc) return;
      out.innerHTML = '<div style="color:var(--text-dim)">' + escText(t("automation.planning")) + "</div>";
      const plan = await automationCall("plan", { rules: doc, event: eventSel.value, path: pathInput.value.trim() });
      out.innerHTML = automationActionsHtml(plan);
    };
    const runBtn = body.querySelector('[data-au="run"]');
    runBtn.onclick = async () => {
      if (!pathInput.value.trim()) { note(t("automation.needPath"), true); return; }
      if (!eventSel.value) return;
      if (runBtn.dataset.armed !== "1") {
        runBtn.dataset.armed = "1";
        runBtn.textContent = t("automation.confirmRun");
        return;
      }
      runBtn.disabled = true;
      const result = await automationCall(
        "run", { event: eventSel.value, path: pathInput.value.trim(), confirm: true });
      runBtn.disabled = false;
      runBtn.dataset.armed = "";
      runBtn.textContent = t("automation.run");
      if (result.need_confirm) {
        out.innerHTML = '<div class="mt-error">' +
          escText(result.msg || t("automation.needConfirm")) + "</div>";
        return;
      }
      out.innerHTML = automationActionsHtml(result) +
        ((result.results || []).length ? '<div style="margin-top:8px"><b>' +
          escText(t("automation.results")) + "</b>" +
          result.results.map((row) => '<div style="color:var(--text-dim);word-break:break-all">' +
            (row.ok ? "OK " : "FAIL ") + escText(actionLabel(row.action)) +
            ": " + escText(row.msg || "") + "</div>").join("") + "</div>" : "");
      const loaded = await automationCall("audit", { limit: 30 });
      if (dlg && loaded.ok) audit.innerHTML = automationAuditHtml(loaded.rows);
      if (result.ok) say(result.msg || t("automation.savedToast"));
    };
  }

  async function consistencyCall(method, ...args) {
    try { return asJson(await api.call(method, ...args)); }
    catch (e) { return { ok: false, msg: t("common.backendDown", { msg: (e && e.message) || e }) }; }
  }

  async function renderConsistency() {
    body.innerHTML = shell('<div style="color:var(--text-dim)">' + escText(t("common.loading")) + "</div>");
    const data = await consistencyCall("model_consistency", { limit: 2000 });
    if (!dlg) return;
    if (!data.ok) {
      body.innerHTML = '<div class="mt-error">' + escText(data.msg || t("consistency.failed")) + "</div>";
      return;
    }
    const c = data.counters || {};
    const orphans = data.orphans || [];
    body.innerHTML = shell(
      '<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">' +
      '<span class="mt-badge">' + escText(t("consistency.verified", { count: c.verified || 0 })) + "</span>" +
      '<span class="mt-badge">' + escText(t("consistency.unverified", { count: c.unverified || 0 })) + "</span>" +
      '<span class="mt-badge">' + escText(t("consistency.stale", { count: c.stale || 0 })) + "</span>" +
      '<span class="mt-badge">' + escText(t("consistency.duplicates", { count: (data.duplicates || []).length })) + "</span>" +
      '<span class="mt-badge">' + escText(t("consistency.orphans", { count: orphans.length })) + "</span>" +
      '<span class="mt-badge">' + escText(t("consistency.sidecar", { count: (data.sidecar_candidates || []).length })) + "</span>" +
      '<button class="btn" data-cons="refresh">' + escText(t("consistency.refreshIndex")) + "</button>" +
      ((data.sidecar_candidates || []).length ? '<button class="btn" data-cons="sidecars">' +
        escText(t("consistency.rebuild")) + "</button>" : "") + "</div>" +
      '<div style="color:var(--text-dim);margin-top:6px">' +
      escText(t("consistency.hint", { total: data.total || 0, scanned: data.scanned || 0 })) + "</div>" +
      '<div style="margin-top:10px"><b>' + escText(t("consistency.items")) + "</b>" +
      ((data.items || []).length ? (data.items || []).slice(0, 200).map((item) =>
        '<div class="mt-line"><span class="mt-grow">' + escText(item.name || item.path) +
        '<div style="color:var(--text-dim)">' + escText(item.path) + " · " +
        escText(item.hash_state || "") + (item.duplicate ? " · " + escText(t("consistency.duplicate")) : "") +
        (item.sidecar ? "" : " · " + escText(t("consistency.noSidecar"))) + "</div></span></div>").join("")
        : '<div style="color:var(--text-dim)">' + escText(t("consistency.empty")) + "</div>") + "</div>" +
      ((data.path_issues || []).length
        ? '<div style="margin-top:10px"><b>' + escText(t("consistency.pathIssues", { count: (data.path_issues || []).length })) + "</b>" +
          data.path_issues.slice(0, 50).map((issue) => '<div class="mt-line"><span class="mt-grow">' +
            escText(issue.path) + '<div style="color:var(--text-dim)">' + escText(issue.suggestion || "") +
            "</div></span></div>").join("") + "</div>" : "") +
      ((data.duplicates || []).length
        ? '<div style="margin-top:10px"><b>' + escText(t("consistency.duplicateGroups")) + "</b>" +
          data.duplicates.map((group) => '<div class="mt-line"><span>' +
            (group.paths || []).map(escText).join("<br>") + "</span></div>").join("") +
          '<button class="btn" data-cons="archive-dup">' +
          escText(t("consistency.archiveDuplicates")) + "</button></div>" : "") +
      '<div style="margin-top:10px"><b>' + escText(t("consistency.orphanList")) + "</b>" +
      (orphans.length ? orphans.map((path, index) =>
        '<label class="mt-line"><input type="checkbox" data-cons-orphan="' + index + '">' +
        '<span class="mt-grow">' + escText(path) + "</span></label>").join("") +
        '<button class="btn" data-cons="trash">' + escText(t("consistency.trashOrphans")) + "</button>"
        : '<div style="color:var(--text-dim)">' + escText(t("consistency.noOrphans")) + "</div>") + "</div>");
    body.querySelector('[data-cons="refresh"]').onclick = async () => {
      const out = await consistencyCall("model_consistency_repair", "refresh_index", [], true);
      note(out.msg || (out.ok ? t("consistency.refreshed") : t("consistency.failed")), !out.ok);
      if (out.ok) renderConsistency();
    };
    const sidecars = body.querySelector('[data-cons="sidecars"]');
    if (sidecars) sidecars.onclick = async () => {
      if (sidecars.dataset.armed !== "1") {
        sidecars.dataset.armed = "1";
        sidecars.textContent = t("consistency.confirmRebuild");
        note(t("consistency.sidecarHint"));
        return;
      }
      sidecars.disabled = true;
      const out = await consistencyCall("model_consistency_repair", "rebuild_sidecars", [], true);
      note(out.msg || (out.ok ? t("consistency.rebuilt", { count: (out.written || []).length }) : t("consistency.failed")), !out.ok);
      if (out.ok || (out.written || []).length) renderConsistency();
      else sidecars.disabled = false;
    };
    const archiveDup = body.querySelector('[data-cons="archive-dup"]');
    if (archiveDup) {
      let armed = false;
      archiveDup.addEventListener("click", async () => {
        archiveDup.disabled = true;
        if (!armed) {
          armed = true;
          archiveDup.textContent = t("consistency.confirmArchive");
          archiveDup.disabled = false;
          note(t("consistency.archiveHint"));
          return;
        }
        const out = await consistencyCall("model_consistency_repair",
          "archive_duplicates", [], true);
        note(out.msg || (out.ok ? t("consistency.archived") : t("consistency.failed")), !out.ok);
        if (out.ok) renderConsistency();
        else archiveDup.disabled = false;
      });
    }
    const trash = body.querySelector('[data-cons="trash"]');
    if (trash) trash.onclick = async () => {
      const paths = [...body.querySelectorAll("[data-cons-orphan]")]
        .filter((box) => box.checked).map((box) => orphans[Number(box.dataset.consOrphan)]);
      if (!paths.length) { note(t("common.noSelection"), true); return; }
      if (trash.dataset.armed !== "1") {
        trash.dataset.armed = "1";
        trash.textContent = t("consistency.confirmTrash");
        return;
      }
      const out = await consistencyCall("model_consistency_repair", "trash_orphans", paths, true);
      note(out.msg || (out.ok ? t("consistency.trashed") : t("consistency.failed")), !out.ok);
      if (out.ok) renderConsistency();
    };
  }

  document.addEventListener("click", (e) => {
    const button = e.target.closest("#mmToolbox");
    if (button) open(button);
  });
  window.addEventListener("cft:language-changed", () => {
    if (!dlg) return;
    const auto = dlg.querySelector('[data-mt-tab="automation"]');
    if (auto) auto.textContent = t("toolbox.tabAutomation");
    if (active === "automation") show("automation");
  });
  window.CFTModelToolbox = { open, close };
})();
