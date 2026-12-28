// CFT 工作流体检（v0.9.1）：加载工作流后检查所有模型 loader 的引用，缺什么一眼看到。
//   · 引用从节点控件的 name 值来（checkpoint / LoRA / VAE / UNet / CLIP / ControlNet / 放大 …）；
//   · 判定交给本插件 /cft/check：本地同名 → ok；唯一对照名命中 → alias（可一键修复）；
//     ＞1 个候选 → ambiguous（不替你猜）；没有 → missing；目录类型不存在 → unsupported（明说未纳入）；
//   · 缺失项搜 C 站候选（样图走 /cft/thumb 本地缓存，支持排序 / 更多结果 / 本地已有判断），
//     加入桌面端下载队列后可看进度（/cft/deps/status），完成后自动重检；
//   · 只改工作流控件值，不自动保存、不写盘；桌面端离线时明确提示，不静默失败。
// app 三级向上（与 cft_lora_picker.js 同布局约定）。
import { app } from "../../../scripts/app.js";
import { CIVITAI_TYPES, SEARCH_PAGE, SEARCH_SORTS, candidateImage, classify,
  collectRefs as collectRefsFrom, downloadTaskView, graphSig, keyOf, modelKey, paidNote,
  problemCount, queryFor, refSig, thumbNeedsBlur, thumbSrc, typeLabel, versionFiles }
  from "./cft_health_logic.js";

const ACCENT = "#e05252";
const CHECK_ENDPOINT = "/cft/check";
const SEARCH_ENDPOINT = "/cft/deps/search";
const DOWNLOAD_ENDPOINT = "/cft/deps/download";
const STATUS_ENDPOINT = "/cft/deps/status";
const LOCAL_ENDPOINT = "/cft/deps/local";
const THUMB_ENDPOINT = "/cft/thumb?u=";
const CHECK_DEBOUNCE = 450;
const RECHECK_MS = 15000;
const MAX_QUERY = 200;
const IGNORE_KEY = "cft_wh_ignore";
const HISTORY_KEY = "cft_deps_history";
const POLL_MS = 2500;
const SNAPSHOT_ENDPOINT = "/cft/snapshots";
const SNAPSHOT_GET = "/cft/snapshots/get";
const REPORT_ENDPOINT = "/cft/report";
const QUEUE_ENDPOINT = "/cft/deps/queue";
const QUEUE_ACTION = "/cft/deps/queue/action";
const SETTINGS_ENDPOINT = "/cft/settings";
const DIAG_ENDPOINT = "/cft/diag";
const QUEUE_POLL_MS = 3000;
const MAX_HISTORY = 6;
const MAX_IGNORE = 300;

const CSS = `
.cft-wh-banner { position: fixed; left: 12px; bottom: 84px; z-index: 9998; display: flex;
  align-items: center; gap: 8px; padding: 7px 10px; border-radius: 8px;
  background: var(--comfy-menu-bg, #2a2a31); color: var(--fg-color, #e8e8ec);
  border: 1px solid var(--border-color, #4a4a58);
  box-shadow: 0 8px 24px rgba(0,0,0,.45); font-size: 12px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; }
.cft-wh-banner .dot { width: 7px; height: 7px; border-radius: 50%; background: ${ACCENT}; flex: none; }
.cft-wh-banner .txt b { font-weight: 600; }
.cft-wh-banner button, .cft-wh-panel button { font-size: 11px; padding: 3px 8px; border-radius: 5px;
  cursor: pointer; color: inherit; border: 1px solid rgba(128,128,128,.45);
  background: rgba(128,128,128,.15); }
.cft-wh-banner button:hover, .cft-wh-panel button:hover { border-color: ${ACCENT}; }
.cft-wh-banner button.fix { border-color: ${ACCENT}; background: ${ACCENT}; color: #fff; }
.cft-wh-banner button.x { border: none; background: none; opacity: .6; padding: 2px 4px; }
.cft-wh-banner button.x:hover { opacity: 1; }

.cft-wh-panel { position: fixed; left: 12px; bottom: 128px; z-index: 9999;
  width: min(720px, 94vw); max-height: min(66vh, 680px); display: flex; flex-direction: column;
  background: var(--comfy-menu-bg, #232329); color: var(--fg-color, #e8e8ec);
  border: 1px solid var(--border-color, #4a4a58); border-radius: 10px;
  box-shadow: 0 18px 50px rgba(0,0,0,.55);
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 12px; overflow: hidden; }
.cft-wh-head { display: flex; align-items: center; gap: 8px; padding: 9px 12px;
  border-bottom: 1px solid rgba(128,128,128,.25); }
.cft-wh-head b { font-size: 12.5px; }
.cft-wh-head .sum { opacity: .65; font-size: 11px; }
.cft-wh-head .sp { flex: 1; }
.cft-wh-head .x { border: none; background: none; opacity: .6; font-size: 13px; padding: 2px 5px; }
.cft-wh-filter { display: flex; gap: 6px; padding: 7px 12px; flex-wrap: wrap;
  border-bottom: 1px solid rgba(128,128,128,.18); }
.cft-wh-fchip { font-size: 11px; padding: 2.5px 9px; border-radius: 20px; cursor: pointer;
  border: 1px solid rgba(128,128,128,.4); background: transparent; color: inherit; opacity: .75; }
.cft-wh-fchip.on { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; opacity: 1; }
.cft-wh-list { overflow-y: auto; padding: 4px 0; }
.cft-wh-row { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 9px; padding: 7px 12px;
  border-bottom: 1px solid rgba(128,128,128,.12); outline: none; }
.cft-wh-row:focus-visible { background: rgba(128,128,128,.12); box-shadow: inset 2px 0 0 ${ACCENT}; }
.cft-wh-row .st { width: 16px; flex: none; text-align: center; font-size: 12px; line-height: 18px; }
.cft-wh-row .st.ok { color: #6fcf97; }
.cft-wh-row .st.alias { color: #7db4e0; }
.cft-wh-row .st.ambiguous { color: #e2b93b; }
.cft-wh-row .st.unsupported { color: #8a8a96; }
.cft-wh-row .st.missing { color: ${ACCENT}; }
.cft-wh-row .main { flex: 1; min-width: 0; }
.cft-wh-row .nm { font-family: ui-monospace, Consolas, monospace; font-size: 11.5px;
  overflow-wrap: anywhere; }
.cft-wh-row .sub { font-size: 10.5px; opacity: .55; margin-top: 2px; display: flex; gap: 6px;
  flex-wrap: wrap; align-items: center; }
.cft-wh-row .sub .nx { font-size: 10px; padding: 0 4px; border-radius: 4px; cursor: pointer;
  border: 1px solid rgba(128,128,128,.35); background: transparent; color: inherit; opacity: .8; }
.cft-wh-row .sub .nx:hover { border-color: ${ACCENT}; opacity: 1; }
.cft-wh-row .act { display: flex; gap: 5px; flex: none; align-items: center; }
.cft-wh-row .act .to { font-size: 10.5px; color: #7db4e0; max-width: 180px; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.cft-wh-row .act select { max-width: 180px; font-size: 11px; padding: 2px 4px; border-radius: 5px;
  background: var(--comfy-input-bg, #1b1b1f); color: inherit;
  border: 1px solid rgba(128,128,128,.45); }
.cft-wh-row .act .ign { border: none; background: none; opacity: .45; font-size: 10.5px; }
.cft-wh-row .act .ign:hover { opacity: 1; }
.cft-wh-exp { flex-basis: 100%; margin-top: 6px; padding: 8px 10px; border-radius: 8px;
  background: rgba(128,128,128,.08); border: 1px solid rgba(128,128,128,.2); }
.cft-wh-exp .qrow { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.cft-wh-exp input[type=text] { flex: 1; min-width: 120px; padding: 4px 7px; border-radius: 5px;
  border: 1px solid rgba(128,128,128,.45); background: var(--comfy-input-bg, #1b1b1f);
  color: inherit; font-size: 11.5px; }
.cft-wh-exp select { font-size: 11px; padding: 3px 5px; border-radius: 5px;
  background: var(--comfy-input-bg, #1b1b1f); color: inherit;
  border: 1px solid rgba(128,128,128,.45); }
.cft-wh-exp .hint { font-size: 10.5px; opacity: .55; margin-top: 6px; }
.cft-wh-hist { display: flex; gap: 5px; flex-wrap: wrap; margin-top: 6px; }
.cft-wh-hist button { font-size: 10.5px; padding: 1px 7px; border-radius: 12px; opacity: .7; }
.cft-wh-hist button:hover { opacity: 1; }
.cft-wh-cand { margin-top: 8px; display: flex; flex-direction: column; gap: 7px; }
.cft-wh-cand .c { padding: 7px 8px; border-radius: 7px; background: rgba(0,0,0,.18);
  border: 1px solid rgba(128,128,128,.18); }
.cft-wh-cand .c { display: flex; gap: 8px; align-items: flex-start; }
.cft-wh-cand .cbody { flex: 1; min-width: 0; }
.cft-wh-cand .cth { flex: 0 0 46px; width: 46px; height: 46px; border-radius: 6px;
  object-fit: cover; background: rgba(128,128,128,.16); }
.cft-wh-cand .cth.blur { filter: blur(6px); cursor: help; }
.cft-wh-cand .cth.ph { display: grid; place-items: center; font-size: 9.5px; opacity: .5; }
.cft-wh-cand .cn { font-weight: 600; font-size: 11.5px; overflow-wrap: anywhere; }
.cft-wh-cand .cm { font-size: 10.5px; opacity: .65; margin-top: 2px; }
.cft-wh-cand .crow { display: flex; gap: 6px; margin-top: 6px; align-items: center; flex-wrap: wrap; }
.cft-wh-cand select { max-width: 200px; font-size: 11px; padding: 2px 4px; border-radius: 5px;
  background: var(--comfy-input-bg, #1b1b1f); color: inherit;
  border: 1px solid rgba(128,128,128,.45); }
.cft-wh-cand .res { font-size: 10.5px; margin-top: 5px; opacity: .8; }
.cft-wh-cand .local { font-size: 10px; padding: 1px 6px; border-radius: 10px; color: #6fcf97;
  border: 1px solid rgba(111,207,151,.5); }
.cft-wh-prog { margin-top: 6px; display: flex; align-items: center; gap: 7px; font-size: 10.5px; }
.cft-wh-prog .bar { flex: 1; height: 4px; border-radius: 3px; background: rgba(128,128,128,.25);
  overflow: hidden; }
.cft-wh-prog .bar i { display: block; height: 100%; width: 0; background: ${ACCENT}; }
.cft-wh-prog .txt { opacity: .7; white-space: nowrap; }
.cft-wh-more { margin-top: 6px; display: flex; justify-content: center; }
.cft-wh-more button { font-size: 11px; padding: 3px 12px; border-radius: 6px; cursor: pointer;
  background: var(--comfy-input-bg, #1b1b1f); color: inherit;
  border: 1px solid rgba(128,128,128,.45); }
.cft-wh-empty { padding: 14px 12px; opacity: .6; }
.cft-wh-foot { padding: 7px 12px; font-size: 10.5px; opacity: .55;
  border-top: 1px solid rgba(128,128,128,.2); }
`;

let styleEl = null;
function injectStyle() {
  if (styleEl && document.head.contains(styleEl)) return;
  styleEl = document.createElement("style");
  styleEl.textContent = CSS;
  document.head.appendChild(styleEl);
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function toast(summary, detail, severity) {
  try {
    app.extensionManager.toast.add({ severity: severity || "info", summary, detail: detail || "", life: 5000 });
  } catch { console.log("[cft-workflow-health]", summary, detail || ""); }
}

function readList(key) {
  try {
    const value = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(value) ? value.filter((x) => typeof x === "string") : [];
  } catch { return []; }
}

function writeList(key, list, cap) {
  try { localStorage.setItem(key, JSON.stringify((list || []).slice(0, cap))); } catch { /* 隐私模式忽略 */ }
}

// 画布 → 模型引用（纯逻辑在 cft_health_logic.js）
function collectRefs() { return collectRefsFrom(app.graph?._nodes || []); }

async function postJson(url, body) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 40000);
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    if (!res.ok) throw new Error((data && data.msg) || ("HTTP " + res.status));
    return data || {};
  } finally {
    clearTimeout(timer);
  }
}

function injectExtraStyle() {
  if (document.getElementById("cft-wh-extra")) return;
  const st = document.createElement("style");
  st.id = "cft-wh-extra";
  st.textContent = `
  .cft-wh-head select.cft-wh-set { font: inherit; font-size: 11px; padding: 2px 4px; border-radius: 6px;
    background: rgba(255,255,255,.06); color: inherit; border: 1px solid rgba(255,255,255,.16); }
  .cft-wh-queue { border-top: 1px solid rgba(255,255,255,.09); padding: 6px 10px 8px; max-height: 180px; overflow: auto; }
  .cft-wh-queue.empty { display: none; }
  .cft-wh-qhead { display: flex; align-items: center; gap: 8px; font-size: 11px; opacity: .8; margin-bottom: 4px; }
  .cft-wh-qhead b { font-size: 11.5px; opacity: 1; }
  .cft-wh-qrow { display: grid; grid-template-columns: minmax(120px, 1.4fr) 54px 90px minmax(80px, 1fr) auto; gap: 8px;
    align-items: center; font-size: 11px; padding: 3px 0; }
  .cft-wh-qrow .qn { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .cft-wh-qrow .qs { text-align: center; border-radius: 8px; padding: 1px 6px; background: rgba(255,255,255,.08); }
  .cft-wh-qrow .qs.done { background: rgba(80,200,120,.22); }
  .cft-wh-qrow .qs.failed { background: rgba(224,82,82,.25); }
  .cft-wh-qrow .qs.running { background: rgba(90,160,255,.25); }
  .cft-wh-qrow .qbar { height: 5px; border-radius: 3px; background: rgba(255,255,255,.12); overflow: hidden; }
  .cft-wh-qrow .qbar i { display: block; height: 100%; background: #5aa0ff; }
  .cft-wh-qrow .qm { opacity: .65; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .cft-wh-diag { position: fixed; inset: 0; z-index: 10030; background: rgba(0,0,0,.5); display: flex;
    align-items: center; justify-content: center; }
  .cft-wh-diag .box { width: min(680px, 92vw); max-height: 80vh; display: flex; flex-direction: column;
    background: #1e1e22; color: #e8e8ec; border-radius: 12px; border: 1px solid rgba(255,255,255,.14); }
  .cft-wh-diag .bh { display: flex; align-items: center; gap: 8px; padding: 10px 14px; border-bottom: 1px solid rgba(255,255,255,.1); }
  .cft-wh-diag pre { margin: 0; padding: 12px 14px; overflow: auto; font-size: 11px; line-height: 1.5; flex: 1; }
  .cft-wh-diag .bf { display: flex; gap: 8px; justify-content: flex-end; padding: 8px 14px; border-top: 1px solid rgba(255,255,255,.1); }`;
  document.head.appendChild(st);
}

function workflowLabel() {
  const wf = app.workflowManager?.activeWorkflow || null;
  const name = String(wf?.filename || wf?.name || wf?.suffix || "").trim();
  return name ? name.slice(0, 120) : "未命名工作流";
}

function downloadText(text, filename, mime) {
  try {
    const blob = new Blob([text], { type: mime || "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    return true;
  } catch (e) {
    toast("导出失败", String(e).slice(0, 120), "warn");
    return false;
  }
}

async function snapshotNow(label) {
  try {
    const workflow = app.graph?.serialize
      ? app.graph.serialize()
      : { nodes: app.graph?._nodes || [] };
    if (!workflow) return null;
    const data = await postJson(SNAPSHOT_ENDPOINT, { workflow, label, kind: "prefix" });
    return data.snapshot || null;
  } catch {
    return null;
  }
}

function tryAutoSave() {
  const wf = app.workflowManager?.activeWorkflow || null;
  const hasPath = !!(wf && (wf.path || wf.directory || wf.filename));
  if (!hasPath) return false;
  const run = (fn) => {
    try {
      const out = fn();
      if (out && typeof out.catch === "function") out.catch(() => {});
      return true;
    } catch { return false; }
  };
  if (run(() => app.command?.execute?.("Comfy.SaveWorkflow"))) return true;
  if (run(() => app.extensionManager?.command?.execute?.("Comfy.SaveWorkflow"))) return true;
  if (wf && typeof wf.save === "function") return run(() => wf.save());
  return false;
}

async function restoreSnapshot(id) {
  const snapId = String(id || state.lastFix?.id || "");
  if (!snapId) return;
  try {
    const res = await fetch(SNAPSHOT_GET + "?id=" + encodeURIComponent(snapId));
    const data = await res.json();
    if (!data.ok || !data.snapshot?.workflow) throw new Error(data.msg || "快照不存在");
    if (typeof app.loadGraphData !== "function") throw new Error("当前前端不支持直接载入工作流");
    await app.loadGraphData(data.snapshot.workflow);
    state.lastFix = null;
    toast("已撤销到修复前的快照", data.snapshot.label || snapId, "success");
    scheduleCheck(300, true);
    showPanel();
  } catch (e) {
    toast("撤销失败", String((e && e.message) || e).slice(0, 160), "warn");
  }
}

async function exportReport(format) {
  const refs = activeRefs().map((r) => ({ type: r.type, name: r.name }));
  if (!refs.length) { toast("没有可导出的引用", "先跑一次体检", "warn"); return; }
  try {
    const data = await postJson(REPORT_ENDPOINT, {
      refs, meta: { workflow: workflowLabel(), mode: state.settings?.preflight || "" },
    });
    if (!data.ok) throw new Error(data.msg || "报告生成失败");
    if (format === "json") {
      downloadText(JSON.stringify(data.json, null, 2), "cft-health.json", "application/json;charset=utf-8");
    } else {
      downloadText(data.markdown || "", "cft-health.md", "text/markdown;charset=utf-8");
    }
    toast("体检报告已导出", format === "json" ? "cft-health.json" : "cft-health.md", "success");
  } catch (e) {
    toast("导出失败", String((e && e.message) || e).slice(0, 160), "warn");
  }
}

async function loadSettings() {
  try {
    const res = await fetch(SETTINGS_ENDPOINT);
    const data = await res.json();
    if (data.ok) state.settings = data.settings || null;
  } catch { /* 设置读不到不影响体检 */ }
}

async function savePreflight(mode) {
  try {
    const data = await postJson(SETTINGS_ENDPOINT, { settings: { preflight: mode } });
    if (!data.ok) throw new Error(data.msg || "保存失败");
    state.settings = data.settings || { preflight: mode };
    toast("提交前体检已设为：" + ({ off: "关闭", warn: "只警告", strict: "拦下缺失" }[mode] || mode), "", "success");
  } catch (e) {
    toast("设置保存失败", String((e && e.message) || e).slice(0, 120), "warn");
  }
}

async function showDiag() {
  injectExtraStyle();
  let hello = null;
  let diag = null;
  try { hello = await (await fetch("/cft/hello")).json(); } catch { /* 忽略 */ }
  try { diag = await (await fetch(DIAG_ENDPOINT)).json(); } catch { /* 忽略 */ }
  const text = JSON.stringify({ hello, diag }, null, 2);
  const el = document.createElement("div");
  el.className = "cft-wh-diag";
  el.innerHTML = `<div class="box"><div class="bh"><b>CFT 诊断</b>
      <span style="opacity:.6;font-size:11px">插件 / 桌面端版本、契约自检与最近错误（不含路径与凭据）</span>
      <span style="flex:1"></span><button data-act="copy">复制</button>
      <button data-act="dl">下载</button><button data-act="x">✕</button></div>
    <pre></pre></div>`;
  el.querySelector("pre").textContent = text;
  document.body.appendChild(el);
  const close = () => el.remove();
  el.addEventListener("click", (ev) => { if (ev.target === el) close(); });
  el.querySelector('[data-act="x"]').addEventListener("click", close);
  el.querySelector('[data-act="copy"]').addEventListener("click", () => {
    navigator.clipboard?.writeText(text).then(() => toast("诊断信息已复制", "", "success"))
      .catch(() => toast("复制失败", "浏览器剪贴板不可用", "warn"));
  });
  el.querySelector('[data-act="dl"]').addEventListener("click", () => {
    downloadText(text, "cft-diag.json", "application/json;charset=utf-8");
  });
}

function queueStatusLabel(status) {
  return ({ queued: "排队", running: "下载中", done: "完成", failed: "失败", canceled: "已取消" })[status] || status || "";
}

function renderQueue() {
  if (!panel) return;
  const host = panel.querySelector('[data-role="queue"]');
  if (!host) return;
  const items = state.queue?.items || [];
  if (!items.length) {
    host.className = "cft-wh-queue empty";
    host.innerHTML = "";
    return;
  }
  host.className = "cft-wh-queue";
  const counts = state.queue?.counts || {};
  const head = `<div class="cft-wh-qhead"><b>下载队列</b>
    <span>排队 ${counts.queued || 0} · 下载中 ${counts.running || 0} · 完成 ${counts.done || 0} · 失败 ${counts.failed || 0}</span>
    <span style="flex:1"></span>
    ${state.queue?.desktop === false ? '<span style="color:#e2b93b">桌面端离线</span>' : ""}
    <button data-qact="clear_done">清理已结束</button></div>`;
  const rows = items.slice(-12).map((it) => {
    const pct = Math.max(0, Math.min(100, Number(it.progress) || 0));
    const isActive = it.status === "queued" || it.status === "running";
    return `<div class="cft-wh-qrow"><span class="qn" title="${esc(it.name || it.label || it.key || "")}">${esc(it.name || it.label || it.version_id)}</span>
      <span class="qs ${esc(it.status)}">${esc(queueStatusLabel(it.status))}</span>
      <span class="qbar"><i style="width:${pct}%"></i></span>
      <span class="qm" title="${esc(it.msg || "")}">${esc(it.msg || "")}</span>
      <span>${isActive ? `<button data-qact="cancel" data-qid="${esc(it.id)}">停止</button>` : ""}
        ${it.status === "failed" ? `<button data-qact="retry" data-qid="${esc(it.id)}">重试</button>` : ""}
        <button data-qact="remove" data-qid="${esc(it.id)}">移除</button></span></div>`;
  }).join("");
  host.innerHTML = head + rows;
  host.querySelectorAll("[data-qact]").forEach((btn) =>
    btn.addEventListener("click", () => queueAction(btn.dataset.qact, btn.dataset.qid)));
  if ((counts.queued || 0) + (counts.running || 0) > 0) scheduleQueuePoll();
}

function scheduleQueuePoll() {
  if (state.queueTimer) return;
  state.queueTimer = setTimeout(async () => {
    state.queueTimer = 0;
    await refreshQueue();
    if (panel) renderQueue();
  }, QUEUE_POLL_MS);
}

async function refreshQueue() {
  try {
    const res = await fetch(QUEUE_ENDPOINT);
    const data = await res.json();
    if (data && data.ok) state.queue = data;
  } catch { /* 队列接口不可用时静默（旧后端） */ }
}

async function queueAction(action, id) {
  try {
    const data = await postJson(QUEUE_ACTION, { action, id });
    state.queue = data;
    if (!data.ok) toast("队列操作失败", data.msg || "", "warn");
    if (panel) renderQueue();
  } catch (e) {
    toast("队列操作失败", String((e && e.message) || e).slice(0, 120), "warn");
  }
}

async function submitEnqueue(ref, modelIndex) {
  const st = searchState(ref);
  const model = (st.results || [])[modelIndex];
  if (!model) return;
  const mkey = modelKey(ref, modelIndex);
  const versions = model.versions || [];
  const vIdx = Math.min(st.version[mkey] ?? 0, Math.max(0, versions.length - 1));
  const version = versions[vIdx];
  const files = versionFiles(version);
  const fIdx = Math.min(st.file[mkey] ?? 0, Math.max(0, files.length - 1));
  const file = files[fIdx];
  if (!version || !file) { st.res = "这个版本没有可下载文件"; st.resModel = modelIndex; renderPanelList(); return; }
  try {
    const data = await postJson(QUEUE_ENDPOINT, {
      items: [{ model_id: model.id, version_id: version.id, file_ids: [file.id],
        name: model.name, key: keyOf(ref), label: file.name }],
    });
    if (!data.ok) throw new Error(data.msg || "入队失败");
    state.queue = data;
    toast(data.added ? "已加入下载队列" : "队列里已有这一条",
      `${model.name} · ${file.name}`, data.added ? "success" : "info");
    renderPanelList();
    renderQueue();
  } catch (e) {
    st.res = String((e && e.message) || e);
    st.resModel = modelIndex;
    renderPanelList();
  }
}

function focusNode(id) {
  const node = app.graph?.getNodeById?.(id);
  if (!node) return false;
  try { app.canvas?.centerOnNode?.(node); } catch { /* 旧前端没有这个方法 */ }
  try { app.canvas?.selectNode?.(node, false); } catch { /* 同上 */ }
  app.graph?.setDirtyCanvas?.(true, true);
  return true;
}

const state = {
  refs: [],               // 最近一次检查的引用（含 status/to/hits/targets）
  filter: "problems",     // problems | all | ignored
  typeFilter: "",         // "" = 全部类型
  bannerHiddenFor: "",
  openKeys: new Set(),    // 展开了搜索面板的引用 key
  search: {},             // key -> {query, loading, error, results, version, file, res, ...}
  checking: false,
  lastSig: "",
  openAfterCheck: false,
  lastGraphSig: "",
  lastAt: 0,
  ignore: new Set(readList(IGNORE_KEY)),
  download: {},           // key -> {taskId, name, model, file, task}
  pollTimer: 0,
  queue: null,            // {items, counts, active, desktop}（服务端下载队列）
  queueTimer: 0,
  lastFix: null,          // 最近一次修复前的快照 {id, label, at}
  settings: null,         // 插件设置（体检档位等）
};

let banner = null;
let panel = null;
let checkTimer = 0;

function activeRefs() {
  return state.refs.filter((ref) => !state.ignore.has(keyOf(ref)));
}

function hideBanner() {
  if (banner) { banner.remove(); banner = null; }
}

function hidePanel() {
  if (panel) { panel.remove(); panel = null; }
}

function persistIgnore() {
  writeList(IGNORE_KEY, Array.from(state.ignore), MAX_IGNORE);
}

function rememberQuery(query) {
  const text = String(query || "").trim();
  if (!text) return;
  const list = [text].concat(readList(HISTORY_KEY).filter((q) => q !== text));
  writeList(HISTORY_KEY, list, MAX_HISTORY);
}

function renderBanner(buckets) {
  const problems = problemCount(buckets);
  if (!problems) { hideBanner(); return; }
  const sig = refSig(state.refs.filter((r) => !state.ignore.has(keyOf(r))));
  if (sig === state.bannerHiddenFor) { hideBanner(); return; }
  hideBanner();
  const parts = [];
  if (buckets.missing.length) parts.push(`缺失 ${buckets.missing.length}`);
  if (buckets.ambiguous.length) parts.push(`多义 ${buckets.ambiguous.length}`);
  if (buckets.alias.length) parts.push(`可修复 ${buckets.alias.length}`);
  const el = document.createElement("div");
  el.className = "cft-wh-banner";
  el.innerHTML = `<span class="dot"></span>
    <span class="txt">CFT：<b>${problems} 个模型引用对不上本地</b> · ${esc(parts.join(" · "))}</span>
    ${buckets.alias.length ? `<button class="fix">修复 ${buckets.alias.length}</button>` : ""}
    <button class="open">查看</button>
    <button class="x" title="本次先不看（引用变化后重新提示）">✕</button>`;
  document.body.appendChild(el);
  banner = el;
  const fix = el.querySelector(".fix");
  if (fix) fix.addEventListener("click", () => applyFixes(buckets.alias));
  el.querySelector(".open").addEventListener("click", showPanel);
  el.querySelector(".x").addEventListener("click", () => {
    state.bannerHiddenFor = sig;
    hideBanner();
  });
}

async function applyFixes(rows) {
  const plan = [];
  for (const ref of rows) {
    if (!ref.to) continue;
    for (const target of ref.targets || []) {
      if (String(target.widget.value ?? "").trim() === ref.name) plan.push([target, ref]);
    }
  }
  if (!plan.length) {
    toast("没有可应用的修复", "控件值已经变了，正在重新检查");
    scheduleCheck(200);
    return;
  }
  // 先留快照再改：快照失败不挡修复，但会明确告知没有撤销点。
  const snap = await snapshotNow("修复前");
  if (snap) state.lastFix = snap;
  let changed = 0;
  const applied = [];
  for (const [target, ref] of plan) {
    target.widget.value = ref.to;
    changed++;
    if (!applied.includes(ref.name + " → " + ref.to)) applied.push(ref.name + " → " + ref.to);
  }
  app.graph?.setDirtyCanvas?.(true, true);
  const saved = tryAutoSave();
  toast(`已修复 ${changed} 处模型引用${saved ? "，已保存工作流" : "（未保存：Ctrl+S 或面板里撤销）"}`,
    applied.slice(0, 3).join("；") + (snap ? " · 已留修复前快照" : " · 快照未生成"),
    "success");
  if (panel) showPanel();
  scheduleCheck(350, true);
}

function copyProblemList(buckets) {
  const lines = [];
  for (const ref of buckets.alias) lines.push(`[可修复] ${typeLabel(ref.type)} · ${ref.name} → ${ref.to}`);
  for (const ref of buckets.ambiguous) lines.push(`[多义] ${typeLabel(ref.type)} · ${ref.name} → ${(ref.hits || []).join(" / ")}`);
  for (const ref of buckets.missing) lines.push(`[缺失] ${typeLabel(ref.type)} · ${ref.name}`);
  const text = lines.join("\n");
  if (!text) return;
  navigator.clipboard?.writeText(text)
    .then(() => toast("已复制模型引用名单", `${lines.length} 行`, "success"))
    .catch(() => toast("复制失败", "浏览器剪贴板不可用", "warn"));
}

function searchState(ref) {
  const key = keyOf(ref);
  let st = state.search[key];
  if (!st) {
    st = {
      query: queryFor(ref).slice(0, MAX_QUERY),
      base: "",
      sort: "",
      loading: false, error: "", results: null, version: {}, file: {}, res: "",
      nsfw: false, nextCursor: "", moreLoading: false,
      local: {}, localBusy: false,
      history: readList(HISTORY_KEY),
    };
    state.search[key] = st;
  }
  return st;
}

function thumbHtml(version, nsfw) {
  const image = candidateImage(version);
  const src = thumbSrc(image);
  if (!src) return '<span class="cth ph" title="这个版本没有可显示的样图">无图</span>';
  const blur = thumbNeedsBlur(image, nsfw);
  return `<img class="cth${blur ? " blur" : ""}" src="${esc(THUMB_ENDPOINT + encodeURIComponent(src))}"
    loading="lazy" referrerpolicy="no-referrer" alt=""
    title="${blur ? "NSFW 样图已模糊（勾选 NSFW 看原图）" : ""}">`;
}

function progressHtml(ref, refIndex, modelIndex) {
  const entry = state.download[keyOf(ref)];
  if (!entry || Number(entry.modelIndex) !== Number(modelIndex)) return "";
  const view = downloadTaskView(entry.task);
  const speed = Number(entry.task?.speed || 0);
  const extra = entry.task && entry.task.status === "downloading" && speed > 0
    ? ` · ${(speed / 1024 / 1024).toFixed(1)} MB/s` : "";
  return `<div class="cft-wh-prog" data-prog="${Number(refIndex)}|${Number(modelIndex)}">
    <span class="bar"><i style="width:${view.pct.toFixed(1)}%"></i></span>
    <span class="txt">${esc(view.text)} ${view.pct.toFixed(0)}%${esc(extra)}</span>
  </div>`;
}

function localBadge(ref, modelIndex, st) {
  const item = (st.local || {})[modelIndex];
  if (!item || !item.local || !item.local_name) return "";
  return `<span class="local" title="${esc(item.path || item.local_name)}">本地已有</span>
    <button data-uselocal="${modelIndex}">用本地名</button>`;
}

function candidateHtml(ref, model, index, st, refIndex) {
  const mkey = modelKey(ref, index);
  const versions = model.versions || [];
  const vIdx = Math.min(st.version[mkey] ?? 0, Math.max(0, versions.length - 1));
  const version = versions[vIdx] || null;
  const files = versionFiles(version);
  const fIdx = Math.min(st.file[mkey] ?? 0, Math.max(0, files.length - 1));
  const stats = model.stats || {};
  const meta = [model.creator, (model.base_models || []).slice(0, 3).join(" / "),
    stats.downloads != null ? `⬇ ${stats.downloads}` : ""].filter(Boolean).join(" · ");
  return `<div class="c" data-model="${index}">
    ${thumbHtml(version, !!st.nsfw)}
    <div class="cbody">
      <div class="cn">${esc(model.name)}</div>
      <div class="cm">${esc(meta || "—")} ${localBadge(ref, index, st)}</div>
      <div class="crow">
        <select data-ver="${index}" aria-label="选择版本">${versions.map((v, i) =>
          `<option value="${i}"${i === vIdx ? " selected" : ""}>${esc(v.name || ("版本 " + (i + 1)))}${v.base_model ? " · " + esc(v.base_model) : ""}</option>`).join("")}</select>
        <select data-file="${index}" aria-label="选择文件">${files.map((f, i) =>
          `<option value="${i}"${i === fIdx ? " selected" : ""}>${esc(f.name)} · ${(Number(f.size_kb || 0) / 1024).toFixed(0)} MB</option>`).join("")}</select>
        <button data-dl="${index}"${files.length ? "" : " disabled"}>加入下载</button>
        <button data-enq="${index}"${files.length ? "" : " disabled"} title="排进本机下载队列：可暂停/重试，ComfyUI 重启不丢">排队</button>
      </div>
      ${progressHtml(ref, refIndex, index)}
      ${st.res && Number(st.resModel) === index ? `<div class="res">${esc(st.res)}</div>` : ""}
    </div>
  </div>`;
}

function searchPanelHtml(ref, st) {
  let body = "";
  if (st.loading) body = `<div class="hint">正在搜索 C 站…</div>`;
  else if (st.error && !st.results) body = `<div class="hint" style="color:#e2b93b">${esc(st.error)}</div>`;
  else if (st.results && !st.results.length) body = `<div class="hint">没有候选；换个搜索词，或到桌面端手动找。</div>`;
  else if (st.results) {
    const more = st.nextCursor
      ? `<div class="cft-wh-more"><button data-more${st.moreLoading ? " disabled" : ""}>${
        st.moreLoading ? "正在加载…" : "更多结果"}</button></div>`
      : "";
    const refIndex = state.refs.indexOf(ref);
    body = `<div class="cft-wh-cand">${st.results.map((m, i) => candidateHtml(ref, m, i, st, refIndex)).join("")}</div>`
      + more + (st.error ? `<div class="hint" style="color:#e2b93b">${esc(st.error)}</div>` : "");
  }
  const sorts = SEARCH_SORTS.map((s) =>
    `<option value="${esc(s.value)}"${st.sort === s.value ? " selected" : ""}>${esc(s.label)}</option>`).join("");
  const hist = (st.history || []).length
    ? `<div class="cft-wh-hist">${st.history.slice(0, MAX_HISTORY).map((q) =>
      `<button data-hist="${esc(q)}" title="用这个搜索词">${esc(q)}</button>`).join("")}</div>`
    : "";
  return `<div class="cft-wh-exp">
    <div class="qrow">
      <input type="text" data-q value="${esc(st.query)}" placeholder="C 站搜索词（默认用文件名）" aria-label="搜索词">
      <select data-sort aria-label="排序">${sorts}</select>
      <input type="text" data-base value="${esc(st.base)}" placeholder="Base（可选）" style="flex:0 0 110px" aria-label="Base 模型过滤">
      <label style="font-size:10.5px;opacity:.7"><input type="checkbox" data-nsfw${st.nsfw ? " checked" : ""}> NSFW</label>
      <button data-search>搜索</button>
    </div>
    ${hist}
    ${body}
    ${!st.results && !st.loading && !st.error ? `<div class="hint">搜索走桌面端的 C 站通道；桌面端未运行时会明确报错，不会假装有结果。</div>` : ""}
  </div>`;
}

function rowHtml(ref, index) {
  const key = keyOf(ref);
  const st = ref.status;
  const icon = { ok: "✓", alias: "↗", ambiguous: "?", missing: "✕", unsupported: "–" }[st] || "•";
  const nodeIds = [...new Set((ref.targets || []).map((t) => t.node?.id).filter((v) => v != null))];
  const nodes = nodeIds.slice(0, 6).map((id) =>
    `<button class="nx" data-node="${esc(id)}" title="在画布中定位这个节点">#${esc(id)}</button>`).join("");
  const ignored = state.ignore.has(key);
  const sub = `<span class="ty">${esc(typeLabel(ref.type))}</span>` +
    (nodeIds.length ? `<span>节点 ${nodes}</span>` : "") +
    (st === "unsupported" ? `<span>未纳入体检</span>` : "") +
    (ignored ? `<span>已忽略</span>` : "");
  let act = "";
  if (ignored) {
    act = `<button data-unignore="${index}">恢复</button>`;
  } else if (st === "alias") {
    act = `<span class="to" title="${esc(ref.to)}">→ ${esc(ref.to)}</span><button data-fix="${index}">采用</button>`;
  } else if (st === "ambiguous") {
    const hits = (ref.hits || []).map((h) => `<option value="${esc(h)}">${esc(h)}</option>`).join("");
    act = `<select data-hit="${index}" aria-label="选择本地文件">${hits}</select><button data-adopt="${index}">采用</button>`;
  } else if (st === "missing") {
    act = `<button data-find="${index}">${state.openKeys.has(key) ? "收起" : "搜索下载"}</button>`;
  } else {
    act = `<span class="to">本地已有</span>`;
  }
  if (st !== "ok" && st !== "unsupported" && !ignored) {
    act += `<button class="ign" data-ignore="${index}" title="不再提示这条引用">忽略</button>`;
  }
  const expand = st === "missing" && state.openKeys.has(key)
    ? searchPanelHtml(ref, searchState(ref)) : "";
  return `<div class="cft-wh-row" data-i="${index}" data-key="${esc(key)}" tabindex="0"
      role="listitem" aria-label="${esc(typeLabel(ref.type))} ${esc(ref.name)}">
    <span class="st ${esc(st)}">${icon}</span>
    <div class="main"><div class="nm" title="${esc(ref.name)}">${esc(ref.name)}</div>
      <div class="sub">${sub}</div></div>
    <div class="act">${act}</div>
    ${expand}
  </div>`;
}

function showPanel() {
  injectStyle();
  hidePanel();
  const buckets = classify(activeRefs());
  const el = document.createElement("div");
  el.className = "cft-wh-panel";
  const mode = state.settings?.preflight || "warn";
  const modeOpt = (value, label) =>
    `<option value="${value}"${mode === value ? " selected" : ""}>${label}</option>`;
  el.innerHTML = `<div class="cft-wh-head">
      <b>工作流模型体检</b><span class="sum">${activeRefs().length} 条引用 · 缺失 ${buckets.missing.length} · 多义 ${buckets.ambiguous.length} · 可修复 ${buckets.alias.length}</span>
      <span class="sp"></span>
      <button data-act="recheck">重新检查</button>
      ${buckets.alias.length ? '<button data-act="fixall">全部修复</button>' : ""}
      ${state.lastFix ? '<button data-act="undo" title="载入修复前快照">↩ 撤销修复</button>' : ""}
      <button data-act="copy">复制名单</button>
      <button data-act="report">导出报告</button>
      <button data-act="diag">诊断</button>
      <select class="cft-wh-set" data-role="preflight" aria-label="提交前体检档位" title="提交生成前自动体检：只警告 / 拦下缺失 / 关闭">
        ${modeOpt("warn", "预检：只警告")}${modeOpt("strict", "预检：拦下缺失")}${modeOpt("off", "预检：关闭")}
      </select>
      <button class="x" data-act="close" aria-label="关闭">✕</button>
    </div>
    <div class="cft-wh-filter" data-role="filters"></div>
    <div class="cft-wh-list" role="list" tabindex="-1"></div>
    <div class="cft-wh-queue empty" data-role="queue"></div>
    <div class="cft-wh-foot">修复会先留一份工作流快照（可撤销），有路径的工作流修完自动保存；下载先进本机队列，重启 ComfyUI 不丢。</div>`;
  document.body.appendChild(el);
  panel = el;
  renderFilters();
  renderPanelList();
  el.querySelector('[data-act="close"]').addEventListener("click", hidePanel);
  el.querySelector('[data-act="recheck"]').addEventListener("click", () => scheduleCheck(0, true));
  const fixAll = el.querySelector('[data-act="fixall"]');
  if (fixAll) fixAll.addEventListener("click", () => applyFixes(buckets.alias));
  el.querySelector('[data-act="copy"]').addEventListener("click", () => copyProblemList(buckets));
  const undo = el.querySelector('[data-act="undo"]');
  if (undo) undo.addEventListener("click", () => restoreSnapshot());
  el.querySelector('[data-act="report"]').addEventListener("click", () => exportReport("md"));
  el.querySelector('[data-act="diag"]').addEventListener("click", showDiag);
  const preflight = el.querySelector('[data-role="preflight"]');
  if (preflight) preflight.addEventListener("change", () => savePreflight(preflight.value));
  el.addEventListener("keydown", onPanelKeydown);
  injectExtraStyle();
  refreshQueue().then(() => { if (panel === el) renderQueue(); });
}

function renderFilters() {
  if (!panel) return;
  const host = panel.querySelector('[data-role="filters"]');
  if (!host) return;
  const refs = activeRefs();
  const problems = refs.filter((r) => r.status !== "ok" && r.status !== "unsupported");
  const counts = new Map();
  for (const ref of refs) counts.set(ref.type, (counts.get(ref.type) || 0) + 1);
  const chips = [`<button class="cft-wh-fchip${state.filter === "problems" ? " on" : ""}" data-filter="problems">只看问题 ${problems.length}</button>`,
    `<button class="cft-wh-fchip${state.filter === "all" ? " on" : ""}" data-filter="all">全部 ${refs.length}</button>`];
  if (state.ignore.size) {
    chips.push(`<button class="cft-wh-fchip${state.filter === "ignored" ? " on" : ""}" data-filter="ignored">已忽略 ${state.ignore.size}</button>`);
  }
  chips.push(`<button class="cft-wh-fchip${state.typeFilter === "" ? " on" : ""}" data-type="">全部类型</button>`);
  for (const [type, count] of counts) {
    chips.push(`<button class="cft-wh-fchip${state.typeFilter === type ? " on" : ""}" data-type="${esc(type)}">${esc(typeLabel(type))} ${count}</button>`);
  }
  host.innerHTML = chips.join("");
  host.querySelectorAll("[data-filter]").forEach((btn) =>
    btn.addEventListener("click", () => { state.filter = btn.dataset.filter; renderFilters(); renderPanelList(); }));
  host.querySelectorAll("[data-type]").forEach((btn) =>
    btn.addEventListener("click", () => { state.typeFilter = btn.dataset.type || ""; renderFilters(); renderPanelList(); }));
}

function currentRows() {
  const refs = state.refs;
  let rows;
  if (state.filter === "ignored") rows = refs.filter((r) => state.ignore.has(keyOf(r)));
  else {
    const active = refs.filter((r) => !state.ignore.has(keyOf(r)));
    rows = state.filter === "all" ? active : active.filter((r) => r.status !== "ok" && r.status !== "unsupported");
  }
  if (state.typeFilter) rows = rows.filter((r) => r.type === state.typeFilter);
  return rows;
}

function renderPanelList() {
  if (!panel) return;
  const list = panel.querySelector(".cft-wh-list");
  if (!list) return;
  const rows = currentRows();
  list.innerHTML = rows.length
    ? rows.map((r) => rowHtml(r, state.refs.indexOf(r))).join("")
    : '<div class="cft-wh-empty">没有需要处理的模型引用。</div>';
  bindRows(list);
  bindSearch(list);
}

function bindRows(list) {
  const refAt = (el) => {
    const host = el.closest("[data-i]");
    if (!host) return null;
    const index = Number(host.dataset.i);
    return Number.isInteger(index) ? state.refs[index] : null;
  };

  list.querySelectorAll("[data-node]").forEach((btn) =>
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (!focusNode(Number(btn.dataset.node))) toast("找不到该节点", "可能已被删除", "warn");
    }));

  list.querySelectorAll("[data-fix]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (ref) applyFixes([ref]);
    }));

  list.querySelectorAll("[data-adopt]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      const sel = btn.parentElement?.querySelector("[data-hit]");
      const pick = sel ? sel.value : "";
      if (ref && pick) applyFixes([Object.assign({}, ref, { to: pick })]);
    }));

  list.querySelectorAll("[data-find]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      const key = keyOf(ref);
      if (state.openKeys.has(key)) state.openKeys.delete(key);
      else state.openKeys.add(key);
      renderPanelList();
      const rowEl = Array.from(panel?.querySelectorAll(".cft-wh-row") || [])
        .find((el) => el.dataset.key === key);
      rowEl?.querySelector("[data-q]")?.focus();
    }));

  list.querySelectorAll("[data-ignore]").forEach((btn) =>
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const ref = refAt(btn);
      if (!ref) return;
      state.ignore.add(keyOf(ref));
      persistIgnore();
      state.bannerHiddenFor = "";
      renderPanelList();
      renderFilters();
      renderBanner(classify(activeRefs()));
    }));

  list.querySelectorAll("[data-unignore]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      state.ignore.delete(keyOf(ref));
      persistIgnore();
      renderFilters();
      renderPanelList();
      renderBanner(classify(activeRefs()));
    }));
}

function bindSearch(list) {
  const refAt = (el) => {
    const host = el.closest("[data-i]");
    if (!host) return null;
    const index = Number(host.dataset.i);
    return Number.isInteger(index) ? state.refs[index] : null;
  };

  list.querySelectorAll("[data-search]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      const box = btn.closest(".cft-wh-exp");
      const st = searchState(ref);
      st.base = String(box?.querySelector("[data-base]")?.value || "").trim();
      st.sort = String(box?.querySelector("[data-sort]")?.value || "");
      st.nsfw = !!box?.querySelector("[data-nsfw]")?.checked;
      runSearch(ref, String(box?.querySelector("[data-q]")?.value || "").trim(), st.nsfw);
    }));

  list.querySelectorAll("[data-hist]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      const box = btn.closest(".cft-wh-exp");
      const input = box?.querySelector("[data-q]");
      if (ref && input) { input.value = btn.dataset.hist || ""; input.focus(); }
    }));

  list.querySelectorAll("[data-more]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      const st = searchState(ref);
      runSearch(ref, st.query, st.nsfw, { cursor: st.nextCursor, append: true });
    }));

  list.querySelectorAll("[data-ver]").forEach((sel) =>
    sel.addEventListener("change", () => {
      const ref = refAt(sel);
      if (!ref) return;
      const st = searchState(ref);
      const mkey = modelKey(ref, Number(sel.dataset.ver) || 0);
      st.version[mkey] = Number(sel.value) || 0;
      st.file[mkey] = 0;
      st.local = {};
      renderPanelList();
      checkLocals(ref, st);
    }));

  list.querySelectorAll("[data-file]").forEach((sel) =>
    sel.addEventListener("change", () => {
      const ref = refAt(sel);
      if (!ref) return;
      const st = searchState(ref);
      st.file[modelKey(ref, Number(sel.dataset.file) || 0)] = Number(sel.value) || 0;
    }));

  list.querySelectorAll("[data-uselocal]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      const st = ref ? searchState(ref) : null;
      const item = st ? (st.local || {})[Number(btn.dataset.uselocal)] : null;
      if (ref && item && item.local_name) {
        applyFixes([Object.assign({}, ref, { to: item.local_name })]);
      }
    }));

  list.querySelectorAll("[data-dl]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      submitDownload(ref, Number(btn.dataset.dl) || 0);
    }));

  list.querySelectorAll("[data-enq]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      submitEnqueue(ref, Number(btn.dataset.enq) || 0);
    }));
}

function onPanelKeydown(ev) {
  if (!panel) return;
  if (ev.key === "Escape") {
    if (panel.contains(document.activeElement)) { ev.preventDefault(); hidePanel(); }
    return;
  }
  if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
  const rows = Array.from(panel.querySelectorAll(".cft-wh-row"));
  if (!rows.length) return;
  const active = document.activeElement;
  const index = rows.indexOf(active);
  const next = ev.key === "ArrowDown"
    ? (index < 0 ? 0 : Math.min(rows.length - 1, index + 1))
    : (index <= 0 ? 0 : index - 1);
  ev.preventDefault();
  rows[next].focus();
}

async function runSearch(ref, query, nsfw, opts = {}) {
  const st = searchState(ref);
  if (!query) { st.error = "搜索词为空"; st.loading = false; renderPanelList(); return; }
  const append = !!opts.append && !!st.results;
  const cursor = append ? String(opts.cursor || st.nextCursor || "") : "";
  st.query = query.slice(0, MAX_QUERY);
  st.nsfw = !!nsfw;
  st.error = "";
  if (append) {
    st.moreLoading = true;
  } else {
    st.loading = true;
    st.res = "";
    st.results = null;
    st.version = {};
    st.file = {};
    st.local = {};
    st.nextCursor = "";
    rememberQuery(st.query);
    st.history = readList(HISTORY_KEY);
  }
  renderPanelList();
  try {
    const data = await postJson(SEARCH_ENDPOINT, {
      query: st.query, limit: SEARCH_PAGE, nsfw: !!nsfw,
      types: CIVITAI_TYPES[ref.type] || "", cursor,
      sort: st.sort || "", base_models: st.base || "",
    });
    if (!data.ok) throw new Error(data.msg || "搜索失败");
    const items = Array.isArray(data.items) ? data.items : [];
    st.results = append ? (st.results || []).concat(items) : items;
    st.nextCursor = items.length ? String(data.next_cursor || "") : "";
  } catch (e) {
    st.error = String((e && e.message) || e);
    if (append) st.nextCursor = st.nextCursor || "";
  } finally {
    st.loading = false;
    st.moreLoading = false;
  }
  renderPanelList();
  checkLocals(ref, st);
}

async function checkLocals(ref, st) {
  if (!st || !st.results || st.localBusy) return;
  const probes = [];
  st.results.forEach((model, index) => {
    const versions = model.versions || [];
    const vIdx = Math.min(st.version[modelKey(ref, index)] ?? 0, Math.max(0, versions.length - 1));
    const version = versions[vIdx];
    const files = versionFiles(version);
    const file = files[Math.min(st.file[modelKey(ref, index)] ?? 0, Math.max(0, files.length - 1))];
    if (!file) return;
    probes.push({ index, name: file.name, version_id: version.id, type: ref.type, key: modelKey(ref, index) });
  });
  if (!probes.length) return;
  st.localBusy = true;
  try {
    const data = await postJson(LOCAL_ENDPOINT, {
      refs: probes.map((p) => ({ name: p.name, version_id: p.version_id, type: p.type })),
    });
    if (!data.ok) return;
    const items = Array.isArray(data.items) ? data.items : [];
    st.local = {};
    probes.forEach((probe, i) => {
      const item = items[i];
      if (!item) return;
      st.local[probe.index] = item;
    });
  } catch { /* 本地索引不可用时不挡搜索 */ }
  finally { st.localBusy = false; }
  if (panel && st.results) { renderFilters(); renderPanelList(); }
}

async function submitDownload(ref, modelIndex) {
  const st = searchState(ref);
  const model = (st.results || [])[modelIndex];
  if (!model) return;
  const mkey = modelKey(ref, modelIndex);
  const versions = model.versions || [];
  const vIdx = Math.min(st.version[mkey] ?? 0, Math.max(0, versions.length - 1));
  const version = versions[vIdx];
  const files = versionFiles(version);
  const fIdx = Math.min(st.file[mkey] ?? 0, Math.max(0, files.length - 1));
  const file = files[fIdx];
  if (!version || !file) {
    st.res = "这个版本没有可下载文件";
    st.resModel = modelIndex;
    renderPanelList();
    return;
  }
  const local = (st.local || {})[modelIndex];
  if (local && local.local && local.local_name) {
    st.res = "本地已有这个文件，直接用本地名即可";
    st.resModel = modelIndex;
    renderPanelList();
    return;
  }
  st.res = "正在提交下载…";
  st.resModel = modelIndex;
  renderPanelList();
  try {
    const data = await postJson(DOWNLOAD_ENDPOINT, {
      items: [{ model_id: model.id, version_id: version.id, file_ids: [file.id] }],
    });
    if (!data.ok) {
      const first = Array.isArray(data.items) && data.items[0] ? data.items[0] : null;
      const paid = paidNote(first);
      const detail = first ? first.msg : "";
      st.res = paid || data.msg || detail || "下载提交失败";
      if (paid) toast("未加入下载队列", paid, "warn");
    } else {
      const first = Array.isArray(data.items) ? data.items[0] : null;
      const task = (data.task_ids || [])[0] || (first && first.task_id) || "";
      const paid = paidNote(first);
      st.res = paid || (first && first.ok === false
        ? (first.msg || "该文件未加入队列")
        : "已加入桌面端下载队列" + (task ? " · " + task : ""));
      if (task) {
        state.download[keyOf(ref)] = {
          taskId: String(task), modelIndex, refIndex: state.refs.indexOf(ref), model, file,
          task: { task_id: String(task), status: "pending", progress: 0 },
        };
        ensurePoll();
      }
      if (paid) toast("未加入下载队列", paid, "warn");
      else toast("已提交下载", `${model.name} · ${file.name}`, "success");
    }
  } catch (e) {
    st.res = String((e && e.message) || e);
  }
  renderPanelList();
}

function ensurePoll() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(pollTasks, POLL_MS);
  pollTasks();
}

function activeDownloads() {
  return Object.entries(state.download)
    .filter(([, entry]) => entry && entry.taskId && entry.task && [
      "pending", "downloading", "retrying", "paused",
    ].includes(String(entry.task.status || "pending")));
}

async function pollTasks() {
  const active = activeDownloads();
  if (!active.length) {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = 0; }
    return;
  }
  let data = null;
  try {
    data = await postJson(STATUS_ENDPOINT, { task_ids: active.map(([, e]) => e.taskId) });
  } catch {
    return;
  }
  if (!data || !data.ok) return;
  const byId = new Map((data.tasks || []).map((t) => [String(t.task_id), t]));
  let finished = 0;
  for (const [key, entry] of Object.entries(state.download)) {
    const task = byId.get(String(entry.taskId));
    if (!task) continue;
    const before = String(entry.task?.status || "");
    entry.task = task;
    if (before !== "done" && task.status === "done") {
      finished++;
      toast("下载完成", `${entry.model?.name || ""} · ${task.filename || ""}`.trim(), "success");
    } else if (before !== "error" && task.status === "error") {
      toast("下载失败", String(task.error || "").slice(0, 120), "warn");
    }
    updateProgressDom(key);
  }
  if (finished) {
    scheduleCheck(600, true);
    if (panel) renderPanelList();
  }
}

function updateProgressDom(key) {
  if (!panel) return;
  const entry = state.download[key];
  if (!entry) return;
  const host = panel.querySelector(`[data-prog="${Number(entry.refIndex)}|${Number(entry.modelIndex)}"]`);
  if (!host) return;
  const view = downloadTaskView(entry.task);
  const bar = host.querySelector(".bar i");
  if (bar) bar.style.width = view.pct.toFixed(1) + "%";
  const txt = host.querySelector(".txt");
  if (txt) txt.textContent = `${view.text} ${view.pct.toFixed(0)}%`;
}

async function checkNow(force = false) {
  if (state.checking) { scheduleCheck(400); return; }
  const refs = collectRefs();
  if (!refs.length) {
    state.refs = [];
    hideBanner();
    hidePanel();
    if (state.openAfterCheck) {
      state.openAfterCheck = false;
      toast("工作流里没有模型引用", "画布上的 loader 都没有可检查的文件控件", "info");
    }
    return;
  }
  const sig = graphSig(refs);
  if (!force && sig === state.lastGraphSig && Date.now() - state.lastAt < 45000) return;
  state.checking = true;
  state.lastGraphSig = sig;
  state.lastAt = Date.now();
  try {
    const data = await postJson(CHECK_ENDPOINT, {
      refs: refs.map((r) => ({ type: r.type, name: r.name })),
    });
    if (!data.ok) throw new Error(data.msg || "体检失败");
    const byKey = new Map();
    for (const item of data.results || []) byKey.set(item.type + "\u0000" + item.name, item);
    for (const ref of refs) {
      const hit = byKey.get(keyOf(ref));
      ref.status = hit ? hit.status : "unknown";
      ref.to = hit ? hit.to : "";
      ref.hits = hit ? hit.hits : [];
    }
    state.refs = refs;
    const sig2 = refSig(activeRefs());
    if (sig2 !== state.lastSig) {
      state.lastSig = sig2;
      if (panel) showPanel();
    }
    const buckets = classify(activeRefs());
    if (!problemCount(buckets)) {
      hideBanner();
      const keepOpen = state.openAfterCheck || !!panel;
      state.openAfterCheck = false;
      if (!keepOpen) hidePanel();
      else if (panel) { renderFilters(); renderPanelList(); }
      else {
        showPanel();
        toast("模型引用全部在位", `${refs.length} 条引用都对上本地文件`, "success");
      }
    } else {
      renderBanner(buckets);
      if (panel) { renderFilters(); renderPanelList(); }
      if (state.openAfterCheck) { state.openAfterCheck = false; showPanel(); }
    }
  } catch (e) {
    console.error("[cft-workflow-health] 体检失败", e);
    toast("模型体检失败", String((e && e.message) || e), "warn");
  } finally {
    state.checking = false;
  }
}

function scheduleCheck(delay = CHECK_DEBOUNCE, force = false) {
  clearTimeout(checkTimer);
  checkTimer = setTimeout(() => checkNow(force), delay);
}

app.registerExtension({
  name: "CFT.WorkflowHealth",
  async setup() {
    injectStyle();
    try {
      if (typeof app.loadGraphData === "function" && !app.__cftHealthHooked) {
        app.__cftHealthHooked = true;
        const original = app.loadGraphData.bind(app);
        app.loadGraphData = async function (...args) {
          const result = await original(...args);
          scheduleCheck(900, true);
          return result;
        };
      }
    } catch (e) { console.error("[cft-workflow-health] 工作流加载钩子安装失败", e); }
    loadSettings().then(() => { if (panel) showPanel(); });
    scheduleCheck(1500, true);
    setInterval(() => {
      if (document.visibilityState === "visible") scheduleCheck(0);
    }, RECHECK_MS);
  },
  getCanvasMenuOptions() {
    return [null, {
      content: "CFT：检查模型引用",
      callback: () => {
        state.bannerHiddenFor = "";
        state.openAfterCheck = true;
        scheduleCheck(0, true);
      },
    }, {
      content: "CFT：导出体检报告",
      callback: () => exportReport("md"),
    }, {
      content: "CFT：诊断信息",
      callback: () => showDiag(),
    }];
  },
});

export { collectRefs, checkNow, scheduleCheck };
