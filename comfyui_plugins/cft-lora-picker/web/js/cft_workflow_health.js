// CFT 工作流体检（v0.8.0）：加载工作流后检查所有模型 loader 的引用，缺什么一眼看到。
//   · 引用从节点控件的 name 值来（checkpoint / LoRA / VAE / UNet / CLIP / ControlNet / 放大 …）；
//   · 判定交给本插件 /cft/check：本地同名 → ok；唯一对照名命中 → alias（可一键修复）；
//     ＞1 个候选 → ambiguous（不替你猜）；没有 → missing；
//   · 缺失项可直接搜 C 站候选并加入桌面端下载队列（/cft/deps/search、/cft/deps/download）；
//   · 只改工作流控件值，不自动保存、不写盘；桌面端离线时明确提示，不静默失败。
// app 三级向上（与 cft_lora_picker.js 同布局约定）。
import { app } from "../../../scripts/app.js";
import { CIVITAI_TYPES, candidateImage, classify, collectRefs as collectRefsFrom,
  keyOf, modelKey, problemCount, queryFor, refSig, thumbNeedsBlur, thumbSrc,
  typeLabel, versionFiles }
  from "./cft_health_logic.js";

const ACCENT = "#e05252";
const CHECK_ENDPOINT = "/cft/check";
const SEARCH_ENDPOINT = "/cft/deps/search";
const DOWNLOAD_ENDPOINT = "/cft/deps/download";
const CHECK_DEBOUNCE = 450;
const RECHECK_MS = 15000;
const MAX_QUERY = 200;

const CSS = `
.cft-wh-banner { position: fixed; left: 12px; bottom: 84px; z-index: 9998; display: flex;
  align-items: center; gap: 8px; padding: 7px 10px; border-radius: 8px;
  background: #2a2a31; color: #e8e8ec; border: 1px solid #4a4a58;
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
  width: min(660px, 94vw); max-height: min(64vh, 640px); display: flex; flex-direction: column;
  background: #232329; color: #e8e8ec; border: 1px solid #4a4a58; border-radius: 10px;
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
  border-bottom: 1px solid rgba(128,128,128,.12); }
.cft-wh-row .st { width: 16px; flex: none; text-align: center; font-size: 12px; line-height: 18px; }
.cft-wh-row .st.ok { color: #6fcf97; }
.cft-wh-row .st.alias { color: #7db4e0; }
.cft-wh-row .st.ambiguous { color: #e2b93b; }
.cft-wh-row .st.missing { color: ${ACCENT}; }
.cft-wh-row .main { flex: 1; min-width: 0; }
.cft-wh-row .nm { font-family: ui-monospace, Consolas, monospace; font-size: 11.5px;
  overflow-wrap: anywhere; }
.cft-wh-row .sub { font-size: 10.5px; opacity: .55; margin-top: 2px; display: flex; gap: 6px;
  flex-wrap: wrap; }
.cft-wh-row .sub .ty { border: 1px solid rgba(128,128,128,.4); border-radius: 6px; padding: 0 5px; }
.cft-wh-row .act { display: flex; gap: 5px; flex: none; align-items: center; }
.cft-wh-row .act .to { font-size: 10.5px; color: #7db4e0; max-width: 180px; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.cft-wh-row .act select { max-width: 180px; font-size: 11px; padding: 2px 4px; border-radius: 5px;
  background: #1b1b1f; color: inherit; border: 1px solid rgba(128,128,128,.45); }
.cft-wh-exp { flex-basis: 100%; margin-top: 6px; padding: 8px 10px; border-radius: 8px;
  background: rgba(128,128,128,.08); border: 1px solid rgba(128,128,128,.2); }
.cft-wh-exp .qrow { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.cft-wh-exp input[type=text] { flex: 1; min-width: 140px; padding: 4px 7px; border-radius: 5px;
  border: 1px solid rgba(128,128,128,.45); background: #1b1b1f; color: inherit; font-size: 11.5px; }
.cft-wh-exp .hint { font-size: 10.5px; opacity: .55; margin-top: 6px; }
.cft-wh-cand { margin-top: 8px; display: flex; flex-direction: column; gap: 7px; }
.cft-wh-cand .c { padding: 7px 8px; border-radius: 7px; background: rgba(0,0,0,.18);
  border: 1px solid rgba(128,128,128,.18); }
.cft-wh-cand .cn { font-weight: 600; font-size: 11.5px; overflow-wrap: anywhere; }
.cft-wh-cand .cm { font-size: 10.5px; opacity: .65; margin-top: 2px; }
.cft-wh-cand .crow { display: flex; gap: 6px; margin-top: 6px; align-items: center; flex-wrap: wrap; }
.cft-wh-cand select { max-width: 210px; font-size: 11px; padding: 2px 4px; border-radius: 5px;
  background: #1b1b1f; color: inherit; border: 1px solid rgba(128,128,128,.45); }
.cft-wh-cand .res { font-size: 10.5px; margin-top: 5px; opacity: .8; }
.cft-wh-cand .c { display: flex; gap: 8px; align-items: flex-start; }
.cft-wh-cand .cbody { flex: 1; min-width: 0; }
.cft-wh-cand .cth { flex: 0 0 46px; width: 46px; height: 46px; border-radius: 6px;
  object-fit: cover; background: rgba(128,128,128,.16); }
.cft-wh-cand .cth.blur { filter: blur(6px); cursor: help; }
.cft-wh-cand .cth.ph { display: grid; place-items: center; font-size: 9.5px; opacity: .5; }
.cft-wh-more { margin-top: 6px; display: flex; justify-content: center; }
.cft-wh-more button { font-size: 11px; padding: 3px 12px; border-radius: 6px; cursor: pointer;
  background: #1b1b1f; color: inherit; border: 1px solid rgba(128,128,128,.45); }
.cft-wh-empty { padding: 14px 12px; opacity: .6; }
.cft-wh-foot { padding: 7px 12px; font-size: 10.5px; opacity: .55;
  border-top: 1px solid rgba(128,128,128,.2); }
`;

let styleInjected = false;
function injectStyle() {
  if (styleInjected) return;
  const st = document.createElement("style");
  st.textContent = CSS;
  document.head.appendChild(st);
  styleInjected = true;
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

// 画布 → 模型引用（纯逻辑在 cft_health_logic.js）
function collectRefs() { return collectRefsFrom(app.graph?._nodes || []); }

async function postJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) throw new Error((data && data.msg) || ("HTTP " + res.status));
  return data || {};
}

const state = {
  refs: [],               // 最近一次检查的引用（含 status/to/hits/targets）
  filter: "problems",     // problems | all
  bannerHiddenFor: "",
  openKeys: new Set(),    // 展开了搜索面板的引用 key
  search: {},             // key -> {query, loading, error, results, version:{}, file:{}, res}
  checking: false,
  lastSig: "",
  openAfterCheck: false,
};

let banner = null;
let panel = null;
let checkTimer = 0;

function hideBanner() {
  if (banner) { banner.remove(); banner = null; }
}

function hidePanel() {
  if (panel) { panel.remove(); panel = null; }
}

function renderBanner(buckets) {
  const problems = problemCount(buckets);
  if (!problems) { hideBanner(); return; }
  const sig = refSig(state.refs);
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

function applyFixes(rows) {
  let changed = 0;
  const applied = [];
  for (const ref of rows) {
    if (!ref.to) continue;
    let hits = 0;
    for (const target of ref.targets || []) {
      if (String(target.widget.value ?? "").trim() === ref.name) {
        target.widget.value = ref.to;
        hits++;
      }
    }
    if (hits) { changed += hits; applied.push(ref.name + " → " + ref.to); }
  }
  if (!changed) { toast("没有可应用的修复", "控件值已经变了，正在重新检查"); scheduleCheck(200); return; }
  app.graph?.setDirtyCanvas?.(true, true);
  toast(`已修复 ${changed} 处模型引用（未保存，确认后自行保存工作流）`, applied.slice(0, 3).join("；"));
  scheduleCheck(350);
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

// 搜索状态按引用 key 持久化：重渲染面板时查询词/候选/选择都不丢
function searchState(ref) {
  const key = keyOf(ref);
  let st = state.search[key];
  if (!st) {
    st = {
      query: queryFor(ref).slice(0, MAX_QUERY),
      loading: false, error: "", results: null, version: {}, file: {}, res: "",
      nsfw: false, nextCursor: "", moreLoading: false,
    };
    state.search[key] = st;
  }
  return st;
}

function candidateHtml(ref, model, index, st) {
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
      <div class="cm">${esc(meta || "—")}</div>
      <div class="crow">
        <select data-ver="${index}">${versions.map((v, i) =>
          `<option value="${i}"${i === vIdx ? " selected" : ""}>${esc(v.name || ("版本 " + (i + 1)))}${v.base_model ? " · " + esc(v.base_model) : ""}</option>`).join("")}</select>
        <select data-file="${index}">${files.map((f, i) =>
          `<option value="${i}"${i === fIdx ? " selected" : ""}>${esc(f.name)} · ${(Number(f.size_kb || 0) / 1024).toFixed(0)} MB</option>`).join("")}</select>
        <button data-dl="${index}"${files.length ? "" : " disabled"}>加入下载</button>
      </div>
      ${st.res && Number(st.resModel) === index ? `<div class="res">${esc(st.res)}</div>` : ""}
    </div>
  </div>`;
}

function thumbHtml(version, nsfw) {
  const image = candidateImage(version);
  const src = thumbSrc(image);
  if (!src) return '<span class="cth ph" title="这个版本没有可显示的样图">无图</span>';
  const blur = thumbNeedsBlur(image, nsfw);
  return `<img class="cth${blur ? " blur" : ""}" src="${esc(src)}" loading="lazy"
    referrerpolicy="no-referrer" alt="" title="${blur ? "NSFW 样图已模糊（勾选 NSFW 看原图）" : ""}">`;
}

function searchPanelHtml(ref, st) {
  let body = "";
  if (st.loading) body = `<div class="hint">正在搜索 C 站…</div>`;
  else if (st.error) body = `<div class="hint" style="color:#e2b93b">${esc(st.error)}</div>`;
  else if (st.results && !st.results.length) body = `<div class="hint">没有候选；换个搜索词，或到桌面端手动找。</div>`;
  else if (st.results) {
    const more = st.nextCursor
      ? `<div class="cft-wh-more"><button data-more${st.moreLoading ? " disabled" : ""}>${
        st.moreLoading ? "正在加载…" : "更多结果"}</button></div>`
      : "";
    body = `<div class="cft-wh-cand">${st.results.map((m, i) => candidateHtml(ref, m, i, st)).join("")}</div>`
      + more + (st.error ? `<div class="hint" style="color:#e2b93b">${esc(st.error)}</div>` : "");
  }
  return `<div class="cft-wh-exp">
    <div class="qrow">
      <input type="text" data-q value="${esc(st.query)}" placeholder="C 站搜索词（默认用文件名）">
      <label style="font-size:10.5px;opacity:.7"><input type="checkbox" data-nsfw> NSFW</label>
      <button data-search>搜索</button>
    </div>
    ${body}
    ${!st.results && !st.loading && !st.error ? `<div class="hint">搜索走桌面端的 C 站通道；桌面端未运行时会明确报错，不会假装有结果。</div>` : ""}
  </div>`;
}

function rowHtml(ref, index) {
  const key = keyOf(ref);
  const st = ref.status;
  const icon = { ok: "✓", alias: "↗", ambiguous: "?", missing: "✕" }[st] || "•";
  const nodeIds = [...new Set((ref.targets || []).map((t) => t.node?.id).filter((v) => v != null))];
  const sub = `<span class="ty">${esc(typeLabel(ref.type))}</span>` +
    (nodeIds.length ? `<span>节点 #${nodeIds.slice(0, 6).join(", #")}</span>` : "");
  let act = "";
  if (st === "alias") {
    act = `<span class="to" title="${esc(ref.to)}">→ ${esc(ref.to)}</span><button data-fix="${index}">采用</button>`;
  } else if (st === "ambiguous") {
    const hits = (ref.hits || []).map((h) => `<option value="${esc(h)}">${esc(h)}</option>`).join("");
    act = `<select data-hit="${index}">${hits}</select><button data-adopt="${index}">采用</button>`;
  } else if (st === "missing") {
    act = `<button data-find="${index}">${state.openKeys.has(key) ? "收起" : "搜索下载"}</button>`;
  } else {
    act = `<span class="to">本地已有</span>`;
  }
  const expand = st === "missing" && state.openKeys.has(key)
    ? searchPanelHtml(ref, searchState(ref)) : "";
  return `<div class="cft-wh-row" data-i="${index}" data-key="${esc(key)}">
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
  const buckets = classify(state.refs);
  const el = document.createElement("div");
  el.className = "cft-wh-panel";
  el.innerHTML = `<div class="cft-wh-head">
      <b>工作流模型体检</b><span class="sum">${state.refs.length} 条引用 · 缺失 ${buckets.missing.length} · 多义 ${buckets.ambiguous.length} · 可修复 ${buckets.alias.length}</span>
      <span class="sp"></span>
      <button data-act="recheck">重新检查</button>
      ${buckets.alias.length ? '<button data-act="fixall">全部修复</button>' : ""}
      <button data-act="copy">复制名单</button>
      <button class="x" data-act="close">✕</button>
    </div>
    <div class="cft-wh-filter">
      <button class="cft-wh-fchip${state.filter === "problems" ? " on" : ""}" data-filter="problems">只看问题</button>
      <button class="cft-wh-fchip${state.filter === "all" ? " on" : ""}" data-filter="all">全部 ${state.refs.length}</button>
    </div>
    <div class="cft-wh-list"></div>
    <div class="cft-wh-foot">修复只改工作流控件值，不自动保存；下载经桌面端队列（沿用 C 站分流与防重复）。</div>`;
  document.body.appendChild(el);
  panel = el;
  renderPanelList();
  el.querySelector('[data-act="close"]').addEventListener("click", hidePanel);
  el.querySelector('[data-act="recheck"]').addEventListener("click", () => scheduleCheck(0));
  const fixAll = el.querySelector('[data-act="fixall"]');
  if (fixAll) fixAll.addEventListener("click", () => applyFixes(buckets.alias));
  el.querySelector('[data-act="copy"]').addEventListener("click", () => copyProblemList(buckets));
  el.querySelectorAll("[data-filter]").forEach((btn) =>
    btn.addEventListener("click", () => { state.filter = btn.dataset.filter; showPanel(); }));
}

function renderPanelList() {
  if (!panel) return;
  const list = panel.querySelector(".cft-wh-list");
  const rows = state.filter === "all" ? state.refs : state.refs.filter((r) => r.status !== "ok");
  list.innerHTML = rows.length
    ? rows.map((r) => rowHtml(r, state.refs.indexOf(r))).join("")
    : '<div class="cft-wh-empty">没有需要处理的模型引用。</div>';

  const refAt = (el) => {
    const host = el.closest("[data-i]");
    if (!host) return null;
    const index = Number(host.dataset.i);
    return Number.isInteger(index) ? state.refs[index] : null;
  };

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
    }));

  list.querySelectorAll("[data-search]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      const box = btn.closest(".cft-wh-exp");
      const input = box?.querySelector("[data-q]");
      const nsfw = box?.querySelector("[data-nsfw]");
      runSearch(ref, String(input?.value || "").trim(), !!nsfw?.checked);
    }));

  // 候选版本/文件选择：按 (引用, 模型下标) 记住
  list.querySelectorAll("[data-ver]").forEach((sel) =>
    sel.addEventListener("change", () => {
      const ref = refAt(sel);
      if (!ref) return;
      const st = searchState(ref);
      const mkey = modelKey(ref, Number(sel.dataset.ver) || 0);
      st.version[mkey] = Number(sel.value) || 0;
      st.file[mkey] = 0;
      renderPanelList();
    }));

  list.querySelectorAll("[data-file]").forEach((sel) =>
    sel.addEventListener("change", () => {
      const ref = refAt(sel);
      if (!ref) return;
      const st = searchState(ref);
      st.file[modelKey(ref, Number(sel.dataset.file) || 0)] = Number(sel.value) || 0;
    }));

  list.querySelectorAll("[data-more]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      const st = searchState(ref);
      runSearch(ref, st.query, st.nsfw, { cursor: st.nextCursor, append: true });
    }));

  list.querySelectorAll("[data-dl]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const ref = refAt(btn);
      if (!ref) return;
      submitDownload(ref, Number(btn.dataset.dl) || 0);
    }));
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
    st.nextCursor = "";
  }
  renderPanelList();
  try {
    const data = await postJson(SEARCH_ENDPOINT, {
      query: st.query, limit: 8, nsfw: !!nsfw,
      types: CIVITAI_TYPES[ref.type] || "", cursor,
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
  st.res = "正在提交下载…";
  st.resModel = modelIndex;
  renderPanelList();
  try {
    const data = await postJson(DOWNLOAD_ENDPOINT, {
      items: [{ model_id: model.id, version_id: version.id, file_ids: [file.id] }],
    });
    if (!data.ok) {
      const detail = Array.isArray(data.items) && data.items[0] ? data.items[0].msg : "";
      st.res = data.msg || detail || "下载提交失败";
    } else {
      const first = Array.isArray(data.items) ? data.items[0] : null;
      const task = (data.task_ids || [])[0] || (first && first.task_id) || "";
      st.res = first && first.ok === false
        ? (first.msg || "该文件未加入队列")
        : "已加入桌面端下载队列" + (task ? " · " + task : "");
      toast("已提交下载", `${model.name} · ${file.name}`, "success");
    }
  } catch (e) {
    st.res = String((e && e.message) || e);
  }
  renderPanelList();
}

async function checkNow() {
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
  state.checking = true;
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
    const sig = refSig(refs);
    if (sig !== state.lastSig) {
      state.lastSig = sig;
      if (panel) showPanel();
    }
    const buckets = classify(refs);
    if (!problemCount(buckets)) {
      hideBanner();
      const keepOpen = state.openAfterCheck || !!panel;
      state.openAfterCheck = false;
      if (!keepOpen) hidePanel();
      else if (panel) renderPanelList();
      else {
        showPanel();
        toast("模型引用全部在位", `${refs.length} 条引用都对上本地文件`, "success");
      }
    } else {
      renderBanner(buckets);
      if (panel) renderPanelList();
      if (state.openAfterCheck) { state.openAfterCheck = false; showPanel(); }
    }
  } catch (e) {
    console.error("[cft-workflow-health] 体检失败", e);
    toast("模型体检失败", String((e && e.message) || e), "warn");
  } finally {
    state.checking = false;
  }
}

function scheduleCheck(delay = CHECK_DEBOUNCE) {
  clearTimeout(checkTimer);
  checkTimer = setTimeout(checkNow, delay);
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
          scheduleCheck(900);
          return result;
        };
      }
    } catch (e) { console.error("[cft-workflow-health] 工作流加载钩子安装失败", e); }
    scheduleCheck(1500);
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
        scheduleCheck(0);
      },
    }];
  },
});

export { collectRefs, checkNow, scheduleCheck };
