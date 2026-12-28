// CFT 批量试跑面板：每个 LoRA 两张（真实版 + 卡通版），同 seed / 同强度 / 同底模；
// 可选基线两张置顶；结果网格支持保留/淘汰/待定、放大对比、复制提示词、插入堆栈；
// 支持本地模式与中转模式（多节点并行，节点列表与同步设置在「同步设置」里）。
import { app } from "../../../scripts/app.js";
import {
  groupRows, progressOf, inferTemplate, statusLabel, markLabel, nodeSummary, runStatusLabel,
  profileSummary,
} from "./cft_testrun_logic.js";

const ACCENT = "#e05252";
const CSS = `
.cfttr-back { position: fixed; inset: 0; z-index: 100000; background: rgba(0,0,0,.5);
  display: flex; align-items: center; justify-content: center;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
.cfttr { width: min(1180px, 96vw); height: min(820px, 92vh); display: flex; flex-direction: column;
  background: var(--cftpk-bg, var(--comfy-menu-bg, #1f1f23));
  color: var(--cftpk-fg, var(--fg-color, #e8e8ec));
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 11px; box-shadow: 0 18px 50px rgba(0,0,0,.5); overflow: hidden; }
.cfttr * { box-sizing: border-box; }
.cfttr-head { display: flex; align-items: center; gap: 10px; padding: 11px 16px 9px;
  border-bottom: 1px solid var(--cftpk-border, #3d3d46); }
.cfttr-title { font-weight: 600; font-size: 14px; }
.cfttr-sub { font-size: 11.5px; opacity: .65; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cfttr-x { cursor: pointer; opacity: .6; font-size: 16px; padding: 2px 6px; border-radius: 4px; }
.cfttr-x:hover { opacity: 1; background: rgba(128,128,128,.2); }
.cfttr-body { flex: 1; min-height: 0; overflow-y: auto; padding: 12px 16px 16px; }
.cfttr-btn { font-size: 12px; padding: 5px 11px; border-radius: 6px; cursor: pointer;
  background: transparent; color: inherit; border: 1px solid var(--cftpk-border, #3d3d46); }
.cfttr-btn:hover { border-color: ${ACCENT}; }
.cfttr-btn.on { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
.cfttr-primary { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; font-weight: 600; padding: 7px 16px; }
.cfttr-primary:hover { filter: brightness(1.08); }
.cfttr-btn:disabled { opacity: .45; cursor: not-allowed; }
.cfttr-sec { display: flex; flex-direction: column; gap: 10px; }
.cfttr-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.cfttr-row label { font-size: 11.5px; opacity: .7; }
.cfttr-row select, .cfttr-row input, .cfttr-sec textarea {
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); color: inherit;
  border: 1px solid var(--cftpk-border, #3d3d46); border-radius: 6px; padding: 5px 8px; font-size: 12px; outline: none; }
.cfttr-row select { max-width: 340px; }
.cfttr-row input[type=number] { width: 86px; }
.cfttr-sec textarea { width: 100%; resize: vertical; font-family: inherit; line-height: 1.45; }
.cfttr-grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.cfttr-grid2 label, .cfttr-sec > div > label { display: block; font-size: 11.5px; opacity: .7; margin-bottom: 4px; }
.cfttr-adv { border: 1px solid var(--cftpk-border, #3d3d46); border-radius: 7px; padding: 7px 10px; }
.cfttr-adv summary { cursor: pointer; font-size: 12px; opacity: .8; }
.cfttr-adv .cfttr-row { margin-top: 8px; }
.cfttr-actions { justify-content: flex-end; margin-top: 4px; }
.cfttr-hint { flex: 1; font-size: 11.5px; opacity: .65; }
.cfttr-accelrow { gap: 8px; }
.cfttr-accel { font-size: 11px; padding: 2px 8px; border-radius: 10px; border: 1px solid var(--cftpk-border, #3d3d46); white-space: nowrap; }
.cfttr-accel.on { border-color: #3cb46e; color: #3cb46e; }
.cfttr-accel.off { border-color: #b48a3c; color: #d8a84a; }
.cfttr-runhead { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 8px; }
.cfttr-runhead select { max-width: 320px; background: var(--cftpk-input, #2b2b31); color: inherit;
  border: 1px solid var(--cftpk-border, #3d3d46); border-radius: 6px; padding: 5px 8px; font-size: 12px; }
.cfttr-badge { font-size: 11px; padding: 2px 8px; border-radius: 10px; border: 1px solid var(--cftpk-border, #3d3d46); }
.cfttr-badge.running { border-color: ${ACCENT}; color: ${ACCENT}; }
.cfttr-badge.done { border-color: #3cb46e; color: #3cb46e; }
.cfttr-prog { font-size: 11.5px; opacity: .75; }
.cfttr-bar { flex: 1; min-width: 120px; height: 6px; border-radius: 3px; background: rgba(128,128,128,.25); overflow: hidden; }
.cfttr-bar > div { height: 100%; background: ${ACCENT}; width: 0; transition: width .3s; }
.cfttr-nodes { font-size: 11.5px; opacity: .7; margin-bottom: 8px; }
.cfttr-grid { display: flex; flex-direction: column; gap: 8px; }
.cfttr-rowitem { display: flex; gap: 10px; align-items: stretch; padding: 8px;
  border: 1px solid var(--cftpk-border, #3d3d46); border-radius: 8px; }
.cfttr-rowitem.keep { border-color: #3cb46e; background: rgba(60,180,110,.07); }
.cfttr-rowitem.drop { opacity: .45; }
.cfttr-meta { width: 220px; flex: none; display: flex; flex-direction: column; gap: 6px; }
.cfttr-name { font-size: 12px; word-break: break-all; line-height: 1.35; }
.cfttr-marks { display: flex; gap: 4px; flex-wrap: wrap; }
.cfttr-marks button { font-size: 11px; padding: 2px 7px; border-radius: 5px; cursor: pointer;
  background: transparent; color: inherit; border: 1px solid var(--cftpk-border, #3d3d46); }
.cfttr-marks button.on[data-mark=keep] { background: #2f8f58; border-color: #2f8f58; color: #fff; }
.cfttr-marks button.on[data-mark=drop] { background: #8f3a3a; border-color: #8f3a3a; color: #fff; }
.cfttr-marks button.on[data-mark=maybe] { background: #8a7a2f; border-color: #8a7a2f; color: #fff; }
.cfttr-cell { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.cfttr-cap { font-size: 11px; opacity: .6; }
.cfttr-img { width: 100%; max-height: 260px; object-fit: contain; border-radius: 6px; cursor: zoom-in;
  background: #17171a; display: block; }
.cfttr-ph { height: 120px; border: 1px dashed var(--cftpk-border, #3d3d46); border-radius: 6px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  font-size: 11.5px; opacity: .7; padding: 6px; text-align: center; }
.cfttr-ph.failed { border-color: #8f3a3a; color: #e08a8a; }
.cfttr-err { font-size: 10.5px; opacity: .85; word-break: break-all; max-height: 54px; overflow: hidden; }
.cfttr-settings { border: 1px solid var(--cftpk-border, #3d3d46); border-radius: 8px; padding: 10px 12px;
  margin-bottom: 10px; display: flex; flex-direction: column; gap: 8px; }
.cfttr-settings .cfttr-row input[type=text], .cfttr-settings .cfttr-row input[type=password] { width: 300px; }
.cfttr-settings .cfttr-row input[type=number] { width: 86px; }
.cfttr-nodelist { font-size: 11.5px; opacity: .8; line-height: 1.6; }
.cfttr-lb { position: fixed; inset: 0; z-index: 100001; background: rgba(0,0,0,.78);
  display: flex; align-items: center; justify-content: center; padding: 24px; }
.cfttr-lb-in { max-width: min(1100px, 94vw); max-height: 92vh; display: flex; flex-direction: column; gap: 8px;
  background: #1f1f23; border: 1px solid #3d3d46; border-radius: 10px; padding: 12px; overflow: auto; }
.cfttr-lb-in img { max-width: 100%; max-height: 68vh; object-fit: contain; border-radius: 6px; background: #111; }
.cfttr-lb-meta { font-size: 12px; line-height: 1.55; opacity: .85; white-space: pre-wrap; word-break: break-all; }
.cfttr-lb-btns { display: flex; flex-wrap: wrap; gap: 6px; }
.cfttr-prof { font-size: 10.5px; opacity: .72; line-height: 1.4; word-break: break-all; }
.cfttr-profbtn { align-self: flex-start; font-size: 11px; padding: 2px 8px; }
.cfttr-prof-in { width: min(760px, 94vw); max-height: 92vh; overflow: auto; display: flex; flex-direction: column; gap: 10px;
  background: #1f1f23; color: #e8e8ec; border: 1px solid #3d3d46; border-radius: 10px; padding: 14px 16px; }
.cfttr-prof-head { display: flex; align-items: center; gap: 8px; }
.cfttr-prof-head b { font-size: 14px; }
.cfttr-prof-head span[data-pname] { flex: 1; min-width: 0; font-size: 12px; opacity: .7; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cfttr-prof-in label { display: block; font-size: 11.5px; opacity: .7; margin-bottom: 4px; }
.cfttr-prof-in textarea, .cfttr-prof-in input[type=text], .cfttr-prof-in input[type=number], .cfttr-prof-in select {
  background: #2b2b31; color: inherit; border: 1px solid #3d3d46; border-radius: 6px; padding: 5px 8px; font-size: 12px; outline: none; }
.cfttr-prof-in textarea { width: 100%; resize: vertical; font-family: inherit; line-height: 1.45; }
.cfttr-prof-in input[type=text] { width: 100%; }
.cfttr-prof-in input[type=number] { width: 96px; }
.cfttr-prof-in .cfttr-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.cfttr-prof-in .cfttr-row label { display: inline; margin: 0; }
`;

let STYLE_INJECTED = false;

function injectStyle() {
  if (STYLE_INJECTED || document.getElementById("cfttr-style")) return;
  STYLE_INJECTED = true;
  const st = document.createElement("style");
  st.id = "cfttr-style";
  st.textContent = CSS;
  document.head.appendChild(st);
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function toast(summary, detail = "", severity = "info") {
  try {
    if (app?.extensionManager?.toast?.add) {
      app.extensionManager.toast.add({ severity, summary, detail, life: 3500 });
      return;
    }
  } catch (_) { /* 宿主没有 toast 就退回控制台 */ }
  console.log("[cft-testrun]", summary, detail);
}

async function jget(url) {
  const res = await fetch(url);
  return res.json();
}

async function jpost(url, body) {
  const res = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  return res.json();
}

export async function openTestRun({ loras = [], items = null, onInsert = null } = {}) {
  injectStyle();
  let state;
  let templates;
  let allItems = items;
  try {
    const [st, tp] = await Promise.all([jget("/cft/testrun/state"), jget("/cft/testrun/templates")]);
    if (!st || !st.ok) throw new Error((st && st.msg) || "state 不可用");
    state = st;
    templates = (tp && tp.templates) || [];
    if (!allItems) {
      const d = await jget("/cft/loras");
      allItems = (d && d.items) || [];
    }
  } catch (e) {
    toast("批量试跑不可用", String((e && e.message) || e));
    return;
  }

  const ui = {
    loras: [...new Set((loras || []).map((x) => String(x || "")).filter(Boolean))],
    templateId: "",
    runId: "",
    detail: null,
    runs: [],
    pollTimer: 0,
    lightbox: null,
    sig: "",
    showSettings: false,
    nodes: state.nodes || [],
    profiles: {},
    profileKeys: {},
    useProfiles: true,
    importedRuns: new Set(),
    autoImportTried: new Set(),
  };
  const itemByName = new Map((allItems || []).map((it) => [it.name, it]));
  const selectedItems = ui.loras.map((n) => itemByName.get(n)).filter(Boolean);
  ui.templateId = inferTemplate(selectedItems, templates) || "";
  try {
    const pr = await jpost("/cft/testrun/profiles", { loras: ui.loras });
    if (pr && pr.ok) {
      ui.profiles = pr.profiles || {};
      ui.profileKeys = pr.keys || {};
    }
  } catch (_) { /* 档案不可用就退回统一提示词 */ }

  const back = document.createElement("div");
  back.className = "cfttr-back";
  document.body.appendChild(back);
  back.innerHTML = `<div class="cfttr">
    <div class="cfttr-head">
      <span class="cfttr-title">批量试跑 · 每个 LoRA 两张（真实版 + 卡通版）</span>
      <span class="cfttr-sub" data-sub></span>
      <button class="cfttr-btn" data-settings>同步设置</button>
      <span class="cfttr-x" data-close title="关闭">✕</span>
    </div>
    <div class="cfttr-body" data-body></div>
  </div>`;
  const root = back.querySelector(".cfttr");
  const body = root.querySelector("[data-body]");
  const sub = root.querySelector("[data-sub]");

  const close = () => {
    stopPoll();
    document.removeEventListener("keydown", onKey);
    back.remove();
  };
  const onKey = (ev) => {
    if (ev.key === "Escape") {
      if (ui.lightbox) { closeLightbox(); return; }
      close();
    }
  };
  document.addEventListener("keydown", onKey);
  root.querySelector("[data-close]").addEventListener("click", close);
  back.addEventListener("mousedown", (ev) => { if (ev.target === back) close(); });

  function stopPoll() {
    if (ui.pollTimer) { clearInterval(ui.pollTimer); ui.pollTimer = 0; }
  }

  function startPoll() {
    stopPoll();
    ui.pollTimer = setInterval(() => {
      if (!back.isConnected) { stopPoll(); return; }
      refreshRun().catch(() => {});
    }, 2000);
  }

  function updateSub() {
    const mode = state.mode === "relay"
      ? `中转 ${state.relay_url}${state.relay_ok === false ? "（离线）" : ""}`
      : "本地模式";
    sub.textContent = `${ui.loras.length} 个 LoRA · ${mode} · 节点 ${state.node?.name || ""}`;
  }

  // ---------------- 同步设置 ----------------

  function renderSettings() {
    const st = state.settings || {};
    const nodes = ui.nodes || [];
    const wrap = document.createElement("div");
    wrap.className = "cfttr-settings";
    wrap.innerHTML = `
      <div class="cfttr-row">
        <label>中转地址</label>
        <input type="text" data-relay placeholder="留空 = 本地模式；例 http://172.22.22.161:47800 或 http://桌面IP:8188/cft/testrun" value="${esc(st.testrun_relay_url || "")}">
      </div>
      <div class="cfttr-row">
        <label>中转口令</label>
        <input type="password" data-token placeholder="${state.has_token ? "已设置（留空不改）" : "未设置"}">
        <label>节点名</label>
        <input type="text" data-nname placeholder="${esc(state.node?.name || "")}" value="${esc(st.testrun_node_name || "")}">
      </div>
      <div class="cfttr-row">
        <label>节点地址</label>
        <input type="text" data-nurl placeholder="${esc(state.node?.url || "")}" value="${esc(st.testrun_node_url || "")}">
        <label><input type="checkbox" data-worker ${st.testrun_worker_enabled !== false ? "checked" : ""}> 作为执行端</label>
        <label><input type="checkbox" data-yield ${st.testrun_yield_to_manual !== false ? "checked" : ""}> 让路给手动任务</label>
        <label>LoRA 缓存 GB</label>
        <input type="number" data-cache value="${esc(st.testrun_lora_cache_gb ?? 50)}">
      </div>
      <div class="cfttr-row">
        <span class="cfttr-hint">多节点：各节点填同一个中转地址与口令；中转可跑在 161/162（python relay.py）或任意一个插件的 /cft/testrun 上。</span>
        <button class="cfttr-btn cfttr-primary" data-save>保存并重连</button>
      </div>
      <div class="cfttr-nodelist">${nodes.length ? nodes.map((n) => `${n.online ? "🟢" : "⚪"} ${esc(n.name || n.node_id)}${n.gpu ? " · " + esc(n.gpu) : ""}${n.vram_gb ? " · " + n.vram_gb + "GB" : ""} · ${esc((n.families || []).join(","))}`).join("<br>") : "暂无节点登记（Worker 每 15 秒上报一次）"}</div>`;
    wrap.querySelector("[data-save]").addEventListener("click", async () => {
      const patch = {
        testrun_relay_url: wrap.querySelector("[data-relay]").value.trim(),
        testrun_node_name: wrap.querySelector("[data-nname]").value.trim(),
        testrun_node_url: wrap.querySelector("[data-nurl]").value.trim(),
        testrun_worker_enabled: wrap.querySelector("[data-worker]").checked,
        testrun_yield_to_manual: wrap.querySelector("[data-yield]").checked,
        testrun_lora_cache_gb: Number(wrap.querySelector("[data-cache]").value) || 50,
      };
      const token = wrap.querySelector("[data-token]").value;
      if (token) patch.testrun_relay_token = token;
      try {
        const res = await jpost("/cft/testrun/settings", { settings: patch });
        if (!res || !res.ok) throw new Error((res && res.msg) || "保存失败");
        state = res;
        ui.nodes = res.nodes || [];
        toast("同步设置已保存", res.mode === "relay" ? "中转模式" : "本地模式");
        renderSettings();
        updateSub();
      } catch (e) {
        toast("保存失败", String((e && e.message) || e));
      }
    });
    return wrap;
  }

  // ---------------- 表单 ----------------

  function modeForModel(tpl, model) {
    if (!tpl) return { accelerated: false, label: "未加速（标准参数）", defaults: {} };
    const chosen = String(model || tpl.auto_model || "");
    for (const mode of tpl.base_modes || []) {
      if ((mode.models || []).includes(chosen)) {
        return { accelerated: true, label: mode.label || tpl.accel_label || "加速底模",
                 defaults: mode.defaults || {} };
      }
    }
    if (tpl.accel_lora) {
      return { accelerated: true, label: tpl.accel_label || "加速 LoRA",
               defaults: tpl.accel_lora_defaults || {} };
    }
    return { accelerated: false, label: "未加速（标准参数）", defaults: tpl.slow_defaults || {} };
  }

  function renderForm() {
    stopPoll();
    ui.detail = null;
    ui.runId = "";
    updateSub();
    const supported = templates.filter((t) => t.supported);
    const tpl = templates.find((t) => t.id === ui.templateId) || supported[0] || templates[0];
    if (tpl && !ui.templateId) ui.templateId = tpl.id;
    const d = (tpl && tpl.defaults) || {};
    const prompts = (tpl && tpl.prompts) || {};
    const modelOpts = (tpl && tpl.models) || [];
    const autoModel = (tpl && tpl.auto_model) || "";
    const isCkpt = tpl && tpl.loader === "checkpoint";
    body.innerHTML = "";
    if (ui.showSettings) body.appendChild(renderSettings());
    const sec = document.createElement("div");
    sec.className = "cfttr-sec";
    sec.innerHTML = `
      <div class="cfttr-row">
        <label>模板</label>
        <select data-tpl>${templates.map((t) => `<option value="${esc(t.id)}"${t.id === ui.templateId ? " selected" : ""}${t.supported ? "" : " disabled"}>${esc(t.label)}${t.supported ? (t.accelerated ? " · 加速" : "") : "（不支持）"}</option>`).join("")}</select>
        <label>底模</label>
        <select data-model>
          <option value="">自动${autoModel ? "（" + esc(autoModel) + "）" : "（无匹配，请手选）"}</option>
          ${modelOpts.map((m) => `<option value="${esc(m)}"${m === autoModel ? " selected" : ""}>${esc(m)}</option>`).join("")}
        </select>
      </div>
      <div class="cfttr-row cfttr-accelrow">
        <span class="cfttr-accel ${tpl && tpl.accelerated ? "on" : "off"}" data-accelbadge>${tpl && tpl.accelerated ? "⚡ 加速" : "未加速"}</span>
        <span class="cfttr-hint" data-accelnote>${esc((tpl && (tpl.accel_label || tpl.accel_note)) || "")}</span>
      </div>
      <div class="cfttr-row" data-assets style="${isCkpt ? "display:none" : ""}">
        <label>文本编码器</label>
        <select data-clip><option value="">自动${tpl && tpl.auto_clip ? "（" + esc(tpl.auto_clip) + "）" : ""}</option>${((tpl && tpl.clips) || []).map((m) => `<option value="${esc(m)}"${m === (tpl && tpl.auto_clip) ? " selected" : ""}>${esc(m)}</option>`).join("")}</select>
        <label>VAE</label>
        <select data-vae><option value="">自动${tpl && tpl.auto_vae ? "（" + esc(tpl.auto_vae) + "）" : ""}</option>${((tpl && tpl.vaes) || []).map((m) => `<option value="${esc(m)}"${m === (tpl && tpl.auto_vae) ? " selected" : ""}>${esc(m)}</option>`).join("")}</select>
      </div>
      <div class="cfttr-grid2">
        <div><label>真实版提示词（real）</label><textarea data-real rows="3">${esc(prompts.real || "")}</textarea></div>
        <div><label>卡通版提示词（cartoon）</label><textarea data-cartoon rows="3">${esc(prompts.cartoon || "")}</textarea></div>
      </div>
      <div><label>负面提示词</label><textarea data-neg rows="2">${esc((tpl && tpl.negative) || "")}</textarea></div>
      <div class="cfttr-row">
        <label><input type="checkbox" data-useprofiles ${ui.useProfiles ? "checked" : ""}> 按 LoRA 档案（触发词 / 强度 / 提示词规范）</label>
        <span class="cfttr-hint">勾选：每个 LoRA 用自己档案里的触发词、强度与自定义提示词（自动从侧车提取，可在运行视图逐行编辑）；不勾选：所有 LoRA 用上面的统一提示词与强度。</span>
      </div>
      <details class="cfttr-adv"><summary>高级参数（seed / 强度 / 步数 / CFG / 采样器 / 尺寸）</summary>
        <div class="cfttr-row">
          <label>seed</label><input type="number" data-seed value="20261228">
          <label>强度</label><input type="number" step="0.05" data-strength value="${esc(d.strength ?? 0.8)}">
          <label>步数</label><input type="number" data-steps value="${esc(d.steps ?? 20)}">
          <label>CFG</label><input type="number" step="0.1" data-cfg value="${esc(d.cfg ?? 1)}">
        </div>
        <div class="cfttr-row">
          <label>采样器</label><input type="text" data-sampler value="${esc(d.sampler || "euler")}">
          <label>调度器</label><input type="text" data-scheduler value="${esc(d.scheduler || "simple")}">
          <label>宽</label><input type="number" data-w value="${esc(d.width ?? 1024)}">
          <label>高</label><input type="number" data-h value="${esc(d.height ?? 1024)}">
          <label data-reswrap style="${tpl && tpl.id === "qwen21" ? "" : "display:none"}">分辨率</label>
          <input type="number" data-res value="${esc(d.resolution ?? 1024)}" style="${tpl && tpl.id === "qwen21" ? "" : "display:none"}">
        </div>
      </details>
      <div class="cfttr-row">
        <label>数量上限</label><input type="number" data-limit value="0" min="0" title="0 = 全部；按当前顺序取前 N 个">
        <label><input type="checkbox" data-nopreview> 只测无预览图的 LoRA</label>
      </div>
      <div class="cfttr-row cfttr-actions">
        <span class="cfttr-hint" data-hint></span>
        <button class="cfttr-btn cfttr-primary" data-start ${ui.loras.length ? "" : "disabled"}>开始试跑</button>
      </div>`;
    body.appendChild(sec);
    sec.querySelector("[data-tpl]").addEventListener("change", (ev) => {
      ui.templateId = ev.target.value;
      renderForm();
    });
    const modelSel = sec.querySelector("[data-model]");
    const applyMode = () => {
      const mode = modeForModel(tpl, modelSel.value || autoModel);
      const md = mode.defaults || {};
      const setVal = (sel, val) => {
        const el = sec.querySelector(sel);
        if (el && val !== undefined && val !== null) el.value = val;
      };
      setVal("[data-steps]", md.steps);
      setVal("[data-cfg]", md.cfg);
      setVal("[data-sampler]", md.sampler);
      setVal("[data-scheduler]", md.scheduler);
      const badge = sec.querySelector("[data-accelbadge]");
      if (badge) {
        badge.textContent = mode.accelerated ? "⚡ 加速" : "未加速";
        badge.className = "cfttr-accel " + (mode.accelerated ? "on" : "off");
      }
      const note = sec.querySelector("[data-accelnote]");
      if (note) {
        note.textContent = mode.accelerated
          ? (mode.label + (tpl && tpl.accel_note ? " · " + tpl.accel_note : ""))
          : ((tpl && tpl.accel_note) || "当前配置未加速");
      }
    };
    modelSel.addEventListener("change", applyMode);
    applyMode();
    const limitEl = sec.querySelector("[data-limit]");
    const noPrevEl = sec.querySelector("[data-nopreview]");
    const hintEl = sec.querySelector("[data-hint]");
    const pickLoras = () => {
      let names = ui.loras.slice();
      if (noPrevEl.checked) {
        names = names.filter((n) => {
          const it = itemByName.get(n);
          return it && !(Number(it.n_imgs) > 0) && !(Number(it.n_gallery) > 0);
        });
      }
      const limit = Math.max(0, Number(limitEl.value) || 0);
      if (limit > 0) names = names.slice(0, limit);
      return names;
    };
    const useProfilesEl = sec.querySelector("[data-useprofiles]");
    const updateHint = () => {
      const names = pickLoras();
      const withProf = useProfilesEl.checked
        ? names.filter((n) => {
          const p = ui.profiles[ui.profileKeys[n]] || null;
          return p && (p.trigger || p.strength != null || p.prompt_real || p.prompt_cartoon);
        }).length
        : 0;
      hintEl.textContent = names.length
        ? `将测试 ${names.length} 个 LoRA：每个 2 张（真实版 + 卡通版）+ 基线 2 张 = ${names.length * 2 + 2} 张`
          + (useProfilesEl.checked ? ` · 按档案（${withProf} 个有触发词/强度/自定义提示词）` : " · 统一提示词与强度")
        : (ui.loras.length ? "当前筛选条件下没有 LoRA" : "没有选择 LoRA：请先在 LoRA 列表里勾选，再点「批量试跑」");
      sec.querySelector("[data-start]").disabled = !names.length;
    };
    limitEl.addEventListener("input", updateHint);
    noPrevEl.addEventListener("change", updateHint);
    useProfilesEl.addEventListener("change", () => { ui.useProfiles = useProfilesEl.checked; updateHint(); });
    updateHint();
    sec.querySelector("[data-start]").addEventListener("click", async () => {
      const btn = sec.querySelector("[data-start]");
      const names = pickLoras();
      if (!names.length) { toast("没有可测试的 LoRA", "调整数量上限或取消「只测无预览图」"); return; }
      btn.disabled = true;
      const payload = {
        name: `${tpl.label} · ${names.length} 个 LoRA`,
        loras: names,
        template_id: tpl.id,
        base_model: sec.querySelector("[data-model]").value || "",
        clip_name: sec.querySelector("[data-clip]").value || "",
        vae_name: sec.querySelector("[data-vae]").value || "",
        prompts: {
          real: sec.querySelector("[data-real]").value,
          cartoon: sec.querySelector("[data-cartoon]").value,
        },
        negative: sec.querySelector("[data-neg]").value,
        seed: Number(sec.querySelector("[data-seed]").value) || 0,
        strength: Number(sec.querySelector("[data-strength]").value),
        steps: Number(sec.querySelector("[data-steps]").value),
        cfg: Number(sec.querySelector("[data-cfg]").value),
        sampler: sec.querySelector("[data-sampler]").value.trim(),
        scheduler: sec.querySelector("[data-scheduler]").value.trim(),
        width: Number(sec.querySelector("[data-w]").value),
        height: Number(sec.querySelector("[data-h]").value),
        resolution: Number(sec.querySelector("[data-res]").value),
        include_baseline: true,
        use_profiles: sec.querySelector("[data-useprofiles]").checked,
      };
      try {
        const res = await jpost("/cft/testrun/runs", payload);
        if (!res || !res.ok) throw new Error((res && res.msg) || "创建失败");
        ui.detail = res.run;
        ui.runId = res.run.run.id;
        ui.sig = "";
        await enterRunView();
      } catch (e) {
        toast("创建失败", String((e && e.message) || e));
        btn.disabled = false;
      }
    });
  }

  // ---------------- 运行视图 ----------------

  async function loadRuns() {
    try {
      const res = await jget("/cft/testrun/runs?limit=20");
      ui.runs = (res && res.runs) || [];
    } catch (_) { ui.runs = []; }
  }

  async function loadProfiles(names) {
    const want = [...new Set((names || []).map((x) => String(x || "")).filter(Boolean))]
      .filter((n) => !Object.prototype.hasOwnProperty.call(ui.profileKeys, n));
    if (!want.length) return;
    try {
      const pr = await jpost("/cft/testrun/profiles", { loras: want });
      if (pr && pr.ok) {
        Object.assign(ui.profiles, pr.profiles || {});
        Object.assign(ui.profileKeys, pr.keys || {});
      }
    } catch (_) { /* 档案不可用就跳过摘要 */ }
  }

  function runLoraNames(detail) {
    return ((detail && detail.jobs) || []).map((j) => j.lora_name).filter(Boolean);
  }

  async function enterRunView() {
    await loadRuns();
    await loadProfiles(runLoraNames(ui.detail));
    renderRun();
    startPoll();
  }

  async function importLibrary(runId, opts = {}) {
    if (!runId) return null;
    try {
      const res = await jpost("/cft/testrun/import_library", { run: runId });
      if (res && res.ok) {
        ui.importedRuns.add(runId);
        toast(opts.silent ? "试跑结果已入库" : "已导入资源库", res.msg || "");
        return res;
      }
      if (!opts.silent) toast("导入资源库失败", (res && res.msg) || "桌面端未运行？");
    } catch (e) {
      if (!opts.silent) toast("导入资源库失败", String((e && e.message) || e));
    }
    return null;
  }

  async function refreshRun() {
    if (!ui.runId) return;
    const res = await jget("/cft/testrun/run?id=" + encodeURIComponent(ui.runId));
    if (!res || !res.ok) return;
    const sig = JSON.stringify([
      res.run.run.status, res.run.run.progress,
      (res.run.jobs || []).map((j) => [j.id, j.status, j.error, j.mark]),
    ]);
    if (sig === ui.sig) return;
    const prevStatus = ui.detail && ui.detail.run ? ui.detail.run.status : "";
    ui.sig = sig;
    ui.detail = res.run;
    await loadProfiles(runLoraNames(ui.detail));
    renderRun();
    const p = progressOf(ui.detail.run);
    if (ui.detail.run.status !== "running" || p.active === 0) stopPoll();
    if (ui.detail.run.status === "done" && prevStatus && prevStatus !== "done"
        && !ui.autoImportTried.has(ui.runId)) {
      ui.autoImportTried.add(ui.runId);
      importLibrary(ui.runId, { silent: true });
    }
  }

  function renderRun() {
    updateSub();
    const detail = ui.detail;
    if (!detail) { renderForm(); return; }
    const run = detail.run;
    const p = progressOf(run);
    const rows = groupRows(detail.jobs);
    body.innerHTML = "";
    if (ui.showSettings) body.appendChild(renderSettings());
    const head = document.createElement("div");
    head.className = "cfttr-runhead";
    head.innerHTML = `
      <select data-runs>${ui.runs.map((r) => `<option value="${esc(r.id)}"${r.id === run.id ? " selected" : ""}>${esc(r.name)} · ${esc(runStatusLabel(r.status))}</option>`).join("")}</select>
      <span class="cfttr-badge ${esc(run.status)}">${esc(runStatusLabel(run.status))}</span>
      <span class="cfttr-prog">完成 ${p.done}/${p.total}${p.failed ? ` · 失败 ${p.failed}` : ""}${p.skipped ? ` · 取消 ${p.skipped}` : ""}${p.active ? ` · 进行中 ${p.active}` : ""}</span>
      <div class="cfttr-bar"><div data-bar style="width:${p.pct}%"></div></div>
      <button class="cfttr-btn" data-pause>${run.status === "paused" ? "继续" : "暂停"}</button>
      <button class="cfttr-btn" data-cancel>取消</button>
      <button class="cfttr-btn" data-retry>重试失败</button>
      <button class="cfttr-btn" data-export>导出 gallery.html</button>
      <button class="cfttr-btn" data-import>导入到资源库</button>
      <button class="cfttr-btn" data-newrun>新建批次</button>`;
    body.appendChild(head);
    const nodesLine = document.createElement("div");
    nodesLine.className = "cfttr-nodes";
    const online = nodeSummary(ui.nodes);
    const accelText = run.accelerated ? ("⚡ " + (run.accel_label || "加速")) : "未加速";
    nodesLine.textContent = `在线节点：${online.length ? online.join(" · ") : "仅本机（未登记中转节点）"} · 模板 ${run.template_label || run.template_id} · 底模 ${run.params?.base_model || ""} · ${accelText}`;
    body.appendChild(nodesLine);
    const grid = document.createElement("div");
    grid.className = "cfttr-grid";
    grid.innerHTML = rows.map((row) => {
      const name = row.lora_key === "__baseline__" ? "基线（无 LoRA）" : (row.lora_name || row.lora_key);
      const cells = ["real", "cartoon"].map((pkey) => {
        const job = row.cells[pkey];
        const label = pkey === "real" ? "真实版" : "卡通版";
        if (!job) return `<div class="cfttr-cell"><div class="cfttr-cap">${label}</div><div class="cfttr-ph">—</div></div>`;
        if (job.status === "done" && job.thumb_url) {
          return `<div class="cfttr-cell"><div class="cfttr-cap">${label}</div>
            <img class="cfttr-img" loading="lazy" src="${esc(job.thumb_url)}" data-full="${esc(job.image_url || "")}" data-job="${esc(job.id)}" alt=""></div>`;
        }
        return `<div class="cfttr-cell"><div class="cfttr-cap">${label}</div>
          <div class="cfttr-ph ${esc(job.status)}">${esc(statusLabel(job.status))}${job.error ? `<div class="cfttr-err">${esc(job.error)}</div>` : ""}</div></div>`;
      }).join("");
      const prof = ui.profiles[row.lora_key] || {};
      const summary = row.lora_key === "__baseline__" ? "" : profileSummary(prof, row.cells.real || row.cells.cartoon || {});
      return `<div class="cfttr-rowitem ${esc(row.mark || "")}" data-key="${esc(row.lora_key)}">
        <div class="cfttr-meta">
          <div class="cfttr-name" title="${esc(name)}">${esc(name)}</div>
          ${summary ? `<div class="cfttr-prof" title="${esc(prof.trigger || "")}">${esc(summary)}</div>` : ""}
          <div class="cfttr-marks">
            <button data-mark="keep" class="${row.mark === "keep" ? "on" : ""}">保留</button>
            <button data-mark="drop" class="${row.mark === "drop" ? "on" : ""}">淘汰</button>
            <button data-mark="maybe" class="${row.mark === "maybe" ? "on" : ""}">待定</button>
          </div>
          ${row.lora_key === "__baseline__" ? "" : `<button class="cfttr-btn cfttr-profbtn" data-profile="${esc(row.lora_key)}">档案</button>`}
        </div>${cells}</div>`;
    }).join("");
    body.appendChild(grid);

    head.querySelector("[data-runs]").addEventListener("change", async (ev) => {
      ui.runId = ev.target.value;
      const res = await jget("/cft/testrun/run?id=" + encodeURIComponent(ui.runId));
      if (res && res.ok) {
        ui.detail = res.run; ui.sig = "";
        await loadProfiles(runLoraNames(ui.detail));
        renderRun(); startPoll();
      }
    });
    head.querySelector("[data-pause]").addEventListener("click", async () => {
      const action = run.status === "paused" ? "resume" : "pause";
      const res = await jpost("/cft/testrun/run/action", { id: run.id, action });
      if (res && res.ok) { ui.detail = res.run; renderRun(); if (action === "resume") startPoll(); }
    });
    head.querySelector("[data-cancel]").addEventListener("click", async () => {
      if (!window.confirm("确定取消这个批次？已生成的图会保留。")) return;
      const res = await jpost("/cft/testrun/run/action", { id: run.id, action: "cancel" });
      if (res && res.ok) { ui.detail = res.run; renderRun(); }
    });
    head.querySelector("[data-retry]").addEventListener("click", async () => {
      const res = await jpost("/cft/testrun/run/action", { id: run.id, action: "retry_failed" });
      if (res && res.ok) { ui.detail = res.run; renderRun(); startPoll(); }
    });
    head.querySelector("[data-export]").addEventListener("click", async () => {
      try {
        const res = await jget("/cft/testrun/export?run=" + encodeURIComponent(run.id));
        if (!res || !res.ok) throw new Error((res && res.msg) || "导出失败");
        toast("已导出 gallery.html", res.path || "");
        if (res.url) window.open(res.url, "_blank");
      } catch (e) {
        toast("导出失败", String((e && e.message) || e));
      }
    });
    head.querySelector("[data-import]").addEventListener("click", async () => {
      const btn = head.querySelector("[data-import]");
      btn.disabled = true;
      await importLibrary(run.id, { silent: false });
      btn.disabled = false;
    });
    head.querySelector("[data-newrun]").addEventListener("click", () => renderForm());

    grid.querySelectorAll(".cfttr-marks button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const rowEl = btn.closest(".cfttr-rowitem");
        const key = rowEl.dataset.key;
        const mark = btn.dataset.mark;
        const cur = (detail.marks_map && detail.marks_map[key] && detail.marks_map[key].mark) || "";
        const next = cur === mark ? "" : mark;
        try {
          const res = await jpost("/cft/testrun/mark", { run: run.id, lora_key: key, mark: next });
          if (!res || !res.ok) throw new Error((res && res.msg) || "标记失败");
          detail.marks_map = detail.marks_map || {};
          detail.marks_map[key] = res.mark;
          for (const job of detail.jobs || []) if (job.lora_key === key) job.mark = next;
          renderRun();
        } catch (e) {
          toast("标记失败", String((e && e.message) || e));
        }
      });
    });
    grid.querySelectorAll(".cfttr-img").forEach((img) => {
      img.addEventListener("click", () => openLightbox(img.dataset.job));
    });
    grid.querySelectorAll("[data-profile]").forEach((btn) => {
      btn.addEventListener("click", () => openProfileEditor(btn.dataset.profile));
    });
  }

  function profileName(key) {
    const row = ((ui.detail && ui.detail.jobs) || []).find((j) => j.lora_key === key);
    if (row && row.lora_name) return row.lora_name;
    return Object.keys(ui.profileKeys).find((n) => ui.profileKeys[n] === key) || key;
  }

  function openProfileEditor(key) {
    const name = profileName(key);
    const prof = ui.profiles[key] || {};
    const auto = prof.auto || {};
    const ov = prof.overrides || {};
    const autoTrig = auto.trigger || "";
    const autoStrength = auto.strength != null ? `${auto.strength}（描述）` : "家族默认";
    const srcLabel = {
      manual: "手动", words: "侧车 trainedWords", activation: "侧车 activation_text",
      description: "描述里的 Trigger prompts", none: "描述声明无触发词",
    }[prof.trigger_source] || "无";
    const lb = document.createElement("div");
    lb.className = "cfttr-lb";
    lb.innerHTML = `<div class="cfttr-prof-in">
      <div class="cfttr-prof-head"><b>LoRA 测试档案</b><span data-pname title="${esc(name)}">${esc(name)}</span><span class="cfttr-x" data-pclose>✕</span></div>
      <div class="cfttr-sec">
        <div>
          <label>触发词（留空 = 自动提取；填 - 表示明确不用触发词）</label>
          <textarea data-p-trigger rows="2" placeholder="自动：${esc(autoTrig || "无")}">${esc(ov.trigger == null ? "" : ov.trigger)}</textarea>
          <div class="cfttr-row"><span class="cfttr-hint">来源：${esc(srcLabel)}</span>
            <button class="cfttr-btn" data-p-autotrigger ${autoTrig ? "" : "disabled"}>填入自动值</button></div>
        </div>
        <div class="cfttr-row">
          <label>触发词位置</label>
          <select data-p-triggermode>
            <option value="prepend">前置（触发词, 提示词）</option>
            <option value="append">后置（提示词, 触发词）</option>
            <option value="off">不注入</option>
          </select>
          <label>提示词模式</label>
          <select data-p-promptmode>
            <option value="family">跟随家族（${esc(auto.prompt_style === "tags" ? "标签式" : "自然语言")}）</option>
            <option value="tags">标签式（Danbooru tags）</option>
            <option value="natural">自然语言</option>
            <option value="custom">自定义提示词</option>
          </select>
        </div>
        <div class="cfttr-grid2">
          <div><label>自定义真实版提示词（留空 = 模板 + 触发词；支持 {trigger}）</label><textarea data-p-real rows="3">${esc(ov.prompt_real || "")}</textarea></div>
          <div><label>自定义卡通版提示词（留空 = 模板 + 触发词；支持 {trigger}）</label><textarea data-p-cartoon rows="3">${esc(ov.prompt_cartoon || "")}</textarea></div>
        </div>
        <div class="cfttr-row">
          <label>强度</label><input type="number" step="0.05" data-p-strength placeholder="自动：${esc(autoStrength)}" value="${ov.strength == null ? "" : esc(ov.strength)}">
          <label>CLIP 强度</label><input type="number" step="0.05" data-p-clip placeholder="同强度" value="${ov.strength_clip == null ? "" : esc(ov.strength_clip)}">
          <button class="cfttr-btn" data-p-example ${auto.example_prompt ? "" : "disabled"} title="把描述里的示例提示词填入真实版">用描述示例</button>
        </div>
        <div><label>追加负面词</label><textarea data-p-neg rows="2">${esc(ov.negative || "")}</textarea></div>
        <div><label>备注</label><input type="text" data-p-notes value="${esc(ov.notes || "")}"></div>
        <div class="cfttr-row cfttr-actions">
          <span class="cfttr-hint" data-p-hint></span>
          <button class="cfttr-btn" data-p-reset>恢复自动</button>
          <button class="cfttr-btn cfttr-primary" data-p-save>保存档案</button>
        </div>
      </div>
    </div>`;
    lb.querySelector("[data-p-triggermode]").value = ov.trigger_mode || "prepend";
    lb.querySelector("[data-p-promptmode]").value = ov.prompt_mode || "family";
    const close = () => lb.remove();
    lb.addEventListener("mousedown", (ev) => { if (ev.target === lb) close(); });
    lb.querySelector("[data-pclose]").addEventListener("click", close);
    lb.querySelector("[data-p-autotrigger]").addEventListener("click", () => {
      lb.querySelector("[data-p-trigger]").value = autoTrig;
    });
    lb.querySelector("[data-p-example]").addEventListener("click", () => {
      lb.querySelector("[data-p-real]").value = auto.example_prompt || "";
      toast("已填入描述示例", "可继续修改真实版/卡通版提示词");
    });
    lb.querySelector("[data-p-save]").addEventListener("click", async () => {
      const triggerRaw = lb.querySelector("[data-p-trigger]").value.trim();
      const numOrNull = (el) => (el.value === "" ? null : Number(el.value));
      const profile = {
        trigger: triggerRaw === "" ? null : (triggerRaw === "-" ? "" : triggerRaw),
        trigger_mode: lb.querySelector("[data-p-triggermode]").value,
        prompt_mode: lb.querySelector("[data-p-promptmode]").value,
        prompt_real: lb.querySelector("[data-p-real]").value.trim(),
        prompt_cartoon: lb.querySelector("[data-p-cartoon]").value.trim(),
        strength: numOrNull(lb.querySelector("[data-p-strength]")),
        strength_clip: numOrNull(lb.querySelector("[data-p-clip]")),
        negative: lb.querySelector("[data-p-neg]").value.trim(),
        notes: lb.querySelector("[data-p-notes]").value.trim(),
      };
      try {
        const res = await jpost("/cft/testrun/profile", { lora_name: name, profile });
        if (!res || !res.ok) throw new Error((res && res.msg) || "保存失败");
        ui.profiles[key] = res.profile;
        close();
        if (ui.detail) renderRun(); else renderForm();
        toast("档案已保存", name);
      } catch (e) { toast("保存失败", String((e && e.message) || e)); }
    });
    lb.querySelector("[data-p-reset]").addEventListener("click", async () => {
      try {
        const res = await jpost("/cft/testrun/profile", { lora_name: name, reset: true });
        if (!res || !res.ok) throw new Error((res && res.msg) || "重置失败");
        ui.profiles[key] = res.profile;
        close();
        if (ui.detail) renderRun(); else renderForm();
        toast("已恢复自动", name);
      } catch (e) { toast("重置失败", String((e && e.message) || e)); }
    });
    document.body.appendChild(lb);
  }

  function jobById(id) {
    return ((ui.detail && ui.detail.jobs) || []).find((j) => j.id === id) || null;
  }

  function openLightbox(jobId) {
    const job = jobById(jobId);
    if (!job || !ui.detail) return;
    closeLightbox();
    const run = ui.detail.run;
    const params = run.params || {};
    const prompt = job.prompt || (params.prompts || {})[job.prompt_key] || "";
    const lb = document.createElement("div");
    lb.className = "cfttr-lb";
    lb.innerHTML = `<div class="cfttr-lb-in">
      <img src="${esc(job.image_url || job.thumb_url || "")}" alt="">
      <div class="cfttr-lb-meta">${esc(job.lora_name || "基线（无 LoRA）")} · ${job.prompt_key === "real" ? "真实版" : "卡通版"}
seed ${esc(job.seed)} · 强度 ${esc(job.strength)}${job.strength_clip != null ? " / CLIP " + esc(job.strength_clip) : ""} · ${esc(job.width || "?")}×${esc(job.height || "?")} · ${esc(job.worker_name || job.node_id || "")}${job.duration_ms ? " · " + Math.round(job.duration_ms / 100) / 10 + "s" : ""}
${esc(prompt)}</div>
      <div class="cfttr-lb-btns">
        <button class="cfttr-btn" data-lb-mark="keep">保留</button>
        <button class="cfttr-btn" data-lb-mark="drop">淘汰</button>
        <button class="cfttr-btn" data-lb-mark="maybe">待定</button>
        <button class="cfttr-btn" data-lb-copy>复制提示词</button>
        ${job.lora_name && onInsert ? '<button class="cfttr-btn" data-lb-insert>插入堆栈</button>' : ""}
        <button class="cfttr-btn" data-lb-close>关闭</button>
      </div>
    </div>`;
    lb.addEventListener("mousedown", (ev) => { if (ev.target === lb) closeLightbox(); });
    lb.querySelector("[data-lb-close]").addEventListener("click", closeLightbox);
    lb.querySelectorAll("[data-lb-mark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mark = btn.dataset.lbMark;
        try {
          const res = await jpost("/cft/testrun/mark", { run: run.id, lora_key: job.lora_key, mark });
          if (res && res.ok) {
            ui.detail.marks_map = ui.detail.marks_map || {};
            ui.detail.marks_map[job.lora_key] = res.mark;
            for (const j of ui.detail.jobs || []) if (j.lora_key === job.lora_key) j.mark = mark;
            toast("已标记", markLabel(mark));
            closeLightbox();
            renderRun();
          }
        } catch (e) { toast("标记失败", String((e && e.message) || e)); }
      });
    });
    lb.querySelector("[data-lb-copy]").addEventListener("click", () => {
      navigator.clipboard?.writeText(prompt).then(() => toast("已复制提示词", "")).catch(() => {});
    });
    const insertBtn = lb.querySelector("[data-lb-insert]");
    if (insertBtn) {
      insertBtn.addEventListener("click", () => {
        try { onInsert(job.lora_name); toast("已插入堆栈", job.lora_name); } catch (e) { toast("插入失败", String(e)); }
        closeLightbox();
      });
    }
    document.body.appendChild(lb);
    ui.lightbox = lb;
  }

  function closeLightbox() {
    if (ui.lightbox) { ui.lightbox.remove(); ui.lightbox = null; }
  }

  root.querySelector("[data-settings]").addEventListener("click", () => {
    ui.showSettings = !ui.showSettings;
    if (ui.detail) renderRun(); else renderForm();
  });

  // 首次进入：有进行中的 run 就直接看进度，否则显示表单
  try {
    const res = await jget("/cft/testrun/runs?limit=5");
    const active = ((res && res.runs) || []).find((r) => r.status === "running");
    if (active) {
      ui.runId = active.id;
      const detail = await jget("/cft/testrun/run?id=" + encodeURIComponent(active.id));
      if (detail && detail.ok) {
        ui.detail = detail.run;
        await enterRunView();
        return;
      }
    }
  } catch (_) { /* 没有历史 run 就显示表单 */ }
  renderForm();
}
