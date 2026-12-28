// CFT 图像选择器弹窗。供 cft_img_node.js 调用：openImgPicker({ current, onApply })
// 数据来自本插件注册的 /cftimg/library（同源）：src=reference 走桌面端 RPC（服务端筛选分页），
// src=media 走桌面端媒体资源库（lib_list 经 /api/rpc，kind/⭐/搜索在服务端筛），
// src=input 扫 ComfyUI input 目录（桌面端离线兜底）。结构照抄 cft_lora_picker.js 改造。
// app 三级向上（见 cft_lora_picker.js 头注释——两级向上在此布局会 404）。
//
// v0.2.1 卡片交互改造（与 cft-lora-picker v0.6 同款，对齐设计稿 cft-picker-v6-actions / v6b-preview）：
//   ① 卡片去悬浮按钮：卡片 hover 显现 15px 迷你 ℹ；双击卡片打开详情侧栏
//      （单击延时 250ms 选中，dblclick 取消单击定时器）。
//   ② hover 迷你 ℹ 300ms → 660×500 大预览面板（视口 clamp）：左图右信息、单图无缩略条；
//      右栏元信息按源适配（reference=集合/底模/比例/尺寸/⭐/作者，media=类型/尺寸/时长/目录/标签，
//      input=文件名/尺寸）；reference 另有 prompt/negative 滚动区（点复制）与 loras 列表。
//      底部按钮：打开详情侧栏 / 📂（reference+media 有真实路径时）/ 📋 复制提示词（reference）。
//   ③ 右键卡片自绘菜单（按源适配）：详情 / 📂(有真实路径) / 复制提示词(prompt 截 200, reference) /
//      复制文件名；点外部关闭。
//   ④ 明确反馈：ℹ 点击 → 卡片蓝描边 + 侧栏滑入 180ms（展开/收回都过渡）+ 弹窗宽度过渡；
//      📂 成败都有 toast（「已在资源管理器打开」/「桌面端未运行」）。
import { app } from "../../../scripts/app.js";
import { clampPanelSize, computePanelPosition, clampCtxMenu, hasRevealPath, copySnippet, panelMetaRows }
  from "./cft_img_logic.js";

let LIB_CACHE = null;       // 侧栏要用的条目缓存（按 src+id 索引）
const LORA_NAMES_TTL = 600000;

// 「最近使用」：只记 src:id，用于排序；不写盘、不影响图片本身
const RECENT_KEY = "cftip_recent";
let RECENT = loadRecent();
function loadRecent() {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    return Array.isArray(v) ? v.filter(x => typeof x === "string") : [];
  } catch { return []; }
}
function rememberRecent(key) {
  const text = String(key || "");
  if (!text) return;
  RECENT = [text].concat(RECENT.filter(k => k !== text)).slice(0, 200);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(RECENT)); } catch { }
}
function recentRank(it) {
  const idx = RECENT.indexOf(`${it.src}:${it.image_id}`);
  return idx < 0 ? Number.MAX_SAFE_INTEGER : idx;
}
function sortRecent(items) {
  return (items || []).slice().sort((a, b) => recentRank(a) - recentRank(b)
    || String(a.label || a.filename || "").localeCompare(String(b.label || b.filename || "")));
}

let overlay = null;
let escHandler = null;
let loraNamesCache = { at: 0, names: null };

const ACCENT = "#e05252";

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

// 显示用翻译：同源路由转桌面端翻译服务；不写盘、不碰工作流，失败保持原文并说明原因。
const ZH_CACHE = new Map();
async function translateText(text) {
  const source = String(text || "");
  if (!source.trim()) return "";
  if (ZH_CACHE.has(source)) return ZH_CACHE.get(source);
  try {
    const chunks = [];
    for (let i = 0; i < source.length; i += 4000) chunks.push(source.slice(i, i + 4000));
    if (chunks.length > 20) return "";
    const r = await fetch("/cftimg/translate", {
      method: "POST", body: JSON.stringify({ texts: chunks }) });
    const d = await r.json();
    if (d?.ok && !d.partial && Array.isArray(d.items) && d.items.length === chunks.length
        && d.items.every((item) => typeof item === "string")) {
      const translated = d.items.join("");
      if (translated) { ZH_CACHE.set(source, translated); return translated; }
    }
    return "";
  } catch { return ""; }
}

const CSS = `
.cftip-back { position: fixed; inset: 0; z-index: 99999; background: rgba(0,0,0,.45);
  display: flex; align-items: center; justify-content: center;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
.cftip { width: min(820px, 94vw); height: min(680px, 88vh); display: flex; flex-direction: column;
  background: var(--cftip-bg, var(--comfy-menu-bg, #1f1f23));
  color: var(--cftip-fg, var(--fg-color, #e8e8ec));
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  border-radius: 11px; box-shadow: 0 18px 50px rgba(0,0,0,.5); overflow: hidden; }
.cftip * { box-sizing: border-box; }
.cftip-head { display: flex; align-items: baseline; gap: 10px; padding: 12px 16px 8px; }
.cftip-title { font-weight: 600; font-size: 14px; }
.cftip-sub { font-size: 11.5px; opacity: .6; }
.cftip-x { margin-left: auto; cursor: pointer; opacity: .6; font-size: 16px; padding: 2px 6px; border-radius: 4px; }
.cftip-x:hover { opacity: 1; background: rgba(128,128,128,.2); }
.cftip-search { margin: 0 16px 9px; display: flex; align-items: center; gap: 8px;
  background: var(--cftip-input, var(--comfy-input-bg, #2b2b31));
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  border-radius: 7px; padding: 6px 10px; }
.cftip-search input { flex: 1; background: transparent; border: none; outline: none;
  color: inherit; font-size: 12.5px; }
.cftip-filters { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 0 16px 9px; }
.cftip-fchip { font-size: 11px; padding: 3.5px 10px; border-radius: 20px; cursor: pointer;
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  background: transparent; color: inherit; opacity: .75; white-space: nowrap; }
.cftip-fchip:hover { opacity: 1; border-color: ${ACCENT}; }
.cftip-fchip.on { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; opacity: 1; }
.cftip-fchip:disabled { opacity: .35; cursor: not-allowed; }
.cftip-fchip .n { opacity: .65; }
.cftip-sort { margin-left: auto; font-size: 11px; padding: 4px 6px; border-radius: 6px; outline: none;
  background: var(--cftip-input, var(--comfy-input-bg, #2b2b31)); color: inherit;
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46)); }
.cftip-grid { flex: 1; overflow-y: auto; padding: 2px 16px 10px; display: grid; gap: 9px;
  grid-template-columns: repeat(auto-fill, minmax(var(--cftip-cw, 150px), 1fr)); align-content: start;
  grid-auto-rows: max-content; }
.cftip-body { flex: 1; display: flex; min-height: 0; border-top: 1px solid var(--cftip-border, var(--border-color, #3d3d46)); }
.cftip.with-detail { width: min(1120px, 96vw); }
.cftip-aside { display: none; width: 320px; flex: none; border-left: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  background: var(--cftip-input, var(--comfy-input-bg, #2b2b31)); overflow-y: auto; }
.cftip.with-detail .cftip-aside { display: flex; flex-direction: column; }
.cftip-ah { display: flex; align-items: center; gap: 6px; padding: 10px 12px 6px; }
.cftip-an { font-weight: 600; font-size: 13px; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-ax { cursor: pointer; opacity: .6; font-size: 14px; padding: 2px 6px; border-radius: 4px; }
.cftip-ax:hover { opacity: 1; background: rgba(128,128,128,.2); }
.cftip-hero { margin: 4px 12px; border-radius: 8px; overflow: hidden; background: #17171a;
  min-height: 150px; display: flex; align-items: center; justify-content: center;
  font-size: 30px; font-weight: 600; color: rgba(255,255,255,.8); }
.cftip-hero img { width: 100%; display: block; }
.cftip-meta { padding: 2px 12px 8px; font-size: 11.5px; display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; }
.cftip-meta .k { opacity: .5; }
.cftip-sec { padding: 4px 12px 8px; }
.cftip-sec .sk { font-size: 10.5px; opacity: .5; margin-bottom: 4px; }
.cftip-tbtn { margin-left: 8px; font-size: 10px; padding: 1px 6px; border-radius: 4px;
  border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.cftip-tbtn:hover { border-color: #e05252; color: #ff9d9d; }
.cftip-zhdst { margin-top: 4px; padding-top: 4px; border-top: 1px dashed rgba(255,255,255,.15); cursor: text; }
.cftip-prompt { font-size: 11px; line-height: 1.5; background: rgba(0,0,0,.25); border-radius: 6px;
  padding: 6px 8px; max-height: 110px; overflow-y: auto; white-space: pre-wrap; word-break: break-word;
  cursor: pointer; opacity: .9; }
.cftip-chip2 { display: inline-block; font-size: 11px; background: rgba(0,0,0,.25);
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46)); border-radius: 5px;
  padding: 2px 8px; margin: 0 4px 4px 0; opacity: .85; }
.cftip-lora { display: flex; align-items: center; gap: 6px; font-size: 11px; padding: 3px 7px;
  border-radius: 5px; background: rgba(128,128,128,.14); border: 1px solid rgba(128,128,128,.28);
  margin-bottom: 4px; }
.cftip-lora .nm { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-lora .wt { color: ${ACCENT}; flex: none; }
.cftip-lora .hit { font-size: 9.5px; opacity: .55; flex: none; }
.cftip-act { display: flex; gap: 8px; padding: 6px 12px 12px; align-items: center; margin-top: auto; flex-wrap: wrap; }
.cftip-card { position: relative; border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  border-radius: 8px; overflow: hidden; cursor: pointer;
  background: var(--cftip-input, var(--comfy-input-bg, #2b2b31)); }
.cftip-card:hover { border-color: ${ACCENT}; }
.cftip-card.sel { border-color: ${ACCENT}; box-shadow: 0 0 0 1.5px ${ACCENT}; }
.cftip-card.hl { border-color: #7db4e0; box-shadow: 0 0 0 1.5px #7db4e0; }
.cftip-card img { width: 100%; aspect-ratio: 4/3; object-fit: cover; display: block; background: #17171a; }
.cftip-card .cftip-ph { width: 100%; aspect-ratio: 4/3; display: flex; align-items: center;
  justify-content: center; font-size: 26px; font-weight: 600; color: rgba(255,255,255,.85); }
.cftip-card .cftip-tick { position: absolute; top: 5px; left: 5px; width: 18px; height: 18px;
  border-radius: 50%; border: 1.5px solid rgba(255,255,255,.8); background: rgba(0,0,0,.4);
  display: flex; align-items: center; justify-content: center; font-size: 11px; color: transparent; }
.cftip-card.sel .cftip-tick { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
.cftip-card.kb { outline: 2px solid #7db4e0; outline-offset: -2px; }
.cftip-card.multi { border-color: #7db4e0; box-shadow: 0 0 0 1.5px #7db4e0; }
.cftip-card .cftip-mt { position: absolute; right: 6px; bottom: 6px; width: 18px; height: 18px;
  border-radius: 50%; border: 1.5px solid rgba(255,255,255,.75); background: rgba(0,0,0,.45);
  display: flex; align-items: center; justify-content: center; font-size: 11px;
  color: rgba(255,255,255,.85); cursor: pointer; z-index: 2; }
.cftip-card.multi .cftip-mt { background: #3b82f6; border-color: #3b82f6; color: #fff; }
.cftip-card .cftip-bb { position: absolute; top: 6px; right: 6px; font-size: 9.5px; padding: 1.5px 6px;
  border-radius: 8px; color: #fff; text-shadow: 0 1px 2px rgba(0,0,0,.4); }
.cftip-card .cftip-fav { position: absolute; top: 27px; right: 6px; font-size: 11px; }
.cftip-card .cftip-coll { position: absolute; bottom: 44px; left: 6px; font-size: 9.5px; padding: 1px 6px;
  border-radius: 7px; background: rgba(0,0,0,.55); color: #fff; max-width: 70%;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-card .cftip-ci { padding: 6px 7px 7px; }
.cftip-card .cftip-cn { font-size: 11.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-card .cftip-ct { font-size: 10px; opacity: .6; margin-top: 2px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* —— v0.2.1 卡片去按钮：hover 显现的 15px 迷你 ℹ ——
   位置：徽章左侧同一行；徽章宽度不定，CSS right:56px 只是 JS 未跑时的兜底，
   bindCards 渲染后按 .cftip-bb offsetWidth 实测设置 inline right = 徽章宽 + 12px。 */
.cftip-card .cftip-mini-info { position: absolute; top: 6px; right: 56px; width: 15px; height: 15px;
  border-radius: 50%; background: rgba(0,0,0,.5); border: 1px solid rgba(255,255,255,.35);
  color: #fff; font-size: 9px; font-style: italic; font-weight: 700; display: flex;
  align-items: center; justify-content: center; cursor: help; opacity: 0; user-select: none; }
.cftip-card:hover .cftip-mini-info { opacity: .9; }
.cftip-card .cftip-mini-info:hover { border-color: #7db4e0; color: #7db4e0; opacity: 1; }
.cftip-foot { display: flex; align-items: center; gap: 10px; padding: 10px 16px;
  border-top: 1px solid var(--cftip-border, var(--border-color, #3d3d46)); }
.cftip-count { font-size: 12px; }
.cftip-count b { color: ${ACCENT}; }
.cftip-pg { display: flex; align-items: center; gap: 6px; font-size: 11.5px; opacity: .8; }
.cftip-pg button { font-size: 11px; padding: 3px 9px; border-radius: 6px; cursor: pointer;
  border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  background: transparent; color: inherit; }
.cftip-pg button:disabled { opacity: .3; cursor: not-allowed; }
.cftip-btn { font-size: 12px; padding: 6.5px 14px; border-radius: 7px; cursor: pointer; }
.cftip-btns { background: transparent; border: 1px solid var(--cftip-border, var(--border-color, #3d3d46));
  color: inherit; opacity: .8; }
.cftip-btns:hover { opacity: 1; border-color: ${ACCENT}; }
.cftip-btnp { margin-left: auto; background: ${ACCENT}; border: 1px solid ${ACCENT}; color: #fff; font-weight: 500; }
.cftip-btnp:hover { filter: brightness(1.08); }
.cftip-btnp:disabled { opacity: .4; cursor: not-allowed; filter: none; }
.cftip-empty { grid-column: 1/-1; text-align: center; opacity: .5; padding: 40px 0; }
.cftip-loading { grid-column: 1/-1; text-align: center; opacity: .6; padding: 60px 0; }
/* —— v0.2.1 侧栏滑入/滑出 + 弹窗宽度过渡 —— */
.cftip { transition: width .18s ease; }
.cftip-aside { transition: transform .18s ease, opacity .18s ease; }
.cftip-aside.a-enter, .cftip-aside.a-leave { transform: translateX(24px); opacity: 0; }
/* —— v0.2.1 hover 大预览面板（660×500 目标档，视口 clamp；左图右信息）—— */
.cftip-hpanel { position: fixed; z-index: 30; display: flex; flex-direction: column; overflow: hidden;
  background: #232329; color: #e8e8ec; border: 1px solid #4a4a58; border-radius: 12px;
  box-shadow: 0 18px 50px rgba(0,0,0,.65);
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
.cftip-hpanel * { box-sizing: border-box; }
.cftip-hphd { display: flex; align-items: center; gap: 8px; padding: 9px 12px 7px; border-bottom: 1px solid #3d3d46; flex: none; }
.cftip-hphd b { font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-hphd .tag { font-size: 10px; color: #fff; border-radius: 8px; padding: 1.5px 8px; flex: none; }
.cftip-hphd .mid { margin-left: auto; font-size: 10.5px; opacity: .55; flex: none; }
.cftip-hpbody { flex: 1; display: flex; min-height: 0; }
.cftip-hpleft { width: 340px; flex: none; padding: 10px 0 0 12px; display: flex; flex-direction: column; min-height: 0; }
.cftip-hpmain { flex: 1; min-height: 0; border-radius: 9px; overflow: hidden; background: #17171a;
  display: flex; align-items: center; justify-content: center;
  font-size: 34px; font-weight: 600; color: rgba(255,255,255,.8); }
.cftip-hpmain img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
.cftip-hpright { flex: 1; min-width: 0; padding: 10px 12px 0; display: flex; flex-direction: column; min-height: 0; overflow-y: auto; }
.cftip-hpright::-webkit-scrollbar { width: 8px; }
.cftip-hpright::-webkit-scrollbar-thumb { background: #3d3d46; border-radius: 4px; }
.cftip-hpgrid { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; font-size: 11px; flex: none; }
.cftip-hpgrid .k { opacity: .5; }
.cftip-hpgrid .v { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.cftip-hpsk { font-size: 10px; opacity: .5; margin: 8px 0 4px; flex: none; }
.cftip-hptext { flex: none; max-height: 110px; overflow-y: auto; background: #2b2b31; border: 1px solid #3d3d46;
  border-radius: 8px; padding: 7px 9px; font-size: 11px; line-height: 1.6;
  white-space: pre-wrap; word-break: break-word; cursor: pointer; }
.cftip-hptext::-webkit-scrollbar { width: 8px; }
.cftip-hptext::-webkit-scrollbar-thumb { background: #3d3d46; border-radius: 4px; }
.cftip-hpword { display: inline-block; font-size: 10.5px; background: rgba(224,82,82,.16);
  border: 1px solid rgba(224,82,82,.4); color: #ff9d9d; border-radius: 5px; padding: 1.5px 7px;
  margin: 0 4px 4px 0; }
.cftip-hplora { display: flex; align-items: center; gap: 6px; font-size: 10.5px; padding: 3px 7px;
  border-radius: 5px; background: rgba(128,128,128,.14); border: 1px solid rgba(128,128,128,.28); margin-bottom: 4px; }
.cftip-hplora .nm { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftip-hplora .wt { color: ${ACCENT}; flex: none; }
.cftip-hpacts { display: flex; gap: 7px; padding: 9px 12px 11px; border-top: 1px solid #3d3d46; flex: none; }
.cftip-hpbtn { flex: 1; font-size: 11.5px; padding: 7px 0; border-radius: 7px; border: 1px solid #3d3d46;
  background: transparent; color: inherit; cursor: pointer; text-align: center; }
.cftip-hpbtn:hover { border-color: ${ACCENT}; color: ${ACCENT}; }
.cftip-hpbtn.p { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
.cftip-hpbtn.p:hover { filter: brightness(1.1); color: #fff; }
/* —— v0.2.1 右键菜单（卡片快捷操作，零占地）—— */
.cftip-ctxmenu { position: fixed; z-index: 40; width: 210px; background: #232329; color: #e8e8ec;
  border: 1px solid #4a4a58; border-radius: 9px; box-shadow: 0 14px 40px rgba(0,0,0,.6);
  overflow: hidden; padding: 4px; font-size: 12px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; }
.cftip-ctxmenu .mi { padding: 6px 10px; border-radius: 6px; cursor: pointer;
  display: flex; gap: 8px; align-items: center; }
.cftip-ctxmenu .mi:hover { background: rgba(224,82,82,.15); color: #ff9d9d; }
`;

const BASE_COLORS = {
  "MOSS Image": "#8b5cf6", "MiniMax H3": "#3b82f6", "Qwen": "#22c55e",
  "SDXL": "#f59e0b", "Krea": "#ec4899", "Flux": "#14b8a6", "Pony": "#ef4444", "Illustrious": "#a855f7",
};
function baseColor(b) {
  if (!b) return "#7b7f8a";
  for (const k of Object.keys(BASE_COLORS)) if (b.startsWith(k)) return BASE_COLORS[k];
  return "#7b7f8a";
}
const COLL_COLORS = ["#3b82f6", "#22c55e", "#eab308", "#ec4899", "#14b8a6", "#f97316", "#8b5cf6"];
function collColor(name) {
  let h = 0;
  for (let i = 0; i < String(name).length; i++) h = (h * 31 + String(name).charCodeAt(i)) >>> 0;
  return COLL_COLORS[h % COLL_COLORS.length];
}
function placeholderColor(name) {
  let h = 0;
  for (let i = 0; i < String(name).length; i++) h = (h * 31 + String(name).charCodeAt(i)) % 360;
  return `hsl(${h},30%,40%)`;
}

// 🔞 NSFW 显示偏好：默认关（nsfw=hide 挡 R 及以上，桌面端 NSFW_LEVEL_MIN=4 口径）；选择记住
function nsfwPref() {
  try { return localStorage.getItem("cftip_nsfw") === "1"; } catch { return false; }
}
function saveNsfwPref(on) {
  try { localStorage.setItem("cftip_nsfw", on ? "1" : "0"); } catch { /* 忽略 */ }
}

function fmtDate(s) {
  const d = new Date(String(s || "").replace(" ", "T"));
  return isNaN(d) ? String(s || "—") : d.toISOString().slice(0, 10);
}

// 参考图源的比例下拉：桌面端 items 接口没有 ratio facets，选项从当前页结果聚合去重——
// 服务端 ratio 筛选生效时当前页全为该比例；翻页/清空后选项可能变（已知局限，title 有标注）
function ratioSelectHtml(items, current) {
  const ratios = [...new Set(items.map(it => String(it.ratio || "").trim()).filter(Boolean))].sort();
  if (current && !ratios.includes(current)) ratios.unshift(current);
  return `<select class="cftip-sort" data-ratio style="margin-left:0"
    title="选项按当前页结果聚合（后端无 ratio facets，翻页后选项可能变化）">
    <option value="">全部比例</option>
    ${ratios.map(r => `<option value="${esc(r)}"${r === current ? " selected" : ""}>${esc(r)}</option>`).join("")}
  </select>`;
}

function toast(summary, detail, severity) {
  try {
    app.extensionManager.toast.add({ severity: severity || "info", summary, detail: detail || "", life: 5000 });
  } catch { console.log("[cft-image-picker]", summary, detail || ""); }
}

async function fetchLoraNames() {
  if (loraNamesCache.names && Date.now() - loraNamesCache.at < LORA_NAMES_TTL) return loraNamesCache.names;
  const names = await new Promise((resolve) => {
    try {
      fetch("/object_info/LoraLoader").then(r => r.json()).then(j => {
        const arr = j?.LoraLoader?.input?.required?.lora_name?.[0];
        resolve(Array.isArray(arr) ? arr.map(String) : []);
      }).catch(() => resolve([]));
    } catch { resolve([]); }
  });
  loraNamesCache = { at: Date.now(), names };
  return names;
}

// 参考图库的 loras.name 是 C 站资源名（meta.resources type=lora 的 {name,hash,weight}），
// 未必等于本地 lora 文件名：精确/归一化包含尽力匹配到本地库，匹配不上按原文合并。
function matchLocalLora(name, locals) {
  const norm = s => String(s).toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]/g, "");
  const n = norm(name);
  if (!n) return "";
  let exact = locals.find(l => norm(l) === n);
  if (exact) return exact;
  let best = "";
  for (const l of locals) {
    const nl = norm(l);
    if (!nl) continue;
    const shorter = Math.min(nl.length, n.length);
    if (shorter >= 6 && (nl.includes(n) || n.includes(nl)) && (!best || nl.length < norm(best).length)) best = l;
  }
  return best;
}

export async function openImgPicker({ current = null, onApply, onApplyMany } = {}) {
  if (!document.getElementById("cftip-style")) {
    const st = document.createElement("style");
    st.id = "cftip-style";
    st.textContent = CSS;
    document.head.appendChild(st);
  }
  const state = {
    src: (current && ["input", "media", "output"].includes(current.src)) ? current.src : "reference",
    q: "", collection: "all", base: "", ratio: "", starred: false, nsfw: nsfwPref(),
    kind: "",                                   // src=media 专用：""|"image"|"video"
    sort: (current && ["media", "output"].includes(current.src)) ? "time_desc" : "saved",
    compact: false, page: 1,
    sel: (current && current.src && current.id != null) ? { src: current.src, id: current.id } : null,
    detail: null,
    multi: new Map(),                         // key -> true：批量插入选择
    hi: 0,                                    // 键盘高亮下标（当前页）
  };
  let DATA = null;          // 最近一次 /cftimg/library 响应
  let seq = 0;              // 竞态防护：只渲染最后一次请求的结果

  const back = document.createElement("div");
  back.className = "cftip-back";
  overlay = back;
  document.body.appendChild(back);

  // —— v0.2.1 hover 大预览面板 / 右键菜单 / 单击延时状态（本次弹窗生命周期内）——
  const hp = { el: null, key: null, openTimer: 0, closeTimer: 0 };
  let ctxEl = null;
  let clickTimer = 0;
  let clickKey = "";
  let asideLeaveTimer = 0;
  let kbHandler = null;
  let lastItems = [];

  const close = () => {
    hidePanel();
    hideCtxMenu();
    clearTimeout(asideLeaveTimer);
    back.remove();
    overlay = null;
    if (escHandler) document.removeEventListener("keydown", escHandler);
    if (kbHandler) document.removeEventListener("keydown", kbHandler);
  };
  escHandler = (ev) => {
    if (ev.key !== "Escape") return;
    // 分层关闭：右键菜单 → hover 面板 → 整个弹窗
    if (ctxEl) { hideCtxMenu(); return; }
    if (hp.el) { hidePanel(); return; }
    close();
  };
  document.addEventListener("keydown", escHandler);
  kbHandler = (ev) => {
    const tag = String(ev.target?.tagName || "").toUpperCase();
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    if (ev.key === "/" && !typing) { ev.preventDefault(); qInput.focus(); return; }
    if (typing || tag === "BUTTON" || tag === "A") return;
    if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
      const it = lastItems[state.hi];
      if (!it) return;
      ev.preventDefault();
      if (ev.key === "Enter") toggleSelect(keyOf(it));
      else toggleMulti(keyOf(it));
      return;
    }
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(ev.key)) return;
    if (!lastItems.length) return;
    ev.preventDefault();
    const cols = Math.max(1, (getComputedStyle(grid).gridTemplateColumns || "").split(" ").filter(Boolean).length);
    const i = Math.max(0, state.hi);
    let next = i;
    if (ev.key === "ArrowRight") next = i + 1;
    else if (ev.key === "ArrowLeft") next = i - 1;
    else if (ev.key === "ArrowDown") next = i + cols;
    else if (ev.key === "ArrowUp") next = i - cols;
    else if (ev.key === "Home") next = 0;
    else if (ev.key === "End") next = lastItems.length - 1;
    state.hi = Math.max(0, Math.min(lastItems.length - 1, next));
    paintHighlight();
  };
  document.addEventListener("keydown", kbHandler);
  back.addEventListener("mousedown", (ev) => { if (ev.target === back) close(); });

  back.innerHTML = `<div class="cftip">
    <div class="cftip-head"><span class="cftip-title">从图库选择图片</span>
      <span class="cftip-sub" data-sub>加载中…</span><span class="cftip-x">✕</span></div>
    <div class="cftip-search">🔍<input data-q placeholder="搜索文件名 / 提示词 / 作者 / 集合…"></div>
    <div class="cftip-filters" data-filters></div>
    <div class="cftip-body">
      <div class="cftip-grid" data-grid><div class="cftip-loading">正在加载图库…</div></div>
      <div class="cftip-aside" data-aside></div>
    </div>
    <div class="cftip-foot"><span class="cftip-count">—</span>
      <span class="cftip-pg" data-pg></span>
      <button class="cftip-btn" data-collect disabled title="把选中的图收藏进桌面端参考图库（带 prompt/seed/LoRA 元数据）">收藏到参考图库</button>
      <button class="cftip-btn" data-compare disabled title="并排对比选中的图（2-4 张）">对比</button>
      <button class="cftip-btn" data-apply-many disabled>插入多个节点</button>
      <button class="cftip-btn cftip-btnp" data-apply disabled>应用到节点</button></div>
  </div>`;

  const root = back.querySelector(".cftip");
  const grid = root.querySelector("[data-grid]");
  const aside = root.querySelector("[data-aside]");
  const filters = root.querySelector("[data-filters]");
  const sub = root.querySelector("[data-sub]");
  const countEl = root.querySelector(".cftip-count");
  const pgEl = root.querySelector("[data-pg]");
  const applyBtn = root.querySelector("[data-apply]");
  const manyBtn = root.querySelector("[data-apply-many]");
  const collectBtn = root.querySelector("[data-collect]");
  const compareBtn = root.querySelector("[data-compare]");
  const qInput = root.querySelector("[data-q]");

  root.querySelector(".cftip-x").addEventListener("click", close);

  const keyOf = (it) => `${it.src}:${it.image_id}`;

  // —— v0.2.1 详情侧栏滑入/滑出（180ms，展开与收回都过渡）——
  function playAsideEnter() {
    aside.classList.add("a-enter");
    requestAnimationFrame(() => requestAnimationFrame(() => aside.classList.remove("a-enter")));
  }
  function openDetail(key) {
    clearTimeout(asideLeaveTimer);
    aside.classList.remove("a-leave");
    state.detail = key;
    render();
    playAsideEnter();
  }
  function closeDetailAnimated() {
    if (!state.detail) return;
    clearTimeout(asideLeaveTimer);
    aside.classList.remove("a-enter");
    aside.classList.add("a-leave");
    asideLeaveTimer = setTimeout(() => {
      aside.classList.remove("a-leave");
      state.detail = null;
      render();
    }, 180);
  }

  // —— v0.2.1 反馈：📂 成败都有 toast ——
  async function revealItem(it) {
    try {
      const r = await fetch("/cftimg/reveal", { method: "POST", body: JSON.stringify({ path: it.path || "" }) });
      if ((await r.json()).ok) { toast("已在资源管理器打开", it.label || it.filename || "", "success"); return true; }
      toast("打开失败", "桌面端未运行", "warn");
    } catch { toast("打开失败", "桌面端未运行", "warn"); }
    return false;
  }
  function copyToClipboard(text, summary, detail) {
    navigator.clipboard?.writeText(text)
      .then(() => toast(summary, String(detail || "").slice(0, 120), "success"))
      .catch(() => toast("复制失败", "浏览器剪贴板不可用", "warn"));
  }

  // —— v0.2.1 hover 大预览面板（单图，左图右信息，按源适配右栏）——
  function hidePanel() {
    clearTimeout(hp.openTimer);
    clearTimeout(hp.closeTimer);
    hp.openTimer = 0;
    hp.closeTimer = 0;
    if (hp.el) { hp.el.remove(); hp.el = null; }
    hp.key = null;
  }
  function schedulePanelClose(delay = 150) {
    clearTimeout(hp.closeTimer);
    hp.closeTimer = setTimeout(() => hidePanel(), delay);
  }
  function showItemPanel(it, anchorEl) {
    hidePanel();
    if (!anchorEl?.isConnected) return;   // 锚点已被重渲染重建则放弃
    const vw = window.innerWidth, vh = window.innerHeight;
    const { w, h } = clampPanelSize(vw, vh);
    const key = keyOf(it);
    const isRef = it.src === "reference";
    const isVideo = it.src === "media" && it.kind === "video";
    const label = it.label || it.filename || "?";
    const hero = isRef ? String(it.preview || "").replace(/w=\d+$/, "w=720") : (it.preview || "");
    const badge = it.src === "media" ? (isVideo ? "🎬 视频" : "🖼 图")
      : (it.base_model || (it.src === "input" ? "input" : "未标注"));
    const badgeBg = it.src === "media" ? (isVideo ? "#8b5cf6" : "#3b82f6") : baseColor(it.base_model);
    const rows = panelMetaRows(it).map(([k, v]) =>
      `<span class="k">${esc(k)}</span><span class="v" title="${esc(v)}">${esc(v)}</span>`).join("");
    const prompt = isRef ? String(it.prompt || "") : "";
    const negative = isRef ? String(it.negative || "") : "";
    const loras = isRef && Array.isArray(it.loras) ? it.loras : [];
    const tags = it.src === "media" && Array.isArray(it.tags) ? it.tags : [];
    const el = document.createElement("div");
    el.className = "cftip-hpanel";
    el.style.width = w + "px";
    el.style.height = h + "px";
    el.innerHTML = `
      <div class="cftip-hphd"><b title="${esc(label)}">${esc(label)}</b>
        <span class="tag" style="background:${badgeBg}">${esc(badge)}</span>
        ${isRef && it.image_id != null ? `<span class="mid">image_id ${esc(it.image_id)}</span>` : ""}</div>
      <div class="cftip-hpbody">
        <div class="cftip-hpleft">
          <div class="cftip-hpmain" data-main style="background:${placeholderColor(it.filename || label)}">${isVideo
            ? "🎬"
            : hero
              ? `<img loading="lazy" src="${esc(hero)}" alt="" onerror="this.style.display='none'">`
              : esc((it.filename || "?").charAt(0).toUpperCase())}</div>
        </div>
        <div class="cftip-hpright">
          <div class="cftip-hpgrid">${rows}</div>
          ${tags.length ? `<div class="cftip-hpsk">标签</div>
            <div style="flex:none">${tags.map(t => `<span class="cftip-hpword"${t.color ? ` style="border-color:${esc(t.color)}"` : ""}>${esc(t.name || "?")}</span>`).join("")}</div>` : ""}
          ${prompt ? `<div class="cftip-hpsk">提示词（点复制）</div>
            <div class="cftip-hptext" data-cp="${esc(prompt)}">${esc(prompt)}</div>` : ""}
          ${negative ? `<div class="cftip-hpsk">负面提示词（点复制）</div>
            <div class="cftip-hptext" data-cp="${esc(negative)}">${esc(negative)}</div>` : ""}
          ${loras.length ? `<div class="cftip-hpsk">生成用 LoRA（${loras.length}）</div>
            <div style="flex:none">${loras.map(l => `<div class="cftip-hplora" title="${esc(l.name || "")}">
              <span class="nm">${esc(l.name || "?")}</span>
              ${l.weight != null ? `<span class="wt">×${esc(l.weight)}</span>` : ""}</div>`).join("")}</div>` : ""}
        </div>
      </div>
      <div class="cftip-hpacts">
        <button class="cftip-hpbtn p" data-pd>打开详情侧栏</button>
        ${hasRevealPath(it) ? `<button class="cftip-hpbtn" data-rv>📂 文件夹</button>` : ""}
        ${prompt ? `<button class="cftip-hpbtn" data-cpy>📋 复制提示词</button>` : ""}
      </div>`;
    const pos = computePanelPosition(anchorEl.getBoundingClientRect(), w, h, vw, vh);
    el.style.left = pos.left + "px";
    el.style.top = pos.top + "px";
    // 面板内滚轮只滚右栏信息，不透传给背后网格 / ComfyUI 画布
    el.addEventListener("wheel", (ev) => ev.stopPropagation());
    el.addEventListener("mouseenter", () => clearTimeout(hp.closeTimer));
    el.addEventListener("mouseleave", () => schedulePanelClose());
    back.appendChild(el);
    hp.el = el;
    hp.key = key;

    // prompt/negative 点复制
    el.querySelectorAll("[data-cp]").forEach(pEl =>
      pEl.addEventListener("click", () => copyFlash(pEl, pEl.dataset.cp)));
    // 底部按钮
    el.querySelector("[data-pd]").addEventListener("click", () => { hidePanel(); openDetail(key); });
    const rv = el.querySelector("[data-rv]");
    if (rv) rv.addEventListener("click", () => revealItem(it));
    const cpy = el.querySelector("[data-cpy]");
    if (cpy) cpy.addEventListener("click", () => copyFlash(cpy, prompt));
  }

  // 点一下复制并短暂回显「已复制 ✓」
  function copyFlash(el, text) {
    navigator.clipboard?.writeText(text).then(() => {
      const old = el.textContent;
      el.textContent = "已复制 ✓";
      setTimeout(() => { el.textContent = old; }, 1200);
    }).catch(() => {});
  }

  // —— v0.2.1 右键菜单（按源适配；近鼠标、边缘内收、点外部关闭）——
  function onCtxDocDown(ev) { if (ctxEl && !ctxEl.contains(ev.target)) hideCtxMenu(); }
  function hideCtxMenu() {
    if (!ctxEl) return;
    ctxEl.remove();
    ctxEl = null;
    document.removeEventListener("mousedown", onCtxDocDown, true);
  }
  function openCtxMenu(ev, it) {
    ev.preventDefault();
    ev.stopPropagation();
    hideCtxMenu();
    hidePanel();
    const key = keyOf(it);
    const isRef = it.src === "reference";
    const filename = it.filename || it.label || "";
    const items = [
      { icon: "ℹ", label: "打开详情侧栏", fn: () => openDetail(key) },
      ...(hasRevealPath(it) ? [{ icon: "📂", label: "打开所在文件夹", fn: () => revealItem(it) }] : []),
      ...(isRef && it.prompt ? [{ icon: "📋", label: "复制提示词",
        fn: () => copyToClipboard(String(it.prompt), "已复制提示词", copySnippet(it.prompt)) }] : []),
      { icon: "📝", label: "复制文件名", fn: () => copyToClipboard(filename, "已复制文件名", filename) },
    ];
    const el = document.createElement("div");
    el.className = "cftip-ctxmenu";
    el.innerHTML = items.map((m, i) =>
      `<div class="mi" data-i="${i}"><span>${m.icon}</span><span>${esc(m.label)}</span></div>`).join("");
    back.appendChild(el);
    const pos = clampCtxMenu(ev.clientX, ev.clientY, el.offsetWidth, el.offsetHeight,
      window.innerWidth, window.innerHeight);
    el.style.left = pos.left + "px";
    el.style.top = pos.top + "px";
    el.querySelectorAll(".mi").forEach(mi => mi.addEventListener("click", () => {
      const m = items[+mi.dataset.i];
      hideCtxMenu();
      m?.fn?.();
    }));
    ctxEl = el;
    document.addEventListener("mousedown", onCtxDocDown, true);
  }

  async function load() {
    const my = ++seq;
    // 「按最近使用」要跨页排：一次取满 500（服务端硬上限），否则只在当前 100 张里排序
    const pageSize = state.sort === "recent" ? 500 : 100;
    const ps = new URLSearchParams({ page: String(state.page), page_size: String(pageSize) });
    if (state.src === "media") {
      // 媒体资源库：kind/starred/q/sort 全在桌面端 lib_list 服务端筛（键名见 media_library）
      ps.set("src", "media");
      ps.set("q", state.q);
      if (state.kind) ps.set("kind", state.kind);
      if (state.starred) ps.set("starred", "1");
      ps.set("sort", state.sort === "recent"
        ? (state.src === "media" ? "time_desc" : "saved") : state.sort);
    } else {
      ps.set("src", state.src);
      ps.set("q", state.q);
      ps.set("collection", state.collection);
      ps.set("base", state.base);
      ps.set("ratio", state.ratio);   // input 源无元数据会忽略；reference 源服务端等值筛
      ps.set("starred", state.starred ? "1" : "");
      ps.set("nsfw", state.nsfw ? "show" : "hide");
      ps.set("sort", state.sort === "recent"
        ? (state.src === "media" ? "time_desc" : "saved") : state.sort);
    }
    grid.innerHTML = '<div class="cftip-loading">加载中…</div>';
    try {
      const resp = await fetch("/cftimg/library?" + ps.toString());
      const data = await resp.json();
      if (my !== seq) return;
      DATA = data;
      for (const it of (data.items || [])) LIB_CACHE.set(keyOf(it), it);
      if (data.ok) state.page = data.page || state.page;
      render();
    } catch (e) {
      if (my !== seq) return;
      grid.innerHTML = `<div class="cftip-empty">加载失败：${esc(String(e))}<br>请确认 ComfyUI 控制台里 cft-image-picker 路由已注册</div>`;
    }
  }

  function renderFilters() {
    const items = DATA?.items || [];
    let html = `<button class="cftip-fchip${state.src === "reference" ? " on" : ""}" data-src="reference">📚 参考图库</button>
      <button class="cftip-fchip${state.src === "media" ? " on" : ""}" data-src="media">🗂 媒体库</button>
      <button class="cftip-fchip${state.src === "input" ? " on" : ""}" data-src="input">📁 input 目录</button>
      <button class="cftip-fchip${state.src === "output" ? " on" : ""}" data-src="output">🖼 output 生成图</button>`;
    if (state.src === "reference" && DATA?.ok) {
      html += `<button class="cftip-fchip${state.collection === "all" ? " on" : ""}" data-coll="all">全部集合</button>`;
      for (const c of (DATA.collections || []).slice(0, 8)) {
        html += `<button class="cftip-fchip${String(state.collection) === String(c.id) ? " on" : ""}" data-coll="${esc(c.id)}">${esc(c.name || "未命名")} <span class="n">${c.count}</span></button>`;
      }
      const facet = (DATA.facets && DATA.facets.base) || {};
      const bases = Object.keys(facet).slice(0, 8);
      for (const b of bases) {
        html += `<button class="cftip-fchip${state.base === b ? " on" : ""}" data-base="${esc(b)}">${esc(b)} <span class="n">${facet[b]}</span></button>`;
      }
      html += `<button class="cftip-fchip${state.starred ? " on" : ""}" data-star>⭐ 收藏</button>
        <button class="cftip-fchip${state.nsfw ? " on" : ""}" data-nsfw>🔞 NSFW</button>
        <select class="cftip-sort" data-sort>
          <option value="saved"${state.sort === "saved" ? " selected" : ""}>按保存时间</option>
          <option value="created"${state.sort === "created" ? " selected" : ""}>按创建时间</option>
          <option value="recent"${state.sort === "recent" ? " selected" : ""}>按最近使用（前 500 张）</option>
        </select>` +
        ratioSelectHtml(items, state.ratio);
    }
    if (state.src === "media" && DATA?.ok) {
      // 媒体库 chips（2-3 个最常用）：kind 图/视频、⭐、排序；q 走顶部搜索框（服务端 FTS/LIKE）
      const kinds = (DATA.facets && DATA.facets.kinds) || {};
      html += `<button class="cftip-fchip${state.kind === "image" ? " on" : ""}" data-kind="image">🖼 图 <span class="n">${kinds.image ?? 0}</span></button>
        <button class="cftip-fchip${state.kind === "video" ? " on" : ""}" data-kind="video">🎬 视频 <span class="n">${kinds.video ?? 0}</span></button>
        <button class="cftip-fchip${state.starred ? " on" : ""}" data-star>⭐ 收藏</button>
        <select class="cftip-sort" data-sort>
          <option value="time_desc"${state.sort === "time_desc" ? " selected" : ""}>按修改时间</option>
          <option value="added_desc"${state.sort === "added_desc" ? " selected" : ""}>按入库时间</option>
          <option value="name_asc"${state.sort === "name_asc" ? " selected" : ""}>按文件名</option>
          <option value="size_desc"${state.sort === "size_desc" ? " selected" : ""}>按文件大小</option>
          <option value="recent"${state.sort === "recent" ? " selected" : ""}>按最近使用（前 500 张）</option>
        </select>`;
    }
    if (state.src === "output" && DATA?.ok) {
      html += `<select class="cftip-sort" data-sort>
          <option value="time_desc"${state.sort === "time_desc" ? " selected" : ""}>按修改时间（新→旧）</option>
          <option value="time_asc"${state.sort === "time_asc" ? " selected" : ""}>按修改时间（旧→新）</option>
          <option value="name_asc"${state.sort === "name_asc" ? " selected" : ""}>按文件名</option>
          <option value="size_desc"${state.sort === "size_desc" ? " selected" : ""}>按文件大小</option>
        </select>`;
    }
    html += `<button class="cftip-fchip${state.compact ? " on" : ""}" data-dens>紧凑</button>`;
    filters.innerHTML = html;

    filters.querySelectorAll("[data-src]").forEach(b => b.addEventListener("click", () => {
      if (state.src === b.dataset.src) return;
      state.src = b.dataset.src;
      state.collection = "all"; state.base = ""; state.ratio = ""; state.kind = ""; state.page = 1;
      state.sel = null; state.detail = null;
      state.sort = ["media", "output"].includes(state.src) ? "time_desc" : "saved";
      state.starred = false;
      load();
    }));
    filters.querySelectorAll("[data-coll]").forEach(b => b.addEventListener("click", () => {
      state.collection = b.dataset.coll; state.page = 1; load();
    }));
    filters.querySelectorAll("[data-base]").forEach(b => b.addEventListener("click", () => {
      state.base = state.base === b.dataset.base ? "" : b.dataset.base; state.page = 1; load();
    }));
    filters.querySelectorAll("[data-kind]").forEach(b => b.addEventListener("click", () => {
      state.kind = state.kind === b.dataset.kind ? "" : b.dataset.kind; state.page = 1; load();
    }));
    const star = filters.querySelector("[data-star]");
    if (star) star.addEventListener("click", () => { state.starred = !state.starred; state.page = 1; load(); });
    const nf = filters.querySelector("[data-nsfw]");
    if (nf) nf.addEventListener("click", () => { state.nsfw = !state.nsfw; saveNsfwPref(state.nsfw); state.page = 1; load(); });
    const sort = filters.querySelector("[data-sort]");
    if (sort) sort.addEventListener("change", function () { state.sort = this.value; state.page = 1; load(); });
    const ratioSel = filters.querySelector("[data-ratio]");
    if (ratioSel) ratioSel.addEventListener("change", function () { state.ratio = this.value; state.page = 1; load(); });
    filters.querySelector("[data-dens]").addEventListener("click", () => {
      state.compact = !state.compact; root.classList.toggle("compact", state.compact);
    });
  }

  function cardHtml(it) {
    const sel = state.sel && state.sel.src === it.src && String(state.sel.id) === String(it.image_id);
    const hl = state.detail === keyOf(it);
    const dims = it.width && it.height ? `${it.width}×${it.height}` : "";
    const ratio = it.ratio || "";
    const dur = it.src === "media" && it.duration ? `${Number(it.duration).toFixed(1)}s` : "";
    const subline = [ratio, dims, dur].filter(Boolean).join(" · ") || "—";
    const coll = it.src === "reference" ? (it.collection || "") : "";
    const isVideo = it.src === "media" && it.kind === "video";
    const badge = it.src === "media" ? (isVideo ? "🎬 视频" : "🖼 图")
      : (it.base_model || (it.src === "input" ? "input" : "未标注"));
    const badgeBg = it.src === "media" ? (isVideo ? "#8b5cf6" : "#3b82f6") : baseColor(it.base_model);
    const img = isVideo
      ? `<div class="cftip-ph" style="background:${placeholderColor(it.label || it.filename)}">🎬</div>`
      : `<img loading="lazy" src="${esc(it.preview)}" alt="" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'">
      <div class="cftip-ph" style="display:none;background:${placeholderColor(it.label || it.filename)}">${esc((it.label || it.filename || "?").charAt(0).toUpperCase())}</div>`;
    // v0.2.1：卡片零按钮——操作收进迷你 ℹ 的 hover 面板 / 右键菜单 / 双击
    const picked = state.multi.has(keyOf(it));
    return `<div class="cftip-card${sel ? " sel" : ""}${hl ? " hl" : ""}${picked ? " multi" : ""}" data-key="${esc(keyOf(it))}">
      <span class="cftip-tick">✓</span>
      <span class="cftip-mt" title="加入批量选择（插入多个节点）">${picked ? "✓" : "＋"}</span>
      ${it.starred ? '<span class="cftip-fav">⭐</span>' : ""}
      <span class="cftip-bb" style="background:${badgeBg}">${esc(badge)}</span>
      <span class="cftip-mini-info" data-mini title="悬停预览 · 点击开详情 · 双击卡片开详情">i</span>
      ${coll ? `<span class="cftip-coll" style="background:${collColor(coll)}" title="${esc(coll)}">${esc(coll)}</span>` : ""}
      ${img}
      <div class="cftip-ci">
        <div class="cftip-cn" title="${esc(it.label || it.filename)}">${esc(it.label || it.filename)}</div>
        <div class="cftip-ct" title="${esc(subline)}">${esc(subline)}</div>
      </div>
    </div>`;
  }

  function render() {
    hideCtxMenu();
    hidePanel();
    renderFilters();
    const raw = DATA?.items || [];
    const items = state.sort === "recent" ? sortRecent(raw) : raw;
    const total = DATA?.total ?? 0;
    const emptyHint = state.src === "media" && DATA?.ok && !total
      ? "媒体库为空——请到桌面端设置页配置资源目录并扫描"
      : (DATA && !DATA.ok && DATA.msg) || "没有匹配的图片";
    grid.innerHTML = items.length ? items.map(cardHtml).join("")
      : `<div class="cftip-empty">${esc(emptyHint)}</div>`;
    const page = DATA?.page ?? state.page;
    const pages = Math.max(1, Math.ceil(total / (DATA?.page_size || 100)));
    const picked = state.multi.size;
    countEl.innerHTML = DATA?.ok
      ? `共 <b>${total}</b> 张${DATA?.capped ? "（只列前 4000 张）" : ""}${state.sel ? " · 已选 1 张" : ""}${picked ? " · 批量 " + picked + " 张" : ""}`
      : "不可用";
    manyBtn.disabled = !picked;
    manyBtn.textContent = picked ? `插入 ${picked} 个节点` : "插入多个节点";
    updateFoot();
    pgEl.innerHTML = pages > 1 ? `
      <button data-prev${page <= 1 ? " disabled" : ""}>◀</button>
      <span>第 ${page} / ${pages} 页</span>
      <button data-next${page >= pages ? " disabled" : ""}>▶</button>` : "";
    const prev = pgEl.querySelector("[data-prev]");
    if (prev) prev.addEventListener("click", () => { if (state.page > 1) { state.page--; load(); } });
    const next = pgEl.querySelector("[data-next]");
    if (next) next.addEventListener("click", () => { if (state.page < pages) { state.page++; load(); } });

    applyBtn.disabled = !state.sel;
    // nsfw=hide 在服务端完成，前端拿不到被藏数量，不伪造「隐藏 N 张」数字
    sub.innerHTML = DATA?.ok
      ? (state.src === "reference"
        ? `参考图库 · 已连接桌面端 ⭐${state.nsfw ? " · NSFW 可见" : ""}`
        : state.src === "media"
          ? "媒体资源库 · 已连接桌面端"
          : "input 目录 · 本地兜底")
      : esc((DATA && DATA.msg) || "桌面端未运行，仅 input 目录可选");

    root.classList.toggle("with-detail", !!state.detail);
    renderDetail();
    lastItems = items;
    state.hi = items.length ? Math.max(0, Math.min(items.length - 1, Number(state.hi) || 0)) : -1;
    bindCards(items);
    paintHighlight();
  }

  function paintHighlight() {
    const cards = Array.from(grid.querySelectorAll(".cftip-card"));
    cards.forEach((c, i) => c.classList.toggle("kb", i === state.hi));
    const cur = cards[state.hi];
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: "nearest" });
  }

  function bindCards(items) {
    const byKey = new Map((items || []).map(it => [keyOf(it), it]));
    grid.querySelectorAll(".cftip-card").forEach(card => {
      const it = byKey.get(card.dataset.key);
      if (!it) return;
      const key = keyOf(it);
      // 迷你 ℹ 贴徽章左缘：徽章宽度不定，按实测 offsetWidth 设 inline right（CSS 兜底 56px）
      const mini = card.querySelector(".cftip-mini-info");
      const bb = card.querySelector(".cftip-bb");
      if (mini && bb) mini.style.right = (bb.offsetWidth + 12) + "px";
      // 单击延时 250ms 选中（给 dblclick 让路）；dblclick 取消单击定时器并打开详情侧栏
      card.addEventListener("click", (ev) => {
        if (ev.target.closest(".cftip-mini-info")) return;
        if (ev.target.closest(".cftip-mt")) { ev.stopPropagation(); toggleMulti(key); return; }
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey) { ev.preventDefault(); toggleMulti(key); return; }
        clearTimeout(clickTimer);
        clickKey = key;
        clickTimer = setTimeout(() => { clickTimer = 0; toggleSelect(key); }, 250);
      });
      card.addEventListener("dblclick", (ev) => {
        if (ev.target.closest(".cftip-mini-info")) return;
        if (clickTimer && clickKey === key) { clearTimeout(clickTimer); clickTimer = 0; }
        openDetail(key);
      });
      card.addEventListener("contextmenu", (ev) => openCtxMenu(ev, it));
      // 迷你 ℹ：左键点击直接开详情（明确反馈）；hover 300ms 弹大预览面板
      if (mini) {
        mini.addEventListener("click", (ev) => { ev.stopPropagation(); openDetail(key); });
        mini.addEventListener("mouseenter", () => {
          clearTimeout(hp.closeTimer);
          clearTimeout(hp.openTimer);
          hp.openTimer = setTimeout(() => { hp.openTimer = 0; showItemPanel(it, mini); }, 300);
        });
        mini.addEventListener("mouseleave", () => {
          clearTimeout(hp.openTimer);
          schedulePanelClose();
        });
      }
    });
  }

  function toggleMulti(key) {
    if (state.multi.has(key)) state.multi.delete(key);
    else state.multi.set(key, true);
    render();
  }

  function toggleSelect(key) {
    if (state.sel && `${state.sel.src}:${state.sel.id}` === key) { state.sel = null; }
    else {
      const [src, id] = key.split(/:(.+)/);
      state.sel = { src, id };
    }
    render();
  }

  // output 图片的 PNG 元数据（prompt / LoRA / 生成参数）：按相对名缓存，打开详情才拉
  const OUT_META = new Map();   // rel -> {status: "loading"|"ok"|"err", data}
  function ensureOutputMeta(it) {
    const rel = String(it.image_id || "");
    if (!rel || OUT_META.has(rel)) return;
    const entry = { status: "loading", data: null };
    OUT_META.set(rel, entry);
    fetch("/cftimg/output_meta?id=" + encodeURIComponent(rel))
      .then(r => r.json())
      .then(d => { entry.status = d?.ok ? "ok" : "err"; entry.data = d; })
      .catch(e => { entry.status = "err"; entry.data = { ok: false, msg: String((e && e.message) || e) }; })
      .finally(() => {
        if (back.isConnected && state.detail === keyOf(it)) renderDetail();
      });
  }

  // 详情侧栏：大图 + 元信息 + prompt/negative/生成参数 + LoRA 回流 + 📂
  function renderDetail() {
    if (!state.detail) { aside.innerHTML = ""; return; }
    const it = LIB_CACHE.get(state.detail);
    if (!it) { state.detail = null; return; }
    const isRef = it.src === "reference";
    const isMedia = it.src === "media";
    const isOutput = it.src === "output";
    const isVideo = isMedia && it.kind === "video";
    const meta = isOutput ? (OUT_META.get(String(it.image_id || ""))?.data || null) : null;
    const hero = it.src === "reference"
      ? String(it.preview || "").replace(/w=\d+$/, "w=720")
      : (it.preview || "");
    const loras = Array.isArray(it.loras) ? it.loras : (meta?.loras || []);
    const tags = isMedia && Array.isArray(it.tags) ? it.tags : [];
    const snippet = isMedia ? String(it.snippet || "") : String(it.prompt || meta?.prompt || "");
    const negative = String(it.negative || meta?.negative || "");
    const sampler = it.sampler || meta?.sampler || "";
    const steps = it.steps ?? meta?.steps;
    const cfg = it.cfg ?? meta?.cfg;
    const seed = it.seed ?? meta?.seed;
    const width = it.width || meta?.width;
    const height = it.height || meta?.height;
    aside.innerHTML = `
      <div class="cftip-ah"><span class="cftip-an" title="${esc(it.label || it.filename)}">${esc(it.label || it.filename)}</span>
        <span class="cftip-ax" data-dx>✕</span></div>
      <div class="cftip-hero">${isVideo
        ? `<div class="cftip-ph" style="background:${placeholderColor(it.filename)}">🎬</div>`
        : hero
          ? `<img loading="lazy" src="${esc(hero)}" alt="" onerror="this.style.display='none';this.parentElement.textContent='?'">`
          : `<div class="cftip-ph" style="background:${placeholderColor(it.filename)}">${esc((it.filename || "?").charAt(0).toUpperCase())}</div>`}
      </div>
      <div class="cftip-meta">
        ${isRef ? `<span class="k">集合</span><span>${esc(it.collection || "—")}</span>`
          : `<span class="k">来源</span><span>${isMedia ? "媒体资源库" : isOutput ? "output 生成图" : "input 目录"}</span>`}
        ${isMedia && (it.dir_path || it.dir_path === "") ? `<span class="k">目录</span><span title="${esc(it.dir_path)}">${esc(it.dir_path || "（根目录）")}</span>` : ""}
        ${isRef && it.base_model ? `<span class="k">底模</span><span>${esc(it.base_model)}</span>` : ""}
        ${isMedia && it.checkpoint ? `<span class="k">checkpoint</span><span>${esc(it.checkpoint)}</span>` : ""}
        ${width && height ? `<span class="k">尺寸</span><span>${width}×${height}${it.ratio ? "（" + esc(it.ratio) + "）" : ""}</span>` : ""}
        ${isMedia && it.duration ? `<span class="k">时长</span><span>${Number(it.duration).toFixed(1)}s</span>` : ""}
        ${isRef && it.username ? `<span class="k">作者</span><span>${esc(it.username)}</span>` : ""}
        ${isRef && it.saved_at ? `<span class="k">保存于</span><span>${esc(fmtDate(it.saved_at))}</span>` : ""}
        ${isMedia && it.added_at ? `<span class="k">入库于</span><span>${esc(fmtDate(it.added_at))}</span>` : ""}
        ${isRef ? `<span class="k">image_id</span><span>${esc(it.image_id)}</span>` : ""}
        ${isMedia ? `<span class="k">item_id</span><span>${esc(it.image_id)}</span>` : ""}
      </div>
      ${tags.length ? `<div class="cftip-sec"><div class="sk">标签</div>
        ${tags.map(t => `<span class="cftip-chip2"${t.color ? ` style="border-color:${esc(t.color)}"` : ""}>${esc(t.name || "?")}</span>`).join("")}</div>` : ""}
      ${snippet ? `<div class="cftip-sec"><div class="sk">${isMedia ? "提示词摘要（点复制）" : "提示词（点复制）"}<button class="cftip-tbtn" data-tr="prompt">译</button></div>
        <div class="cftip-prompt" data-copy="${esc(snippet)}">${esc(snippet)}</div>
        <div class="cftip-prompt cftip-zhdst" data-zh="prompt" hidden></div></div>` : ""}
      ${negative ? `<div class="cftip-sec"><div class="sk">负面提示词（点复制）<button class="cftip-tbtn" data-tr="negative">译</button></div>
        <div class="cftip-prompt" data-copy="${esc(negative)}">${esc(negative)}</div>
        <div class="cftip-prompt cftip-zhdst" data-zh="negative" hidden></div></div>` : ""}
      ${(isRef || isOutput) && (sampler || steps != null || cfg != null || seed != null)
        ? `<div class="cftip-sec"><div class="sk">生成参数</div>
            ${[sampler && "🎯 " + sampler, steps != null && "步数 " + steps,
               cfg != null && "CFG " + cfg, seed != null && "seed " + seed]
              .filter(Boolean).map(x => `<span class="cftip-chip2">${esc(x)}</span>`).join("")}</div>` : ""}
      ${(isRef || isOutput) && loras.length ? `<div class="cftip-sec"><div class="sk">生成用 LoRA（${loras.length}）</div>
        ${loras.map((l, i) => `<div class="cftip-lora" title="${esc(l.name || "")}">
            <span class="nm">${esc(l.name || "?")}</span>
            <span class="hit" data-hit="${i}"></span>
            ${l.weight != null ? `<span class="wt">×${esc(l.weight)}</span>` : ""}</div>`).join("")}
        <button class="cftip-btn cftip-btns" data-stuff style="width:100%;margin-top:4px">⇩ 把 LoRA 塞进工作流堆栈</button></div>` : ""}
      <div class="cftip-act">
        <button class="cftip-btn cftip-btnp" data-dsel style="margin-left:auto">${state.sel && `${state.sel.src}:${state.sel.id}` === keyOf(it) ? "已选 ✓" : "选择这张"}</button>
      </div>`;
    aside.querySelector("[data-dx]").addEventListener("click", () => closeDetailAnimated());
    aside.querySelectorAll("[data-copy]").forEach(el => el.addEventListener("click", () => copyFlash(el, el.dataset.copy)));
    aside.querySelectorAll("[data-tr]").forEach(btn => btn.addEventListener("click", async () => {
      const which = btn.dataset.tr;
      const source = which === "negative" ? negative : snippet;
      const dst = aside.querySelector(`[data-zh="${which}"]`);
      if (!dst || dst.dataset.busy) return;
      dst.hidden = false;
      dst.dataset.busy = "1";
      dst.textContent = "翻译中…（经桌面端翻译服务）";
      const zh = await translateText(source);
      delete dst.dataset.busy;
      dst.textContent = zh
        ? "机器翻译（仅供参考，不改原文 / 不写盘）：" + zh
        : "翻译失败：桌面端未运行或未配置翻译服务（设置 → 翻译）";
    }));
    const dsel = aside.querySelector("[data-dsel]");
    if (dsel) dsel.addEventListener("click", () => {
      if (state.sel && `${state.sel.src}:${state.sel.id}` === keyOf(it)) { state.sel = null; }
      else { state.sel = { src: it.src, id: it.image_id }; }
      render();
    });
    const stuff = aside.querySelector("[data-stuff]");
    if (stuff) stuff.addEventListener("click", () => stuffLoras({ ...it, loras }));
    if ((isRef || isOutput) && loras.length) {
      fetchLoraNames().then(names => {
        aside.querySelectorAll("[data-hit]").forEach(el => {
          const l = loras[+el.dataset.hit];
          if (!l) return;
          const hit = matchLocalLora(l.name || "", names);
          el.textContent = hit ? "本地✓" : "未匹配";
          el.title = hit ? ("匹配本地：" + hit) : "没匹配到本地 lora 文件，塞入后执行会显式报错";
        });
      }).catch(() => {});
    }
    if (isOutput) ensureOutputMeta(it);
  }

  // 杀手锏：把参考图的生成用 LoRA 塞进图上的 CftLoraStack（多个取第一个）。
  // 合并规则：{"name","sm","sc","on":true}，已存在的（正/反斜杠同形）跳过。
  async function stuffLoras(item) {
    const loras = (item.loras || []).filter(l => l && String(l.name || "").trim());
    if (!loras.length) return;
    const stacks = (app.graph?._nodes || []).filter(n => n.type === "CftLoraStack");
    if (!stacks.length) {
      toast("图上没有 CFT LoRA 堆栈节点", "先添加「CFT LoRA 堆栈（选择器）」节点再塞", "warn");
      return;
    }
    const stack = stacks[0];
    if (stacks.length > 1) toast("图上有多个堆栈节点", `已使用第一个 #${stack.id}`, "warn");
    const w = (stack.widgets || []).find(x => x.name === "loras_json");
    if (!w) { toast("堆栈节点缺少 loras_json", "", "warn"); return; }
    let list = [];
    try {
      const v = JSON.parse(typeof w.value === "string" ? w.value || "[]" : "[]");
      if (Array.isArray(v)) list = v;
    } catch { list = []; }
    const locals = await fetchLoraNames();
    let added = 0, unmatched = 0;
    for (const l of loras) {
      const raw = String(l.name || "").trim();
      const local = matchLocalLora(raw, locals) || raw;
      const key = local.replace(/\\/g, "/");
      if (list.some(e => String(e?.name || "").replace(/\\/g, "/") === key)) continue;
      const wt = Number(l.weight);
      const strength = isFinite(wt) && wt > 0 ? wt : 1.0;
      list.push({ name: local, sm: strength, sc: strength, on: true });
      added++;
      if (!matchLocalLora(raw, locals)) unmatched++;
    }
    if (!added) { toast("没有可塞入的 LoRA", "列表里的 LoRA 已全部在堆栈中"); return; }
    w.value = JSON.stringify(list);
    stack.onResize?.(stack.size);
    app.graph.setDirtyCanvas(true, true);
    toast(`已塞入 ${added} 个 LoRA → 节点 #${stack.id}`,
      unmatched ? `其中 ${unmatched} 个未匹配本地库（按 C 站原名写入，执行时会显式报错，可停用或改名）` : "");
  }

  let qTimer = null;
  qInput.addEventListener("input", function () {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => { state.q = this.value.trim(); state.page = 1; load(); }, 300);
  });

  function selectedItems() {
    const out = [];
    if (state.multi.size) {
      for (const key of state.multi.keys()) {
        const it = LIB_CACHE.get(key);
        if (it) out.push(it);
      }
    } else if (state.sel) {
      const it = LIB_CACHE.get(`${state.sel.src}:${state.sel.id}`);
      if (it) out.push(it);
    }
    return out;
  }

  function injectCompareStyle() {
    if (document.getElementById("cftip-cmp-style")) return;
    const st = document.createElement("style");
    st.id = "cftip-cmp-style";
    st.textContent = `
    .cftip-cmp { position: fixed; inset: 0; z-index: 100060; background: rgba(0,0,0,.62);
      display: flex; align-items: center; justify-content: center; }
    .cftip-cmp .box { width: min(1080px, 94vw); max-height: 88vh; display: flex; flex-direction: column;
      background: #1c1c20; color: #e9e9ee; border-radius: 12px; border: 1px solid rgba(255,255,255,.14); overflow: hidden; }
    .cftip-cmp .bh { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid rgba(255,255,255,.1); }
    .cftip-cmp .bg { flex: 1; overflow: auto; display: grid; gap: 10px; padding: 12px;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
    .cftip-cmp .cell { border: 1px solid rgba(255,255,255,.1); border-radius: 10px; overflow: hidden; background: rgba(255,255,255,.03); }
    .cftip-cmp .cell img { width: 100%; max-height: 46vh; object-fit: contain; background: #111; display: block; }
    .cftip-cmp .meta { padding: 8px 10px; font-size: 11px; line-height: 1.55; }
    .cftip-cmp .meta .k { opacity: .55; margin-right: 4px; }
    .cftip-cmp .meta div { display: flex; gap: 4px; }
    .cftip-cmp .pr { margin-top: 6px; opacity: .85; white-space: pre-wrap; max-height: 90px; overflow: auto; }`;
    document.head.appendChild(st);
  }

  function showCompare() {
    const items = selectedItems().slice(0, 4);
    if (items.length < 2) { toast("至少选两张才能对比", "点卡片右上角的 ＋ 多选几张", "warn"); return; }
    injectCompareStyle();
    const el = document.createElement("div");
    el.className = "cftip-cmp";
    const cells = items.map((it) => {
      const rows = panelMetaRows(it).map(([k, v]) =>
        `<div><span class="k">${esc(k)}</span><span>${esc(String(v))}</span></div>`).join("");
      const prompt = String(it.prompt || "").trim();
      return `<div class="cell"><img src="${esc(it.preview || "")}" alt=""
        onerror="this.style.display='none'"><div class="meta">${rows}
        ${prompt ? `<div class="pr">${esc(prompt.slice(0, 240))}</div>` : ""}</div></div>`;
    }).join("");
    el.innerHTML = `<div class="box"><div class="bh"><b>对比 ${items.length} 张</b>
      <span style="opacity:.6;font-size:11px">并排看尺寸/底模/提示词差异</span><span style="flex:1"></span>
      <button data-x>✕</button></div><div class="bg">${cells}</div></div>`;
    document.body.appendChild(el);
    el.addEventListener("click", (ev) => { if (ev.target === el) el.remove(); });
    el.querySelector("[data-x]").addEventListener("click", () => el.remove());
  }

  async function collectSelected() {
    const items = selectedItems().map((it) => ({
      src: it.src,
      id: it.src === "reference" ? it.image_id : String(it.image_id),
      path: it.path || "",
    }));
    if (!items.length) { toast("没有选中的图片", "先点一张图，或用 ＋ 多选", "warn"); return; }
    const before = collectBtn.textContent;
    collectBtn.disabled = true;
    collectBtn.textContent = "收藏中…";
    try {
      const resp = await fetch("/cftimg/collect", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items }),
      });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.msg || "收藏失败");
      const failed = (data.results || []).filter((r) => !r.ok);
      if (data.saved) {
        toast(`已收藏 ${data.saved} 张到参考图库`,
          failed.length ? `${failed.length} 张失败：${failed[0].msg || failed[0].reason || ""}` : "",
          failed.length ? "warn" : "success");
      } else if (failed.length) {
        const first = failed[0];
        toast("收藏失败", String(first.desktop === false ? "桌面端未运行" : (first.msg || first.reason || "")).slice(0, 140), "warn");
      } else {
        toast("没有新增", "这些图已经在参考图库里", "info");
      }
    } catch (e) {
      toast("收藏失败", String((e && e.message) || e).slice(0, 140), "warn");
    } finally {
      collectBtn.textContent = before || "收藏到参考图库";
      updateFoot();
    }
  }

  function updateFoot() {
    const have = selectedItems().length;
    if (collectBtn) {
      collectBtn.disabled = !have;
      collectBtn.textContent = have > 1 ? `收藏 ${have} 张` : "收藏到参考图库";
    }
    if (compareBtn) {
      compareBtn.disabled = have < 2;
      compareBtn.textContent = have > 1 ? `对比 ${Math.min(have, 4)}` : "对比";
    }
  }

  collectBtn?.addEventListener("click", collectSelected);
  compareBtn?.addEventListener("click", showCompare);

  manyBtn.addEventListener("click", () => {
    const list = [];
    for (const key of state.multi.keys()) {
      const it = LIB_CACHE.get(key);
      if (!it) continue;
      list.push({
        src: it.src,
        id: it.src === "reference" ? it.image_id : String(it.image_id),
        path: it.path || "",
        label: it.label || it.filename || "",
      });
      rememberRecent(key);
    }
    if (!list.length) { toast("批量选择已过期", "请重新点选图片"); return; }
    onApplyMany?.(list);
    close();
  });

  applyBtn.addEventListener("click", () => {
    if (!state.sel) return;
    const it = LIB_CACHE.get(`${state.sel.src}:${state.sel.id}`);
    if (!it) { toast("选中的图片数据已过期", "请重新点选"); return; }
    rememberRecent(`${state.sel.src}:${state.sel.id}`);
    onApply?.({
      src: it.src,
      id: it.src === "reference" ? it.image_id : String(it.image_id),
      path: it.path || "",
      label: it.label || it.filename || "",
    });
    close();
  });

  LIB_CACHE = LIB_CACHE || new Map();
  if (current && current.src && current.id != null) {
    LIB_CACHE.set(`${current.src}:${current.id}`, {
      src: current.src, image_id: current.id, path: current.path || "",
      label: current.label || "", filename: current.label || "",
    });
  }
  await load();
  app.graph?.setDirtyCanvas?.(true, true);
}

export function pickerOpen() { return overlay != null; }
